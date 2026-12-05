from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from drivers import validated_association
from fundamental import oil_inventory, us_macro_snapshot
from temel_islem import Bar, explain, read_events, utc


def bar(end, movement):
    close = 100 * math.exp(movement / 10_000)
    return Bar(end, 100, max(100, close), min(100, close), close)


class DriverTests(unittest.TestCase):
    def test_prior_validation_and_current_exclusion(self):
        factor = {300 * i: bar(300 * i, i % 7 - 3) for i in range(73)}
        asset = {end: bar(end, 2 * b.move + .5) for end, b in factor.items()}
        end = 300 * 70
        result = validated_association(asset, factor, end)
        self.assertEqual(result["status"], "PRIOR_ASSOCIATION_VALIDATED")
        self.assertAlmostEqual(result["beta"], 2)
        self.assertEqual(result["winning_folds"], 3)
        self.assertEqual(sum(f["holdout_samples"] for f in result["folds"]), result["holdout_samples"])
        asset[end] = bar(end, 100)
        asset[end + 300] = bar(end + 300, -100)
        changed = validated_association(asset, factor, end)
        self.assertEqual(changed["beta"], result["beta"])
        self.assertNotEqual(changed["residual_bps"], result["residual_bps"])

    def test_holdout_reversal_does_not_promote_factor(self):
        factor = {300 * i: bar(300 * i, i % 7 - 3) for i in range(91)}
        asset = {end: bar(end, b.move * (1 if end < 300 * 58 else -1)) for end, b in factor.items()}
        self.assertEqual(validated_association(asset, factor, 300 * 90)["status"], "HOLDOUT_NOT_VALIDATED")

    def test_release_uses_pre_release_expectation_and_actual_difference(self):
        end = 3600
        event = {"id": "test", "asset": "ALL", "category": "expectations", "direction": -1,
                 "title": "CPI", "source": "https://example.com/release",
                 "published_at": utc(end - 30), "first_seen_at": utc(end - 25),
                 "release": {"actual": .4, "expected": .2, "scale": .1, "unit": "percentage points",
                             "expected_at": utc(end - 100), "expectation_kind": "CONSENSUS",
                             "expectation_source": "https://example.com/poll"}}
        with TemporaryDirectory() as temp:
            path = Path(temp) / "events.json"
            path.write_text(json.dumps([event]))
            events = read_events(path)
            row = explain("BTC", {"spot": {end: bar(end, -10)}}, {}, end, events)
            surprise = row["drivers"]["expectations"]["surprises"][0]
            self.assertAlmostEqual(surprise["normalized_difference"], 2)
            self.assertTrue(surprise["observed_before_close"])
            event["release"]["expected_at"] = utc(end)
            path.write_text(json.dumps([event]))
            with self.assertRaisesRegex(ValueError, "before release"):
                read_events(path)

    def test_oil_inventory_baseline_excludes_current_release(self):
        first = datetime(2026, 1, 2, tzinfo=timezone.utc)
        rows = []
        for i in range(15):
            date = first + timedelta(weeks=i)
            level = 100 + i + (20 if i == 14 else 0)
            rows.append(f"<tr><td class='B6'>&nbsp;&nbsp;{date:%Y-%b}</td>"
                        f"<td class='B5'>{date:%m/%d}&nbsp;</td><td class='B3'>{level}&nbsp;</td></tr>")
        released = first + timedelta(weeks=14, days=4)
        raw = ("Weekly U.S. Ending Stocks excluding SPR of Crude Oil" + "".join(rows)
               + f"<td>Release Date: {released:%m/%d/%Y}</td>").encode()
        result = oil_inventory(raw, released)
        self.assertEqual(result["weekly_change_thousand_bbl"], 21)
        self.assertEqual(result["historical_median_change_thousand_bbl"], 1)
        self.assertEqual(result["publication_precision"], "DATE_ONLY")

    def test_macro_metrics_allow_different_latest_months_and_exclude_future(self):
        raw = (b"observation_date,CPIAUCSL,PAYEMS,UNRATE\n"
               b"2026-09-01,100,1500,4.2\n2026-10-01,101,1505,4.3\n"
               b"2026-11-01,,1501,4.1\n2027-01-01,110,1,1\n")
        result = us_macro_snapshot(raw, datetime(2026, 12, 5, tzinfo=timezone.utc))
        self.assertEqual(result["status"], "OBSERVED")
        self.assertEqual(result["metrics"]["cpi_monthly_pct"]["value"], 1)
        self.assertEqual(result["metrics"]["payroll_monthly_change"]["value"], -4)
        self.assertEqual(result["metrics"]["unemployment_rate"]["period"], "2026-11")
