"""Measure the observed crypto response to released BLS labor data."""
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
from statistics import mean

from forward import line
from release_surprises import BLS_SCHEDULE, METRICS, OBSERVATIONS

STEP = 300
HORIZONS = {"30m": 1800, "4h": 14400, "1d": 86400, "3d": 259200}
BASKET = ("SOL", "XRP", "ADA", "LINK")
INDICATORS = {indicator: (series, unit) for indicator, series, unit, _ in METRICS.values()}


def release_inputs(schedule, rows, locks, now):
    matches = {}
    for row in rows:
        metric = row["indicator_id"]
        period = row["period"]
        release = schedule.get(period)
        if INDICATORS.get(metric) != (row.get("source_series"), row.get("unit")) or release is None:
            continue
        if not 0 <= now - release.timestamp() <= 7 * 86400:
            continue
        observed = datetime.fromisoformat(row["first_seen_utc"])
        actual = row["value_first_observed"]
        if observed.utcoffset() is None or not release.timestamp() <= observed.timestamp() <= now:
            continue
        if type(actual) not in (int, float) or not math.isfinite(actual):
            continue
        event = matches.setdefault(period, {"period": period, "anchor": int(release.timestamp()),
                                           "release_at": release.astimezone(timezone.utc).isoformat(),
                                           "metrics": {}, "duplicated": set()})
        if metric in event["metrics"]:
            event["duplicated"].add(metric)
        record = {"actual": actual, "unit": row["unit"], "series": row["source_series"],
                  "actual_first_seen": observed.isoformat(), "actual_source": OBSERVATIONS,
                  "expectation_status": "NO_VERIFIED_PRE_RELEASE_SURPRISE"}
        month = datetime.strptime(period, "%Y-%m")
        previous_period = (month - timedelta(days=1)).strftime("%Y-%m")
        prior = [candidate for candidate in rows if
                 (candidate["indicator_id"], candidate["period"], candidate.get("source_series"),
                  candidate.get("unit")) == (metric, previous_period, row["source_series"], row["unit"])
                 and datetime.fromisoformat(candidate["first_seen_utc"]) < release]
        if len(prior) == 1 and math.isfinite(prior[0]["value_first_observed"]):
            comparator = prior[0]["value_first_observed"]
            record.update(prior_period=previous_period, prior_first_observed=comparator,
                          change_vs_prior_observation=round(actual - comparator, 6))
        candidates = [lock for lock in locks if lock.get("kind") == "surprise" and
                      (lock["indicator"], lock["period"], lock["release_at"], lock["unit"],
                       lock["series"], lock["actual"]) ==
                      (metric, period, event["release_at"], row["unit"], row["source_series"], actual)]
        if len(candidates) == 1 and datetime.fromisoformat(candidates[0]["observed_at"]) < release:
            lock = candidates[0]
            record.update(expectation_status="VERIFIED_PRE_RELEASE_SURPRISE",
                          expected=lock["expected"], surprise=lock["difference"],
                          expectation_source=lock["source"], expected_observed_at=lock["observed_at"])
        event["metrics"][metric] = record
    for event in matches.values():
        for key in event.pop("duplicated"):
            del event["metrics"][key]
    return [event for event in matches.values() if event["metrics"]]


def monitored_news(items, existing, now):
    """Interpret exact-time monitored headlines without inferring direction."""
    seen = {event.get("source") for event in existing}
    result = []
    for item in items:
        if item["source"] in seen or item.get("basis") == "BULLETIN_SNAPSHOT_NOT_INDIVIDUAL_RELEASE":
            continue
        published = datetime.fromisoformat(item["published_at"])
        observed = datetime.fromisoformat(item["first_seen_at"])
        age = now - published.timestamp()
        if published.utcoffset() is None or observed.utcoffset() is None or not 0 <= age <= 7 * 86400:
            continue
        if not published <= observed or observed.timestamp() > now:
            continue
        # The next UTC boundary avoids mixing pre-publication trades.
        anchor = math.ceil(published.timestamp() / STEP) * STEP
        result.append({"kind": "MONITORED_NEWS", "period": item["id"], "anchor": anchor,
                       "release_at": published.astimezone(timezone.utc).isoformat(), "metrics": {},
                       "source": item["source"], "title": item["title"], "scope_asset": item["asset"],
                       "observed_at": observed.isoformat(), "timing_basis": "FIRST_FULL_WINDOW_AFTER_PUBLICATION"})
        seen.add(item["source"])
    return result


