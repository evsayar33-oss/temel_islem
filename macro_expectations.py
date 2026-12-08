"""Prospective numeric locks for official CPI, Fed and oil releases."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from html import unescape
import json
import math
from pathlib import Path
import re

from consensus import CALENDAR
from forward import line
from official_releases import CPI_SCHEDULE, EIA_SCHEDULE, eia_release
from release_surprises import EASTERN, official_dates

IDENTITIES = {
    "US_CPI": ("CPI", "headline_sa_monthly_pct", "%"),
    "FOMC_RATE_DECISION": ("Fed Interest Rate Decision", "target_upper_pct", "%"),
    "EIA_CRUDE_INVENTORY": ("Crude Oil Inventories", "weekly_change_thousand_bbl", "M"),
}


def parse_provider_value(text, suffix):
    clean = unescape(text or "").strip().replace(",", "")
    if not re.fullmatch(r"[+-]?\d+(?:\.\d+)?" + re.escape(suffix), clean):
        return None
    value = Decimal(clean[:-1])
    return value * (1000 if suffix == "M" else 1)


def prospective_lock(spec, documents, now):
    release = spec["stamp"]
    if not now < release:
        return None
    title, metric, unit = IDENTITIES[spec["kind"]]
    rows = []
    for url, data in documents:
        if not isinstance(data.get("data"), dict):
            return None
        for item in data["data"].get("rows") or []:
            if (item["country"] != "United States" or item["eventName"].strip() != title
                    or item["gmt"] != release.astimezone(EASTERN).strftime("%H:%M")):
                continue
            rows.append((url, item))
    # CPI's unlabeled monthly/yearly rows must be disambiguated by the prior
    # official monthly print. If two values agree, we have no usable identity.
    expected_prior = Decimal(str(spec["previous"]))
    if spec["kind"] == "US_CPI":
        expected_prior = expected_prior.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
        rows = [(url, row) for url, row in rows
                if parse_provider_value(row.get("previous"), unit) == expected_prior]
    if len(rows) != 1:
        return None
    source, row = rows[0]
    value = parse_provider_value(row.get("consensus"), unit)
    provider_prior = parse_provider_value(row.get("previous"), unit)
    if value is None or provider_prior != expected_prior or unescape(row.get("actual") or "").strip():
        return None
    return {"record": "EXPECTATION", "kind": spec["kind"], "metric": metric, "period": spec["period"],
            "release_at": release.astimezone(timezone.utc).isoformat(), "expected": float(value),
            "previous_official_value": float(expected_prior), "source": source,
            "schedule_source": spec["source"], "observed_at": now.isoformat(),
            "basis": "PROVIDER_CONSENSUS_MATCHED_TO_OFFICIAL_SCHEDULE_AND_PRIOR",
            "requires_release_time_confirmation": True}


def schedule_cpi(read, now):
    try:
        return official_dates(read(CPI_SCHEDULE), "Consumer Price Index")
    except (OSError, ValueError, UnicodeError):
        snapshot = json.loads((Path(__file__).parent / "data/bls_cpi_schedule.json").read_text())
        reviewed = datetime.fromisoformat(snapshot["reviewed_at"])
        if not reviewed <= now <= reviewed + timedelta(days=45) or snapshot["source"] != CPI_SCHEDULE:
            raise ValueError("stale official CPI calendar copy")
        return {key: datetime.fromisoformat(stamp) for key, stamp in snapshot["release_at"].items()}


def fed_schedule(read, now):
    local = now.astimezone(EASTERN)
    months = {local.strftime("%Y-%B"), (local + timedelta(days=7)).strftime("%Y-%B")}
    for month in sorted(months):
        url = f"https://www.federalreserve.gov/newsevents/{month.lower()}.htm"
        html = read(url).decode("utf-8-sig")
        for day in re.findall(r"<p>2:30 p\.m\.</p>\s*</div>\s*<div[^>]*>\s*"
                             r'<p><a href="https://www\.federalreserve\.gov/live-broadcast\.htm">'
                             r"FOMC Press Conference</a>\s*</p>.*?</div>\s*<div[^>]*>\s*<p>(\d{1,2})</p>",
                             html, flags=re.S):
            stamp = datetime.strptime(f"{month}-{day}", "%Y-%B-%d").replace(hour=14, tzinfo=EASTERN)
            # Scheduled decision precedes the officially listed press conference by 30 min.
            # The release timestamp is rechecked against the actual statement before settlement.
            yield stamp, url


def upcoming(read, latest, inventory, now):
    for name, observation in latest.items():
        if name not in IDENTITIES:
            continue
        metric = IDENTITIES[name][1]
        prior = observation["metrics"].get(metric)
        try:
            if name == "US_CPI":
                if prior is None:
                    prior = observation["metrics"]["headline_sa_monthly_pct_current_vintage"]
                for period, stamp in schedule_cpi(read, now).items():
                    if now < stamp <= now + timedelta(days=7):
                        yield {"kind": name, "stamp": stamp, "period": period, "previous": prior,
                               "source": CPI_SCHEDULE}
            elif name == "FOMC_RATE_DECISION":
                for stamp, url in fed_schedule(read, now):
                    if now < stamp <= now + timedelta(days=7):
                        yield {"kind": name, "stamp": stamp, "period": stamp.date().isoformat(), "previous": prior,
                               "source": url}
            elif inventory.get("next_release_date"):
                period = datetime.fromisoformat(inventory["period_end"]).date() + timedelta(days=7)
                next_inventory = {**inventory, "period_end": period.isoformat(),
                                  "release_date": inventory["next_release_date"]}
                scheduled = eia_release(next_inventory, read(EIA_SCHEDULE))
                stamp = datetime.fromisoformat(scheduled["release_at"])
                if now < stamp <= now + timedelta(days=7):
                    yield {"kind": name, "stamp": stamp, "period": period.isoformat(), "previous": prior,
                           "source": EIA_SCHEDULE}
        except (OSError, ValueError, KeyError, TypeError, InvalidOperation):
            continue


def settle(lock, actual):
    identity = lock["kind"], lock["period"], lock["release_at"]
    if identity != (actual["kind"], actual["period"], actual["release_at"]):
        return None
    if not datetime.fromisoformat(lock["observed_at"]) < datetime.fromisoformat(actual["release_at"]):
        return None
    value = actual["metrics"].get(lock["metric"])
    if type(value) not in (int, float) or not math.isfinite(value):
        return None
    return {**lock, "record": "SURPRISE", "actual": value, "actual_source": actual["source"],
            "actual_timing_basis": actual["timing_basis"], "difference": round(value - lock["expected"], 6)}


def refresh(path, read, read_json, latest, inventory, clock):
    history = [json.loads(raw) for raw in path.read_text().splitlines()] if path and path.is_file() else []
    locks = {(r["kind"], r["period"], r["release_at"]): r for r in history if r["record"] == "EXPECTATION"}
    done = {(r["kind"], r["period"], r["release_at"]) for r in history if r["record"] == "SURPRISE"}
    now = datetime.fromtimestamp(clock(), timezone.utc)
    coverage, additions = [], []
    for spec in upcoming(read, {r["kind"]: r for r in latest}, inventory, now):
        stamp = spec["stamp"].astimezone(EASTERN)
        entry = {"kind": spec["kind"], "official_reference": spec["source"],
                 "release_at": stamp.astimezone(timezone.utc).isoformat(), "status": "NO_VERIFIED_PROVIDER_VALUE"}
        try:
            docs = [(url, read_json(url)) for shift in (-1, 0, 1)
                    if (url := CALENDAR + (stamp.date() + timedelta(days=shift)).isoformat())]
            lock = prospective_lock(spec, docs, datetime.fromtimestamp(clock(), timezone.utc))
            if lock:
                key = lock["kind"], lock["period"], lock["release_at"]
                if key not in locks or locks[key]["expected"] != lock["expected"]:
                    additions.append(lock)
                    locks[key] = lock
                entry.update(status="OBSERVED_PRE_RELEASE_CONSENSUS", expected=lock["expected"])
        except (OSError, ValueError, TypeError, KeyError, InvalidOperation) as error:
            entry["error_type"] = type(error).__name__
        coverage.append(entry)
    for actual in latest:
        key = actual["kind"], actual["period"], actual["release_at"]
        if key in locks and key not in done:
            result = settle(locks[key], actual)
            if result:
                additions.append(result)
    if additions and path:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as file:
            file.write("".join(line(record) + "\n" for record in additions))
    return {"upcoming": coverage, "new_records": additions, "saved_expectations": len(locks)}
