"""Public fundamental observations with dated, source-specific evidence."""
from __future__ import annotations

from datetime import datetime
import re
from statistics import median

EIA_STOCKS = "https://www.eia.gov/dnav/pet/hist/LeafHandler.ashx?n=PET&s=WCESTUS1&f=W"


def oil_inventory(raw, now):
    """EIA crude excluding SPR, with an observable historical baseline."""
    if b"Weekly U.S. Ending Stocks excluding SPR of Crude Oil" not in raw:
        raise ValueError("unexpected EIA series title")
    date = re.search(rb">Release Date:\s*(\d{1,2}/\d{1,2}/\d{4})<", raw)
    if date is None:
        raise ValueError("missing EIA release date")
    released = datetime.strptime(date[1].decode(), "%m/%d/%Y").date()
    if released > now.date():
        raise ValueError("future release")
    levels = {}
    for year, row in re.findall(rb"class='B6'>&nbsp;&nbsp;(\d{4})-[A-Za-z]{3}</td>(.*?)</tr>", raw, re.S):
        for day, level in re.findall(rb"class='B5'>(\d{2}/\d{2})&nbsp;</td>\s*"
                                     rb"<td class='B3'>([\d,]+)&nbsp;", row):
            period = datetime.strptime(year.decode() + "/" + day.decode(), "%Y/%m/%d").date()
            if period in levels or period > released:
                raise ValueError("invalid EIA inventory period")
            levels[period] = int(level.replace(b",", b""))
    periods = sorted(levels)[-28:]
    if len(periods) < 14:
        raise ValueError("insufficient EIA inventory history")
    changes = [levels[b] - levels[a] for a, b in zip(periods, periods[1:]) if (b - a).days == 7]
    if len(changes) != len(periods) - 1:
        raise ValueError("non-contiguous recent EIA inventory weeks")
    current, prior = changes[-1], changes[:-1]
    baseline = median(prior)
    deviation = median(abs(value - baseline) for value in prior)
    return {
        "status": "OBSERVED", "series": "WCESTUS1", "source": EIA_STOCKS,
        "release_date": released.isoformat(), "first_seen_at": now.isoformat(),
        "period_end": periods[-1].isoformat(), "stocks_thousand_bbl": levels[periods[-1]],
        "weekly_change_thousand_bbl": current,
        "historical_median_change_thousand_bbl": baseline,
        "difference_from_historical_baseline_thousand_bbl": current - baseline,
        "scaled_deviation": round((current - baseline) / (1.4826 * deviation), 4) if deviation else None,
        "comparison_basis": "PRIOR_26_WEEK_MEDIAN_NOT_MARKET_CONSENSUS",
        "publication_precision": "DATE_ONLY",
    }


def collect_fundamentals(now, read):
    try:
        return {"oil_us_crude_inventory": oil_inventory(read(EIA_STOCKS), now)}
    except (OSError, ValueError, TypeError) as error:
        return {"oil_us_crude_inventory": {"status": "UNAVAILABLE", "source": EIA_STOCKS,
                                          "error_type": type(error).__name__}}
