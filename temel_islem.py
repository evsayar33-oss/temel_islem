"""Time-aligned evidence about market moves. Standard-library research CLI."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import math
import re
import time
from pathlib import Path
from html import unescape
from statistics import median
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
from xml.etree import ElementTree

from consensus import collect_consensus
from release_surprises import OBSERVATIONS, load_schedule, refresh as refresh_release_surprises
from native_flow import load_windows
from macro_expectations import refresh as refresh_macro_expectations
from official_releases import archive_releases, collect_official
from traditional_flow import PROXIES, compare_proxy, load_proxy
from macro_scenarios import BASKET, archive as archive_scenarios, evaluate as evaluate_scenario, monitored_news, release_inputs
from drivers import compare_drivers, surprise, validated_association
from fundamental import collect_fundamentals
from evidence_audit import coverage
from forward import instrument, update as update_forward
from research_context import remember_events, refresh_usd, fundamental_ref
from evidence_storage import compact

STEP = 1800
BASE_STEP = 300
INTERVALS = (5, 15, 30, 60, 240)
# Explicit observation instruments. Spot indices have no executable order flow.
MARKETS = {
    "SP500": ("^GSPC", "ES=F", "E-mini S&P 500 futures front-contract proxy"),
    "NQ": ("^NDX", "NQ=F", "E-mini Nasdaq-100 futures front-contract proxy"),
    "XAU": ("GLD", "GC=F", "gold futures front-contract proxy"),
    "XAG": ("SLV", "SI=F", "silver futures front-contract proxy"),
    "BTC": ("BTCUSDT", "BTCUSDT", "Binance BTC/USDT"),
    "ETH": ("ETHUSDT", "ETHUSDT", "Binance ETH/USDT"),
    "OIL": (None, "BZ=F", "Brent front-contract proxy"),
}
EVENT_FEEDS = (
    ("https://www.federalreserve.gov/feeds/press_all.xml", "news", "ALL",
     "https://www.federalreserve.gov/newsevents/pressreleases/monetary"),
    ("https://www.eia.gov/rss/todayinenergy.xml", "fundamentals", "OIL", "https://www.eia.gov/todayinenergy/"),
    ("https://apps.bea.gov/rss/rss.xml", "fundamentals", "ALL", "https://www.bea.gov/news/"),
    ("https://www.bls.gov/feed/bls_latest.rss", "fundamentals", "ALL", "https://www.bls.gov/bls/"),
)
FACTORS = {
    "dollar_index": "DX-Y.NYB", "treasury_10y_futures": "ZN=F", "implied_volatility": "^VIX",
    "fed_funds_expectation_proxy": "ZQ=F", "equity_risk_proxy": "ES=F",
    "wti": "CL=F", "gasoline": "RB=F", "copper": "HG=F",
}
COMMON_FACTORS = ("dollar_index", "treasury_10y_futures", "fed_funds_expectation_proxy")
MARKET_FACTORS = {
    "SP500": COMMON_FACTORS + ("implied_volatility",),
    "NQ": COMMON_FACTORS + ("implied_volatility", "equity_risk_proxy"),
    "XAU": COMMON_FACTORS + ("equity_risk_proxy",),
    "XAG": COMMON_FACTORS + ("copper",),
    "BTC": COMMON_FACTORS + ("equity_risk_proxy",),
    "ETH": COMMON_FACTORS + ("equity_risk_proxy",),
    "OIL": COMMON_FACTORS + ("wti", "gasoline"),
}
EVENT_GROUPS = {"news", "expectations", "fundamentals"}


@dataclass(frozen=True)
class Bar:
    end: int
    open: float
    high: float
    low: float
    close: float
    volume: float | None = None
    imbalance: float | None = None
    flow_volume: float | None = None

    def __post_init__(self):
        if self.end % BASE_STEP or not all(math.isfinite(x) and x > 0 for x in
                                     (self.open, self.high, self.low, self.close)):
            raise ValueError("invalid timestamp or price")
        if not self.low <= min(self.open, self.close) <= max(self.open, self.close) <= self.high:
            raise ValueError("inconsistent OHLC")
        if self.volume is not None and (not math.isfinite(self.volume) or self.volume < 0):
            raise ValueError("invalid volume")
        if self.imbalance is not None and not -1 <= self.imbalance <= 1:
            raise ValueError("invalid imbalance")

    @property
    def move(self):
        return 10_000 * math.log(self.close / self.open)


def http(url):
    request = Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
    with urlopen(request, timeout=12) as response:
        return json.load(response)


def read_feed(url):
    request = Request(url, headers={"User-Agent": "TemelIslem market research"})
    with urlopen(request, timeout=12) as response:
        payload = response.read(2_000_001)
    if len(payload) > 2_000_000:
        raise ValueError("RSS response exceeds limit")
    return payload


def collect_events(now, read=read_feed, *, clock=None):
    items, health = [], []
    for url, category, asset, source_prefix in EVENT_FEEDS:
        try:
            root = ElementTree.fromstring(read(url))
            seen_at = clock() if clock else now
            channel = root.find("./channel")
            if channel is None:
                raise ValueError("missing RSS channel")
            accepted = {}
            for entry in channel.findall("./item"):
                source = (entry.findtext("link") or "").strip().replace("http://", "https://", 1)
                title = (entry.findtext("title") or "").strip()
                stamp = (entry.findtext("pubDate") or "").strip()
                if not source.startswith(source_prefix) or not title or not stamp:
                    continue
                try:
                    date = parsedate_to_datetime(stamp)
                    if date.utcoffset() is None or date.timestamp() > seen_at:
                        continue
                except (ValueError, TypeError, OverflowError):
                    continue
                item = {"id": source, "source": source, "title": title, "asset": asset,
                        "category": category, "direction": 0, "published_at": date.isoformat(),
                        "first_seen_at": utc(seen_at), "basis": "PROVIDER_PUBLICATION_TIMESTAMP"}
                if source_prefix == "https://www.bls.gov/bls/":
                    # The bulletin timestamp belongs to the whole snapshot, not each statistic.
                    item["basis"] = "BULLETIN_SNAPSHOT_NOT_INDIVIDUAL_RELEASE"
                    item["id"] = source + "#" + date.isoformat()
                    description = entry.findtext("description") or ""
                    observations = re.findall(r"<p[^>]*>\s*([^<]+):\s*<br[^>]*>\s*"
                                              r"<strong>\s*<span[^>]*>([^<]+)", description)
                    item["observations"] = [{"name": unescape(label).strip(), "reported": unescape(value).strip()}
                                            for label, value in observations[:20]]
                accepted[item["id"]] = item
            items.extend(accepted.values())
            health.append({"provider_url": url, "status": "OBSERVED", "items": len(accepted)})
        except (OSError, ValueError, ElementTree.ParseError) as error:
            health.append({"provider_url": url, "status": "UNAVAILABLE", "error_type": type(error).__name__})
    return items, health


def load_bars(symbol, kind, now, read=http, *, step=STEP, bounds=None):
    interval = f'{step // 60}m'
    if kind == "chart":
        args = {"interval": interval}
        if bounds:
            args.update(period1=bounds[0], period2=bounds[1])
        else:
            args["range"] = "5d"
        url = ("https://query1.finance.yahoo.com/v8/finance/chart/" + quote(symbol, safe="")
               + "?" + urlencode(args))
        chart = read(url)["chart"]["result"][0]
        if chart["meta"]["symbol"] != symbol:
            raise ValueError("unexpected chart symbol")
        columns = chart["indicators"]["quote"][0]
        starts = chart["timestamp"]
        if any(len(columns[k]) != len(starts) for k in ("open", "high", "low", "close", "volume")):
            raise ValueError("mismatched chart columns")
        rows = []
        for i, start in enumerate(starts):
            ohlc = [columns[k][i] for k in ("open", "high", "low", "close")]
            if None not in ohlc and start % step == 0 and start + step <= now:
                rows.append(Bar(start + step, *map(float, ohlc), columns["volume"][i]))
    elif kind == "gate_perp":
        contract = symbol.removesuffix("USDT") + "_USDT"
        url = "https://api.gateio.ws/api/v4/futures/usdt/candlesticks?" + urlencode(
            {"contract": contract, "interval": interval, "limit": 1000}
        )
        rows = [Bar(int(row["t"]) + step, *map(float, (row["o"], row["h"], row["l"], row["c"])),
                    float(row["v"]))
                for row in read(url) if int(row["t"]) + step <= now]
    else:
        host = {"spot": "https://data-api.binance.vision/api/v3/klines",
                "perp": "https://fapi.binance.com/fapi/v1/klines"}[kind]
        args = {"symbol": symbol, "interval": interval, "limit": 1000}
        if bounds:
            args.update(startTime=1000 * bounds[0], endTime=1000 * bounds[1] - 1)
        url = host + "?" + urlencode(args)
        rows = []
        for row in read(url):
            end = int(row[0]) // 1000 + step
            if int(row[6]) + 1 != end * 1000 or end > now:
                continue
            volume, taker_buy = float(row[7]), float(row[10])
            if not 0 <= taker_buy <= volume:
                raise ValueError("invalid taker buy quote volume")
            rows.append(Bar(end, *map(float, row[1:5]), volume,
                            2 * taker_buy / volume - 1 if volume else None))
    result = {bar.end: bar for bar in rows}
    if not result or len(result) != len(rows):
        raise ValueError("empty or duplicated closed candles")
    return result, url


def gate_flow(rows, stats, now):
    """Match published signed contract volume to closed same-contract candles."""
    counts = {}
    for stat in stats:
        end = int(stat["time"]) + BASE_STEP
        buy, sell = float(stat["long_taker_size"]), float(stat["short_taker_size"])
        if end in counts or end % BASE_STEP or not all(math.isfinite(x) and x >= 0 for x in (buy, sell)):
            raise ValueError("invalid or duplicate Gate taker bucket")
        counts[end] = buy, sell
    matched = {}
    for end, bar in rows.items():
        if end not in counts or end + 60 > now or not bar.volume:
            continue
        buy, sell = counts[end]
        total = buy + sell
        # The statistics and candle feeds can publish at different times.
        # Large discrepancies indicate insufficient coverage, including partial bins.
        if total and abs(total / bar.volume - 1) <= .10:
            matched[end] = replace(bar, imbalance=(buy - sell) / total, flow_volume=total)
    return rows | matched, len(matched)


def aggregate_bars(rows, step):
    """Build only complete UTC buckets, retaining volume-weighted signed flow."""
    if step == BASE_STEP:
        return rows
    result = {}
    for end in sorted(rows):
        if end % step:
            continue
        parts = [rows.get(t) for t in range(end - step + BASE_STEP, end + 1, BASE_STEP)]
        if any(bar is None for bar in parts):
            continue
        volume = sum(bar.volume for bar in parts) if all(bar.volume is not None for bar in parts) else None
        imbalance = None
        flow_volume = None
        if volume and all(bar.volume == 0 or bar.imbalance is not None for bar in parts):
            weights = [bar.flow_volume if bar.flow_volume is not None else bar.volume for bar in parts]
            flow_volume = sum(weights)
            if flow_volume:
                imbalance = sum(weight * (bar.imbalance or 0) for bar, weight in zip(parts, weights)) / flow_volume
        result[end] = Bar(end, parts[0].open, max(bar.high for bar in parts),
                          min(bar.low for bar in parts), parts[-1].close, volume, imbalance, flow_volume)
    return result


def signed(value):
    return (value > 0) - (value < 0)


def utc(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def parse_time(value):
    moment = datetime.fromisoformat(value)
    if moment.utcoffset() is None:
        raise ValueError("timestamp must include offset")
    return moment.timestamp()


def read_events(path):
    if path is None:
        return []
    events = json.loads(path.read_text())
    seen = set()
    for event in events:
        if (event["category"] not in EVENT_GROUPS or event["asset"] not in (*MARKETS, "ALL")
                or not event["id"] or event["id"] in seen or not event["title"].strip()
                or not event["source"].startswith("https://")
                or event["direction"] not in (-1, 0, 1)):
            raise ValueError("invalid event record")
        seen.add(event["id"])
        published = parse_time(event["published_at"])
        if published > parse_time(event["first_seen_at"]):
            raise ValueError("publication later than first observation")
        if "release" in event:
            value = surprise(event)
            if parse_time(value["expected_at"]) >= published:
                raise ValueError("expectation must be recorded before release")
    return events


def evidence(status, **details):
    return {"status": status, **details}


def explain(asset, books, sources, now, events, *, step=STEP):
    primary = "spot" if asset in ("BTC", "ETH") else "futures"
    reference = books.get(primary, {})
    if not reference:
        return {"status": "PRICE_UNAVAILABLE", "causal_attribution": "UNRESOLVED",
                "source_status": sources, "candle": None,
                "drivers": {k: evidence("UNAVAILABLE") for k in
                            ("spot", "futures", "technical", *sorted(EVENT_GROUPS))}}
    end = max(reference)
    candle = reference[end]
    direction = signed(candle.move)
    report = {"status": "CURRENT" if now - end <= step * 2 else "STALE_OR_SESSION_CLOSED",
              "source_status": sources, "candle": {**vars(candle), "end": utc(end),
                                                   "return_bps": round(candle.move, 4)},
              "drivers": {}, "supporting_evidence": [], "opposing_evidence": []}
    drivers = report["drivers"]
    for lane in ("spot", "futures"):
        aligned = books.get(lane, {}).get(end)
        if aligned is None:
            drivers[lane] = evidence("NO_MATCHING_BAR" if books.get(lane) else "UNAVAILABLE")
            continue
        if lane == primary and aligned.imbalance is None:
            state = "REFERENCE_PRICE_ONLY"
        elif not direction:
            state = "NEUTRAL_CANDLE"
        elif aligned.imbalance is None:
            state = "PRICE_ALIGNMENT" if signed(aligned.move) == direction else "PRICE_NOT_ALIGNED"
        elif abs(aligned.imbalance) < .10:
            state = "BALANCED_FLOW"
        elif signed(aligned.imbalance) == direction and signed(aligned.move) == direction:
            state = "SUPPORTING_FLOW"
        elif signed(aligned.imbalance) == -direction:
            state = "OPPOSING_FLOW"
        else:
            state = "MIXED_FLOW"
        if lane == "spot" and asset in ("XAU", "XAG"):
            state = {"PRICE_ALIGNMENT": "ETF_PROXY_ALIGNMENT",
                     "PRICE_NOT_ALIGNED": "ETF_PROXY_NOT_ALIGNED"}.get(state, state)
        drivers[lane] = evidence(state, return_bps=round(aligned.move, 4),
                                 taker_imbalance=aligned.imbalance,
                                 signed_flow_volume=aligned.flow_volume if aligned.flow_volume is not None
                                 else aligned.volume if aligned.imbalance is not None else None)
    # Technical context uses contiguous prior candles and a pre-existing range.
    prior = [reference.get(end - step * offset) for offset in range(1, 21)]
    if None in prior:
        drivers["technical"] = evidence("INSUFFICIENT_CONTIGUOUS_HISTORY", required_bars=20)
    else:
        lower, upper = min(b.low for b in prior), max(b.high for b in prior)
        breakout = 1 if candle.close > upper else -1 if candle.close < lower else 0
        baseline = median(abs(b.move) for b in prior)
        drivers["technical"] = evidence("RANGE_BREAKOUT" if breakout else "WITHIN_PRIOR_RANGE",
                                        direction=breakout, aligns_with_candle=bool(breakout and direction == breakout),
                                        prior_low=lower, prior_high=upper,
                                        median_abs_move_bps=round(baseline, 4))
    for lane in ("spot", "futures"):
        aligned = books.get(lane, {}).get(end)
        if aligned is None or aligned.volume is None:
            continue
        history = [books[lane].get(end - i * step) for i in range(1, 21)]
        if all(bar is not None and bar.volume is not None and bar.volume > 0 for bar in history):
            drivers[lane]["volume_vs_prior_20_median"] = round(
                aligned.volume / median(bar.volume for bar in history), 4
            )
    for group in sorted(EVENT_GROUPS):
        matched, later_observed = [], []
        for item in events:
            if item["category"] != group or item["asset"] not in (asset, "ALL"):
                continue
            first_seen = parse_time(item["first_seen_at"])
            if not end - step <= parse_time(item["published_at"]) < end:
                continue
            if first_seen < end:
                matched.append(item)
            elif first_seen <= now:
                later_observed.append(item)
        matched.sort(key=lambda item: (parse_time(item["first_seen_at"]), item["id"]))
        drivers[group] = evidence(
            "EVENT_OVERLAP" if matched else "RETROSPECTIVE_OVERLAP" if later_observed else "NO_EVENT_EVIDENCE",
            events=matched, retrospective_events=later_observed,
            aligned_events=[item["id"] for item in matched if direction and item["direction"] == direction],
            opposed_events=[item["id"] for item in matched if direction and item["direction"] == -direction],
            surprises=[{"event_id": item["id"], "observed_before_close": item in matched, **value}
                       for item in matched + later_observed if (value := surprise(item)) is not None],
        )
    if report["status"] == "CURRENT":
        report["supporting_evidence"] = [k for k, v in drivers.items()
                                         if v["status"] == "SUPPORTING_FLOW"]
        report["opposing_evidence"] = [k for k, v in drivers.items()
                                      if v["status"] == "OPPOSING_FLOW"]
    report["causal_attribution"] = "UNRESOLVED"
    return report


def collect(now, events, read=http, *, intervals=INTERVALS, forward_bars=None, scenario_inputs=None):
    specs = {}
    for asset, (spot, future, _) in MARKETS.items():
        crypto = asset in ("BTC", "ETH")
        if spot:
            specs[asset, "spot"] = (spot, "spot" if crypto else "chart")
        specs[asset, "futures"] = (future, "perp" if crypto else "chart")
    for factor, symbol in FACTORS.items():
        specs["factors", factor] = (symbol, "chart")

    def get(job):
        (asset, lane), (symbol, kind) = job
        try:
            bars, url = load_bars(symbol, kind, now, read, step=BASE_STEP)
            return asset, lane, bars, {"symbol": symbol, "provider": {"chart": "Yahoo Finance", "spot": "Binance Spot",
                                                    "perp": "Binance USD-M"}[kind], "url": url,
                                       "latest_bar_end": utc(max(bars)), "status": "OBSERVED"}
        except (OSError, ValueError, TypeError, KeyError, IndexError) as error:
            status = {"symbol": symbol, "provider": kind, "status": "UNAVAILABLE",
                      "error_type": type(error).__name__}
            if isinstance(getattr(error, "code", None), int):
                status["http_status"] = error.code
            if kind == "perp":
                try:
                    bars, url = load_bars(symbol, "gate_perp", now, read, step=BASE_STEP)
                except (OSError, ValueError, TypeError, KeyError, IndexError) as fallback_error:
                    status["fallback_error"] = type(fallback_error).__name__
                else:
                    contract = symbol.removesuffix("USDT") + "_USDT"
                    stats_url = ("https://api.gateio.ws/api/v4/futures/usdt/contract_stats?"
                                 + urlencode({"contract": contract, "interval": "5m", "limit": 96}))
                    source = {"symbol": contract, "provider": "Gate USDT Perpetual", "url": url,
                              "latest_bar_end": utc(max(bars)), "status": "OBSERVED_PRICE_ONLY",
                              "primary_failure": status, "taker_stats_url": stats_url}
                    try:
                        bars, matched = gate_flow(bars, read(stats_url), now)
                    except (OSError, ValueError, TypeError, KeyError, IndexError) as flow_error:
                        source["taker_error"] = type(flow_error).__name__
                    else:
                        source["verified_taker_buckets"] = matched
                        if bars[max(bars)].imbalance is not None:
                            source["status"] = "OBSERVED_WITH_TAKER_FLOW"
                    return asset, lane, bars, source
            return asset, lane, {}, status

    books = {a: {} for a in (*MARKETS, "factors")}
    sources = {a: {} for a in books}
    with ThreadPoolExecutor(max_workers=8) as pool:
        for asset, lane, bars, status in pool.map(get, specs.items()):
            books[asset][lane], sources[asset][lane] = bars, status
    with ThreadPoolExecutor(max_workers=5) as pool:
        proxy_inputs = dict(zip(PROXIES, pool.map(
            lambda asset: load_proxy(asset, now, read, load_bars, gate_flow, BASE_STEP), PROXIES
        )))
    if scenario_inputs is not None:
        for asset in ("BTC", "ETH"):
            scenario_inputs[asset] = books[asset]["spot"], sources[asset]["spot"]
            scenario_inputs[asset + "_PERP"] = books[asset]["futures"], sources[asset]["futures"]
        scenario_inputs["ZQ"] = (books["factors"]["fed_funds_expectation_proxy"],
                                 sources["factors"]["fed_funds_expectation_proxy"])
        for asset in PROXIES:
            scenario_inputs[asset] = books[asset]["futures"], sources[asset]["futures"]
        scenario_inputs["WTI"] = books["factors"]["wti"], sources["factors"]["wti"]
    frames = {}
    for minutes in intervals:
        step = minutes * 60
        frame = {}
        factors = {name: aggregate_bars(rows, step) for name, rows in books["factors"].items()}
        for asset, (_, _, name) in MARKETS.items():
            aggregated = {lane: aggregate_bars(rows, step) for lane, rows in books[asset].items()}
            report = explain(asset, aggregated, sources[asset], now, events, step=step)
            reference = aggregated.get("spot" if asset in ("BTC", "ETH") else "futures", {})
            if forward_bars is not None:
                primary = "spot" if asset in ("BTC", "ETH") else "futures"
                forward_bars[f"{minutes}m", asset] = instrument(sources[asset].get(primary)), reference
            context, lead = {}, {}
            if reference:
                end = max(reference)
                for key in MARKET_FACTORS[asset]:
                    series = factors.get(key, {})
                    context[key] = validated_association(reference, series, end)
                    if key == "fed_funds_expectation_proxy" and end in series:
                        bar = series[end]
                        context[key]["implied_rate_change_bps"] = round(100 * (bar.open - bar.close), 4)
                        context[key]["interpretation"] = "CONTRACT_MONTH_AVERAGE_RATE_PROXY"
                for lane in ("spot", "futures"):
                    lead[lane] = validated_association(reference, aggregated.get(lane, {}), end,
                                                       lag=step, signal=lambda bar: bar.imbalance)
            report["cross_market_associations"] = context
            report["preceding_flow_associations"] = lead
            report["candidate_drivers"] = compare_drivers(report, context, lead)
            if asset in proxy_inputs:
                proxy_bars, source = proxy_inputs[asset]
                report["traditional_proxy_flow"] = compare_proxy(reference, aggregate_bars(proxy_bars, step), source)
            frame[asset] = {"reference_instrument": name, **report}
            if asset == "OIL":
                brent = aggregated.get("futures", {})
                wti = factors.get("wti", {})
                match = wti.get(max(brent)) if brent else None
                frame[asset]["wti_crosscheck"] = (
                    evidence("MATCHED_BAR", symbol="CL=F", return_bps=round(match.move, 4))
                    if match else evidence("NO_MATCHING_BAR", symbol="CL=F")
                )
        frames[f"{minutes}m"] = frame
    result = {"generated_at": utc(now), "intervals": frames, "factor_sources": sources["factors"]}
    if "30m" in frames:
        result.update(interval_minutes=30, assets=frames["30m"])
    return result


def crypto_macro_report(now, inputs, state, official, news=()):
    schedule, metadata = load_schedule(read_feed, datetime.fromtimestamp(now, timezone.utc))
    report = {"schedule": metadata, "scenarios": [], "status": "UNAVAILABLE"}
    events = list(official)
    if schedule:
        try:
            lock_path = state / "consensus" / "bls_consensus.jsonl" if state else None
            locks = [json.loads(row) for row in lock_path.read_text().splitlines()] if lock_path and lock_path.is_file() else []
            events.extend(release_inputs(schedule, http(OBSERVATIONS), locks, now))
        except (OSError, ValueError, TypeError, KeyError) as error:
            report["labor_error"] = type(error).__name__
    events.extend(monitored_news(news, events, now))
    if not events:
        return {**report, "status": "NO_RECENT_CONFIRMED_RELEASES"}
    def alt(asset):
        symbol = asset + "USDT"
        try:
            rows, url = load_bars(symbol, "spot", now, step=BASE_STEP)
            return asset, rows, {"provider": "Binance Spot", "symbol": symbol, "url": url, "status": "OBSERVED"}
        except (OSError, ValueError, TypeError, KeyError, IndexError) as error:
            return asset, {}, {"provider": "Binance Spot", "symbol": symbol, "status": "UNAVAILABLE",
                               "error_type": type(error).__name__}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for asset, rows, source in pool.map(alt, BASKET):
            inputs[asset] = rows, source
    def dated_prices(job):
        asset, (rows, source), anchor = job
        if anchor in rows:
            return asset, rows, source
        kind = {"Binance Spot": "spot", "Binance USD-M": "perp", "Yahoo Finance": "chart"}.get(source.get("provider"))
        if kind is None:
            return asset, rows, source
        try:
            bounded, url = load_bars(source["symbol"], kind, now, step=BASE_STEP,
                                     bounds=(anchor - BASE_STEP, min(now, anchor + 3 * 86400)))
            return asset, bounded, {**source, "event_window_url": url, "status": "OBSERVED"}
        except (OSError, ValueError, TypeError, KeyError, IndexError) as error:
            return asset, rows, {**source, "event_window_error": type(error).__name__}

    for event in events:
        if event.get("kind") == "MONITORED_NEWS":
            selected = inputs
        else:
            with ThreadPoolExecutor(max_workers=8) as pool:
                selected = {asset: (bars, source) for asset, bars, source in
                            pool.map(dated_prices, ((asset, pair, event["anchor"]) for asset, pair in inputs.items()))}
        scenario = evaluate_scenario(event, {key: pair[0] for key, pair in selected.items()}, now)
        scenario["schedule_basis"] = event.get("timing_basis", metadata.get("schedule_basis"))
        scenario["market_sources"] = {key: pair[1] for key, pair in selected.items()}
        report["scenarios"].append(scenario)
    if state:
        for prefix, name in (("US_EMPLOYMENT:", "crypto_employment.jsonl"), (None, "official_macro.jsonl")):
            selected = [item for item in report["scenarios"]
                        if item["scenario_id"].startswith("US_EMPLOYMENT:") == bool(prefix)]
            if selected:
                report[f"new_archived_{name.removesuffix('.jsonl')}"] = archive_scenarios(
                    state / "scenarios" / name, selected, now
                )
    return {**report, "status": "OBSERVED"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--events", type=Path)
    parser.add_argument("--interval", type=int, choices=INTERVALS, action="append")
    parser.add_argument("--macro-cache", type=Path)
    parser.add_argument("--capture-consensus", action="store_true")
    parser.add_argument("--native-flow", type=Path)
    parser.add_argument("--forward-ledger", type=Path)
    parser.add_argument("--out", type=Path, default=Path("out"))
    args = parser.parse_args()
    now = int(datetime.now(timezone.utc).timestamp())
    official, event_sources = collect_events(now, clock=lambda:int(time.time()))
    state = args.forward_ledger.parent if args.forward_ledger else None
    if state is not None:
        official = remember_events(state / "contexts" / "events", official)
    now = int(time.time())
    forward_bars = {} if args.forward_ledger else None
    scenario_inputs = {} if args.capture_consensus else None
    manual_events = read_events(args.events)
    report = collect(now, manual_events + official, intervals=args.interval or INTERVALS,
                     forward_bars=forward_bars, scenario_inputs=scenario_inputs)
    report["event_sources"] = event_sources
    if args.native_flow:
        matches, rejected = load_windows(json.loads(args.native_flow.read_text()), now)
        report["native_flow_import"] = {"reconciled_windows": len(matches), "rejected": rejected}
        for interval, assets in report["intervals"].items():
            step = 60 * int(interval.removesuffix("m"))
            for asset, row in assets.items():
                if row["candle"]:
                    at = parse_time(row["candle"]["end"])
                    if native := matches.get((asset, step, at)):
                        row["supplied_native_exchange_flow"] = native
    else:
        report["native_flow_import"] = {"status": "NO_AUTHORIZED_TAPE_SUPPLIED"}
    fundamentals = collect_fundamentals(datetime.fromtimestamp(now, timezone.utc), read_feed, args.macro_cache)
    if args.capture_consensus:
        report["consensus_preview"] = collect_consensus(now, http)
        if args.forward_ledger:
            report["bls_consensus"] = refresh_release_surprises(
                args.forward_ledger.parent / "consensus", http, read_feed, time.time
            )
        official_releases, release_sources = collect_official(
            datetime.fromtimestamp(now, timezone.utc), read_feed, fundamentals["oil_us_crude_inventory"],
            fundamentals["us_inflation_and_labor"],
        )
        report["official_macro_releases"] = {"releases": official_releases, "sources": release_sources}
        report["macro_expectations"] = refresh_macro_expectations(
            state / "consensus" / "official_macro.jsonl" if state else None,
            read_feed, http, official_releases, fundamentals["oil_us_crude_inventory"], time.time,
        )
        if state:
            report["official_macro_releases"]["new_receipts"] = archive_releases(
                state / "scenarios" / "official_releases.jsonl", official_releases, datetime.now(timezone.utc)
            )
        recent = [event for event in official_releases if 0 <= now - event["anchor"] <= 7 * 86400]
        report["macro_crypto_scenarios"] = crypto_macro_report(now, scenario_inputs, state, recent, manual_events + official)
    report["fundamental_context"] = fundamentals
    for frame in report["intervals"].values():
        for asset, row in frame.items():
            row["fundamental_context"] = {
                name: value for name, value in fundamentals.items()
                if asset == "OIL" or name != "oil_us_crude_inventory"
            }
    if args.forward_ledger:
        # Capture slow context before locking any candidate. No direction or trade gate.
        captured = datetime.now(timezone.utc)
        context = {}
        fundamental = fundamental_ref(state / "contexts" / "fundamentals", fundamentals, captured)
        if fundamental:
            context["fundamental_receipt"] = fundamental
        usd = refresh_usd(state / "contexts" / "usd", captured)
        report["usd_regime_context"] = usd
        if usd["status"] == "VERIFIED_RESEARCH_ONLY":
            context.update(usd_event=usd["source_event_sha256"], usd_receipt=usd["receipt_sha256"])
        captured_at = int(datetime.now(timezone.utc).timestamp())
        report["forward_validation"] = update_forward(
            args.forward_ledger, report["intervals"], forward_bars, captured_at,
            event_coverage=all(source["status"] == "OBSERVED" for source in event_sources
                               if "bls_latest" not in source["provider_url"]),
            research_context=context,
        )
        receipt = coverage(report, captured_at)
        directory = args.forward_ledger.parent / "coverage"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "latest.json").write_text(json.dumps(receipt, indent=2) + "\n")
        with (directory / (receipt["observed_at"][:10] + ".jsonl")).open("a") as history:
            history.write(json.dumps(receipt, separators=(",", ":")) + "\n")
        report["storage_compaction"] = compact(state, captured_at)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "latest.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    lines = ["## Piyasa hareketi kanıtı", "", f"UTC gözlem zamanı {report['generated_at']}"]
    for interval, frame in report["intervals"].items():
        lines.extend(["", f"### {interval}", "",
                      "| Varlık | Son mum | Değişim (bps) | Güncellik | Aynı yönlü akış | Karşı yönlü akış |",
                      "|---|---|---:|---|---|---|"])
        for asset, row in frame.items():
            bar = row["candle"] or {}
            lines.append(f"| {asset} | {bar.get('end', '—')} | {bar.get('return_bps', '—')} | {row['status']} | "
                         f"{', '.join(row.get('supporting_evidence', [])) or '—'} | "
                         f"{', '.join(row.get('opposing_evidence', [])) or '—'} |")
    source_frame = next(iter(report["intervals"].values()))
    lines.extend(["", "### Kaynak durumu", "", "| Varlık | Kaynak | Durum |",
                  "|---|---|---|"])
    for asset, row in source_frame.items():
        for lane, source in row["source_status"].items():
            status = source["status"]
            if "http_status" in source:
                status += f" (HTTP {source['http_status']})"
            lines.append(f"| {asset} | {lane} · {source['symbol']} | {status} |")
    for name, source in report["factor_sources"].items():
        lines.append(f"| Çapraz piyasa | {name} · {source['symbol']} | {source['status']} |")
    for source in event_sources:
        lines.append(f"| Olay | {source['provider_url']} | {source['status']} |")
    for key, context in fundamentals.items():
        lines.append(f"| Temel veri | {key} | {context['status']} |")
    lines.extend(["", "### Geleneksel varlık vekillerinde Gate agresör akışı · 5 dk", "",
                  "| Varlık | Piyasa | Durum | Dengesizlik |", "|---|---|---|---|"])
    for asset, row in report["intervals"].get("5m", {}).items():
        proxy = row.get("traditional_proxy_flow")
        if proxy:
            lines.append(f"| {asset} | {proxy['source']['symbol']} | {proxy['status']} | "
                         f"{proxy.get('taker_imbalance', '—')} |")
    if args.capture_consensus:
        preview = report["consensus_preview"]
        observed = sum(row["status"] == "OBSERVED" for row in preview["sources"])
        lines.extend(["", f"Nasdaq konsensüs ön gözlemi · {observed}/6 takvim sayfası, "
                      f"{len(preview['previews'])} eşleştirilmemiş beklenti."])
    if args.capture_consensus:
        lines.extend(["", "### Resmî makro açıklamalar", "", "| Gösterge | Kaynak durumu |",
                      "|---|---|"])
        for key, source_status in report["official_macro_releases"]["sources"].items():
            lines.append(f"| {key} | {source_status} |")
        lines.append("")
        for release in report["official_macro_releases"]["releases"]:
            values = ", ".join(f"{metric} {value}" for metric, value in release["metrics"].items())
            lines.append(f"- {release['kind']} · {release['release_at']} · {values}")
        for row in report["macro_expectations"]["upcoming"]:
            lines.append(f"- Beklenti · {row['kind']} · {row['release_at']} · {row['status']} · "
                         f"{row.get('expected', '—')}")
        macro = report["macro_crypto_scenarios"]
        lines.extend(["", f"Makro / kripto senaryosu · {macro['status']} · {len(macro['scenarios'])} olay."])
        headlines = [scenario for scenario in macro["scenarios"] if scenario.get("headline")]
        observed_news = sum(any(item["status"] == "OBSERVED"
                                for item in scenario["market_reaction"]["30m"]["instruments"].values())
                            for scenario in headlines)
        lines.append(f"İzlenen haber · {len(headlines)} olay · {observed_news} olayda 30 dk kripto tepkisi.")
        for scenario in macro["scenarios"]:
            if scenario.get("headline"):
                continue
            lines.extend(["", f"- {scenario['scenario_id']} · {scenario['release_at']} · {scenario['labor_interpretation']} · "
                          f"ZQ 30 dk {scenario['rates_30m']['status']}"])
            for metric, observed in scenario["labor"].items():
                lines.append(f"- {metric} · {observed['actual']} {observed['unit']} · {observed['expectation_status']}")
            for metric, value in scenario.get("official_metrics", {}).items():
                lines.append(f"- {metric} · {value}")
            rate = scenario["rates_30m"]
            if rate["status"] == "OBSERVED":
                lines.append(f"- ZQ ima edilen faiz değişimi · {rate['implied_rate_change_bps']} bp")
            lines.extend(["", "| Ufuk | BTC | ETH | Altcoin sepeti |", "|---|---|---|---|"])
            for horizon, row in scenario["market_reaction"].items():
                values = [row["instruments"]["BTC"], row["instruments"]["ETH"], row["altcoin_basket"]]
                rendered = [str(item["return_pct"]) + "%" if item["status"] == "OBSERVED"
                            else item["status"] for item in values]
                lines.append(f"| {horizon} | {' | '.join(rendered)} |")
            markets = scenario["traditional_market_reaction"]["30m"]
            measured = [f"{key} {value['return_pct']}%" for key, value in markets.items()
                        if value["status"] == "OBSERVED"]
            if measured:
                lines.extend(["", "Geleneksel piyasalar · 30 dk · " + " · ".join(measured)])
    if "bls_consensus" in report:
        bls = report["bls_consensus"]
        lines.extend(["", f"BLS eşleşmesi · {bls['status']} · {bls['new_expectations']} yeni beklenti, "
                      f"{bls['new_surprises']} yeni sürpriz · {bls.get('schedule_basis', 'takvim yok')}."])
    if args.forward_ledger:
        state = report["forward_validation"]
        lines.extend(["", f"İleri doğrulama · {state['new_observations']} yeni gözlem, "
                      f"{state['new_outcomes']} sonuç, {state['pending']} bekleyen.",
                      f"USD rejimi · {report['usd_regime_context']['status']}",
                      f"Araştırma matrisi · {state['research_review']['rule_count']} sabit formül, günlük özet: {state['research_review']['groups']}",
                      f"Kalıcı avantaj ileri testi · {state['research_review']['prospective']['status']} · "
                      f"{state['research_review']['prospective']['registered']} kayıtlı aday · "
                      f"{state['research_review']['prospective']['statuses']} · erken izleme: "
                      f"{state['research_review']['prospective'].get('early_watches',{})}"])
    (args.out / "summary.md").write_text("\n".join(lines) + "\n")
    if all(row["status"] == "PRICE_UNAVAILABLE" for frame in report["intervals"].values() for row in frame.values()):
        raise SystemExit("No reference instrument was available")


if __name__ == "__main__":
    main()
