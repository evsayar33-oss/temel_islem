from datetime import datetime, timezone, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import gzip
import unittest

from evidence_storage import compact, read_day, capacity, daily_report, index_positives, evidence_digest, review_records, REVIEW_DAYS
from research_context import remember_events, fundamental_ref, refresh_usd
from research_matrix import lock, validate, RULES, performance
from forward import update, read_recent, utc
from evidence_audit import audit
from temel_islem import Bar
from usd_regime_reference import reference, digest, AUDIT, GCR, ROOT, SUBDIR, COMMITS, AXES

def sample():
    return {"status":"CURRENT","candle":{"end":utc(300),"return_bps":5},
        "source_status":{"spot":{"url":"https://example.org","provider":"P","symbol":"BTC"}},"drivers":{
        "technical":{"status":"RANGE_BREAKOUT","direction":1,"aligns_with_candle":True,"median_abs_move_bps":2},
        "spot":{"taker_imbalance":.32,"volume_vs_prior_20_median":2},
        "futures":{"taker_imbalance":-.15}},
        "cross_market_associations":{"dollar_index":{"status":"PRIOR_ASSOCIATION_VALIDATED","estimated_component_bps":-3,
          "beta":-.5,"factor_value":6,"holdout_improvement":.12,"training_samples":80,"winning_folds":3}},
        "preceding_flow_associations":{}, "candidate_drivers":[]}

