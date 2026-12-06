import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from evidence_storage import compact, verify_sampled_archives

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

    def test_rotating_archive_sample_is_bounded_and_exposes_old_corruption(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            folder = root / "ledger"
            folder.mkdir()
            start = datetime(2026, 1, 1, tzinfo=timezone.utc)
            now = int((start + timedelta(days=40)).timestamp())
            for i in range(10):
                p = folder / f"{(start + timedelta(days=i)).date()}.jsonl"
                p.write_text('{"id":"preserved"}\n')
            compact(root, now)
            report = verify_sampled_archives(root, now)
            lane = report["lanes"]["ledger"]
            self.assertEqual(lane["eligible"], 10)
            self.assertEqual(len(lane["verified"]), 3)
            self.assertFalse(report["exhaustive"])
            self.assertEqual(report, verify_sampled_archives(root, now))
            self.assertGreater(len({tuple(verify_sampled_archives(root, now + i * 86400)
                                           ["lanes"]["ledger"]["verified"]) for i in range(10)}), 1)
            oldest = sorted(folder.glob("*.jsonl.gz"))[0]
            oldest.with_suffix(".gz.sha256").write_text("wrong")
            with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                verify_sampled_archives(root, now)

    def test_orphan_archive_checksum_is_not_reported_as_healthy(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            folder = root / "coverage"
            folder.mkdir()
            (folder / "2026-01-01.jsonl.gz.sha256").write_text("orphaned")
            with self.assertRaisesRegex(ValueError, "orphaned"):
                verify_sampled_archives(root, 1770000000)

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
