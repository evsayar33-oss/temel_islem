import unittest

from temel_islem import Bar, STEP, collect_events, explain, load_bars, utc


class EvidenceTests(unittest.TestCase):
    def test_exact_alignment_opposing_flow_and_technical_breakout(self):
        end = 50 * STEP
        prior = {end - i * STEP: Bar(end - i * STEP, 100, 102, 98, 101)
                 for i in range(1, 21)}
        spot = Bar(end, 100, 110, 99, 108, 500, .4)
        perp = Bar(end, 100, 110, 99, 107, 500, -.4)
        result = explain("BTC", {"spot": prior | {end: spot}, "futures": {end: perp}}, {}, end, [])
        self.assertEqual(result["supporting_evidence"], ["spot"])
        self.assertEqual(result["opposing_evidence"], ["futures"])
        self.assertEqual(result["drivers"]["technical"]["status"], "RANGE_BREAKOUT")
        self.assertEqual(result["causal_attribution"], "UNRESOLVED")
        missing = explain("BTC", {"spot": {end: spot}, "futures": prior}, {}, end, [])
        self.assertEqual(missing["drivers"]["futures"]["status"], "NO_MATCHING_BAR")

    def test_event_timing_distinguishes_retrospective_and_point_in_time(self):
        end = 50 * STEP
        bar = Bar(end, 100, 102, 99, 101)
        items = [{"id": name, "asset": "ALL", "category": "news", "direction": 1,
                  "published_at": utc(end - 30), "first_seen_at": utc(seen)}
                 for name, seen in (("visible", end - 20), ("retrospective", end + 1), ("future", end + 500))]
        result = explain("BTC", {"spot": {end: bar}}, {}, end + 30, items)["drivers"]["news"]
        self.assertEqual(result["aligned_events"], ["visible"])
        self.assertEqual([x["id"] for x in result["retrospective_events"]], ["retrospective"])

    def test_binance_uses_exact_closed_candles_and_real_taker_volume(self):
        row = [0, "100", "110", "99", "101", "200", STEP * 1000 - 1, "300", 4, "80", "180"]
        unfinished = [STEP * 1000, *row[1:6], 2 * STEP * 1000 - 1, *row[7:]]
        bars, _ = load_bars("BTCUSDT", "spot", STEP, lambda _: [row, unfinished])
        self.assertEqual(list(bars), [STEP])
        self.assertAlmostEqual(bars[STEP].imbalance, .2)

    def test_gate_fallback_exposes_price_but_never_invents_imbalance(self):
        row = {"t": 0, "o": "100", "h": "110", "l": "99", "c": "101", "v": 20}
        bars, url = load_bars("BTCUSDT", "gate_perp", STEP, lambda _: [row, {**row, "t": STEP}])
        self.assertIn("contract=BTC_USDT", url)
        self.assertEqual(list(bars), [STEP])
        self.assertIsNone(bars[STEP].imbalance)

    def test_official_rss_preserves_source_and_observation_time(self):
        rss = b"""<rss><channel><item><title>Fed release</title>
          <link>https://www.federalreserve.gov/newsevents/pressreleases/monetary20261204a.htm</link>
          <pubDate>Fri, 04 Dec 2026 15:00:00 GMT</pubDate></item></channel></rss>"""
        now = 1796500000
        events, health = collect_events(now, lambda _: rss)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["first_seen_at"], utc(now))
        self.assertEqual(health[0]["status"], "OBSERVED")
