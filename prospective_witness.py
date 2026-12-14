"""Research-only server-clock witness of newly registered prospective locks.

No trade authority, no claim of unobserved historical data.  GitHub artifact
metadata is an external-to-runner publication clock, not a cryptographic TSA.
The original native ledger remains authoritative and does not depend on this
optional witness. Only newly created locks are witnessed.
"""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import zipfile

from prospective import check_lock, location, midnight, time_of
from datetime import date
from research_context import atomic, canonical

SCHEMA="temel-islem.registration-witness.v1"
FILE="prospective-lock-witness.json"
PREFIX="prospective-lock-witness-"
MAX_BYTES=2*1024*1024
MAX_LOCKS=10000


def digest(data):
    return hashlib.sha256(data).hexdigest()


def manifest(root, names, repo, run, attempt):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+",repo) or not str(run).isdigit() or not str(attempt).isdigit():
        raise ValueError("invalid witness scope")
    locks=[]
    for name in sorted(set(names)):
        if not re.fullmatch(r"[a-f0-9]{64}\.json",name):
            raise ValueError("invalid lock filename")
        key=name[:-5]
        lock=check_lock(key,json.loads((location(root)/"locks"/name).read_text()))
        locks.append({"candidate_id":key,"lock_sha256":lock["sha256"],
                      "locked_at":lock["locked_at"],"start_utc":lock["start_utc"]})
    if len(locks)>MAX_LOCKS:raise ValueError("registration witness batch bound")
    return {"schema":SCHEMA,"repository":repo,"run_id":int(run),"attempt":int(attempt),
            "locks":locks,"trade_authorized":False,"paper_approved":False}


def prepare(root,out,repo,run,attempt):
    tracked=subprocess.check_output(["git","-C",str(root),"ls-files","-z","--",
        "research_reviews/prospective/locks/"],timeout=10).decode().split("\0")
    previous={Path(p).name for p in tracked if p}
    names=[p.name for p in (location(root)/"locks").glob("*.json") if p.name not in previous]
    data=manifest(root,names,repo,run,attempt)
    if not data["locks"]:return False
    atomic(out,data)
    if out.stat().st_size>MAX_BYTES:raise ValueError("manifest too large")
    return True


def record(root,out,artifact_id,artifact_digest):
    data=json.loads(out.read_text())
    aid=int(artifact_id)
    value=artifact_digest.removeprefix("sha256:")
    if aid<=0 or not re.fullmatch(r"[a-f0-9]{64}",value):raise ValueError("invalid artifact identity")
    receipt={"manifest":data,"artifact_id":aid,"artifact_sha256":value,
             "manifest_sha256":digest(canonical(data).encode())}
    path=location(root)/"witnesses"/f"{aid}.json"
    if path.exists() and json.loads(path.read_text())!=receipt:
        raise ValueError("witness receipt collision")
    if not path.exists():atomic(path,receipt)


def verify(root,repo,receipt,meta,raw):
    data=receipt["manifest"]
    if (data.get("schema")!=SCHEMA or data.get("repository")!=repo
            or data.get("trade_authorized") is not False or data.get("paper_approved") is not False
            or receipt["manifest_sha256"]!=digest(canonical(data).encode())
            or meta["id"]!=receipt["artifact_id"]
            or meta["name"]!=f'{PREFIX}{data["run_id"]}-{data["attempt"]}'
            or meta["workflow_run"]["id"]!=data["run_id"]
            or meta.get("expired") is not False
            or meta.get("digest")!="sha256:"+receipt["artifact_sha256"]
            or type(meta["size_in_bytes"]) is not int
            or not 0<meta["size_in_bytes"]<=MAX_BYTES
            or len(raw)!=meta["size_in_bytes"] or digest(raw)!=receipt["artifact_sha256"]):
        raise ValueError("witness artifact identity mismatch")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        if z.namelist()!=[FILE] or z.getinfo(FILE).file_size>MAX_BYTES:
            raise ValueError("unexpected witness archive members")
        witnessed=json.loads(z.read(FILE))
    if witnessed!=data:raise ValueError("witness manifest mismatch")
    locks=data["locks"]
    if not isinstance(locks,list) or not 0<len(locks)<=MAX_LOCKS:
        raise ValueError("invalid witness lock list")
    expected=manifest(root,[r["candidate_id"]+".json" for r in locks],repo,data["run_id"],data["attempt"])
    if expected!=data:raise ValueError("witness lock changed")
    published=time_of(meta["created_at"])
    early=0
    for lock in locks:
        if time_of(lock["locked_at"])<=published and published.timestamp()<midnight(date.fromisoformat(lock["start_utc"])):
            early+=1
    return {"status":"GITHUB_SERVER_PUBLICATION_BEFORE_START" if early==len(locks) else "LATE_OR_INCONSISTENT_WITNESS",
            "artifact_id":meta["id"],"server_created_at":published.isoformat(),
            "locks":len(locks),"before_start":early,"independent_tsa_attested":False,
            "untouched_outcomes_proven":False,"trade_authorized":False}


