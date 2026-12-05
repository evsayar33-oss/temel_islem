from datetime import date, datetime, timezone
import unittest

from consensus import forecasts


class ConsensusTests(unittest.TestCase):
    def test_only_unique_unreleased_records_with_numeric_expectations(self):
        def row(name, value, actual="&nbsp;"):
            return {"country": "United States", "eventName": name, "consensus": value,
                    "actual": actual, "gmt": "08:30"}

        records = forecasts({"data": {"rows": [
            row("Trade Balance", "-119.40B"), row("CPI", "2.5%", "2.4%"),
            row("Nonfarm Payrolls", "200K"), row("Nonfarm Payrolls", "210K"),
            row("Unemployment Rate", ""),
        ]}}, date(2026, 12, 9), datetime(2026, 12, 5, tzinfo=timezone.utc))
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["consensus_display_value"], "-119.40B")
        self.assertEqual(records[0]["status"], "UNMATCHED_CONSENSUS_PREVIEW")
        self.assertNotIn("release_at", records[0])
