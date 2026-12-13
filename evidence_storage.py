"""Lossless daily cold storage, bounded hot reads and inspectable capacity metrics."""
from datetime import datetime, timezone, timedelta, date
import gzip
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile
from collections import Counter

HOT_DAYS=11
REVIEW_DAYS=45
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

def compare_archive(source, archive):
    """Check all decoded bytes, including EOF/CRC, with bounded memory."""
    digest=hashlib.sha256()
    size=0
    with source.open("rb") as raw, gzip.open(archive, "rb") as decoded:
        while True:
            block=raw.read(MIB)
            other=decoded.read(MIB)
            if block!=other:
                raise ValueError(f"archive conflict: {archive}")
            if not block:
                break
            digest.update(block)
            size+=len(block)
    return digest.hexdigest()+"\n",size

def compact(root, now):
    today=datetime.fromtimestamp(now, timezone.utc).date()
    cutoff=today-timedelta(days=HOT_DAYS)
    rows=[]
    for name in ("ledger","coverage"):
        for path in sorted((root/name).glob("*.jsonl")):
            if not DAY_NAME.fullmatch(path.name) or date.fromisoformat(path.stem)>cutoff:
                continue
            target=path.with_suffix(".jsonl.gz")
            stamp=target.with_suffix(".gz.sha256")
            # Work in the same directory for atomic publication. Existing
            # immutable archives are never overwritten.
            if not target.exists():
                with tempfile.TemporaryDirectory(dir=path.parent) as scratch:
                    temp=Path(scratch)/"archive.gz"
                    with path.open("rb") as raw, temp.open("wb") as packed:
                        with gzip.GzipFile(filename="", mode="wb", fileobj=packed,
                                           compresslevel=9, mtime=0) as out:
                            shutil.copyfileobj(raw,out,MIB)
                    digest,size=compare_archive(path,temp)
                    if stamp.exists() and stamp.read_text()!=digest:
                        raise ValueError("archive checksum conflict")
                    # An exclusive hard link publishes without replacing any
                    # archive that might already have appeared.
                    try:
                        target.hardlink_to(temp)
                    except FileExistsError:
                        pass
            digest,size=compare_archive(path,target)
            if stamp.exists() and stamp.read_text()!=digest:
                raise ValueError("archive checksum conflict")
            if not stamp.exists():
                stamp.write_text(digest)
            path.unlink()  # only after exact byte equality + checksum; git history remains
            rows.append({"path":str(target.relative_to(root)),"raw_bytes":size,"stored_bytes":target.stat().st_size})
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

def index_negatives(root, report, archive):
    """First measured negative per exact rule/version; never a trade veto.
    The immutable daily review retains every result, including later changes.
    Only a pointer and its evidence identity are exported, not raw records.
    """
    from research_context import atomic
    for group in report["groups"]:
        if group["status"]!="NEGATIVE_AT_5BPS":
            continue
        key=hashlib.sha256(json.dumps([report["version"],group["group"]],separators=(",",":")).encode()).hexdigest()
        path=root/"research_reviews"/"negative_index"/(key+".json")
        if not path.exists():
            atomic(path,{"group":group["group"],"version":report["version"],"first_review":archive,
                         "as_of":report["as_of"],"evidence_sha256":report["evidence_sha256"],
                         "status":group["status"],"samples":group["n"],"hit":group["hit"],
                         "net_bps":group["net_bps"],"research_only":True,"trade_authorized":False,
                         "paper_approved":False,"direction_authorized":False,
                         "automatic_rejection":False,"independent_retest_required":True})


def review_records(root, today, originals, outcomes):
    """Expand only the once-daily review, not the five-minute hot grading path.
    Load completed days from the existing verified archive; never create records."""
    cutoff=(today-timedelta(days=REVIEW_DAYS)).isoformat()
    end=today.isoformat()
    prior={k:r for k,r in originals.items() if cutoff<=r["observed_at"][:10]<end}
    historical_outcomes={}
    for offset in range(REVIEW_DAYS,HOT_DAYS-1,-1):
        path=root/"ledger"/f"{today-timedelta(days=offset)}.jsonl"
        for raw in read_day(path):
            row=json.loads(raw)
            if not cutoff<=row["observed_at"][:10]<end:
                raise ValueError(f"review ledger clock mismatch: {path}")
            target=prior if row["kind"]=="observation" else historical_outcomes if row["kind"]=="outcome" else None
            if target is None:
                raise ValueError("unknown archived evidence kind")
            key=row["id"]
            if key in target:
                raise ValueError("duplicate historical evidence")
            target[key]=row
    if historical_outcomes.keys() & outcomes.keys():
        raise ValueError("duplicate outcome across hot and cold evidence")
    resolved={k:r for k,r in (historical_outcomes | outcomes).items()
              if k in prior and cutoff<=r["observed_at"][:10]<end}
    return prior,resolved