def gh_bytes(endpoint):
    return subprocess.check_output(["gh","api",endpoint],timeout=20,stderr=subprocess.PIPE)


def release_bytes(repo,tag,name):
    return subprocess.check_output(["gh","release","download",tag,"--repo",repo,
                                    "--pattern",name,"--output","-"],
                                   timeout=25,stderr=subprocess.PIPE)


def verify_archived(root,repo,receipt,reader=gh_bytes,download=release_bytes):
    """Use only the original guardian-preserved ZIP and metadata.

    An archive receipt preserves the original claimed server clock. It does
    not replace direct live API attestation or supply an independent TSA.
    """
    aid=receipt["artifact_id"]
    if type(aid) is not int or aid<=0:raise ValueError("archive artifact id")
    tag=f"evidence-archive-{aid//500}"
    doc=json.loads(reader(f"repos/{repo}/releases/tags/{tag}"))
    names=(f"artifact-{aid}.json",f"artifact-{aid}.zip")
    assets={}
    for a in doc["assets"]:
        if a["name"] in names:
            if a["name"] in assets:raise ValueError("duplicate archive asset")
            assets[a["name"]]=a
    def load(name,cap):
        a=assets[name]
        size=a["size"]
        if a.get("state")!="uploaded" or type(size) is not int or not 0<size<=cap:
            raise ValueError("archive asset metadata")
        raw=download(repo,tag,name)
        if len(raw)!=size or a.get("digest")!="sha256:"+digest(raw):
            raise ValueError("archive asset digest mismatch")
        return raw
    archived=json.loads(load(names[0],1024*1024))
    if (archived.get("repository")!=repo or archived.get("release_tag")!=tag
            or archived.get("round_trip_verified") is not True
            or archived.get("sha256")!=receipt["artifact_sha256"]):
        raise ValueError("archive provenance mismatch")
    meta=archived["artifact"]
    raw=load(names[1],MAX_BYTES)
    if archived.get("bytes")!=len(raw):raise ValueError("archive size mismatch")
    result=verify(root,repo,receipt,meta,raw)
    result["status"]=("ARCHIVED_SERVER_CLOCK_RECEIPT_MATCHED"
                      if result["status"]=="GITHUB_SERVER_PUBLICATION_BEFORE_START"
                      else result["status"])
    result["live_server_metadata_verified"]=False
    result["archive_tag"]=tag
    return result


def audit(root,repo,reader=gh_bytes,download=release_bytes):
    """Bounded latest receipts, with verified original guardian archive fallback."""
    paths=sorted((location(root)/"witnesses").glob("*.json"),key=lambda p:int(p.stem))
    rows=[]
    for path in paths[-2:]:
        try:
            rec=json.loads(path.read_text())
            aid=rec["artifact_id"]
            if type(aid) is not int or aid<=0 or str(aid)!=path.stem:raise ValueError("artifact id")
            endpoint=f"repos/{repo}/actions/artifacts/{aid}"
            try:
                meta=json.loads(reader(endpoint))
            except (OSError,ValueError,TypeError,subprocess.SubprocessError):
                meta=None
            if meta is None or meta.get("expired") is True:
                rows.append(verify_archived(root,repo,rec,reader,download))
            else:
                if meta.get("expired") is not False or type(meta.get("size_in_bytes")) is not int or not 0<meta["size_in_bytes"]<=MAX_BYTES:
                    raise ValueError("witness too large or invalid metadata")
                # A live digest or identity mismatch must not be hidden by archive fallback.
                rows.append(verify(root,repo,rec,meta,reader(endpoint+"/zip")))
        except (OSError,ValueError,TypeError,KeyError,AttributeError,zipfile.BadZipFile,subprocess.SubprocessError) as exc:
            rows.append({"status":"WITNESS_UNVERIFIED","artifact_id":path.stem,
                         "reason":type(exc).__name__,"trade_authorized":False})
    return {"schema":SCHEMA,"status":"OBSERVED_SAMPLE" if rows else "NO_WITNESSES",
            "recorded_batches":len(paths),"checked_batches":len(rows),"rows":rows,
            "full_history_verified":False,"trade_authorized":False}


def main():
    p=argparse.ArgumentParser()
    p.add_argument("mode",choices=("prepare","record","audit"))
    p.add_argument("--state",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args()
    if a.mode=="prepare":
        ready=prepare(a.state,a.out,os.environ["GITHUB_REPOSITORY"],os.environ["GITHUB_RUN_ID"],os.environ["GITHUB_RUN_ATTEMPT"])
        if ready:
            with open(os.environ["GITHUB_OUTPUT"],"a") as f:f.write("has_new=true\n")
    elif a.mode=="record":
        record(a.state,a.out,os.environ["WITNESS_ARTIFACT_ID"],os.environ["WITNESS_ARTIFACT_DIGEST"])
    else:
        atomic(a.out,audit(a.state,os.environ["GITHUB_REPOSITORY"]))


if __name__=="__main__":main()
