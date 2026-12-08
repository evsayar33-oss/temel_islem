"""Independent audit of observation receipts and append-only outcomes."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

from forward import read_recent, timestamp
from research_matrix import validate as validate_research
from evidence_storage import verify_sampled_archives, capacity, tree_sizes
from research_context import canonical
from prospective import audit_state as audit_prospective
from usd_regime_reference import digest
import hashlib

STALE_AFTER = 25 * 60
OUTCOME_GRACE = 20 * 60


def coverage(report, now):
    cells = {}
    for interval, assets in report["intervals"].items():
        cells[interval] = {}
        for asset, row in assets.items():
            cells[interval][asset] = {
                "status": row["status"],
                "end": (row["candle"] or {}).get("end"),
                "lanes": {lane: {"provider": source["provider"], "symbol": source["symbol"],
                                 "status": source["status"], "http": source.get("http_status")}
                          for lane, source in row["source_status"].items()},
                "aggressor": {lane: row["drivers"].get(lane, {}).get("taker_imbalance") is not None
                              for lane in ("spot", "futures")},
            }
    for interval, rows in report["intervals"].items():
        for asset, row in rows.items():
            proxy = row.get("traditional_proxy_flow")
            if proxy:
                cells[interval][asset]["traditional_proxy_flow"] = {
                    "symbol": proxy["source"]["symbol"], "status": proxy["status"],
                    "native_aggressor_status": proxy["native_aggressor_status"],
                }
    return {"observed_at": datetime.fromtimestamp(now, timezone.utc).isoformat(),
            "cells": cells, "events": report["event_sources"],
            "fundamentals": {key: value["status"] for key, value in report["fundamental_context"].items()}}


def check_context(state, row, observed, cache):
    context = row["research"].get("context", {})
    for field, folder in (("fundamental_receipt","fundamentals"), ("usd_receipt","usd/receipts")):
        ref=context.get(field)
        if not ref:
            continue
        if not isinstance(ref,str) or len(ref)!=64 or any(c not in "0123456789abcdef" for c in ref):
            raise ValueError("invalid context reference")
        path=state/"contexts"/folder/(ref+".json")
        if path not in cache:
            obj=json.loads(path.read_text())
            if field=="usd_receipt":
                if digest({k:obj[k] for k in ("source_event_sha256","source_summary_sha256","audit_sha256")})!=ref:
                    raise ValueError("USD receipt digest mismatch")
                if obj["status"]!="VERIFIED_RESEARCH_ONLY" or obj["trade_authorized"] is not False or obj["paper_approved"] is not False:
                    raise ValueError("USD permission or validation mismatch")
            else:
                identity={k:{f:v for f,v in value.items() if f!="upstream_generated_at"} for k,value in obj["values"].items()}
                if hashlib.sha256(canonical(identity).encode()).hexdigest()!=ref:
                    raise ValueError("fundamental receipt digest mismatch")
            cache[path]=obj
        obj=cache[path]
        # Observation timestamps have second precision; imported_at may carry microseconds.
        if timestamp(obj["imported_at"])>observed:
            raise ValueError("future context receipt")
        if field=="usd_receipt":
            if context.get("usd_event")!=obj["source_event_sha256"] or observed-timestamp(obj["observed_at"])>3*86400:
                raise ValueError("stale or different USD event")
    for candidate in row["candidates"]:
        ref=candidate.get("event_ref")
        if ref:
            if len(ref)!=64 or any(c not in "0123456789abcdef" for c in ref):
                raise ValueError("invalid RSS reference")
            path=state/"contexts"/"events"/ref[:2]/(ref+".json")
            if path not in cache:
                obj=json.loads(path.read_text())
                if hashlib.sha256(canonical({k:v for k,v in obj.items() if k!="first_seen_at"}).encode()).hexdigest()!=ref:
                    raise ValueError("RSS receipt digest mismatch")
                cache[path]=obj
            obj=cache[path]
            if obj["id"]!=candidate["event_id"] or timestamp(obj["first_seen_at"])>observed:
                raise ValueError("invalid RSS identity or first-seen clock")


def audit(records, receipt, now, *, state=None):
    originals, outcomes, errors = {}, {}, []
    verified_contexts = {}
    for row in records:
        key = row["id"]
        if row["kind"] == "observation":
            if key in originals:
                errors.append(f"{key}: duplicate observation")
            observed = timestamp(row["observed_at"])
            if not row["anchor_end"] <= observed < row["target_start"] < row["target_end"]:
                errors.append(f"{key}: invalid observation ordering")
            research = row.get("research")
            if research:
                try:
                    if not validate_research(research):
                        raise ValueError("matrix mask invalid")
                    if state is not None:
                        check_context(state, row, observed, verified_contexts)
                except (KeyError, ValueError, TypeError, OSError, AttributeError) as error:
                    errors.append(f"{key}: research evidence {error}")
            originals[key] = row
        elif row["kind"] == "outcome":
            if key in outcomes:
                errors.append(f"{key}: duplicate outcome")
            entry = originals.get(key)
            if entry is None:
                # The record may have fallen just outside the bounded read window.
                continue
            if (timestamp(row["observed_at"]) < entry["target_end"] or
                    (row["status"] == "GRADED" and row["target_end"] != entry["target_end"])):
                errors.append(f"{key}: invalid outcome ordering")
            outcomes[key] = row
        else:
            errors.append(f"{key}: unknown evidence kind")
    receipt_age = now - timestamp(receipt["observed_at"]) if receipt else None
    if receipt_age is not None and receipt_age < 0:
        errors.append("future coverage receipt")
    overdue = [row for key, row in originals.items() if key not in outcomes and
               row["asset"] in ("BTC", "ETH") and OUTCOME_GRACE <= now - row["target_end"] < 86400]
    crypto = (receipt or {}).get("cells", {}).get("5m", {})
    stale_crypto = [asset for asset in ("BTC", "ETH") if asset in crypto and
                    (not crypto[asset]["end"] or now - timestamp(crypto[asset]["end"]) > STALE_AFTER)]
    recovery_due = not errors and (receipt_age is None or receipt_age > STALE_AFTER
                                  or bool(overdue) or bool(stale_crypto))
    return {"status": "INTEGRITY_ERROR" if errors else "RECOVERY_DUE" if recovery_due else "OBSERVED",
            "recovery_due": recovery_due, "receipt_age_seconds": receipt_age,
            "observations": len(originals), "outcomes": len(outcomes),
            "overdue_continuous_market_outcomes": len(overdue), "stale_crypto_5m": stale_crypto, "errors": errors,
            "coverage": receipt}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--tree", type=Path)
    parser.add_argument("--prospective-deep", action="store_true")
    args = parser.parse_args()
    now = int(datetime.now(timezone.utc).timestamp())
    latest = args.state / "coverage" / "latest.json"
    receipt = json.loads(latest.read_text()) if latest.is_file() else None
    report = audit(read_recent(args.state / "ledger", now), receipt, now, state=args.state)
    try:
        report["cold_archive_restore"] = verify_sampled_archives(args.state, now)
    except (OSError, ValueError, EOFError) as error:
        report["cold_archive_restore"] = {"status": "INTEGRITY_ERROR"}
        report["errors"].append(f"cold archive: {error}")
        report.update(status="INTEGRITY_ERROR",recovery_due=False)
    try:
        p=audit_prospective(args.state,now,deep=args.prospective_deep or datetime.fromtimestamp(now,timezone.utc).hour==3)
    except (ValueError,TypeError,KeyError,OSError,EOFError,IndexError) as error:
        p={"status":"INTEGRITY_ERROR","registered":0,"errors":[str(error)],"recovery_due":False}
    report["prospective"]=p
    if p["errors"]:
        report["errors"].extend("prospective: "+error for error in p["errors"])
        report.update(status="INTEGRITY_ERROR",recovery_due=False)
    elif p["recovery_due"] and not report["errors"]:
        report.update(status="RECOVERY_DUE",recovery_due=True)
    if args.tree and args.tree.exists():
        report["capacity"] = capacity(tree_sizes(args.tree.read_text()),now)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "audit.json").write_text(json.dumps(report, indent=2) + "\n")
    lines = ["## Bağımsız kanıt denetimi", "",
             f"Durum **{report['status']}** · {report['observations']} gözlem · {report['outcomes']} sonuç",
             f"Geciken BTC/ETH sonucu {report['overdue_continuous_market_outcomes']}", "",
             "| Vade | Varlık | Mum | Spot agresör | Vadeli agresör |",
             "|---|---|---|---|---|"]
    for interval, cells in (receipt or {}).get("cells", {}).items():
        for asset, cell in cells.items():
            lines.append(f"| {interval} | {asset} | {cell['status']} | "
                         f"{'var' if cell['aggressor']['spot'] else 'eksik'} | "
                         f"{'var' if cell['aggressor']['futures'] else 'eksik'} |")
    lines.extend(["", f"Kalıcı avantaj denetimi · {p['status']} · {p.get('registered',0)} kayıtlı aday; "
                  f"{len(p.get('deep_replayed',[]))} derin kanıt tekrarı."])
    archive = report["cold_archive_restore"]
    if "lanes" in archive:
        lines.extend(["", "Soğuk arşiv geri yükleme · " +
                      " · ".join(f"{name}: {len(lane['verified'])}/{lane['eligible']}"
                                  for name, lane in archive["lanes"].items()) +
                      " · " + ("tam" if archive["exhaustive"] else "örneklem")])
    else:
        lines.extend(["", "Soğuk arşiv geri yükleme · INTEGRITY_ERROR"])
    if "capacity" in report:
        c=report["capacity"]
        lines.extend(["", f"Depolama · {c['status']} · {c['logical_bytes']/1024**2:.2f} MiB · 1 GiB iç eşik tahmini: {c['days_to_1gib_uncompressed_trend']} gün."])
        if c["status"]=="CAPACITY_WARNING":
            print("::warning::Evidence capacity threshold or growth projection reached")
    (args.out / "summary.md").write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
