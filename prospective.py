"""Frozen, post-discovery research-only 30-day blocks.

No new market downloads, target records, executions or retrospective admissions.
Existing exact-bar observations and outcomes are the only evidence. Blocks are
disjoint and finalized after the original outcome recovery grace.
"""
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from math import comb, isfinite
import gzip
import hashlib
import json
import re
from pathlib import Path

from research_context import atomic, canonical
from research_matrix import RULES, VERSION, RULE_SPEC_SHA256, validate, sign
from evidence_storage import read_day, write_gzip

SCHEMA = "temel-islem.prospective.v1"
PERMISSIONS = {"research_only":True,"trade_authorized":False,"paper_approved":False,"direction_authorized":False}
POLICY = {"block_days":30,"settlement_grace_days":8,"min_graded":60,"min_graded_days":10,
          "min_grade_coverage":.90,"primary_cost_bps":5,"costs_bps":[0,2,5,10],
          "min_robust_day_share":.60,"preview_min_graded":20,"preview_min_days":5,"comparison":"both_persistence_and_reversal",
          "family_sign_diagnostic_budget":7280,"no_reoptimization":True}
BLOCK = timedelta(days=POLICY["block_days"])
GRACE = timedelta(days=POLICY["settlement_grace_days"])
MAX_BATCHES = 2
HEX = re.compile(r"[0-9a-f]{64}")
REVIEW = re.compile(r"research_reviews/\d{4}-\d{2}-\d{2}\.json\.gz")

def sha(row):
    return hashlib.sha256(canonical(row).encode()).hexdigest()

def signed(row):
    return {**row,"sha256":sha(row)}

def checked(row):
    if row.get("schema")!=SCHEMA or row.get("sha256")!=sha({k:v for k,v in row.items() if k!="sha256"}):
        raise ValueError("prospective receipt checksum mismatch")
    if any(row.get(k) is not v for k,v in PERMISSIONS.items()):
        raise ValueError("prospective permission violation")
    return row

def time_of(value):
    t=datetime.fromisoformat(value)
    if t.utcoffset()!=timedelta(0):
        raise ValueError("non-UTC prospective timestamp")
    return t

def midnight(day):
    return int(datetime.combine(day,datetime.min.time(),timezone.utc).timestamp())

def today_of(now):
    return datetime.fromtimestamp(now,timezone.utc).date()

def candidate_id(version,group):
    # Existing immutable first-positive index key.
    return hashlib.sha256(json.dumps([version,group],separators=(",",":")).encode()).hexdigest()

def location(root):
    return root/"research_reviews"/"prospective"

def read_json(path):
    return json.loads(path.read_text())

def read_checkpoint(path):
    return checked(json.loads(gzip.decompress(path.read_bytes())))

def validate_index(root, key, index, *, deep=False, archive_cache=None):
    if (not HEX.fullmatch(key) or candidate_id(index["version"],index["group"])!=key
            or index["status"]!="POSITIVE_RESEARCH_CANDIDATE"
            or index.get("research_only") is not True or index.get("trade_authorized") is not False
            or index.get("paper_approved") is not False or not REVIEW.fullmatch(index["first_review"])
            or not HEX.fullmatch(index["evidence_sha256"])):
        raise ValueError("invalid first-positive index")
    if deep:
        cache=archive_cache if archive_cache is not None else {}
        path=index["first_review"]
        if path not in cache:
            cache[path]=json.loads(gzip.decompress((root/path).read_bytes()))
        report=cache[path]
        matching=[r for r in report["groups"] if r["group"]==index["group"]]
        if (len(matching)!=1 or matching[0]["status"]!=index["status"] or report["version"]!=index["version"]
                or report["as_of"]!=index["as_of"] or report["evidence_sha256"]!=index["evidence_sha256"]
                or matching[0]["n"]!=index["samples"] or matching[0]["hit"]!=index["hit"]
                or matching[0]["net_bps"]!=index["net_bps"]):
            raise ValueError("first-positive archive mismatch")