def evidence_digest(originals,outcomes):
    """Same canonical JSON SHA-256 as v1, streamed instead of one large string."""
    digest=hashlib.sha256()
    digest.update(b"[")
    for position,records in enumerate((originals,outcomes)):
        if position:
            digest.update(b",")
        digest.update(b"[")
        for index,key in enumerate(sorted(records)):
            if index:
                digest.update(b",")
            digest.update(json.dumps([key,records[key]],sort_keys=True,separators=(",",":"),allow_nan=False).encode())
        digest.update(b"]")
    digest.update(b"]")
    return digest.hexdigest()

def daily_report(root, now, originals, outcomes):
    """One deterministic compact snapshot per UTC day; never replace older
    classifications. Outcomes and observations remain the reproducible evidence."""
    from research_matrix import performance, slow_cohorts
    today=datetime.fromtimestamp(now, timezone.utc).date().isoformat()
    directory=root/"research_reviews"
    target=directory/f"{today}.json.gz"
    records=None
    if target.exists():
        report=json.loads(gzip.decompress(target.read_bytes()))
    else:
        directory.mkdir(parents=True,exist_ok=True)
        prior,resolved=review_records(root,date.fromisoformat(today),originals,outcomes)
        records=(prior,resolved)
        data=performance(prior,resolved)
        report={"as_of": datetime.fromtimestamp(now,timezone.utc).isoformat(),
                "observations":len(prior),"outcomes":len(resolved),
                "evidence_window_days":REVIEW_DAYS,
                "evidence_sha256":evidence_digest(prior,resolved),
                **data, "slow_feature_cohorts":slow_cohorts(root,prior,resolved)}
        write_gzip(target,json.dumps(report,sort_keys=True,separators=(",",":"),allow_nan=False).encode())
    archive=str(target.relative_to(root))
    index_positives(root,report,archive)
    index_negatives(root,report,archive)
    from prospective import update_safely
    prospect=update_safely(root,now,records)
    return {"archive":archive, "as_of":report["as_of"],"prospective":prospect,
            "rule_count":report["rule_count"],"evidence_window_days":report["evidence_window_days"],"observations":report["observations"],"outcomes":report["outcomes"],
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

def verify_sampled_archives(root, now=None):
    """Bounded read-only restoration audit, inspired by Superlab Guardian.

    Verify the newest, oldest and one deterministic daily sample in each
    lane, plus all archive/checksum pairs' metadata. This is sampling, not
    a claim that every historical payload has been restored.
    """
    now = int(datetime.now(timezone.utc).timestamp()) if now is None else now
    day = datetime.fromtimestamp(now, timezone.utc).date().isoformat()
    result = {"method": "NEWEST_OLDEST_DAILY_ROTATING_SAMPLE", "utc_day": day,
              "lanes": {}, "exhaustive": True}
    for name in ("ledger", "coverage"):
        folder = root / name
        paths = sorted(folder.glob("*.jsonl.gz"))
        stamps = set(folder.glob("*.jsonl.gz.sha256"))
        expected = {p.with_suffix(".gz.sha256") for p in paths}
        if stamps != expected:
            raise ValueError(f"{name}: orphaned archive or checksum")
        # Use a date-seeded sample across the older population without a
        # mutable cursor; new archives never replace the edge checks.
        sample = {paths[0], paths[-1]} if paths else set()
        if len(paths) > 2:
            index = int.from_bytes(hashlib.sha256(f"{name}:{day}".encode()).digest()[:8], "big")
            sample.add(paths[1 + index % (len(paths) - 2)])
        verified = []
        for path in sorted(sample):
            read_day(path.with_suffix(""))  # decompression and SHA-256
            verified.append(str(path.relative_to(root)))
        result["lanes"][name] = {"eligible": len(paths), "verified": verified,
                                  "not_sampled": len(paths) - len(sample)}
        result["exhaustive"] &= len(paths) == len(sample)
    return result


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
