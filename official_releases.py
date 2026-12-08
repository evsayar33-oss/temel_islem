"""Official US macro releases. Reference period and publication timing stay explicit."""
from datetime import date, datetime, time, timedelta, timezone
from email.utils import parsedate_to_datetime
from fractions import Fraction
from html import unescape
import json
import math
from pathlib import Path
import re
from xml.etree import ElementTree

from forward import line
from release_surprises import EASTERN, official_dates

CPI_SCHEDULE = "https://www.bls.gov/schedule/news_release/cpi.htm"
CPI = "https://www.bls.gov/news.release/cpi.nr0.htm"
FED_RSS = "https://www.federalreserve.gov/feeds/press_monetary.xml"
EIA_SCHEDULE = "https://www.eia.gov/petroleum/supply/weekly/schedule.php"
MAX_AGE = timedelta(days=7)


def text(raw):
    return " ".join(unescape(re.sub(r"<[^>]*>", " ", raw.decode("utf-8-sig"))).split())


def event(kind, period, release, metrics, source, basis):
    return {"kind": kind, "period": period, "release_at": release.astimezone(timezone.utc).isoformat(),
            "anchor": int(release.timestamp()), "metrics": metrics, "source": source, "timing_basis": basis}


def cpi_release(raw):
    body = text(raw)
    embargo = re.search(r"embargoed until (\d{1,2}:\d\d [ap]\.m\.) \(ET\) \w+, (\w+ \d+, \d{4})", body, re.I)
    period = re.search(r"CONSUMER PRICE INDEX - ([A-Z]+ \d{4})\b", body)
    monthly = re.search(r"Consumer Price Index for All Urban Consumers \(CPI-U\) "
                        r"(increased|decreased) ([\d.]+) percent on a seasonally adjusted basis in (\w+)", body)
    if not (embargo and period and monthly):
        raise ValueError("unrecognized official CPI release")
    month = datetime.strptime(period[1].title(), "%B %Y")
    if monthly[3].casefold() != month.strftime("%B").casefold():
        raise ValueError("CPI reference month mismatch")
    clock = embargo[1].replace(".", "").upper()
    released = datetime.strptime(f"{embargo[2]} {clock}", "%B %d, %Y %I:%M %p").replace(tzinfo=EASTERN)
    if released.strftime("%Y-%m") <= month.strftime("%Y-%m"):
        raise ValueError("CPI release predates its period")
    value = float(monthly[2]) * (1 if monthly[1] == "increased" else -1)
    return event("US_CPI", month.strftime("%Y-%m"), released,
                 {"headline_sa_monthly_pct": value}, CPI, "BLS_EXPLICIT_EMBARGO_TIME")


def cpi_context(read, now, macro):
    try:
        return cpi_release(read(CPI))
    except (OSError, ValueError, UnicodeError):
        pass
    try:
        schedule = official_dates(read(CPI_SCHEDULE), "Consumer Price Index")
        basis = "BLS_LIVE_SCHEDULE_FIRST_PRINT_UNVERIFIED"
    except (OSError, ValueError, UnicodeError):
        snapshot = json.loads((Path(__file__).parent / "data/bls_cpi_schedule.json").read_text())
        reviewed = datetime.fromisoformat(snapshot["reviewed_at"])
        if snapshot["source"] != CPI_SCHEDULE or not reviewed <= now <= reviewed + timedelta(days=45):
            raise ValueError("unusable CPI schedule snapshot")
        schedule = {key: datetime.fromisoformat(stamp) for key, stamp in snapshot["release_at"].items()}
        basis = "REVIEWED_BLS_SCHEDULE_FIRST_PRINT_UNVERIFIED"
    metric = macro["metrics"]["cpi_monthly_pct"]
    released = schedule[metric["period"]]
    value = metric["value"]
    seen = datetime.fromisoformat(macro["first_seen_at"])
    if (metric["status"] != "OBSERVED" or metric["unit"] != "percent"
            or type(value) not in (float, int) or not math.isfinite(value)
            or not released <= seen <= now):
        raise ValueError("CPI vintage is not an observed matching release")
    return event("US_CPI", metric["period"], released,
                 {"headline_sa_monthly_pct_current_vintage": value}, macro["source"], basis)


def rate_value(value):
    if "-" in value:
        whole, fraction = value.split("-", 1)
        return float(Fraction(whole) + Fraction(fraction))
    return float(Fraction(value))