def check_lock(key,lock):
    checked(lock)
    if (lock["kind"]!="lock" or lock["candidate_id"]!=key or candidate_id(lock["version"],lock["group"])!=key
            or len(lock["group"])!=5 or lock["group"][-1] not in RULES or lock["rule_index"]!=RULES.index(lock["group"][-1])
            or lock["policy"]!=POLICY or not HEX.fullmatch(lock["rule_spec_sha256"])
            or not HEX.fullmatch(lock["index_sha256"])
            or date.fromisoformat(lock["start_utc"])!=time_of(lock["locked_at"]).date()+timedelta(days=1)
            or time_of(lock["discovered_at"])>time_of(lock["locked_at"])):
        raise ValueError("prospective lock identity or clock mismatch")
    return lock

def register(root,now):
    base=location(root)
    locks={}
    archive_cache={}
    for path in sorted((base/"locks").glob("*.json")):
        locks[path.stem]=check_lock(path.stem,read_json(path))
    for path in sorted((root/"research_reviews"/"positive_index").glob("*.json")):
        key=path.stem
        if key in locks:
            continue
        index=read_json(path)
        # A future version needs its own registered evaluator; do not silently
        # substitute the current rule. Preserve the previously indexed result.
        if index["version"]!=VERSION:
            continue
        validate_index(root,key,index,deep=True,archive_cache=archive_cache)
        if time_of(index["as_of"]).timestamp()>now:
            raise ValueError("future discovery")
        if len(index["group"])!=5 or index["group"][-1] not in RULES:
            raise ValueError("unknown prospective rule")
        lock=signed({"schema":SCHEMA,"kind":"lock","candidate_id":key,"group":index["group"],
                     "version":index["version"],"rule_index":RULES.index(index["group"][-1]),
                     "rule_spec_sha256":RULE_SPEC_SHA256,"policy":POLICY,
                     "locked_at":datetime.fromtimestamp(now,timezone.utc).isoformat(),
                     "start_utc":(today_of(now)+timedelta(days=1)).isoformat(),
                     "discovered_at":index["as_of"],"first_review":index["first_review"],
                     "discovery_evidence_sha256":index["evidence_sha256"],"index_sha256":sha(index),
                     **PERMISSIONS})
        atomic(base/"locks"/path.name,lock)
        locks[key]=lock
    return locks

def load_window(root,start,settled):
    """Bounded 38-day read only for a due stage outside the existing daily read."""
    originals,outcomes={},{}
    for offset in range((settled-start).days):
        day=start+timedelta(days=offset)
        for text in read_day(root/"ledger"/f"{day}.jsonl"):
            row=json.loads(text)
            if time_of(row["observed_at"]).date()!=day:
                raise ValueError("prospective ledger day mismatch")
            kind=row["kind"]
            selected=originals if kind=="observation" else outcomes if kind=="outcome" else None
            if selected is None or row["id"] in selected:
                raise ValueError("duplicate or unknown prospective ledger record")
            selected[row["id"]]=row
    return originals,outcomes

def stage_number(lock,end):
    delta=end-date.fromisoformat(lock["start_utc"])
    if delta.days<=0 or delta.days%POLICY["block_days"]:
        raise ValueError("invalid stage boundary")
    return delta.days//POLICY["block_days"]

def sign_diagnostic(wins,days):
    """Conditional iid-day sign diagnostic only; not a statistical guarantee."""
    if not days:
        return None
    nominal=sum(comb(days,k) for k in range(wins,days+1))/2**days
    return {"nominal_p":round(nominal,12),
            "bonferroni_p":round(min(1,nominal*POLICY["family_sign_diagnostic_budget"]),12),
            "basis":"IID_DAY_SIGN_DIAGNOSTIC_NOT_PROOF_OF_INDEPENDENCE"}

