import unittest

from official_releases import cpi_release, eia_release, fed_range
from traditional_flow import compare_proxy
from temel_islem import Bar


class OfficialReleaseTests(unittest.TestCase):
    def test_cpi_uses_explicit_embargo_and_signed_monthly_value(self):
        raw = b"""<pre>Transmission is embargoed until 8:30 a.m. (ET) Tuesday, November 10, 2026
        CONSUMER PRICE INDEX - OCTOBER 2026
        The Consumer Price Index for All Urban Consumers (CPI-U) decreased 0.4 percent
        on a seasonally adjusted basis in October</pre>"""
        row = cpi_release(raw)
        self.assertEqual(row["release_at"], "2026-11-10T13:30:00+00:00")
        self.assertEqual(row["metrics"]["headline_sa_monthly_pct"], -.4)

    def test_fomc_target_range_reads_fractional_bounds(self):
        row = b"<p>The Committee decided to lower the target range for the federal funds rate by 1/4 percentage point to 3-3/4 to 4 percent.</p>"
        self.assertEqual(fed_range(row), (3.75, 4))

    def test_eia_holiday_override_and_date_reconciliation(self):
        schedule = b"""10:30 a.m. eastern time on Wednesday with the following exceptions
        <th scope="row">November 6, 2026</th><td>November 12, 2026</td><td>Thursday</td><td>12:00 p.m.</td>"""
        inventory = {"period_end": "2026-11-06", "release_date": "2026-11-12", "source": "eia",
                     "stocks_thousand_bbl": 100, "weekly_change_thousand_bbl": 2,
                     "historical_median_change_thousand_bbl": 3,
                     "difference_from_historical_baseline_thousand_bbl": -1}
        self.assertEqual(eia_release(inventory, schedule)["release_at"], "2026-11-12T17:00:00+00:00")
        with self.assertRaisesRegex(ValueError, "disagree"):
            eia_release({**inventory, "release_date": "2026-11-11"}, schedule)

    def test_perpetual_proxy_never_labels_native_aggressor_observed(self):
        primary = Bar(300, 100, 102, 99, 101)
        other = Bar(300, 100, 103, 99, 102, 50, .2, 50)
        report = compare_proxy({300: primary}, {300: other}, {"symbol": "SPY_USDT"})
        self.assertEqual(report["status"], "OBSERVED_PROXY_FLOW")
        self.assertEqual(report["native_aggressor_status"], "UNAVAILABLE")
        self.assertEqual(report["taker_imbalance"], .2)
