from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from macro_scenarios import BASKET, archive, evaluate, exact_return, release_inputs
from release_surprises import official_dates
from test_release_surprises import HTML
from temel_islem import Bar, utc


class MacroScenarioTests(unittest.TestCase):
    def test_release_separates_actuals_and_unverified_expectations(self):
        schedule = official_dates(HTML)
        release = schedule["2026-11"]
        anchor = int(release.timestamp())
        row = {"indicator_id": "nonfarm_change_k", "period": "2026-11", "source_series": "CES0000000001",
               "unit": "THOUSANDS", "first_seen_utc": utc(anchor + 60), "value_first_observed": -6}
        events = release_inputs(schedule, [row], [], anchor + 600)
        self.assertEqual(events[0]["metrics"]["nonfarm_change_k"]["actual"], -6)
        self.assertEqual(evaluate(events[0], {}, anchor + 600)["labor_interpretation"],
                         "INSUFFICIENT_VERIFIED_CONSENSUS")
        self.assertEqual(release_inputs(schedule, [{**row, "first_seen_utc": utc(anchor - 1)}],
                                        [], anchor + 600), [])

    def test_reaction_checks_closed_contiguous_path_and_all_basket_members(self):
        bars = {t: Bar(t, 100, 103, 99, 102 if t else 100) for t in range(0, 1801, 300)}
        self.assertEqual(exact_return(bars, 0, 1800, 1799)["status"], "AWAITING_CLOSE")
        self.assertEqual(exact_return({0: bars[0], 1800: bars[1800]}, 0, 1800, 1800)["status"],
                         "MISSING_EXACT_WINDOW")
        event = {"period": "2026-11", "anchor": 0, "release_at": utc(0), "metrics": {}}
        inputs = {asset: bars for asset in ("BTC", *BASKET[:-1])}
        self.assertEqual(evaluate(event, inputs, 1800)["market_reaction"]["30m"]["altcoin_basket"]["status"],
                         "INCOMPLETE_BASKET")
        inputs[BASKET[-1]] = bars
        result = evaluate(event, inputs, 1800)
        self.assertEqual(result["market_reaction"]["30m"]["altcoin_basket"]["return_pct"], 2)
        with TemporaryDirectory() as temp:
            path = Path(temp) / "scenario.jsonl"
            self.assertEqual(archive(path, [result], 1800), 6)
            self.assertEqual(archive(path, [result], 2100), 0)

class ReactionPathV1(unittest.TestCase):
    def test_complete_pre_post_path_and_no_missing_imputation(self):
        from types import SimpleNamespace
        from macro_scenarios import reaction_path
        anchor=1800
        bars={t:SimpleNamespace(close=100.+(t-anchor)/300 if t<=3600 else 106.-(t-3600)/300)
              for t in range(0,5401,300)}
        self.assertEqual(reaction_path(bars,anchor,5100)["status"],"AWAITING_CLOSE")
        result=reaction_path(bars,anchor,5400)
        self.assertEqual(result["pattern"],"REVERSAL")
        self.assertAlmostEqual(result["post_60m_pct"],0)
        del bars[300]
        self.assertEqual(reaction_path(bars,anchor,5400)["status"],"MISSING_EXACT_WINDOW")
