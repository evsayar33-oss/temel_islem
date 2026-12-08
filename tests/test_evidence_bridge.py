from datetime import datetime, timezone
import json
import unittest

from evidence_bridge import export


class BridgeTests(unittest.TestCase):
    def test_pins_bytes_filters_assets_and_rejects_late_consensus(self):
        commit = "a" * 40
        now = datetime(2026, 12, 8, 10, tzinfo=timezone.utc)
        expectation = {"record": "EXPECTATION", "observed_at": "2026-12-08T09:00:00+00:00",
                       "release_at": "2026-12-09T19:00:00+00:00"}
        data = {
            "coverage/latest.json": {"observed_at": "2026-12-08T09:55:00+00:00",
                                     "cells": {"5m": {"BTC": {}, "SP500": {}}}},
            "consensus/official_macro.jsonl": [expectation, {**expectation, "observed_at": expectation["release_at"]}],
            "research_reviews/prospective/latest.json": {"trade_authorized": True},
        }

        def read(url):
            self.assertIn("/" + commit + "/", url)
            item = data.get(url.split(f"/{commit}/")[1])
            if item is None:
                raise OSError("missing source")
            if isinstance(item, list):
                return "\n".join(map(json.dumps, item)).encode()
            return json.dumps(item).encode()

        report = export(commit, "crypto", now, read)
        self.assertEqual(report["status"], "PARTIAL")
        self.assertFalse(report["trade_authorized"])
        self.assertEqual(report["evidence"]["coverage"]["cells"], {"5m": {"BTC": {}}})
        self.assertEqual(report["evidence"]["macro_expectations"], [expectation])
        self.assertNotIn("prospective", report["evidence"])
        self.assertEqual(len(report["sources"]["coverage"]["sha256"]), 64)

    def test_prospective_review_uses_official_date_schema(self):
        now = datetime(2026, 12, 8, 10, tzinfo=timezone.utc)
        review = {"as_of_utc": "2026-12-08", "research_only": True,
                  "direction_authorized": False, "paper_approved": False, "trade_authorized": False}
        report = export("a" * 40, "research", now, lambda _: json.dumps(review).encode())
        self.assertEqual(report["sources"]["prospective"]["status"], "OBSERVED")
        self.assertEqual(report["evidence"]["prospective"], review)
