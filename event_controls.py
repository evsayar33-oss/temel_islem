"""Prospective event-window comparison with prior observed controls."""
from collections import defaultdict
from datetime import datetime, timezone
from statistics import median


def group(row):
    moment = datetime.fromtimestamp(row["target_start"], timezone.utc)
    return (row["asset"], row["interval"], tuple(row["instrument"]), moment.hour, moment.weekday() >= 5)


def compare(originals, outcomes):
    controls = defaultdict(list)
    events = []
    for key, row in originals.items():
        outcome = outcomes.get(key)
        if not outcome or outcome["status"] != "GRADED" or row.get("event_window") is None:
            continue
        if row["event_window"]["class"] == "CONTROL_WINDOW":
            controls[group(row)].append((outcome["observed_at"], abs(outcome["return_bps"])))
        elif row["event_window"]["class"] == "EVENT_WINDOW":
            events.append((row, outcome))
    details = []
    for row, outcome in events:
        # A matched comparison is constructed entirely from outcomes that were
        # already observed when the event-window hypothesis was locked.
        matches = [value for seen, value in controls[group(row)] if seen <= row["observed_at"]]
        baseline = median(matches) if len(matches) >= 5 else None
        details.append({"id": row["id"], "asset": row["asset"], "interval": row["interval"],
                        "event_ids": row["event_window"]["ids"], "controls": len(matches),
                        "status": "MATCHED_DESCRIPTIVE" if baseline is not None else "INSUFFICIENT_CONTROLS",
                        "absolute_return_bps": round(abs(outcome["return_bps"]), 6),
                        "control_median_bps": baseline,
                        "excess_absolute_return_bps": (round(abs(outcome["return_bps"]) - baseline, 6)
                                                        if baseline is not None else None)})
    return {"eligible_controls": sum(map(len, controls.values())), "graded_events": len(events),
            "comparisons": details}
