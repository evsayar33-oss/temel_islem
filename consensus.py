"""Public calendar forecasts captured prospectively, pending release identity matching."""
from datetime import datetime, timedelta, timezone
from html import unescape
import re
from urllib.error import URLError


CALENDAR = "https://api.nasdaq.com/api/calendar/economicevents?date="
TARGETS = {
    "consumer price index": "US_CPI",
    "cpi": "US_CPI",
    "nonfarm payrolls": "US_PAYROLLS",
    "unemployment rate": "US_UNEMPLOYMENT",
    "fed interest rate decision": "US_FED_RATE",
    "crude oil inventories": "US_CRUDE_INVENTORY",
    "initial jobless claims": "US_INITIAL_CLAIMS",
    "trade balance": "US_TRADE_BALANCE",
    "nonfarm productivity": "US_NONFARM_PRODUCTIVITY",
    "unit labor costs": "US_UNIT_LABOR_COSTS",
}
VALUE = re.compile(r"[+-]?(?:\d+(?:,\d{3})*)(?:\.\d+)?(?:%|[KMBT])?")


def forecasts(document, query_date, observed_at):
    data = document["data"]
    if not isinstance(data, dict):
        raise ValueError("calendar response has no data object")
    rows = data.get("rows") or []
    counts, records = {}, {}
    for row in rows:
        title = row["eventName"].strip()
        key = TARGETS.get(title.casefold())
        if row["country"] != "United States" or key is None:
            continue
        counts[key] = counts.get(key, 0) + 1
        val = unescape(row["consensus"] or "").strip()
        actual = unescape(row["actual"] or "").strip()
        if actual or VALUE.fullmatch(val) is None:
            continue
        records[key] = {
            "indicator": key, "title": title, "provider_query_date": query_date.isoformat(),
            "provider_display_time": row["gmt"], "consensus_display_value": val,
            "first_seen_at": observed_at.isoformat(), "source": CALENDAR + query_date.isoformat(),
            "status": "UNMATCHED_CONSENSUS_PREVIEW",
        }
    return [record for key, record in records.items() if counts[key] == 1]


def collect_consensus(now, read):
    observed = datetime.fromtimestamp(now, timezone.utc)
    previews, sources = [], []
    # Keep a two-day margin because the calendar response does not establish a
    # reliable timezone or official release identity for its display date.
    for offset in range(2, 8):
        day = observed.date() + timedelta(days=offset)
        url = CALENDAR + day.isoformat()
        try:
            records = forecasts(read(url), day, observed)
            previews.extend(records)
            sources.append({"source": url, "status": "OBSERVED", "previews": len(records)})
        except (URLError, OSError, TypeError, ValueError, KeyError) as error:
            sources.append({"source": url, "status": "UNAVAILABLE", "error_type": type(error).__name__})
    return {"previews": previews, "sources": sources}
