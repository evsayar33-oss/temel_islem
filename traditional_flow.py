"""Verified signed flow from explicitly separate Gate reference markets."""
from urllib.parse import urlencode

BASE = "https://api.gateio.ws/api/v4/futures/usdt/"
PROXIES = {
    "SP500": ("SPY_USDT", "SPY ETF-linked perpetual"),
    "NQ": ("QQQ_USDT", "QQQ ETF-linked perpetual"),
    "XAU": ("XAU_USDT", "gold-linked perpetual"),
    "XAG": ("XAG_USDT", "silver-linked perpetual"),
    "OIL": ("CL_USDT", "WTI-linked perpetual"),
}


def load_proxy(asset, now, read, load_bars, gate_flow, step):
    symbol, description = PROXIES[asset]
    source = {"provider": "Gate USDT Perpetual", "symbol": symbol, "description": description,
              "role": "SEPARATE_PROXY_MARKET", "status": "UNAVAILABLE"}
    try:
        contract = read(BASE + "contracts/" + symbol)
        if (contract["name"] != symbol or contract["type"] != "direct"
                or contract.get("in_delisting") is not False):
            raise ValueError("unexpected perpetual contract identity")
        bars, url = load_bars(symbol.replace("_", ""), "gate_perp", now, read, step=step)
    except (OSError, ValueError, TypeError, KeyError, IndexError) as error:
        return {}, {**source, "error_type": type(error).__name__}
    stats_url = BASE + "contract_stats?" + urlencode({"contract": symbol, "interval": "5m", "limit": 96})
    source.update(url=url, stats_url=stats_url, status="OBSERVED_PRICE_ONLY")
    try:
        bars, matched = gate_flow(bars, read(stats_url), now)
    except (OSError, ValueError, TypeError, KeyError, IndexError) as error:
        source["taker_error"] = type(error).__name__
    else:
        source["verified_taker_buckets"] = matched
        source["status"] = "OBSERVED_WITH_TAKER_FLOW" if matched else "OBSERVED_PRICE_ONLY"
    return bars, source


def compare_proxy(reference, bars, source):
    report = {"role": "SEPARATE_PROXY_MARKET", "native_aggressor_status": "UNAVAILABLE",
              "source": source}
    if not reference:
        return {**report, "status": "NO_REFERENCE_BAR"}
    end = max(reference)
    bar = bars.get(end)
    if not bar:
        return {**report, "status": "NO_ALIGNED_PROXY_BAR"}
    report["proxy_return_bps"] = round(bar.move, 4)
    if bar.imbalance is None:
        return {**report, "status": "ALIGNED_PRICE_NO_SIGNED_FLOW"}
    report.update(status="OBSERVED_PROXY_FLOW", taker_imbalance=bar.imbalance,
                  proxy_signed_contract_volume=bar.flow_volume)
    return report
