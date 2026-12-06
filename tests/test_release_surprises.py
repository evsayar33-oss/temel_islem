from datetime import datetime, timezone
import unittest

from release_surprises import official_dates, provider_lock, reconcile


HTML = b"""Schedule of Releases for the Employment Situation
<tr class="release-list-even-row">
<td>November 2026</td><td>Dec. 04, 2026</td><td>08:30 AM</td>
</tr>"""


class ReleaseSurpriseTests(unittest.TestCase):
    def setUp(self):
        self.schedule = official_dates(HTML)
        self.release = self.schedule["2026-11"]
        self.before = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)
        self.now = datetime(2026, 12, 4, 14, tzinfo=timezone.utc)
        self.row = {"country": "United States", "eventName": "Nonfarm Payrolls", "gmt": "08:30",
                    "actual": "&nbsp;", "consensus": "92K"}

    def documents(self, *rows):
        return [("https://example.test/adjacent", {"data": {"rows": rows}})]

    def test_schedule_sets_utc_and_late_expectations_fail_closed(self):
        locks = provider_lock(self.documents(self.row), "2026-11", self.release, self.before)
        self.assertEqual(len(locks), 1)
        self.assertEqual(locks[0]["release_at"], "2026-12-04T13:30:00+00:00")
        self.assertFalse(provider_lock(self.documents(self.row, self.row), "2026-11", self.release, self.before))
        self.assertFalse(provider_lock(self.documents(self.row), "2026-11", self.release, self.now))
        self.assertFalse(provider_lock(self.documents({**self.row, "actual": "-6K"}),
                                       "2026-11", self.release, self.before))

    def test_official_series_period_and_first_observed_actual(self):
        locks = provider_lock(self.documents(self.row), "2026-11", self.release, self.before)
        row = {"indicator_id": "nonfarm_change_k", "period": "2026-11", "source_series": "CES0000000001",
               "unit": "THOUSANDS", "first_seen_utc": "2026-12-04T13:50:00+00:00",
               "value_first_observed": -6, "value_latest_observed": 10}
        result = reconcile(locks, [row], self.schedule, self.now)
        self.assertEqual((result[0]["actual"], result[0]["difference"]), (-6, -98))
        self.assertFalse(reconcile(locks, [{**row, "unit": "PERCENT"}], self.schedule, self.now))
        self.assertFalse(reconcile(locks, [row], {"2026-11": self.now}, self.now))

    def test_persisted_locks_are_revalidated_independently_at_settlement(self):
        locks = provider_lock(self.documents(self.row), "2026-11", self.release, self.before)
        row = {"indicator_id": "nonfarm_change_k", "period": "2026-11", "source_series": "CES0000000001",
               "unit": "THOUSANDS", "first_seen_utc": "2026-12-04T13:50:00+00:00",
               "value_first_observed": -6}
        invalid = [{**locks[0], "observed_at": "2026-12-04T13:30:00+00:00"},
                   {**locks[0], "observed_at": "2026-12-04T10:00:00"},
                   {**locks[0], "expected": float("inf")}, {**locks[0], "expected": True},
                   {"indicator": "bad"}]
        result = reconcile(invalid + locks, [{}, row], self.schedule, self.now)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["difference"], -98)
        self.assertFalse(reconcile(locks, [row, row], self.schedule, self.now))
        self.assertFalse(reconcile(locks, [{**row, "value_first_observed": True}], self.schedule, self.now))

    def test_nonfinite_or_naive_consensus_never_becomes_a_lock(self):
        self.assertFalse(provider_lock(self.documents({**self.row, "consensus": "9"*400 + "K"}),
                                       "2026-11", self.release, self.before))
        self.assertFalse(provider_lock(self.documents(self.row), "2026-11", self.release,
                                       self.before.replace(tzinfo=None)))