def exact_return(bars, anchor, end, now, *, require_contiguous=True):
    if end > now:
        return {"status": "AWAITING_CLOSE"}
    if anchor not in bars or end not in bars:
        return {"status": "MISSING_EXACT_WINDOW"}
    contiguous = all(stamp in bars for stamp in range(anchor + STEP, end + 1, STEP))
    if require_contiguous and not contiguous:
        return {"status": "MISSING_EXACT_WINDOW"}
    return {"status": "OBSERVED", "return_pct": round(100 * (bars[end].close / bars[anchor].close - 1), 6),
            "basis": "CONTIGUOUS_BARS" if contiguous else "ALIGNED_ENDPOINTS_WITH_INTERIOR_GAPS"}


def reaction_path(bars, anchor, now):
    pre=exact_return(bars,anchor-1800,anchor,now)
    early=exact_return(bars,anchor,anchor+1800,now)
    late=exact_return(bars,anchor+1800,anchor+3600,now)
    if anchor+3600>now:return {"status":"AWAITING_CLOSE"}
    if any(x["status"]!="OBSERVED" for x in (pre,early,late)):
        return {"status":"MISSING_EXACT_WINDOW"}
    a,b,c=(x["return_pct"] for x in (pre,early,late))
    path=[100*(bars[t].close/bars[anchor].close-1) for t in range(anchor,anchor+3600+STEP,STEP)]
    return {"status":"OBSERVED","pre_30m_pct":a,"post_0_30m_pct":b,"post_30_60m_pct":c,
            "post_60m_pct":round(path[-1],6),"max_up_pct":round(max(path),6),"max_down_pct":round(min(path),6),
            "pattern":"CONTINUATION" if b*c>0 else "REVERSAL" if b*c<0 else "FLAT",
            "causality":"UNRESOLVED"}


def monetary_context(bars, anchor, now):
    end = anchor + HORIZONS["30m"]
    if end > now:
        return {"status": "AWAITING_CLOSE"}
    if anchor not in bars or end not in bars:
        return {"status": "MISSING_ALIGNED_FED_FUNDS_PRICES"}
    bps = round(100 * (bars[anchor].close - bars[end].close), 4)
    return {"status": "OBSERVED", "implied_rate_change_bps": bps,
            "basis": "ZQ_FRONT_CONTRACT_MONTH_AVERAGE_RATE",
            "interpretation": "EASING_REPRICING" if bps < 0 else "TIGHTER_REPRICING" if bps > 0 else "UNCHANGED"}


def flow_context(bars, anchor, now):
    end = anchor + HORIZONS["30m"]
    if end > now:
        return {"status": "AWAITING_CLOSE"}
    parts = [bars.get(t) for t in range(anchor + STEP, end + 1, STEP)]
    if not all(bar and bar.imbalance is not None and bar.volume for bar in parts):
        return {"status": "MISSING_SIGNED_FLOW_WINDOW"}
    weights = [bar.flow_volume if bar.flow_volume is not None else bar.volume for bar in parts]
    result = sum(weight * bar.imbalance for weight, bar in zip(weights, parts)) / sum(weights)
    return {"status": "OBSERVED", "taker_imbalance": round(result, 6)}


