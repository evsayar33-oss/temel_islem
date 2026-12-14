"""Append-only live observation and outcome records."""
from collections import defaultdict
from datetime import datetime, timezone, timedelta
import hashlib
import json
import os

from event_controls import compare as compare_event_controls
from research_matrix import lock as lock_research, RULES
from exit_policy_research import compare_peer as compare_exits, add as add_exits, report as exit_report
from evidence_storage import read_day, daily_report


def timestamp(text):
    return int(datetime.fromisoformat(text).timestamp())


def line(data):
    return json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def utc(moment):
    return datetime.fromtimestamp(moment, timezone.utc).isoformat()


def instrument(source):
    if not source or not source.get("url"):
        return None
    return [source["provider"], source["symbol"]]


def observations(frames, observed_at, *, event_coverage=False, research_context=None):
    for interval, assets in frames.items():
        step = int(interval.removesuffix("m")) * 60
        # The target opens after capture, with time for the workflow to persist it.
        target_start = (observed_at + 60 + step - 1) // step * step
        for asset, report in assets.items():
            candle = report.get("candle")
            if report["status"] != "CURRENT" or not candle:
                continue
            anchor = timestamp(candle["end"])
            if not 0 <= observed_at - anchor < step:
                continue
            primary = "spot" if asset in ("BTC", "ETH") else "futures"
            identity = instrument(report["source_status"].get(primary))
            if identity is None:
                continue
            hypotheses = []
            technical = report["drivers"]["technical"]
            if technical["status"] == "RANGE_BREAKOUT" and technical["aligns_with_candle"]:
                hypotheses.append({"name": "technical_breakout_continuation", "direction": technical["direction"]})
            for lane in ("spot", "futures"):
                pressure = report["drivers"].get(lane, {}).get("taker_imbalance")
                if pressure is not None and abs(pressure) >= .10:
                    hypotheses.append({"name": lane + "_aggressive_flow_continuation",
                                       "direction": 1 if pressure > 0 else -1, "taker_imbalance": pressure})
            for lane, model in report["preceding_flow_associations"].items():
                pressure = report["drivers"][lane].get("taker_imbalance")
                if model["status"] == "PRIOR_ASSOCIATION_VALIDATED" and pressure is not None and abs(pressure) >= .10:
                    value = model["beta"] * pressure
                    if value:
                        hypotheses.append({"name": lane + "_lagged_flow", "direction": 1 if value > 0 else -1,
                                           "beta": model["beta"], "taker_imbalance": pressure})
            event_ids = sorted({candidate["event_id"] for candidate in report["candidate_drivers"]
                                if candidate.get("event_id")})
            if not (report["candidate_drivers"] or hypotheses or event_coverage or research_context is not None):
                continue
            event_window = None
            if event_coverage:
                event_window = {"class": "EVENT_WINDOW" if event_ids else "CONTROL_WINDOW", "ids": event_ids}
            key = hashlib.sha256(line([asset, interval, identity, anchor]).encode()).hexdigest()[:24]
            yield {"kind": "observation", "id": key, "asset": asset, "interval": interval,
                   "observed_at": utc(observed_at), "anchor_end": anchor,
                   "target_start": target_start, "target_end": target_start + step, "instrument": identity,
                   "anchor_return_bps": candle["return_bps"], "candidates": report["candidate_drivers"],
                   "hypotheses": hypotheses, "event_window": event_window,
                   "policy_version": 1, "code_revision": os.getenv("GITHUB_SHA"),
                   **({"research": lock_research(report, research_context, primary)} if research_context is not None else {})}


def read_recent(folder, now):
    today = datetime.fromtimestamp(now, timezone.utc).date()
    for delta in range(10, -1, -1):
        path = folder / f"{today - timedelta(days=delta)}.jsonl"
        for record in read_day(path):
            yield json.loads(record)


def grade(entry, bars, now):
    end = entry["target_end"]
    if end > now:
        return None
    key = entry["interval"], entry["asset"]
    identity, series = bars.get(key, (None, {}))
    candle = series.get(end) if identity == entry["instrument"] else None
    record = {"kind": "outcome", "id": entry["id"], "observed_at": utc(now)}
    if candle is None:
        if now - end >= 7 * 86400:
            return {**record, "status": "UNOBSERVABLE_EXACT_BAR"}
        return None
    actual = candle.move
    sign = (actual > 0) - (actual < 0)
    prior = entry["anchor_return_bps"]
    baseline = (prior > 0) - (prior < 0)
    return {**record, "status": "GRADED", "return_bps": round(actual, 6), "target_end": end,
            "scores": [{"name": h["name"], "direction_hit": h["direction"] == sign,
                        "persistence_hit": baseline == sign} for h in entry["hypotheses"]]}


