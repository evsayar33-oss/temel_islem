"""Pre-release Nasdaq consensus and official BLS identity reconciliation."""
from datetime import datetime, timedelta, timezone
from html import unescape
import json
import math
from pathlib import Path
import re
from zoneinfo import ZoneInfo

from consensus import CALENDAR
from forward import line, utc

BLS_SCHEDULE = "https://www.bls.gov/schedule/news_release/empsit.htm"
OBSERVATIONS = ("https://raw.githubusercontent.com/evsayar33-oss/quant_superlab/"
                "main/decisions/usd/observations.json")
EASTERN = ZoneInfo("America/New_York")
METRICS = {
    "Nonfarm Payrolls": ("nonfarm_change_k", "CES0000000001", "THOUSANDS", "K"),
    "Unemployment Rate": ("unemployment_pct", "LNS14000000", "PERCENT", "%"),
}


def official_dates(raw, title="Employment Situation"):
    html = raw.decode("utf-8-sig")
    if f"Schedule of Releases for the {title}" not in html:
        raise ValueError("unexpected BLS schedule")
    rows = re.findall(r'<tr class="release-list-(?:even|odd)-row">\s*<td>([^<]+)</td>\s*'
                      r'<td>([^<]+)</td>\s*<td>([^<]+)</td>', html)
    result = {}
    for period, day, clock in rows:
        try:
            month = datetime.strptime(period.strip(), "%B %Y").strftime("%Y-%m")
            stamp = datetime.strptime(day.strip().replace(".", "") + " " + clock.strip(),
                                      "%b %d, %Y %I:%M %p").replace(tzinfo=EASTERN)
        except ValueError:
            try:
                stamp = datetime.strptime(day.strip() + " " + clock.strip(),
                                          "%B %d, %Y %I:%M %p").replace(tzinfo=EASTERN)
                month = datetime.strptime(period.strip(), "%B %Y").strftime("%Y-%m")
            except ValueError:
                continue
        if month in result or stamp.strftime("%Y-%m") <= month:
            raise ValueError("invalid or duplicate BLS period")
        result[month] = stamp
    if not result:
        raise ValueError("empty BLS schedule")
    return result


def provider_lock(documents, period, release, observed):
    if observed.utcoffset() is None or release.utcoffset() is None or observed >= release:
        return []
    locks = []
    for title, (indicator, series, unit, suffix) in METRICS.items():
        matches = []
        for url, document in documents:
            calendar = document.get("data")
            if not isinstance(calendar, dict):
                return []
            for row in calendar.get("rows") or []:
                if (row["country"] == "United States" and row["eventName"].strip() == title
                        and row["gmt"] == release.strftime("%H:%M")):
                    matches.append((url, row))
        if len(matches) != 1:
            continue
        url, row = matches[0]
        if unescape(row["actual"] or "").strip():
            continue
        expected = unescape(row["consensus"] or "").strip().replace(",", "")
        if not re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]+)?" + re.escape(suffix), expected):
            continue
        number = float(expected[:-1])
        if not math.isfinite(number):
            continue
        locks.append({"kind": "expectation", "indicator": indicator, "series": series, "unit": unit,
                      "period": period, "release_at": release.astimezone(timezone.utc).isoformat(),
                      "expected": number, "observed_at": observed.isoformat(),
                      "source": url, "official_schedule": BLS_SCHEDULE})
    return locks


def reconcile(locks, results, schedule, now):
    settled = []
    for lock in locks:
        # Revalidate the persisted lock at settlement, not only at collection.
        # A corrupt record must never stop unrelated valid releases.
        try:
            expected = lock["expected"]
            observed = datetime.fromisoformat(lock["observed_at"])
            release = schedule.get(lock["period"])
            if (release is None or release.utcoffset() is None or now.utcoffset() is None
                    or observed.utcoffset() is None or not observed < release <= now
                    or release.astimezone(timezone.utc).isoformat() != lock["release_at"]
                    or type(expected) not in (int, float) or not math.isfinite(expected)):
                continue
            identity = (lock["indicator"], lock["period"], lock["series"], lock["unit"])
            if not any((indicator, series, unit) == (identity[0], identity[2], identity[3])
                       for indicator, series, unit, _ in METRICS.values()):
                continue
            rows = [r for r in results if isinstance(r, dict) and
                    (r.get("indicator_id"), r.get("period"), r.get("source_series"), r.get("unit")) == identity]
            if len(rows) != 1:
                continue
            row = rows[0]
            first_seen = datetime.fromisoformat(row["first_seen_utc"])
            actual = row["value_first_observed"]
            if (first_seen.utcoffset() is None or not release <= first_seen <= now
                    or type(actual) not in (int, float) or not math.isfinite(actual)):
                continue
            difference = actual - expected
            if not math.isfinite(difference):
                continue
            settled.append({**lock, "kind": "surprise", "actual": actual, "actual_seen_at": first_seen.isoformat(),
                            "difference": round(difference, 6), "actual_source": OBSERVATIONS,
                            "actual_basis": "UPSTREAM_FIRST_OBSERVED_OFFICIAL_SERIES"})
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    return settled