class UpgradeTests(unittest.TestCase):
    def test_matrix_explicit_reverse_and_unavailable(self):
        r=lock(sample(),primary="spot")
        self.assertTrue(validate(r))
        self.assertTrue(r["l"] & 1<<RULES.index("spot_flow_20_continue"))
        self.assertTrue(r["s"] & 1<<RULES.index("spot_flow_20_reverse"))
        self.assertFalse((r["l"]|r["s"]) & 1<<RULES.index("spot_flow_35_continue"))
        self.assertTrue(r["s"] & 1<<RULES.index("futures_flow_10_continue"))
        self.assertTrue(r["l"] & 1<<RULES.index("volume_confirm"))
        r["l"] ^= 1
        self.assertFalse(validate(r))

    def test_forward_matrix_dedup_and_audit(self):
        with TemporaryDirectory() as d:
            root=Path(d)
            folder=root/"ledger"
            frame={"5m":{"BTC":sample()}}
            self.assertEqual(update(folder,frame,{},350,research_context={})["new_observations"],1)
            self.assertEqual(update(folder,frame,{},360,research_context={})["new_observations"],0)
            bars={("5m","BTC"):(["P","BTC"],{900:Bar(900,100,103,99,102)})}
            self.assertEqual(update(folder,{},bars,900,research_context={})["new_outcomes"],1)
            rows=list(read_recent(folder,900))
            self.assertTrue(validate(rows[0]["research"]))
            self.assertEqual(audit(rows,None,900,state=root)["errors"],[])
            result=performance({rows[0]["id"]:rows[0]},{rows[1]["id"]:rows[1]})
            self.assertTrue(result["groups"])
            self.assertTrue(all(x["graded_observations"]==1 and x["active_among_graded_fraction"]==1 for x in result["groups"]))
            self.assertTrue(all(x["status"]=="INSUFFICIENT" for x in result["groups"]))
            self.assertFalse(result["trade_authorized"])
            rows[0]["research"]["l"]^=1
            self.assertTrue(audit(rows,None,900,state=root)["errors"])

    def test_first_seen_revision_is_not_rewritten(self):
        with TemporaryDirectory() as d:
            root=Path(d)
            raw={"id":"a","source":"https://example.org","title":"A","published_at":utc(100),"first_seen_at":utc(150)}
            a=remember_events(root,[raw])[0]
            b=remember_events(root,[{**raw,"first_seen_at":utc(200)}])[0]
            c=remember_events(root,[{**raw,"title":"B","first_seen_at":utc(220)}])[0]
            self.assertEqual(a,b);self.assertEqual(c["first_seen_at"],utc(220))
            self.assertNotEqual(a["evidence_sha256"],c["evidence_sha256"])
            self.assertEqual(len(list(root.rglob("*.json"))),2)

    def test_fundamental_value_dedup_not_poll_time(self):
        with TemporaryDirectory() as d:
            t=datetime(2026,1,1,tzinfo=timezone.utc);root=Path(d)
            data={"a":{"status":"OBSERVED_UPSTREAM_SNAPSHOT","first_seen_at":t.isoformat(),"upstream_generated_at":t.isoformat(),"value":2}}
            k=fundamental_ref(root,data,t)
            data["a"]["upstream_generated_at"]=(t+timedelta(hours=1)).isoformat()
            self.assertEqual(k,fundamental_ref(root,data,t+timedelta(hours=1)))
            data["a"]["value"]=3
            self.assertNotEqual(k,fundamental_ref(root,data,t+timedelta(hours=1)))

    def test_unverified_macro_is_not_used_and_cached(self):
        with TemporaryDirectory() as d:
            root=Path(d);now=datetime(2026,1,1,tzinfo=timezone.utc);calls=[]
            def fetch(repo, stamp):
                calls.append(stamp)
                return {"status":"WAITING_MATCHED_INDEPENDENT_AUDIT","trade_authorized":False}
            a=refresh_usd(root,now,fetch,lambda:now)
            b=refresh_usd(root,now+timedelta(hours=1),fetch,lambda:now+timedelta(hours=1))
            self.assertEqual(a,b);self.assertEqual(len(calls),1)
            self.assertIsNone(a["receipt_sha256"])
            self.assertFalse((root/"receipts").exists())

    def test_verified_macro_receipt_pinned_once(self):
        with TemporaryDirectory() as d:
            root=Path(d);now=datetime(2026,1,1,tzinfo=timezone.utc)
            row={"status":"VERIFIED_RESEARCH_ONLY","source_event_sha256":"a","source_summary_sha256":"b","audit_sha256":"c",
                "observed_at":now.isoformat(),"audit_checked_at":now.isoformat(),"context":{}}
            a=refresh_usd(root,now,lambda *_:row,lambda:now)
            b=refresh_usd(root,now+timedelta(hours=6),lambda *_:row,lambda:now+timedelta(hours=6))
            self.assertEqual(a["receipt_sha256"],b["receipt_sha256"])
            self.assertEqual(len(list((root/"receipts").glob("*.json"))),1)
            self.assertEqual(a["imported_at"],b["imported_at"])
            expired=refresh_usd(root,now+timedelta(days=4),lambda *_:row,lambda:now+timedelta(days=4))
            self.assertEqual(expired["status"],"STALE_OR_FUTURE")

    def test_lossless_compaction_and_hot_window(self):
        with TemporaryDirectory() as d:
            root=Path(d);folder=root/"ledger";folder.mkdir()
            old=folder/"2025-12-20.jsonl"; raw=b'{"id":"positive"}\n{"id":"negative"}\n'
            old.write_bytes(raw)
            hot=folder/"2026-01-01.jsonl"; hot.write_bytes(raw)
            t=int(datetime(2026,1,1,tzinfo=timezone.utc).timestamp())
            moved=compact(root,t)
            self.assertEqual(len(moved),1);self.assertFalse(old.exists())
            self.assertEqual(gzip.decompress(old.with_suffix(".jsonl.gz").read_bytes()),raw)
            self.assertEqual(read_day(old),raw.decode().splitlines())
            self.assertTrue(hot.exists());self.assertEqual(compact(root,t),[])
            old.with_suffix(".jsonl.gz.sha256").write_text("wrong")
            with self.assertRaises(ValueError):read_day(old)

    def test_conflicting_archive_never_overwrites_or_purges(self):
        with TemporaryDirectory() as d:
            root=Path(d);folder=root/"coverage";folder.mkdir()
            p=folder/"2025-12-20.jsonl";p.write_bytes(b"new")
            gz=p.with_suffix(".jsonl.gz");gz.write_bytes(gzip.compress(b"old"))
            t=int(datetime(2026,1,1,tzinfo=timezone.utc).timestamp())
            with self.assertRaises(ValueError):compact(root,t)
            self.assertEqual(p.read_bytes(),b"new")
            self.assertEqual(gzip.decompress(gz.read_bytes()),b"old")

    def test_capacity_labels_not_quota(self):
        t=int(datetime(2026,1,5,tzinfo=timezone.utc).timestamp())
        result=capacity({"ledger/2026-01-01.jsonl":20*1024**2,"coverage/2026-01-02.jsonl":20*1024**2,
                         "ledger/2026-01-03.jsonl":20*1024**2,"ledger/older":900*1024**2},t)
        self.assertEqual(result["status"],"CAPACITY_WARNING")
        self.assertIn("not a GitHub quota",result["policy"])

    def test_negative_learning_pointer_is_first_seen_and_not_a_veto(self):
        from evidence_storage import index_negatives
        with TemporaryDirectory() as d:
            root=Path(d)
            group={"status":"NEGATIVE_AT_5BPS","group":["BTC","5m","P","BTC","spot_flow_20_continue"],
                   "n":60,"hit":.2,"net_bps":[-3,-5,-8,-13]}
            report={"version":1,"as_of":utc(900),"evidence_sha256":"abc","groups":[group,{**group,"status":"INSUFFICIENT"}]}
            index_negatives(root,report,"research_reviews/first.json.gz")
            files=list((root/"research_reviews"/"negative_index").glob("*.json"))
            self.assertEqual(len(files),1)
            raw=files[0].read_bytes()
            index_negatives(root,{**report,"as_of":utc(1000)},"research_reviews/second.json.gz")
            self.assertEqual(files[0].read_bytes(),raw)
            row=json.loads(raw)
            self.assertFalse(row["trade_authorized"])
            self.assertFalse(row["automatic_rejection"])
            self.assertTrue(row["independent_retest_required"])
            self.assertFalse((root/"research_reviews"/"positive_index").exists())

    def test_positive_index_keeps_first_and_never_promotes_negative(self):
        with TemporaryDirectory() as d:
            root=Path(d)
            group={"status":"POSITIVE_RESEARCH_CANDIDATE","group":["BTC","5m","P","BTC","spot_flow_20_continue"],
                   "n":60,"hit":.7,"net_bps":[9,7,4,-1]}
            report={"version":1,"as_of":utc(900),"evidence_sha256":"abc","groups":[group,{**group,"status":"NEGATIVE_AT_5BPS"}]}
            index_positives(root,report,"research_reviews/first.json.gz")
            files=list((root/"research_reviews"/"positive_index").glob("*.json"))
            self.assertEqual(len(files),1)
            original=files[0].read_bytes()
            index_positives(root,{**report,"as_of":utc(1000)},"research_reviews/second.json.gz")
            self.assertEqual(files[0].read_bytes(),original)
            self.assertFalse(json.loads(original)["trade_authorized"])

    def test_long_interval_review_uses_cold_evidence_without_lowering_threshold(self):
        from datetime import date
        from hashlib import sha256
        with TemporaryDirectory() as d:
            root=Path(d); folder=root/"ledger";folder.mkdir()
            today=datetime(2026,1,25,tzinfo=timezone.utc)
            now=int(today.timestamp())
            recent, outcomes={},{}
            # 15 prior completed days at four eligible 4h samples each.
            for offset in range(15,0,-1):
                day=today-timedelta(days=offset)
                records=[]
                for i in range(4):
                    start=int(day.timestamp())+i*14400+60
                    key=f"{offset}-{i}"
                    entry={"kind":"observation","id":key,"asset":"BTC","interval":"240m","instrument":["P","BTC"],
                           "observed_at":utc(start),"anchor_return_bps":5 if i%2 else -5,
                           "research":lock(sample(),primary="spot")}
                    result={"kind":"outcome","id":key,"observed_at":utc(start+14400),"status":"GRADED","return_bps":30}
                    if offset>=11:
                        records.extend([entry,result])
                    else:
                        recent[key]=entry;outcomes[key]=result
                if records:
                    (folder/f"{day.date()}.jsonl").write_text("".join(json.dumps(r)+"\n" for r in records))
            # The old 10-day review has at most 40 samples. New review reaches 60.
            compact(root,now)
            self.assertEqual(len(recent),40)
            prior,resolved=review_records(root,today.date(),recent,outcomes)
            self.assertEqual((len(prior),len(resolved)),(60,60))
            expected=sha256(json.dumps([sorted(prior.items()),sorted(resolved.items())],
                           sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()
            self.assertEqual(evidence_digest(prior,resolved),expected)
            review=daily_report(root,now,recent,outcomes)
            self.assertEqual(review["evidence_window_days"],REVIEW_DAYS)
            data=json.loads(gzip.decompress((root/review["archive"]).read_bytes()))
            group=next(g for g in data["groups"] if g["group"][-1]=="spot_flow_20_continue")
            self.assertEqual([b["n"] for b in group["blocks"]],[20,20,20])
            self.assertEqual(group["status"],"POSITIVE_RESEARCH_CANDIDATE")
            self.assertEqual(daily_report(root,now+300,{},{}),review)

    def test_daily_review_immutable(self):
        with TemporaryDirectory() as d:
            root=Path(d)
            a=daily_report(root,900,{},{});b=daily_report(root,930,{}, {})
            self.assertEqual(a,b);self.assertTrue((root/a["archive"]).is_file())

    def test_last_audited_source_used_when_latest_advanced(self):
        now=datetime(2026,1,1,12,tzinfo=timezone.utc)
        common={"research_only":True,"paper_approved":False,"trade_authorized":False}
        def signed(row):
            return {**row,"sha256":digest(row)}
        event=signed({**common,"schema":"GCR.usd-regime.v2","observed_at":now.isoformat(),
                      "features":{},"event_keys":{},"market_values":{},"source_errors":{},"sources":{},
                      "regimes":{axis:{"available":{},"missing":[]} for axis in AXES["temel_islem"]},
                      "status":"PARTIAL","missing_features":["auction_bid_to_cover"]})
        summary=signed({**common,"schema":"GCR.usd-regime.v2","latest_event_sha256":event["sha256"]})
        audited=signed({**common,"schema":"QS.usd-regime-audit.v2","status":"VERIFIED_RESEARCH_ONLY",
                        "checked_at":now.isoformat(),"source_event_sha256":event["sha256"],
                        "source_summary_sha256":summary["sha256"]})
        sha="a"*40
        previous=ROOT+sha+"/"+SUBDIR
        def reader(url):
            if url==AUDIT:return audited
            if url==GCR+"latest.json":return {}
            if url==GCR+"summary.json":return {}
            if url.startswith(COMMITS):return [{"sha":sha}]
            if url==previous+"latest.json":return event
            if url==previous+"summary.json":return summary
            if url.startswith(GCR+"events/"):return event
            raise AssertionError(url)
        result=reference("temel_islem",now,reader)
        self.assertEqual(result["status"],"VERIFIED_RESEARCH_ONLY")
        self.assertEqual(result["source_status"],"PARTIAL")
        self.assertEqual(result["source_event_sha256"],event["sha256"])

    def test_absence_never_becomes_a_direction(self):
        result=reference("temel_islem",datetime.now(timezone.utc),lambda _: {})
        self.assertEqual(result["status"],"UNVERIFIED_OR_MISSING")
        self.assertFalse(result["direction_authorized"])

if __name__=="__main__":unittest.main()
