"""Time-aligned evidence about market moves. Standard-library research CLI."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import math
from pathlib import Path
from statistics import median
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
from xml.etree import ElementTree

STEP = 1800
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
     "/newsevents/pressreleases/monetary"),
    ("https://www.eia.gov/rss/todayinenergy.xml", "fundamentals", "OIL", "/todayinenergy/"),
)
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

    def __post_init__(self):
        if self.end % STEP or not all(math.isfinite(x) and x > 0 for x in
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


def collect_events(now, read=read_feed):
    items, health = [], []
    for url, category, asset, path in EVENT_FEEDS:
        try:
            root = ElementTree.fromstring(read(url))
            channel = root.find("./channel")
            if channel is None:
                raise ValueError("missing RSS channel")
            accepted = {}
            for entry in channel.findall("./item"):
                source = (entry.findtext("link") or "").strip().replace("http://", "https://", 1)
                title = (entry.findtext("title") or "").strip()
                stamp = (entry.findtext("pubDate") or "").strip()
                if not source.startswith(url.split("/rss/")[0].split("/feeds/")[0] + path) or not title or not stamp:
                    continue
                try:
                    date = parsedate_to_datetime(stamp)
                    if date.utcoffset() is None or date.timestamp() > now:
                        continue
                except (ValueError, TypeError, OverflowError):
                    continue
                accepted[source] = {"id": source, "source": source, "title": title, "asset": asset,
                                    "category": category, "direction": 0, "published_at": date.isoformat(),
                                    "first_seen_at": utc(now), "basis": "PROVIDER_PUBLICATION_TIMESTAMP"}
            items.extend(accepted.values())
            health.append({"provider_url": url, "status": "OBSERVED", "items": len(accepted)})
        except (OSError, ValueError, ElementTree.ParseError) as error:
            health.append({"provider_url": url, "status": "UNAVAILABLE", "error_type": type(error).__name__})
    return items, health


def load_bars(symbol, kind, now, read=http):
    if kind == "chart":
        url = ("https://query1.finance.yahoo.com/v8/finance/chart/" + quote(symbol, safe="")
               + "?interval=30m&range=5d")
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
            if None not in ohlc and start % STEP == 0 and start + STEP <= now:
                rows.append(Bar(start + STEP, *map(float, ohlc), columns["volume"][i]))
    elif kind == "gate_perp":
        contract = symbol.removesuffix("USDT") + "_USDT"
        url = "https://api.gateio.ws/api/v4/futures/usdt/candlesticks?" + urlencode(
            {"contract": contract, "interval": "30m", "limit": 96}
        )
        rows = [Bar(int(row["t"]) + STEP, *map(float, (row["o"], row["h"], row["l"], row["c"])),
                    float(row["v"]))
                for row in read(url) if int(row["t"]) + STEP <= now]
    else:
        host = {"spot": "https://data-api.binance.vision/api/v3/klines",
                "perp": "https://fapi.binance.com/fapi/v1/klines"}[kind]
        url = host + "?" + urlencode({"symbol": symbol, "interval": "30m", "limit": 96})
        rows = []
        for row in read(url):
            end = int(row[0]) // 1000 + STEP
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
        if parse_time(event["published_at"]) > parse_time(event["first_seen_at"]):
            raise ValueError("publication later than first observation")
    return events


def evidence(status, **details):
    return {"status": status, **details}


def explain(asset, books, sources, now, events):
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
    report = {"status": "CURRENT" if now - end <= STEP * 2 else "STALE_OR_SESSION_CLOSED",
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
                                 taker_imbalance=aligned.imbalance)
    # Technical context uses contiguous prior candles and a pre-existing range.
    prior = [reference.get(end - STEP * offset) for offset in range(1, 21)]
    if None in prior:
        drivers["technical"] = evidence("INSUFFICIENT_CONTIGUOUS_HISTORY", required_bars=20)
    else:
        lower, upper = min(b.low for b in prior), max(b.high for b in prior)
        breakout = 1 if candle.close > upper else -1 if candle.close < lower else 0
        baseline = median(abs(b.move) for b in prior)
        drivers["technical"] = evidence("RANGE_BREAKOUT" if breakout else "WITHIN_PRIOR_RANGE",
                                        direction=breakout, prior_low=lower, prior_high=upper,
                                        median_abs_move_bps=round(baseline, 4))
    for lane in ("spot", "futures"):
        aligned = books.get(lane, {}).get(end)
        if aligned is None or aligned.volume is None:
            continue
        history = [books[lane].get(end - i * STEP) for i in range(1, 21)]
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
            if not end - STEP <= parse_time(item["published_at"]) < end:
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
        )
    if report["status"] == "CURRENT":
        report["supporting_evidence"] = [k for k, v in drivers.items()
                                         if v["status"] == "SUPPORTING_FLOW"]
        report["opposing_evidence"] = [k for k, v in drivers.items()
                                      if v["status"] == "OPPOSING_FLOW"]
    report["causal_attribution"] = "UNRESOLVED"
    return report


def collect(now, events, read=http):
    specs = {}
    for asset, (spot, future, _) in MARKETS.items():
        crypto = asset in ("BTC", "ETH")
        if spot:
            specs[asset, "spot"] = (spot, "spot" if crypto else "chart")
        specs[asset, "futures"] = (future, "perp" if crypto else "chart")
    specs["OIL", "wti_crosscheck"] = ("CL=F", "chart")

    def get(job):
        (asset, lane), (symbol, kind) = job
        try:
            bars, url = load_bars(symbol, kind, now, read)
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
                    bars, url = load_bars(symbol, "gate_perp", now, read)
                except (OSError, ValueError, TypeError, KeyError, IndexError) as fallback_error:
                    status["fallback_error"] = type(fallback_error).__name__
                else:
                    return asset, lane, bars, {
                        "symbol": symbol.removesuffix("USDT") + "_USDT", "provider": "Gate USDT Perpetual",
                        "url": url, "latest_bar_end": utc(max(bars)), "status": "OBSERVED_PRICE_ONLY",
                        "primary_failure": status,
                    }
            return asset, lane, {}, status

    books, sources = {a: {} for a in MARKETS}, {a: {} for a in MARKETS}
    with ThreadPoolExecutor(max_workers=8) as pool:
        for asset, lane, bars, status in pool.map(get, specs.items()):
            books[asset][lane], sources[asset][lane] = bars, status
    reports = {}
    for asset, (_, _, name) in MARKETS.items():
        report = explain(asset, books[asset], sources[asset], now, events)
        reports[asset] = {"reference_instrument": name, **report}
    brent = books["OIL"]["futures"]
    match = books["OIL"]["wti_crosscheck"].get(max(brent)) if brent else None
    reports["OIL"]["wti_crosscheck"] = (evidence("MATCHED_BAR", symbol="CL=F", return_bps=round(match.move, 4))
                                         if match else evidence("NO_MATCHING_BAR", symbol="CL=F"))
    return {"generated_at": utc(now), "interval_minutes": 30, "assets": reports}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--events", type=Path)
    parser.add_argument("--out", type=Path, default=Path("out"))
    args = parser.parse_args()
    now = int(datetime.now(timezone.utc).timestamp())
    official, event_sources = collect_events(now)
    report = collect(now, read_events(args.events) + official)
    report["event_sources"] = event_sources
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "latest.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    lines = ["## Piyasa hareketi kanıtı", "", f"UTC gözlem zamanı {report['generated_at']}", "",
             "| Varlık | Son mum | Değişim (bps) | Güncellik | Aynı yönlü akış | Karşı yönlü akış |",
             "|---|---|---:|---|---|---|"]
    for asset, row in report["assets"].items():
        bar = row["candle"] or {}
        lines.append(f"| {asset} | {bar.get('end', '—')} | {bar.get('return_bps', '—')} | {row['status']} | "
                     f"{', '.join(row.get('supporting_evidence', [])) or '—'} | "
                     f"{', '.join(row.get('opposing_evidence', [])) or '—'} |")
    lines.extend(["", "### Kaynak durumu", "", "| Varlık | Kaynak | Durum |",
                  "|---|---|---|"])
    for asset, row in report["assets"].items():
        for lane, source in row["source_status"].items():
            status = source["status"]
            if "http_status" in source:
                status += f" (HTTP {source['http_status']})"
            lines.append(f"| {asset} | {lane} · {source['symbol']} | {status} |")
    for source in event_sources:
        lines.append(f"| Olay | {source['provider_url']} | {source['status']} |")
    (args.out / "summary.md").write_text("\n".join(lines) + "\n")
    if all(row["status"] == "PRICE_UNAVAILABLE" for row in report["assets"].values()):
        raise SystemExit("No reference instrument was available")


if __name__ == "__main__":
    main()