def evaluate(event, prices, now):
    anchor = event["anchor"]
    results = {}
    for window, width in HORIZONS.items():
        returns = {asset: exact_return(prices.get(asset, {}), anchor, anchor + width, now)
                   for asset in ("BTC", "ETH", *BASKET)}
        parts = [returns[asset] for asset in BASKET]
        result = {"instruments": returns, "altcoin_basket": {"members": list(BASKET),
                  "status": "AWAITING_CLOSE" if anchor + width > now else "INCOMPLETE_BASKET"}}
        if all(part["status"] == "OBSERVED" for part in parts):
            basket_return = round(mean(part["return_pct"] for part in parts), 6)
            result["altcoin_basket"].update(status="OBSERVED", return_pct=basket_return)
            if returns["BTC"]["status"] == "OBSERVED":
                result["altcoin_basket"]["relative_to_btc_pp"] = round(
                    basket_return - returns["BTC"]["return_pct"], 6
                )
        results[window] = result
    monetary = monetary_context(prices.get("ZQ", {}), anchor, now)
    kind = event.get("kind", "US_EMPLOYMENT")
    metrics = event["metrics"] if kind == "US_EMPLOYMENT" else {}
    payroll = metrics.get("nonfarm_change_k", {}).get("surprise")
    unemployment = metrics.get("unemployment_pct", {}).get("surprise")
    if payroll is None or unemployment is None:
        labor = "INSUFFICIENT_VERIFIED_CONSENSUS"
    elif payroll < 0 and unemployment > 0:
        labor = "BOTH_SURPRISES_WEAKER_LABOR"
    elif payroll > 0 and unemployment < 0:
        labor = "BOTH_SURPRISES_STRONGER_LABOR"
    else:
        labor = "MIXED_OR_FLAT_SURPRISES"
    traditional = {window: {asset: exact_return(prices.get(asset, {}), anchor, anchor + width, now,
                                                 require_contiguous=False)
                            for asset in ("SP500", "NQ", "XAU", "XAG", "OIL", "WTI")}
                   for window, width in HORIZONS.items()}
    return {"scenario_id": f"{kind}:{event['period']}:{anchor}", "release_at": event["release_at"],
            "anchor_basis": event.get("timing_basis", "OFFICIAL_SCHEDULED_TIME"),
            "schedule_source": event.get("source", BLS_SCHEDULE),
            "headline": event.get("title"), "news_scope": event.get("scope_asset"),
            "news_observed_at": event.get("observed_at"),
            "official_metrics": event["metrics"] if kind != "US_EMPLOYMENT" else {},
            "traditional_market_reaction": traditional,
            "labor": metrics, "labor_interpretation": labor if kind == "US_EMPLOYMENT" else "NOT_EMPLOYMENT_RELEASE", "rates_30m": monetary,
            "market_reaction": results,
            "reaction_path_60m":{asset:reaction_path(prices.get(asset,{}),anchor,now)
                                 for asset in ("BTC","ETH",*BASKET,*(("SP500","NQ","XAU","XAG","OIL","WTI") if kind!="US_EMPLOYMENT" else ()))},
            "flow_30m": {
                f"{asset}_{lane}": flow_context(prices.get(asset if lane == "spot" else asset + "_PERP", {}), anchor, now)
                for asset in ("BTC", "ETH") for lane in ("spot", "perp")
            }, "causality": "UNRESOLVED",
            "assessment_basis": "OBSERVED_EVENT_WINDOW_REACTION"}


def archive(path: Path, scenarios, now):
    """Freeze each first completed market measurement, including split coverage."""
    seen = set()
    if path.is_file():
        for raw in path.read_text().splitlines():
            item = json.loads(raw)
            seen.add((item["scenario_id"], item["window"], item["instrument"]))
    records = []
    for scenario in scenarios:
        groups = {}
        for window, reaction in scenario["market_reaction"].items():
            groups[window] = {**reaction["instruments"], "ALT_BASKET": reaction["altcoin_basket"]}
        for window, market in scenario.get("traditional_market_reaction", {}).items():
            groups[window].update(market)
        groups["pre30_post60_path_v1"]=scenario.get("reaction_path_60m",{})
        groups["30m"]["ZQ"] = scenario["rates_30m"]
        groups["30m"].update({key + "_flow": value for key, value in scenario["flow_30m"].items()})
        for window, items in groups.items():
            for instrument, record in items.items():
                key = scenario["scenario_id"], window, instrument
                if key not in seen and record["status"] == "OBSERVED":
                    records.append({"scenario_id": key[0], "window": window, "instrument": instrument,
                                    "observed_at": datetime.fromtimestamp(now, timezone.utc).isoformat(),
                                    "release_at": scenario["release_at"],
                                    "schedule_basis": scenario.get("schedule_basis"),
                                    "source": scenario.get("market_sources", {}).get(instrument.removesuffix("_flow")),
                                    "data": record})
                    seen.add(key)
    if records:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as file:
            file.write("".join(line(record) + "\n" for record in records))
    return len(records)
