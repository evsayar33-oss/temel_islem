"""Public fundamental observations with dated, source-specific evidence."""
from __future__ import annotations

import csv
from datetime import date, datetime
import io
import json
import math
import re
from statistics import median

FRED_MACRO = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=CPIAUCSL,PAYEMS,UNRATE"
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
    next_date = re.search(rb">Next Release Date:\s*(\d{1,2}/\d{1,2}/\d{4})<", raw)
    current, prior = changes[-1], changes[:-1]
    baseline = median(prior)
    deviation = median(abs(value - baseline) for value in prior)
    return {
        "status": "OBSERVED", "series": "WCESTUS1", "source": EIA_STOCKS,
        "release_date": released.isoformat(), "first_seen_at": now.isoformat(),
        "period_end": periods[-1].isoformat(),
        "next_release_date": datetime.strptime(next_date[1].decode(), "%m/%d/%Y").date().isoformat() if next_date else None,
        "stocks_thousand_bbl": levels[periods[-1]],
        "weekly_change_thousand_bbl": current,
        "historical_median_change_thousand_bbl": baseline,
        "difference_from_historical_baseline_thousand_bbl": current - baseline,
        "scaled_deviation": round((current - baseline) / (1.4826 * deviation), 4) if deviation else None,
        "comparison_basis": "PRIOR_26_WEEK_MEDIAN_NOT_MARKET_CONSENSUS",
        "publication_precision": "DATE_ONLY",
    }


def us_macro_snapshot(raw, now):
    """Official-source data via FRED, without inventing release timestamps."""
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
    series = {"CPIAUCSL": {}, "PAYEMS": {}, "UNRATE": {}}
    if not set(series).issubset(reader.fieldnames or []):
        raise ValueError("unexpected FRED macro CSV columns")
    for row in reader:
        period = date.fromisoformat(row["observation_date"])
        if period.day != 1 or period > now.date():
            continue
        for key, values in series.items():
            raw_value = row.get(key)
            if raw_value and raw_value != ".":
                value = float(raw_value)
                if not math.isfinite(value) or period in values:
                    raise ValueError("invalid or duplicate FRED observations")
                values[period] = value
    metrics = {}
    names = {"CPIAUCSL": ("cpi_monthly_pct", "percent"),
             "PAYEMS": ("payroll_monthly_change", "thousand_jobs"),
             "UNRATE": ("unemployment_rate", "percent")}
    for key, values in series.items():
        name, unit = names[key]
        if len(values) < 2:
            metrics[name] = {"status": "UNAVAILABLE"}
            continue
        prior, latest = sorted(values)[-2:]
        previous, current = values[prior], values[latest]
        if key != "UNRATE" and (latest.year - prior.year) * 12 + latest.month - prior.month != 1:
            metrics[name] = {"status": "NONCONTIGUOUS_PERIODS"}
            continue
        if key == "CPIAUCSL" and previous <= 0:
            raise ValueError("nonpositive CPI base")
        result = (100 * (current / previous - 1) if key == "CPIAUCSL"
                  else current - previous if key == "PAYEMS" else current)
        metrics[name] = {"status": "OBSERVED", "series": key, "period": latest.strftime("%Y-%m"),
                         "value": round(result, 6), "unit": unit}
    return {"status": "OBSERVED" if all(item["status"] == "OBSERVED" for item in metrics.values())
            else "PARTIAL", "source": FRED_MACRO, "first_seen_at": now.isoformat(),
            "publication_precision": "NO_RELEASE_TIMESTAMP_FROM_CSV", "metrics": metrics}


BLS_SERIES = {"CPIAUCSL": "CUSR0000SA0", "PAYEMS": "CES0000000001", "UNRATE": "LNS14000000"}
BLS_API = "https://api.bls.gov/publicAPI/v2/timeseries/data/"