def prepared_rows(locks,originals,outcomes,start,end,settled):
    """Exact instrument, complete target, temporal ordering and canonical source hashes.
    Only rows in a block are materialized. Each rule later selects the earliest
    eligible observation for each distinct target candle."""
    groups={tuple(lock["group"][:-1]) for lock in locks.values()}
    begin,finish,deadline=midnight(start),midnight(end),midnight(settled)
    result=defaultdict(list)
    for key,row in originals.items():
        group=(row["asset"],row["interval"],*row["instrument"])
        if group not in groups:
            continue
        t=int(time_of(row["observed_at"]).timestamp())
        if not begin<=t<finish:
            continue
        target_start,target_end=row["target_start"],row["target_end"]
        if not begin<=target_start<target_end<=finish:
            continue
        if not (row["anchor_end"]<=t<target_start and target_end-target_start==int(row["interval"].removesuffix("m"))*60):
            raise ValueError("invalid prospective observation ordering")
        research=row.get("research")
        if not research:
            continue
        if research.get("v")==VERSION and research.get("rule_spec_sha256")==RULE_SPEC_SHA256 and not validate(research):
            raise ValueError("invalid frozen research mask")
        outcome=outcomes.get(key)
        if outcome:
            actual_seen=int(time_of(outcome["observed_at"]).timestamp())
            if actual_seen<target_end:
                raise ValueError("outcome before exact target close")
            if outcome["status"]=="GRADED" and (outcome["target_end"]!=target_end or not isfinite(outcome["return_bps"])):
                raise ValueError("invalid graded exact target")
            if actual_seen>=deadline:
                outcome=None  # frozen recovery cutoff, no late look-ahead
        result[group].append((target_start,t,key,row,outcome,sha(row),sha(outcome) if outcome else None))
    for values in result.values():
        values.sort(key=lambda x:(x[0],x[1],x[2]))
    return result

def metrics(lock,rows,end):
    """Rule evaluation uses frozen direction masks, paired baseline comparisons,
    unique targets and day-level robustness. Missing outcomes reduce coverage."""
    bit=1<<lock["rule_index"]
    locked=int(time_of(lock["locked_at"]).timestamp())
    opportunities,opportunity_days,selected=set(),set(),set()
    days=defaultdict(lambda:[0,0.0,0.0,0.0])
    count=hits=persistence_hits=reversal_hits=0
    gross=base_gross=reverse_gross=0.0
    proof=hashlib.sha256()
    for target,observed,key,row,outcome,row_sha,outcome_sha in rows:
        mask=row["research"]
        if observed<=locked or mask.get("v")!=lock["version"] or mask.get("rule_spec_sha256")!=lock["rule_spec_sha256"]:
            continue
        opportunities.add(target)
        opportunity_days.add(today_of(target).isoformat())
        direction=1 if mask["l"]&bit else -1 if mask["s"]&bit else 0
        if not direction or target in selected:
            continue
        selected.add(target)
        proof.update((canonical([key,row_sha,outcome_sha,direction])+"\n").encode())
        if not outcome or outcome["status"]!="GRADED":
            continue
        actual=outcome["return_bps"]
        baseline=sign(row["anchor_return_bps"])
        model,control,reverse=actual*direction,actual*baseline,-actual*baseline
        count+=1
        hits+=int(direction==sign(actual))
        persistence_hits+=int(baseline==sign(actual))
        reversal_hits+=int(-baseline==sign(actual))
        gross+=model;base_gross+=control;reverse_gross+=reverse
        day=today_of(target).isoformat()
        acc=days[day];acc[0]+=1;acc[1]+=model;acc[2]+=control;acc[3]+=reverse
    eligible=len(selected)
    good_days=sum(g/n>POLICY["primary_cost_bps"] and g>max(p,r) for n,g,p,r in days.values())
    def rate(value):
        return round(value/count,8) if count else None
    coverage=count/eligible if eligible else None
    enough=(count>=POLICY["min_graded"] and len(days)>=POLICY["min_graded_days"]
            and coverage is not None and coverage>=POLICY["min_grade_coverage"])
    net=[round(gross/count-cost,8) for cost in POLICY["costs_bps"]] if count else None
    supported=enough and (hits>max(count/2,persistence_hits,reversal_hits) and gross/count>POLICY["primary_cost_bps"]
                         and gross>max(base_gross,reverse_gross) and good_days/len(days)>=POLICY["min_robust_day_share"])
    status="SUPPORTED" if supported else "NOT_SUPPORTED" if enough else "INSUFFICIENT_DATA"
    return {"stage":stage_number(lock,end),"group":lock["group"],"lock_sha256":lock["sha256"],
            "status":status,"opportunities":len(opportunities),"opportunity_days":len(opportunity_days),
            "calendar_days_without_observations":POLICY["block_days"]-len(opportunity_days),"eligible":eligible,"graded":count,
            "missing":eligible-count,"coverage":round(coverage,8) if coverage is not None else None,
            "graded_days":len(days),"robust_days":good_days,"hit_rate":rate(hits),
            "persistence_hit_rate":rate(persistence_hits),"reversal_hit_rate":rate(reversal_hits),
            "net_bps":net,"gross_edge_vs_best_control_bps":rate(gross-max(base_gross,reverse_gross)),
            "day_sign_diagnostic":sign_diagnostic(good_days,len(days)),
            "selected_evidence_sha256":proof.hexdigest()}