def exit_replay(originals,bars,now,outcomes=None):
    """Separate 3/5/10-bar exploration, never grades/replaces the original target."""
    book={};recovery_book={};missing=0;matched_original=0;revised_original=0
    outcomes=outcomes or {}
    for r in sorted(originals.values(),key=lambda x:x["observed_at"]):
        if not r.get("research"):continue
        step=int(r["interval"].removesuffix("m"))*60
        identity,series=bars.get((r["interval"],r["asset"]),(None,{}))
        if identity!=r["instrument"]:continue
        old=outcomes.get(r["id"],{})
        target=series.get(r["target_end"])
        verified=old.get("status")=="GRADED" and target is not None and abs(target.move-old["return_bps"])<=1e-6
        if old.get("status")=="GRADED" and not verified:revised_original+=1
        if verified:matched_original+=1
        for h in (3,5,10):
            start=r["target_start"]
            if start+(h+1)*step>now:continue
            path=[series.get(start+(i+1)*step) for i in range(h+1)]
            if any(x is None for x in path):missing+=1;continue
            price=path[0].open
            for side in (-1,1):
                fills=[side*(x.open/price-1) for x in path]
                trigger=[side*(x.close/price-1) for x in path[:-1]]
                result=compare_exits(trigger,fills,.0005)
                for i,rule in enumerate(RULES):
                    if r["research"]["l" if side==1 else "s"]&(1<<i):
                        key="/".join([r["asset"],r["interval"],*r["instrument"],rule,str(side),str(h)])
                        add_exits(book,key,result)
                        # The original candle prediction was graded on the first target bar.
                        # Its losing subset is diagnosis only, not a selection signal.
                        if verified and side*old["return_bps"]<=0:
                            add_exits(recovery_book,key,result)
    return {"research_only":True,"current_source_replay":True,"overlap_possible":True,
            "roundtrip_cost_bps":5,"missing_windows":missing,"groups":exit_report(book),
            "strategy_recovery":{"original_graded_matches":matched_original,"missing_or_revised_originals":revised_original,
                                 "original_direction_nonpositive":exit_report(recovery_book),
                                 "outcome_conditioned":True,"untouched_oos":False}}


def update(folder, frames, bars, now, *, event_coverage=False, research_context=None):
    folder.mkdir(parents=True, exist_ok=True)
    records = list(read_recent(folder, now))
    originals = {r["id"]: r for r in records if r["kind"] == "observation"}
    outcomes = {r["id"]: r for r in records if r["kind"] == "outcome"}
    pending = [r for key, r in originals.items() if key not in outcomes]
    scored = [outcome for entry in pending if (outcome := grade(entry, bars, now)) is not None]
    new = [r for r in observations(frames, now, event_coverage=event_coverage, research_context=research_context) if r["id"] not in originals]
    if new or scored:
        path = folder / (utc(now)[:10] + ".jsonl")
        with path.open("a", encoding="utf-8") as file:
            file.write("".join(line(record) + "\n" for record in new + scored))
    groups = defaultdict(list)
    for result in list(outcomes.values()) + scored:
        entry = originals.get(result["id"])
        if entry:
            for score in result.get("scores", []):
                groups[entry["asset"], entry["interval"], score["name"], entry.get("policy_version", 0)].append(score)
    performance = [
        {"asset": key[0], "interval": key[1], "hypothesis": key[2], "policy_version": key[3], "samples": len(scores),
         "hit_rate": sum(s["direction_hit"] for s in scores) / len(scores),
         "persistence_hit_rate": sum(s["persistence_hit"] for s in scores) / len(scores)}
        for key, scores in sorted(groups.items())
    ]
    review = daily_report(folder.parent, now, originals, outcomes | {row["id"]: row for row in scored}) if research_context is not None else None
    return {"research_review": review, "exit_replay":exit_replay(originals,bars,now,outcomes | {row["id"]: row for row in scored}), "new_observations": len(new), "new_outcomes": len(scored),
            "pending": len(pending) + len(new) - len(scored),
            "recent_hypothesis_performance": performance,
            "event_controls": compare_event_controls(originals, outcomes | {row["id"]: row for row in scored})}
