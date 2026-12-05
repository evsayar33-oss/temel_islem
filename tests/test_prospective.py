"""Synthetic controlled fixtures only. No test fixture is persisted to production."""
from datetime import datetime, date, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import gzip
import json
import unittest

from evidence_storage import index_positives, write_gzip, compact
from prospective import (update, update_safely, audit_state, candidate_id, register, location,
                         read_checkpoint, checkpoint_path, build_checkpoint, POLICY, midnight,
                         load_window, GRACE, BLOCK)
from research_matrix import lock, VERSION, RULE_SPEC_SHA256
from test_research_upgrade import sample
from forward import utc

GROUP=["BTC","5m","P","BTC","spot_flow_20_continue"]

def seed(root,day):
    stamp=utc(midnight(day))
    result={"group":GROUP,"status":"POSITIVE_RESEARCH_CANDIDATE","n":60,"hit":.75,"net_bps":[20,18,15,10]}
    report={"as_of":stamp,"evidence_sha256":"a"*64,"version":VERSION,"groups":[result]}
    archive=root/"research_reviews"/f"{day}.json.gz"
    archive.parent.mkdir(parents=True,exist_ok=True)
    write_gzip(archive,json.dumps(report).encode())
    index_positives(root,report,str(archive.relative_to(root)))
    return candidate_id(VERSION,GROUP)

def evidence(day,i,*,actual=20,duplicate="",fingerprint=RULE_SPEC_SHA256):
    target=midnight(day)+3600+i*600
    key=f"{day}-{i}{duplicate}"
    mask=lock(sample(),primary="spot")
    mask["rule_spec_sha256"]=fingerprint
    row={"kind":"observation","id":key,"asset":"BTC","interval":"5m","instrument":["P","BTC"],
         "observed_at":utc(target-120 if not duplicate else target-60),
         "anchor_end":target-300,"target_start":target,"target_end":target+300,
         "anchor_return_bps":5 if i%2 else -5,"research":mask}
    outcome={"kind":"outcome","id":key,"observed_at":utc(target+301),"status":"GRADED",
             "target_end":target+300,"return_bps":actual}
    return row,outcome

def add_stage(root,start,stage,actual=20,days=10,missing=0):
    first=start+BLOCK*(stage-1)
    folder=root/"ledger";folder.mkdir(exist_ok=True)
    for offset in range(days):
        day=first+timedelta(days=offset)
        rows=[]
        for i in range(6):
            row,result=evidence(day,i,actual=actual)
            rows.append(row)
            if i>=missing:
                rows.append(result)
        path=folder/f"{day}.jsonl"
        path.write_text("".join(json.dumps(r)+"\n" for r in rows))

def state(root,key):
    return json.loads((location(root)/"latest.json").read_text())["candidates"][key]

