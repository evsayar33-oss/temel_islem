from datetime import datetime, timezone
import unittest

from macro_expectations import prospective_lock, settle
from native_flow import native_window


class MacroExpectationTests(unittest.TestCase):
    def test_cpi_prior_disambiguates_provider_and_official_actual_settles(self):
        release = datetime.fromisoformat("2026-12-10T08:30:00-05:00")
        now = datetime(2026, 12, 8, tzinfo=timezone.utc)
        spec = {"kind": "US_CPI", "period": "2026-11", "stamp": release, "previous": .350285,
                "source": "https://bls.example"}
        def row(prior, future):
            return {"country": "United States", "eventName": "CPI", "gmt": "08:30",
                    "actual": "&nbsp;", "previous": prior, "consensus": future}
        inputs = [("https://nasdaq.example", {"data": {"rows": [row("0.4%", "-0.1%"), row("3.7%", "3.7%")]}})]
        lock = prospective_lock(spec, inputs, now)
        self.assertEqual(lock["expected"], -.1)
        actual = {"kind": "US_CPI", "period": "2026-11", "release_at": "2026-12-10T13:30:00+00:00",
                  "metrics": {"headline_sa_monthly_pct": .2}, "source": "https://bls.example",
                  "timing_basis": "BLS_EXPLICIT_EMBARGO_TIME"}
        self.assertEqual(settle(lock, actual)["difference"], .3)
        self.assertIsNone(settle(lock, {**actual, "metrics": {"headline_sa_monthly_pct_current_vintage": .2}}))
        self.assertIsNone(prospective_lock(spec, inputs, release))

    def test_ice_native_flow_fails_without_complete_side_or_independent_volume(self):
        item = {"root": "BRN", "symbol": "BRNH27", "venue": "ICE",
                "start": "2026-12-08T12:00:00+00:00", "end": "2026-12-08T12:05:00+00:00",
                "trade_source": "https://example.com/trades", "volume_source": "https://example.com/volume",
                "exchange_volume_contracts": 5,
                "executions": [{"id": "a", "at": "2026-12-08T12:03:00+00:00", "quantity": 3, "price": 72, "side": "B"},
                               {"id": "b", "at": "2026-12-08T12:04:00+00:00", "quantity": 2, "price": 72, "side": "N"}]}
        now = datetime.fromisoformat(item["end"]).timestamp()
        self.assertIsNone(native_window(item, now)["taker_imbalance"])
        item["executions"][1]["side"] = "A"
        self.assertEqual(native_window(item, now)["taker_imbalance"], .2)
        with self.assertRaisesRegex(ValueError, "volume"):
            native_window({**item, "exchange_volume_contracts": 6}, now)