def load_schedule(read_bytes, now):
    try:
        return official_dates(read_bytes(BLS_SCHEDULE)), {"schedule_basis": "LIVE_OFFICIAL_BLS"}
    except (OSError, ValueError, UnicodeError) as error:
        metadata = {"live_schedule_error": type(error).__name__}
    try:
        snapshot = json.loads((Path(__file__).parent / "data/bls_employment_schedule.json").read_text())
        reviewed = datetime.fromisoformat(snapshot["reviewed_at"])
        if snapshot["source"] != BLS_SCHEDULE or not reviewed <= now <= reviewed + timedelta(days=45):
            raise ValueError("unusable official schedule snapshot")
        schedule = {period: datetime.fromisoformat(stamp).astimezone(EASTERN)
                    for period, stamp in snapshot["release_at"].items()}
        return schedule, {**metadata, "schedule_basis": "REVIEWED_OFFICIAL_BLS_SNAPSHOT",
                          "schedule_reviewed_at": snapshot["reviewed_at"]}
    except (OSError, ValueError, KeyError, TypeError) as error:
        return {}, {**metadata, "error_type": type(error).__name__}


def refresh(state: Path, read_json, read_bytes, clock):
    report = {"status": "UNAVAILABLE", "new_expectations": 0, "new_surprises": 0, "upcoming": [],
              "official_schedule": BLS_SCHEDULE}
    initial = datetime.fromtimestamp(clock(), timezone.utc)
    schedule, metadata = load_schedule(read_bytes, initial)
    report.update(metadata)
    if not schedule:
        return report
    path = state / "bls_consensus.jsonl"
    past = [json.loads(row) for row in path.read_text().splitlines()] if path.is_file() else []
    latest, settled = {}, set()
    for row in past:
        key = row["indicator"], row["period"], row["release_at"]
        if row["kind"] == "expectation":
            latest[key] = row
        else:
            settled.add(key)
    new = []
    for period, release in sorted(schedule.items()):
        if not initial < release <= initial + timedelta(days=8):
            continue
        report["upcoming"].append({"period": period, "release_at": utc(int(release.timestamp()))})
        try:
            # Search the official date and its adjacent request buckets.
            # The calendar API has returned an event in the next day's bucket.
            docs = [(url, read_json(url)) for delta in (-1, 0, 1)
                    if (url := CALENDAR + (release.date() + timedelta(days=delta)).isoformat())]
            for lock in provider_lock(docs, period, release, datetime.fromtimestamp(clock(), timezone.utc)):
                key = lock["indicator"], lock["period"], lock["release_at"]
                if key not in latest or latest[key]["expected"] != lock["expected"]:
                    entry = {**lock, "schedule_basis": report["schedule_basis"]}
                    latest[key] = entry
                    new.append(entry)
        except (OSError, ValueError, KeyError, TypeError) as error:
            report["provider_error"] = type(error).__name__
    report["new_expectations"] = len(new)
    now = datetime.fromtimestamp(clock(), timezone.utc)
    due = [row for key, row in latest.items()
           if key not in settled and datetime.fromisoformat(row["release_at"]) <= now]
    if due and report["schedule_basis"] == "LIVE_OFFICIAL_BLS":
        try:
            results = reconcile(due, read_json(OBSERVATIONS), schedule, now)
            report["new_surprises"] = len(results)
            new.extend(results)
        except (OSError, ValueError, KeyError, TypeError) as error:
            report["actual_error"] = type(error).__name__
    if new:
        state.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as file:
            file.write("".join(line(row) + "\n" for row in new))
    report.update(status="MONITORING", locked_releases=len(latest),
                  awaiting_live_schedule=len(due) if report["schedule_basis"] != "LIVE_OFFICIAL_BLS" else 0)
    return report
