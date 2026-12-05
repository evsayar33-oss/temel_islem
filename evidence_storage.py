"""Lossless daily cold storage, bounded hot reads and inspectable capacity metrics."""
from datetime import datetime, timezone, timedelta, date
import gzip
import hashlib
import json
from pathlib import Path
import re
from collections import Counter

HOT_DAYS=11
MIB=1024**2
DAY_NAME=re.compile(r"\d{4}-\d{2}-\d{2}\.jsonl")

def write_gzip(path, raw):
    """Only publish a new archive if decompression is byte-identical.
    Do not overwrite an existing archive with different content."""
    if path.exists():
        if gzip.decompress(path.read_bytes()) != raw:
            raise ValueError(f"archive conflict: {path}")
        return
    temp=path.with_suffix(path.suffix+".tmp")
    temp.write_bytes(gzip.compress(raw, compresslevel=9, mtime=0))
    if gzip.decompress(temp.read_bytes())!=raw:
        raise ValueError("archive verification failed")
    temp.replace(path)

def compact(root, now):
    today=datetime.fromtimestamp(now, timezone.utc).date()
    cutoff=today-timedelta(days=HOT_DAYS)
    rows=[]
    for name in ("ledger","coverage"):
        for path in sorted((root/name).glob("*.jsonl")):
            if not DAY_NAME.fullmatch(path.name) or date.fromisoformat(path.stem)>cutoff:
                continue
            raw=path.read_bytes()
            target=path.with_suffix(".jsonl.gz")
            write_gzip(target,raw)
            digest=hashlib.sha256(raw).hexdigest()+"\n"
            stamp=target.with_suffix(".gz.sha256")
            if stamp.exists() and stamp.read_text()!=digest:
                raise ValueError("archive checksum conflict")
            if not stamp.exists():
                stamp.write_text(digest)
            if hashlib.sha256(gzip.decompress(target.read_bytes())).hexdigest()!=digest.strip():
                raise ValueError("archive checksum failed")
            path.unlink()  # only after exact byte equality + checksum; git history remains
            rows.append({"path":str(target.relative_to(root)),"raw_bytes":len(raw),"stored_bytes":target.stat().st_size})
    return rows

def read_day(path):
    archived=path.with_suffix(".jsonl.gz")
    if path.exists() and archived.exists():
        raise ValueError("duplicate hot and cold day")
    if path.exists():
        return path.read_text(encoding="utf-8").splitlines()
    if archived.exists():
        raw=gzip.decompress(archived.read_bytes())
        expected=archived.with_suffix(".gz.sha256").read_text().strip()
        if hashlib.sha256(raw).hexdigest()!=expected:
            raise ValueError("archive checksum mismatch")
        return raw.decode("utf-8").splitlines()
    return []

def index_positives(root, report, archive):
    """Bounded first-positive index, one immutable pointer per group/version.
    Full historical outcomes, including negative observations, are in the archive."""
    for group in report["groups"]:
        if group["status"]!="POSITIVE_RESEARCH_CANDIDATE":
            continue
        key=hashlib.sha256(json.dumps([report["version"],group["group"]],separators=(",",":")).encode()).hexdigest()
        path=root/"research_reviews"/"positive_index"/(key+".json")
        if not path.exists():
            from research_context import atomic
            atomic(path,{"group":group["group"],"version":report["version"],"first_review":archive,
                         "as_of":report["as_of"],"evidence_sha256":report["evidence_sha256"],
                         "status":group["status"],"samples":group["n"],"hit":group["hit"],
                         "net_bps":group["net_bps"],"research_only":True,"trade_authorized":False,
                         "paper_approved":False})

