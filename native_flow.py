"""Validate optional exchange-signed executions against a separate volume receipt."""
from collections import Counter
from datetime import datetime
import math
import re

# WTI is deliberately excluded from the Brent reference market.
CONTRACTS = {"ES": ("CME", "SP500"), "NQ": ("CME", "NQ"), "GC": ("COMEX", "XAU"),
             "SI": ("COMEX", "XAG"), "BRN": ("ICE", "OIL")}
MONTHS = "FGHJKMNQUVXZ"


def epoch(value):
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        raise ValueError("native tape timestamp lacks offset")
    return stamp.timestamp()


def native_window(entry, now):
    root = entry["root"]
    venue, asset = CONTRACTS[root]
    if entry["venue"] != venue or not re.fullmatch(root + "[" + MONTHS + r"]\d{1,4}", entry["symbol"]):
        raise ValueError("wrong native exchange or expiry")
    begin, end = epoch(entry["start"]), epoch(entry["end"])
    if not 0 < end - begin <= 4 * 3600 or end > now or begin % 300 or end % 300:
        raise ValueError("unclosed or invalid native window")
    source, receipt = entry["trade_source"], entry["volume_source"]
    if source == receipt or not all(u.startswith("https://") for u in (source, receipt)):
        raise ValueError("independent volume evidence required")
    total = entry["exchange_volume_contracts"]
    if type(total) is not int or total <= 0:
        raise ValueError("invalid exchange control volume")
    side_counts = Counter()
    identities = set()
    for trade in entry["executions"]:
        key, quantity, price = trade["id"], trade["quantity"], trade["price"]
        if (not key or key in identities or type(quantity) is not int or quantity <= 0
                or type(price) not in (int, float) or not math.isfinite(price) or price <= 0
                or not begin <= epoch(trade["at"]) < end or trade["side"] not in ("B", "A", "N")):
            raise ValueError("invalid or duplicate native execution")
        identities.add(key)
        side_counts[trade["side"]] += quantity
    if sum(side_counts.values()) != total:
        raise ValueError("tape fails exchange volume reconciliation")
    known = side_counts["B"] + side_counts["A"]
    return {"asset": asset, "venue": venue, "contract": entry["symbol"], "start": entry["start"],
            "end": entry["end"], "end_epoch": end, "interval_seconds": end - begin,
            "trade_source": source, "volume_source": receipt, "contracts": total,
            "unknown_side_contracts": side_counts["N"],
            "taker_imbalance": ((side_counts["B"] - side_counts["A"]) / known
                                if known == total else None),
            "status": "RECONCILED_SUPPLIED_EXCHANGE_TAPE" if known == total
            else "RECONCILED_VOLUME_SIDE_INCOMPLETE",
            "provenance": "SUPPLIED_TAPE_AND_INDEPENDENT_VOLUME_RECEIPT"}


def load_windows(document, now):
    if not isinstance(document, list):
        raise ValueError("native tape document must be a list")
    matches, rejected, duplicate = {}, [], set()
    for i, entry in enumerate(document):
        try:
            row = native_window(entry, now)
        except (KeyError, ValueError, TypeError, OverflowError) as error:
            rejected.append({"index": i, "reason": str(error)})
            continue
        key = row["asset"], row["interval_seconds"], row["end_epoch"]
        if key in matches:
            duplicate.add(key)
            rejected.append({"index": i, "reason": "ambiguous expiry or duplicate market window"})
        matches[key] = row
    return {key: row for key, row in matches.items() if key not in duplicate}, rejected