class ProspectiveTests(unittest.TestCase):
    def test_lock_never_backdates_and_keeps_original_discovery(self):
        with TemporaryDirectory() as d:
            root=Path(d);discovery=date(2026,1,1);actual=discovery+timedelta(days=4)
            key=seed(root,discovery)
            self.assertEqual(update(root,midnight(actual))["registered"],1)
            path=location(root)/"locks"/f"{key}.json"
            receipt=json.loads(path.read_text())
            self.assertEqual(receipt["start_utc"],(actual+timedelta(days=1)).isoformat())
            self.assertEqual(receipt["discovered_at"],utc(midnight(discovery)))
            self.assertEqual(receipt["rule_spec_sha256"],RULE_SPEC_SHA256)
            raw=path.read_bytes()
            update(root,midnight(actual+timedelta(days=1)))
            self.assertEqual(path.read_bytes(),raw)

    def test_three_separate_blocks_and_future_weakening_recovery(self):
        with TemporaryDirectory() as d:
            root=Path(d);day=date(2026,1,1);start=day+timedelta(days=1);key=seed(root,day)
            update(root,midnight(day))
            stages=("FORWARD_30_SUPPORTED","FORWARD_60_STABLE_CANDIDATE",
                    "REPEATED_FORWARD_EDGE_RESEARCH_ONLY","EDGE_WEAKENED",
                    "INSUFFICIENT_FORWARD_DATA","FORWARD_30_SUPPORTED",
                    "FORWARD_60_STABLE_CANDIDATE","REPEATED_FORWARD_EDGE_RESEARCH_ONLY")
            first_repeat=None
            for n,expected in enumerate(stages,1):
                add_stage(root,start,n,actual=-20 if n==4 else 20,missing=3 if n==5 else 0)
                end=start+BLOCK*n
                # Outcomes have a fixed 8-day maturity grace. Not yet a sealed result.
                update(root,midnight(end))
                self.assertEqual(state(root,key)["last_stage"],n-1)
                now=midnight(end+GRACE)
                compact(root,now)
                result=update(root,now)
                self.assertEqual(result["statuses"],{expected:1})
                current=state(root,key)
                self.assertEqual(current["last_stage"],n)
                checkpoint=read_checkpoint(checkpoint_path(location(root),end))
                data=checkpoint["results"][key]
                self.assertEqual(data["graded"],30 if n==5 else 60)
                self.assertFalse(checkpoint["trade_authorized"])
                if n==3:
                    first_repeat=current["first_repeated"]
                if n>3:
                    self.assertEqual(current["first_repeated"],first_repeat)
                    self.assertTrue(current["ever_repeated"])
                audit=audit_state(root,now,deep=True)
                self.assertEqual(audit["errors"],[],audit)
                self.assertTrue(audit["deep_replayed"])
            self.assertEqual(len(list((location(root)/"checkpoints").glob("*.json.gz"))),8)

    def test_excludes_discovery_wrong_rule_duplicate_targets_and_late_outcome(self):
        with TemporaryDirectory() as d:
            root=Path(d);day=date(2026,1,1);key=seed(root,day);start=day+timedelta(days=1)
            locks=register(root,midnight(day))
            end=start+BLOCK;settled=end+GRACE
            before,prior=evidence(day,0)
            first,_=evidence(start,1)
            later,good=evidence(start,1,duplicate="-late")
            changed,changed_result=evidence(start,2,fingerprint="b"*64)
            late,late_result=evidence(start,3)
            late_result["observed_at"]=utc(midnight(settled))
            current,valid=evidence(start,4)
            originals={r["id"]:r for r in (before,first,later,changed,late,current)}
            outcomes={r["id"]:r for r in (prior,good,changed_result,late_result,valid)}
            checkpoint=build_checkpoint(locks,originals,outcomes,end,midnight(settled))
            result=checkpoint["results"][key]
            self.assertEqual(result["eligible"],3)
            self.assertEqual(result["graded"],1)
            self.assertEqual(result["missing"],2)
            self.assertEqual(result["status"],"INSUFFICIENT_DATA")
            self.assertEqual(result["opportunity_days"],1)

    def test_daily_preview_warns_without_early_finalization(self):
        with TemporaryDirectory() as d:
            root=Path(d);day=date(2026,1,1);key=seed(root,day);start=day+timedelta(days=1)
            update(root,midnight(day))
            add_stage(root,start,1,actual=-20,days=5)
            today=start+timedelta(days=6)
            records=load_window(root,start,today)
            result=update(root,midnight(today),records)
            self.assertEqual(result["statuses"],{"COLLECTING_FIRST_30D":1})
            self.assertEqual(result["early_watches"],{"EARLY_WEAKNESS_WATCH":1})
            self.assertEqual(state(root,key)["last_stage"],0)
            self.assertEqual(audit_state(root,midnight(today))["errors"],[])

    def test_independent_integrity_detects_modified_checkpoint(self):
        with TemporaryDirectory() as d:
            root=Path(d);day=date(2026,1,1);key=seed(root,day);start=day+timedelta(days=1)
            update(root,midnight(day));add_stage(root,start,1)
            end=start+BLOCK;now=midnight(end+GRACE)
            update(root,now)
            path=checkpoint_path(location(root),end)
            row=json.loads(gzip.decompress(path.read_bytes()))
            row["results"][key]["graded"]=500
            path.write_bytes(gzip.compress(json.dumps(row).encode()))
            self.assertEqual(audit_state(root,now)["status"],"INTEGRITY_ERROR")

    def test_bounded_recovery_and_cached_daily_state(self):
        with TemporaryDirectory() as d:
            root=Path(d);day=date(2026,1,1);key=seed(root,day);start=day+timedelta(days=1)
            update(root,midnight(day))
            now=midnight(start+BLOCK*5+GRACE)
            first=update(root,now)
            self.assertEqual(state(root,key)["last_stage"],2)
            self.assertGreater(first["backlog_due"],0)
            update(root,now+300);self.assertEqual(state(root,key)["last_stage"],4)
            last=update(root,now+600)
            self.assertEqual(state(root,key)["last_stage"],5)
            self.assertEqual(last["backlog_due"],0)
            self.assertEqual(last,update(root,now+900))
            paths=list((location(root)/"checkpoints").glob("*.json.gz"))
            raw={p:p.read_bytes() for p in paths}
            # Lost latest cache is rebuilt from immutable receipts, not from invented history.
            (location(root)/"latest.json").unlink()
            update(root,now+1200)
            self.assertEqual(state(root,key)["last_stage"],5)
            self.assertEqual({p:p.read_bytes() for p in paths},raw)

    def test_failure_is_visible_and_native_writer_can_continue(self):
        with TemporaryDirectory() as d:
            root=Path(d);day=date(2026,1,1);key=seed(root,day)
            (root/"research_reviews"/f"{day}.json.gz").write_bytes(b"corrupt")
            result=update_safely(root,midnight(day))
            self.assertEqual(result["status"],"INTEGRITY_ERROR")
            self.assertEqual(audit_state(root,midnight(day))["status"],"INTEGRITY_ERROR")
            self.assertEqual(result["trade_authorized"],False)

if __name__=="__main__":unittest.main()