def build_checkpoint(locks,originals,outcomes,end,now):
    start=end-BLOCK;settled=end+GRACE
    if today_of(now)<settled:
        raise ValueError("prospective stage not mature")
    rows=prepared_rows(locks,originals,outcomes,start,end,settled)
    return signed({"schema":SCHEMA,"kind":"checkpoint","window_start":start.isoformat(),
                   "window_end_exclusive":end.isoformat(),"settled_until_exclusive":settled.isoformat(),
                   "sealed_at":datetime.fromtimestamp(now,timezone.utc).isoformat(),
                   "policy":POLICY,"results":{key:metrics(lock,rows[tuple(lock["group"][:-1])],end)
                                              for key,lock in sorted(locks.items())},**PERMISSIONS})

def checkpoint_path(base,end):
    return base/"checkpoints"/f"{end.isoformat()}.json.gz"

def apply_checkpoint(states,locks,checkpoint,path):
    checked(checkpoint)
    end=date.fromisoformat(checkpoint["window_end_exclusive"])
    if (checkpoint["kind"]!="checkpoint" or checkpoint["policy"]!=POLICY
        or checkpoint["window_start"]!=(end-BLOCK).isoformat()
        or checkpoint["settled_until_exclusive"]!=(end+GRACE).isoformat()
        or time_of(checkpoint["sealed_at"]).date()<end+GRACE):
        raise ValueError("invalid checkpoint policy or time")
    for key,row in checkpoint["results"].items():
        lock=locks[key]
        if row["lock_sha256"]!=lock["sha256"] or row["group"]!=lock["group"] or row["stage"]!=stage_number(lock,end):
            raise ValueError("checkpoint lock mismatch")
        if row["status"] not in ("SUPPORTED","NOT_SUPPORTED","INSUFFICIENT_DATA"):
            raise ValueError("unknown checkpoint status")
        state=states.setdefault(key,{"last_stage":0,"recent":[],"ever_repeated":False,"first_repeated":None})
        if row["stage"]!=state["last_stage"]+1:
            raise ValueError("nonsequential checkpoint")
        pointer={"stage":row["stage"],"status":row["status"],"checkpoint":path,
                 "checkpoint_sha256":checkpoint["sha256"],"graded":row["graded"],
                 "graded_days":row["graded_days"],"robust_days":row["robust_days"],"net_bps":row["net_bps"]}
        state["last_stage"]=row["stage"]
        state["recent"]=(state["recent"]+[pointer])[-3:]
        if len(state["recent"])==3 and all(p["status"]=="SUPPORTED" for p in state["recent"]):
            state["ever_repeated"]=True
            if not state["first_repeated"]:
                state["first_repeated"]=pointer

def classify(state):
    recent=state["recent"]
    if not recent:
        return "COLLECTING_FIRST_30D"
    latest=recent[-1]["status"]
    if latest=="INSUFFICIENT_DATA":
        return "INSUFFICIENT_FORWARD_DATA"
    if latest=="NOT_SUPPORTED":
        return "EDGE_WEAKENED" if state["ever_repeated"] or any(r["status"]=="SUPPORTED" for r in recent[:-1]) else "NO_DEMONSTRATED_ADVANTAGE"
    streak=0
    for row in reversed(recent):
        if row["status"]!="SUPPORTED":
            break
        streak+=1
    return {1:"FORWARD_30_SUPPORTED",2:"FORWARD_60_STABLE_CANDIDATE",3:"REPEATED_FORWARD_EDGE_RESEARCH_ONLY"}[streak]

