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

    def test_recovery_requires_original_graded_candle(self):
        from forward import exit_replay
        r={"id":"x","asset":"BTC","interval":"5m","instrument":["P","BTC"],"observed_at":utc(350),
           "target_start":600,"target_end":900,"research":{"l":1,"s":0}}
        bars={("5m","BTC"):(["P","BTC"],{600+(i+1)*300:Bar(600+(i+1)*300,100,103,97,99 if i==0 else 102) for i in range(11)})}
        target=bars[("5m","BTC")][1][900]
        old={"x":{"status":"GRADED","return_bps":round(target.move,6)}}
        result=exit_replay({"x":r},bars,5000,old)["strategy_recovery"]
        self.assertEqual(result["original_graded_matches"],1)
        self.assertTrue(result["original_direction_nonpositive"])
        old["x"]["return_bps"]=123.
        result=exit_replay({"x":r},bars,5000,old)["strategy_recovery"]
        self.assertEqual(result["missing_or_revised_originals"],1)
        self.assertFalse(result["original_direction_nonpositive"])