def fed_range(raw):
    body = text(raw)
    result = re.search(r"decided to (?:maintain|lower|raise|increase|reduce) the target range for the "
                       r"federal funds rate (?:by [^.!?]{1,120}? percentage points? )?(?:at|to) "
                       r"([\d./-]+) (?:to|–) ([\d./-]+) percent", body, re.I)
    if not result:
        raise ValueError("unrecognized FOMC decision")
    low, high = map(rate_value, result.groups())
    if not 0 <= low < high <= 25:
        raise ValueError("invalid FOMC target range")
    return low, high


def fed_releases(feed, reader, now):
    root = ElementTree.fromstring(feed)
    releases = {}
    for item in root.findall("./channel/item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        if title != "Federal Reserve issues FOMC statement" or not re.fullmatch(
                r"https://www\.federalreserve\.gov/newsevents/pressreleases/monetary\d{8}a\.htm", link):
            continue
        stamp = parsedate_to_datetime(item.findtext("pubDate") or "")
        if stamp.utcoffset() is not None and stamp <= now:
            local_date = stamp.astimezone(EASTERN).strftime("%Y%m%d")
            if link.endswith(local_date + "a.htm"):
                releases[stamp] = link
    if not releases:
        raise ValueError("no published FOMC statements")
    checks = sorted(releases, reverse=True)[:2]
    values = [fed_range(reader(releases[stamp])) for stamp in checks]
    low, high = values[0]
    metrics = {"target_lower_pct": low, "target_upper_pct": high}
    if len(values) == 2:
        metrics["target_midpoint_change_bps"] = round(50 * (low + high - sum(values[1])), 6)
    recent = checks[0]
    return event("FOMC_RATE_DECISION", recent.date().isoformat(), recent, metrics,
                 releases[recent], "FED_STATEMENT_RSS_PUBLICATION_TIME")


def eia_release(inventory, schedule):
    html = schedule.decode("utf-8-sig")
    if "10:30 a.m. eastern time on Wednesday with the following exceptions" not in html:
        raise ValueError("unrecognized EIA schedule convention")
    period = date.fromisoformat(inventory["period_end"])
    official_date = date.fromisoformat(inventory["release_date"])
    overrides = {}
    for week, shifted, hour in re.findall(
        r'<th scope="row">(\w+ \d+, \d{4})</th>\s*<td>(\w+ \d+, \d{4})</td>'
        r"\s*<td>\w+</td>\s*<td>(\d{1,2}:\d\d [ap]\.m\.)</td>", html
    ):
        key = datetime.strptime(week, "%B %d, %Y").date()
        stamp = datetime.strptime(shifted + " " + hour.replace(".", "").upper(), "%B %d, %Y %I:%M %p")
        overrides[key] = stamp.replace(tzinfo=EASTERN)
    scheduled = overrides.get(period, datetime.combine(period + timedelta(days=5), time(10, 30), EASTERN))
    if period.weekday() != 4 or scheduled.date() != official_date:
        raise ValueError("EIA release date and schedule disagree")
    metrics = {key: inventory[key] for key in ("stocks_thousand_bbl", "weekly_change_thousand_bbl",
                                              "historical_median_change_thousand_bbl",
                                              "difference_from_historical_baseline_thousand_bbl")}
    return event("EIA_CRUDE_INVENTORY", period.isoformat(), scheduled, metrics,
                 inventory["source"], "EIA_SERIES_DATE_MATCHED_TO_OFFICIAL_SCHEDULE")


def collect_official(now, read, inventory, macro):
    sources = (
        ("US_CPI", lambda: cpi_context(read, now, macro)),
        ("FOMC_RATE_DECISION", lambda: fed_releases(read(FED_RSS), read, now)),
        ("EIA_CRUDE_INVENTORY", lambda: eia_release(inventory, read(EIA_SCHEDULE))),
    )
    events, health = [], {}
    for key, fetch in sources:
        try:
            item = fetch()
            release = datetime.fromisoformat(item["release_at"])
            if release > now:
                health[key] = "AWAITING_RELEASE"
                continue
            health[key] = "OBSERVED" if now - release <= MAX_AGE else "LATEST_RELEASE_OUTSIDE_7D"
            if now - release <= MAX_AGE:
                events.append(item)
        except (OSError, ValueError, TypeError, KeyError, ElementTree.ParseError, ZeroDivisionError) as error:
            health[key] = "UNAVAILABLE:" + type(error).__name__
    return events, health


def archive_releases(path, events, observed_at):
    """Retain changing numeric releases without requiring a market reaction."""
    existing = set()
    if path.is_file():
        for raw in path.read_text().splitlines():
            existing.add(line(json.loads(raw)["release"]))
    new = []
    for item in events:
        key = line(item)
        if key not in existing:
            new.append({"first_seen_at": observed_at.isoformat(), "release": item})
            existing.add(key)
    if new:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as stream:
            stream.write("".join(line(item) + "\n" for item in new))
    return len(new)