def summarize(locks,states,today):
    for key,lock in locks.items():
        state=states.setdefault(key,{"last_stage":0,"recent":[],"ever_repeated":False,"first_repeated":None})
        end=date.fromisoformat(lock["start_utc"])+BLOCK*(state["last_stage"]+1)
        state.update(group=lock["group"],start_utc=lock["start_utc"],status=classify(state),
                     next_window_end=end.isoformat(),next_finalization=(end+GRACE).isoformat(),
                     next_phase="AWAITING_OUTCOMES" if today>=end else "COLLECTING",
                     calendar_days_in_next_stage=max(0,min(POLICY["block_days"],(today-(end-BLOCK)).days)))
        # Aggregate only the most recent three completed, disjoint periods.
        state["recent_day_sign_diagnostic"]=sign_diagnostic(sum(r["robust_days"] for r in state["recent"]),
                                                           sum(r["graded_days"] for r in state["recent"]))
    return states

def previews(locks,states,today,records):
    """Daily provisional health only; never promote/demote a sealed result.
    Reuses the existing daily scan, and explicitly excludes incomplete target bars."""
    if records is None:
        for state in states.values():
            old=state.get("preview")
            if not old or old["stage"]!=state["last_stage"]+1 or old["through_utc_exclusive"]!=today.isoformat():
                state["preview"]=None
        return
    originals,outcomes=records
    windows=defaultdict(dict)
    for key,lock in locks.items():
        state=states[key]
        end=date.fromisoformat(state["next_window_end"])
        if today>end-BLOCK:
            windows[end][key]=lock
        else:
            state["preview"]=None
    # The input snapshot includes only completed observation and outcome days.
    for end,chosen in sorted(windows.items()):
        observation_end=min(end,today)
        # Keep period identity fixed; exclude any target not fully closed as of today.
        rows=prepared_rows(chosen,originals,outcomes,end-BLOCK,observation_end,today)
        for key,lock in chosen.items():
            row=metrics(lock,rows[tuple(lock["group"][:-1])],end)
            enough=(row["graded"]>=POLICY["preview_min_graded"] and row["graded_days"]>=POLICY["preview_min_days"]
                    and row["coverage"] is not None and row["coverage"]>=POLICY["min_grade_coverage"])
            weak=enough and (row["net_bps"][2]<=0 or row["gross_edge_vs_best_control_bps"]<=0
                 or row["hit_rate"]<=max(.5,row["persistence_hit_rate"],row["reversal_hit_rate"]))
            label="EARLY_WEAKNESS_WATCH" if weak else "EARLY_SUPPORT_WATCH" if enough else "INSUFFICIENT_PREVIEW_DATA"
            states[key]["preview"]={"stage":row["stage"],"status":label,"provisional":True,
                                   "through_utc_exclusive":today.isoformat(),
                                   **{k:row[k] for k in ("graded","graded_days","eligible","coverage","hit_rate",
                                                       "net_bps","gross_edge_vs_best_control_bps")}}

def public(latest):
    return {"as_of_utc":latest["as_of_utc"],"registered":len(latest["candidates"]),
            "statuses":dict(Counter(s["status"] for s in latest["candidates"].values())),
            "early_watches":dict(Counter(s["preview"]["status"] for s in latest["candidates"].values() if s.get("preview"))),
            "backlog_due":latest["backlog_due"],"checkpoint_count":latest["checkpoint_count"],
            "policy":POLICY,**PERMISSIONS}

