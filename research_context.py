"""Point-in-time context receipts; no market direction or execution permission."""
from datetime import datetime, timezone, timedelta
import hashlib
import json
from pathlib import Path

from usd_regime_reference import reference, digest, clock

def canonical(row):
    return json.dumps(row, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))

def atomic(path, row):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(canonical(row) + "\n", encoding="utf-8")
    tmp.replace(path)

def receipt(root, row):
    """Content-addressed, append-only evidence; reject incompatible existing bytes."""
    key = hashlib.sha256(canonical(row).encode()).hexdigest()
    target = root / (key + ".json")
    if target.exists():
        if json.loads(target.read_text()) != row:
            raise ValueError("receipt content mismatch")
    else:
        atomic(target, row)
    return key

def remember_events(root, items):
    """Retain first actual capture of each version, not publisher's time."""
    if root is None:
        return items
    result = []
    for item in items:
        payload = {k: v for k, v in item.items() if k != "first_seen_at"}
        key = hashlib.sha256(canonical(payload).encode()).hexdigest()
        path = root / key[:2] / (key + ".json")
        if path.exists():
            row = json.loads(path.read_text())
            if {k: v for k, v in row.items() if k != "first_seen_at"} != payload:
                raise ValueError("event version collision")
            if clock(row["first_seen_at"]) > clock(item["first_seen_at"]):
                raise ValueError("first-seen time in future")
        else:
            row = item
            atomic(path, row)
        result.append({**row, "evidence_sha256": key})
    return result

def refresh_usd(root, now, fetch=reference, observed_clock=lambda: datetime.now(timezone.utc)):
    """Refresh at most every six hours, including failed attempts. Cache verified
    context only while original source and independent audit remain within 72h."""
    latest = root / "latest.json"
    previous = json.loads(latest.read_text()) if latest.exists() else None
    if previous and timedelta(0) <= now - clock(previous["attempted_at"]) < timedelta(hours=6):
        result = previous
    else:
        row = fetch("temel_islem", now)
        captured = observed_clock()
        result = {"attempted_at": captured.isoformat(), **row, "receipt_sha256": None}
        if row["status"] == "VERIFIED_RESEARCH_ONLY":
            locked = {**row, "imported_at": captured.isoformat()}
            # Include independently audited context once per source/audit tuple;
            # reuse the first receipt on a later refresh of the same upstream event.
            key = digest({k: locked[k] for k in ("source_event_sha256", "source_summary_sha256", "audit_sha256")})
            path = root / "receipts" / (key + ".json")
            if path.exists():
                existing = json.loads(path.read_text())
                if {k:v for k,v in existing.items() if k != "imported_at"} != row:
                    raise ValueError("macro receipt changed")
                locked = existing
            else:
                atomic(path, locked)
            result = {**locked, "attempted_at": captured.isoformat(), "receipt_sha256": key}
        atomic(latest, result)
    if result["status"] == "VERIFIED_RESEARCH_ONLY":
        current = observed_clock()
        if not (clock(result["observed_at"]) <= clock(result["audit_checked_at"]) <=
                clock(result["imported_at"]) <= current and current-clock(result["observed_at"]) <= timedelta(days=3)):
            return {k:v for k,v in result.items() if k not in ("context", "receipt_sha256")} | {"status":"STALE_OR_FUTURE"}
    return result

def fundamental_ref(root, data, now):
    """One receipt per source/value/version, independent of repeated reads.
    Missing sources remain missing; clock is when this repo actually saw them."""
    rows = {k: {field: value for field, value in v.items() if field != "first_seen_at"}
            for k, v in data.items() if v.get("status") in ("OBSERVED", "OBSERVED_UPSTREAM_SNAPSHOT", "PARTIAL")}
    if not rows:
        return None
    # Upstream polling time is provenance, not a new economic observation.
    identity = {k: {f:v for f,v in row.items() if f != "upstream_generated_at"} for k,row in rows.items()}
    key = hashlib.sha256(canonical(identity).encode()).hexdigest()
    path = root / (key + ".json")
    if path.exists():
        previous = json.loads(path.read_text())
        old = {k: {f:v for f,v in row.items() if f != "upstream_generated_at"} for k,row in previous["values"].items()}
        if old != identity or clock(previous["imported_at"]) > now:
            raise ValueError("fundamental receipt mismatch")
    else:
        atomic(path, {"imported_at": now.isoformat(), "values": rows, "research_only": True})
    return key