def bls_macro_snapshot(now, read):
    values = {}
    for symbol, series in BLS_SERIES.items():
        doc = json.loads(read(BLS_API + series))
        rows = doc["Results"]["series"]
        if doc["status"] != "REQUEST_SUCCEEDED" or len(rows) != 1 or rows[0]["seriesID"] != series:
            raise ValueError("unexpected BLS series result")
        for record in rows[0]["data"]:
            month = record["period"]
            if re.fullmatch(r"M(?:0[1-9]|1[0-2])", month):
                stamp = f"{record['year']}-{month[1:]}-01"
                values.setdefault(stamp, {})[symbol] = record["value"]
    out = io.StringIO()
    writer = csv.DictWriter(out, ["observation_date", *BLS_SERIES])
    writer.writeheader()
    for stamp, row in sorted(values.items()):
        writer.writerow({"observation_date": stamp, **row})
    result = us_macro_snapshot(out.getvalue().encode(), now)
    result["source"] = BLS_API
    for name in result["metrics"].values():
        if "series" in name:
            name["series"] = BLS_SERIES[name["series"]]
    return result


SUPERLAB_MACRO = ("https://raw.githubusercontent.com/evsayar33-oss/quant_superlab/"
                  "main/decisions/usd/latest.json")


def superlab_macro_snapshot(raw, now):
    snapshot = json.loads(raw)
    generated = datetime.fromisoformat(snapshot["generated_utc"])
    age = (now - generated).total_seconds()
    if not 0 <= age < 72 * 3600 or snapshot["sources"]["fred_secondary"]["state"] != "OK":
        raise ValueError("unusable upstream macro snapshot")
    fred = snapshot["market"]["fred_secondary"]
    cpi = float(fred["cpiaucsl_value"])
    previous = cpi - float(fred["cpiaucsl_change_1m_raw"])
    if previous <= 0:
        raise ValueError("invalid upstream CPI base")
    series = (
        ("cpi_monthly_pct", "CPIAUCSL", "percent", 100 * (cpi / previous - 1)),
        ("payroll_monthly_change", "PAYEMS", "thousand_jobs", float(fred["payems_change_1m_raw"])),
        ("unemployment_rate", "UNRATE", "percent", float(fred["unrate_value"])),
    )
    metrics = {}
    for key, symbol, unit, value in series:
        period = date.fromisoformat(fred[symbol.lower() + "_date"])
        if period.day != 1 or period > generated.date() or not math.isfinite(value):
            raise ValueError("invalid upstream macro observation")
        metrics[key] = {"status": "OBSERVED", "series": symbol,
                        "period": period.strftime("%Y-%m"), "unit": unit, "value": round(value, 6)}
    return {"status": "OBSERVED_UPSTREAM_SNAPSHOT", "source": SUPERLAB_MACRO,
            "upstream_source": fred["source"], "upstream_generated_at": generated.isoformat(),
            "first_seen_at": now.isoformat(), "publication_precision": "NO_RELEASE_TIMESTAMP_FROM_SNAPSHOT",
            "metrics": metrics}


def collect_fundamentals(now, read, cache=None):
    output = {}
    adapters = (("oil_us_crude_inventory", EIA_STOCKS, oil_inventory),
                ("us_inflation_and_labor", FRED_MACRO, us_macro_snapshot))
    for key, url, adapter in adapters:
        try:
            output[key] = adapter(read(url), now)
        except (OSError, ValueError, TypeError, KeyError) as error:
            output[key] = {"status": "UNAVAILABLE", "source": url, "error_type": type(error).__name__}
    macro = output["us_inflation_and_labor"]
    if macro["status"] != "OBSERVED":
        cached = None
        if cache is not None and cache.is_file():
            try:
                entry = json.loads(cache.read_text())
                age = (now - datetime.fromisoformat(entry["first_seen_at"])).total_seconds()
                if 0 <= age < 4 * 3600:
                    cached = entry
            except (OSError, ValueError, TypeError, KeyError):
                pass
        if cached is None:
            try:
                cached = bls_macro_snapshot(now, read)
            except (OSError, ValueError, TypeError, KeyError) as error:
                # A failed attempt is kept for the same bounded interval.
                cached = {"status": "UNAVAILABLE", "source": BLS_API, "error_type": type(error).__name__,
                          "first_seen_at": now.isoformat()}
            if cache is not None:
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_text(json.dumps(cached) + "\n")
        if cached["status"] != "OBSERVED":
            try:
                cached = superlab_macro_snapshot(read(SUPERLAB_MACRO), now)
            except (OSError, ValueError, TypeError, KeyError) as error:
                cached["upstream_error"] = type(error).__name__
        output["us_inflation_and_labor"] = {**cached, "primary_source_status": macro["status"]}
    return output