def update(root,now,records=None):
    """Run once per UTC day; bounded catch-up if the scheduler missed closures."""
    base=location(root);latest_path=base/"latest.json";today=today_of(now)
    old=checked(read_json(latest_path)) if latest_path.exists() else None
    if old and (old["kind"]!="latest" or old["policy"]!=POLICY):
        raise ValueError("prospective state policy mismatch")
    if old and old["as_of_utc"]>today.isoformat():
        raise ValueError("prospective state from future")
    index_paths=list((root/"research_reviews"/"positive_index").glob("*.json"))
    if (old and old["as_of_utc"]==today.isoformat() and not old["backlog_due"]
            and {p.stem for p in index_paths}==set(old["candidates"])):
        return public(old)
    locks=register(root,now)
    # A missing mutable cache is rebuilt exclusively from immutable checkpoints.
    states=old["candidates"] if old else {}
    paths=sorted((base/"checkpoints").glob("*.json.gz"))
    if not old:
        for path in paths:
            apply_checkpoint(states,locks,read_checkpoint(path),str(path.relative_to(root)))
    elif set(states)-set(locks):
        raise ValueError("prospective lock disappeared")
    checkpoint_count=len(paths)
    def due():
        pending=defaultdict(dict)
        for key,lock in locks.items():
            n=states.get(key,{}).get("last_stage",0)+1
            end=date.fromisoformat(lock["start_utc"])+BLOCK*n
            if end+GRACE<=today:
                pending[end][key]=lock
        return pending
    for _ in range(MAX_BATCHES):
        pending=due()
        if not pending:
            break
        end=min(pending);selected=pending[end];path=checkpoint_path(base,end)
        if path.exists():
            checkpoint=read_checkpoint(path)
        else:
            start=end-BLOCK;settled=end+GRACE
            # Reuse the producer's once-daily 45-day research scan whenever it covers the stage.
            originals,outcomes=records if records is not None and start>=today-timedelta(days=45) else load_window(root,start,settled)
            checkpoint=build_checkpoint(selected,originals,outcomes,end,now)
            path.parent.mkdir(parents=True,exist_ok=True)
            write_gzip(path,canonical(checkpoint).encode())
            checkpoint_count+=1
        if set(checkpoint["results"])!=set(selected):
            raise ValueError("checkpoint candidate set mismatch")
        apply_checkpoint(states,locks,checkpoint,str(path.relative_to(root)))
    summarize(locks,states,today)
    previews(locks,states,today,records)
    latest=signed({"schema":SCHEMA,"kind":"latest","as_of_utc":today.isoformat(),"policy":POLICY,
                   "candidates":states,"backlog_due":len(due()),"checkpoint_count":checkpoint_count,**PERMISSIONS})
    atomic(latest_path,latest)
    return public(latest)

def update_safely(root,now,records=None):
    """Isolate a prospective-lane failure from the native observation writer.
    Fail visibly through the independent integrity audit, not by erasing evidence."""
    health=location(root)/"health.json"
    try:
        result=update(root,now,records)
        if health.exists():
            previous=read_json(health)
            if previous.get("status")=="ACTIVE_ERROR":
                atomic(health,{**previous,"status":"RECOVERED",
                               "recovered_at":datetime.fromtimestamp(now,timezone.utc).isoformat()})
        return {**result,"status":"OBSERVED"}
    except (ValueError,TypeError,KeyError,OSError,EOFError,IndexError,ArithmeticError) as error:
        detail=f"{type(error).__name__}: {error}"
        try:
            previous=read_json(health) if health.exists() else {}
        except (OSError,ValueError,TypeError):
            previous={}
        if previous.get("status")!="ACTIVE_ERROR" or previous.get("detail")!=detail:
            atomic(health,{"status":"ACTIVE_ERROR","detail":detail,
                           "observed_at":datetime.fromtimestamp(now,timezone.utc).isoformat(),**PERMISSIONS})
        return {"status":"INTEGRITY_ERROR","detail":detail,"registered":None,"statuses":{},**PERMISSIONS}