def daily_report(root, now, originals, outcomes):
    """One deterministic compact snapshot per UTC day; never replace older
    classifications. Outcomes and observations remain the reproducible evidence."""
    from research_matrix import performance, slow_cohorts
    today=datetime.fromtimestamp(now, timezone.utc).date().isoformat()
    directory=root/"research_reviews"
    target=directory/f"{today}.json.gz"
    if target.exists():
        report=json.loads(gzip.decompress(target.read_bytes()))
    else:
        directory.mkdir(parents=True,exist_ok=True)
        prior={k:r for k,r in originals.items() if r["observed_at"][:10]<today}
        resolved={k:r for k,r in outcomes.items() if k in prior and r["observed_at"][:10]<today}
        data=performance(prior,resolved)
        report={"as_of": datetime.fromtimestamp(now,timezone.utc).isoformat(),
                "observations":len(prior),"outcomes":len(resolved),
                "evidence_window_days":HOT_DAYS,
                "evidence_sha256":hashlib.sha256(json.dumps([sorted(prior.items()),sorted(resolved.items())],
                                     sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest(),
                **data, "slow_feature_cohorts":slow_cohorts(root,prior,resolved)}
        write_gzip(target,json.dumps(report,sort_keys=True,separators=(",",":"),allow_nan=False).encode())
    archive=str(target.relative_to(root))
    index_positives(root,report,archive)
    return {"archive":archive, "as_of":report["as_of"],
            "rule_count":report["rule_count"],"observations":report["observations"],"outcomes":report["outcomes"],
            "groups":dict(Counter(r["status"] for r in report["groups"])),
            "macro_cohorts":report["macro_cohorts"],"slow_feature_groups":len(report.get("slow_feature_cohorts",[]))}

def capacity(files, now):
    """Tracked state tree logical bytes, not GitHub billing/quota or git history.
    Use completed daily files only; estimate gross growth, never promise capacity."""
    total=sum(files.values())
    today=datetime.fromtimestamp(now,timezone.utc).date()
    daily=Counter()
    for path,size in files.items():
        name=Path(path).name
        if Path(path).parts[0] not in ("ledger","coverage","research_reviews"):
            continue
        match=re.match(r"^(\d{4}-\d{2}-\d{2})\.(?:jsonl|json)(?:\.gz)?$",name)
        if match:
            day=date.fromisoformat(match[1])
            if today-timedelta(days=7)<=day<today:
                daily[day]+=size
    rate=sum(daily.values())/len(daily) if daily else None
    days=(max(0,1024*MIB-total)/rate) if rate else None
    return {"logical_bytes":total,"tracked_files":len(files),"completed_days":len(daily),
            "gross_daily_bytes":round(rate) if rate else None,
            "days_to_1gib_uncompressed_trend":round(days,1) if days is not None else None,
            "status":"CAPACITY_WARNING" if total>=256*MIB or (len(daily)>=3 and days is not None and days<=45) else
                     "MONITORING" if len(daily)>=3 else "INSUFFICIENT_HISTORY",
            "policy":"No purge; lossless verified daily archive; 1 GiB is an internal monitoring threshold, not a GitHub quota."}

def tree_sizes(text):
    files={}
    for line in text.splitlines():
        info,path=line.split("\t",1)
        fields=info.split()
        if fields[1]=="blob":
            files[path]=int(fields[3])
    return files

def verify_sampled_archives(root):
    """Audit the newest available compressed day in each lane without reading all history."""
    for name in ("ledger","coverage"):
        paths=sorted((root/name).glob("*.jsonl.gz"))
        if paths:
            read_day(paths[-1].with_suffix(""))  # .jsonl

def main():
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("--root",type=Path,required=True)
    parser.add_argument("--tree",type=Path)
    parser.add_argument("--out",type=Path,required=True)
    args=parser.parse_args()
    now=int(datetime.now(timezone.utc).timestamp())
    if args.tree and args.tree.exists():
        files=tree_sizes(args.tree.read_text())
    else:
        files={str(p.relative_to(args.root)):p.stat().st_size for p in args.root.rglob("*") if p.is_file() and p.name!=".git"}
    result=capacity(files,now)
    args.out.parent.mkdir(parents=True,exist_ok=True)
    args.out.write_text(json.dumps(result,indent=2)+"\n")
    print("CAPACITY",result["status"],"state MiB",round(result["logical_bytes"]/MIB,3),"days to internal threshold",result["days_to_1gib_uncompressed_trend"])
    if result["status"]=="CAPACITY_WARNING":
        print("::warning::Evidence capacity threshold or growth projection reached; archive retained; investigate before expansion.")
if __name__=="__main__":
    main()
