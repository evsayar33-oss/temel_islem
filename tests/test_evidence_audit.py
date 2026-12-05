import unittest

from event_controls import compare
from evidence_audit import audit
from forward import utc


class EvidenceAuditTests(unittest.TestCase):
    def observation(self, key, asset="BTC"):
        return {"kind": "observation", "id": key, "asset": asset, "anchor_end": 300,
                "observed_at": utc(330), "target_start": 600, "target_end": 900}

    def test_only_continuous_market_overdue_outcomes_request_recovery(self):
        now = 2200
        receipt = {"observed_at": utc(now - 30)}
        self.assertFalse(audit([self.observation("a", "OIL")], receipt, now)["recovery_due"])
        self.assertTrue(audit([self.observation("b")], receipt, now)["recovery_due"])
        self.assertTrue(audit([], None, now)["recovery_due"])

    def test_duplicate_and_early_outcome_prevent_recovery(self):
        row = self.observation("a")
        report = audit([row, row, {"kind": "outcome", "id": "a", "status": "GRADED",
                                  "target_end": 900, "observed_at": utc(850)}], None, 1000)
        self.assertEqual(len(report["errors"]), 2)
        self.assertFalse(report["recovery_due"])

    def test_event_comparison_uses_only_previously_completed_controls(self):
        originals, outcomes = {}, {}
        event = {"asset": "BTC", "interval": "5m", "instrument": ["P", "BTC"], "target_start": 86400 * 10,
                 "observed_at": utc(86400 * 10), "id": "event",
                 "event_window": {"class": "EVENT_WINDOW", "ids": ["release"]}}
        originals["event"] = event
        outcomes["event"] = {"status": "GRADED", "return_bps": -9, "observed_at": utc(86400 * 11)}
        for i in range(6):
            key = str(i)
            originals[key] = {**event, "event_window": {"class": "CONTROL_WINDOW", "ids": []}}
            outcomes[key] = {"status": "GRADED", "return_bps": 3 if i < 5 else 100,
                             "observed_at": utc(86400 * (9 if i < 5 else 12))}
        result = compare(originals, outcomes)["comparisons"][0]
        self.assertEqual(result["controls"], 5)
        self.assertEqual(result["excess_absolute_return_bps"], 6)
