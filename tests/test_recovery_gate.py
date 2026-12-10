import unittest
from datetime import datetime, timezone
from recovery_gate import ACTIVE, recovery_allowed


class RecoveryGateTests(unittest.TestCase):
    def setUp(self):
        self.report = {'recovery_due': True, 'errors': []}
        self.counts = dict.fromkeys(ACTIVE, 0)
        self.now = 1800000000

    def allowed(self, report=None, counts=None, manual=None, remote='a'):
        return recovery_allowed(self.report if report is None else report,
                                self.counts if counts is None else counts,
                                [] if manual is None else manual, self.now, 'a', remote)

    def test_only_due_clean_unchanged_receipt(self):
        self.assertTrue(self.allowed())
        self.assertFalse(self.allowed(report={'recovery_due': False, 'errors': []}))
        self.assertFalse(self.allowed(report={'recovery_due': True, 'errors': ['integrity']}))
        self.assertFalse(self.allowed(remote='new'))

    def test_all_active_states_and_missing_counts_block(self):
        for state in ACTIVE:
            self.assertFalse(self.allowed(counts={**self.counts, state: 1}))
        self.assertFalse(self.allowed(counts={}))
        self.assertFalse(self.allowed(counts={**self.counts, 'queued': False}))

    def test_cooldown_and_bad_timestamp(self):
        def row(seconds):
            return [{'created_at': datetime.fromtimestamp(self.now - seconds, timezone.utc).isoformat()}]
        self.assertTrue(self.allowed(manual=row(3600)))
        self.assertFalse(self.allowed(manual=row(3599)))
        self.assertFalse(self.allowed(manual=row(-1)))
        self.assertFalse(self.allowed(manual=[{'created_at': 'invalid'}]))
        self.assertFalse(self.allowed(manual=[{}]))


if __name__ == '__main__':
    unittest.main()
