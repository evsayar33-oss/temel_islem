"""Independent audit of observation receipts and append-only outcomes."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

from forward import read_recent, timestamp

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
    return {"observed_at": datetime.fromtimestamp(now, timezone.utc).isoformat(),
            "cells": cells, "events": report["event_sources"],
            "fundamentals": {key: value["status"] for key, value in report["fundamental_context"].items()}}


def audit(records, receipt, now):
    originals, outcomes, errors = {}, {}, []
    for row in records:
        key = row["id"]
        if row["kind"] == "observation":
            if key in originals:
                errors.append(f"{key}: duplicate observation")
            observed = timestamp(row["observed_at"])
            if not row["anchor_end"] <= observed < row["target_start"] < row["target_end"]:
                errors.append(f"{key}: invalid observation ordering")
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
    args = parser.parse_args()
    now = int(datetime.now(timezone.utc).timestamp())
    latest = args.state / "coverage" / "latest.json"
    receipt = json.loads(latest.read_text()) if latest.is_file() else None
    report = audit(read_recent(args.state / "ledger", now), receipt, now)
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
    (args.out / "summary.md").write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