def audit_state(root,now,*,deep=False):
    """Read-only independent replay of due evidence. Shallow checks remain cheap;
    scheduled deep verification reconstructs the most recent checkpoint from raw ledger."""
    base=location(root);latest_path=base/"latest.json";today=today_of(now)
    health=base/"health.json"
    if health.exists():
        marker=read_json(health)
        if marker.get("status")=="ACTIVE_ERROR":
            return {"status":"INTEGRITY_ERROR","registered":0,"errors":[marker["detail"]],"recovery_due":False}
    if not latest_path.exists():
        waiting=any((root/"research_reviews"/"positive_index").glob("*.json"))
        return {"status":"WAITING_INITIALIZATION","registered":0,"errors":[],"recovery_due":waiting}
    errors=[]
    try:
        latest=checked(read_json(latest_path))
        if latest["kind"]!="latest" or latest["policy"]!=POLICY or latest["as_of_utc"]>today.isoformat():
            raise ValueError("invalid prospective latest")
        locks={}
        indices={}
        for path in sorted((base/"locks").glob("*.json")):
            key=path.stem;lock=check_lock(key,read_json(path))
            index=read_json(root/"research_reviews"/"positive_index"/path.name)
            validate_index(root,key,index)
            if sha(index)!=lock["index_sha256"] or time_of(lock["locked_at"]).timestamp()>now:
                raise ValueError("lock provenance or clock mismatch")
            locks[key]=lock;indices[key]=index
        eligible_indices={path.stem for path in (root/"research_reviews"/"positive_index").glob("*.json")
                          if read_json(path)["version"]==VERSION}
        if set(locks)!=eligible_indices:
            raise ValueError("prospective candidate registration mismatch")
        if set(locks)!=set(latest["candidates"]):
            raise ValueError("latest lock set mismatch")
        checkpoints={}
        paths=sorted((base/"checkpoints").glob("*.json.gz"))
        if len(paths)!=latest["checkpoint_count"]:
            raise ValueError("checkpoint count mismatch")
        for key,state in latest["candidates"].items():
            if (state["group"]!=locks[key]["group"] or state["status"]!=classify(state)
                or state["start_utc"]!=locks[key]["start_utc"]
                or bool(state["first_repeated"])!=state["ever_repeated"]):
                raise ValueError("candidate state mismatch")
            if state["last_stage"]!=(state["recent"][-1]["stage"] if state["recent"] else 0):
                raise ValueError("candidate stage cursor mismatch")
            expected=list(range(max(1,state["last_stage"]-2),state["last_stage"]+1))
            if [r["stage"] for r in state["recent"]]!=expected:
                raise ValueError("candidate checkpoint continuity")
            preview=state.get("preview")
            if preview and (preview["provisional"] is not True or preview["stage"]!=state["last_stage"]+1
                            or preview["through_utc_exclusive"]!=latest["as_of_utc"]
                            or preview["status"] not in ("EARLY_WEAKNESS_WATCH","EARLY_SUPPORT_WATCH","INSUFFICIENT_PREVIEW_DATA")):
                raise ValueError("invalid provisional watch")
            pointers=state["recent"]+([state["first_repeated"]] if state["first_repeated"] else [])
            for pointer in pointers:
                end=date.fromisoformat(locks[key]["start_utc"])+BLOCK*pointer["stage"]
                path=checkpoint_path(base,end)
                if str(path.relative_to(root))!=pointer["checkpoint"]:
                    raise ValueError("checkpoint pointer path")
                if path not in checkpoints:
                    checkpoints[path]=read_checkpoint(path)
                checkpoint=checkpoints[path];result=checkpoint["results"][key]
                if (checkpoint["sha256"]!=pointer["checkpoint_sha256"] or result["lock_sha256"]!=locks[key]["sha256"]
                    or result["stage"]!=pointer["stage"] or any(result[k]!=pointer[k] for k in
                    ("status","graded","graded_days","robust_days","net_bps"))):
                    raise ValueError("checkpoint pointer mismatch")
        replayed=[]
        if deep:
            # At most the two latest batches; no periodic 90-day full rescans.
            # Newest plus an older rotating sample. Every receipt is independently
            # reproducible on demand; never imply all historical batches were replayed.
            selected=paths[-1:]
            if len(paths)>1:
                pos=int(hashlib.sha256(today.isoformat().encode()).hexdigest()[:12],16)%(len(paths)-1)
                selected=[paths[pos],*selected]
            for path in selected:
                checkpoint=read_checkpoint(path)
                end=date.fromisoformat(checkpoint["window_end_exclusive"])
                chosen={key:locks[key] for key in checkpoint["results"]}
                cache={}
                for key in chosen:
                    validate_index(root,key,indices[key],deep=True,archive_cache=cache)
                originals,outcomes=load_window(root,end-BLOCK,end+GRACE)
                rebuilt=build_checkpoint(chosen,originals,outcomes,end,int(time_of(checkpoint["sealed_at"]).timestamp()))
                if rebuilt!=checkpoint:
                    raise ValueError("independent prospective replay differs")
                replayed.append(str(path.relative_to(root)))
        stale=(today-date.fromisoformat(latest["as_of_utc"])).days>1 or bool(latest["backlog_due"])
        return {**public(latest),"status":"RECOVERY_DUE" if stale else "OBSERVED",
                "recovery_due":stale,"deep_replayed":replayed,"errors":[]}
    except (ValueError,TypeError,KeyError,OSError,EOFError,IndexError) as error:
        errors.append(str(error))
        return {"status":"INTEGRITY_ERROR","registered":0,"recovery_due":False,"errors":errors}
