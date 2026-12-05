from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from forward import read_recent, update, utc
from temel_islem import Bar


class ForwardTests(unittest.TestCase):
    def test_candidate_locks_and_grades_once_against_exact_future_bar(self):
        report = {"status": "CURRENT", "candle": {"end": utc(300), "return_bps": -5},
                  "source_status": {"spot": {"url": "https://example.org", "provider": "P", "symbol": "BTC"}},
                  "drivers": {"technical": {"status": "RANGE_BREAKOUT", "aligns_with_candle": True, "direction": 1}},
                  "preceding_flow_associations": {}, "candidate_drivers": [{"driver": "technical"}]}
        frames = {"5m": {"BTC": report}}
        key = ("5m", "BTC")
        target = Bar(900, 100, 103, 99, 102)
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            self.assertEqual(update(folder, frames, {}, 350)["new_observations"], 1)
            self.assertEqual(update(folder, frames, {}, 360)["new_observations"], 0)
            self.assertEqual(update(folder, {}, {key: (["P", "BTC"], {900: target})}, 899)["new_outcomes"], 0)
            self.assertEqual(update(folder, {}, {key: (["P", "OTHER"], {900: target})}, 900)["new_outcomes"], 0)
            result = update(folder, {}, {key: (["P", "BTC"], {900: target})}, 900)
            self.assertEqual(result["new_outcomes"], 1)
            self.assertEqual(result["recent_hypothesis_performance"][0]["hit_rate"], 1)
            self.assertEqual(result["recent_hypothesis_performance"][0]["persistence_hit_rate"], 0)
            self.assertEqual(update(folder, {}, {}, 930)["new_outcomes"], 0)
            entry, outcome = list(read_recent(folder, 930))
            self.assertEqual((entry["target_start"], entry["target_end"]), (600, 900))
            self.assertEqual(entry["id"], outcome["id"])
