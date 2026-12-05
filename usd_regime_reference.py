"""Public read-only independently audited dollar/fiscal context, not a trade gate."""
import hashlib
import json
import re
from datetime import datetime, timedelta
from urllib.parse import urlencode
from urllib.request import urlopen, Request

ROOT = "https://raw.githubusercontent.com/evsayar33-oss/global_capital_radar/"
SUBDIR = "history/usd_fiscal_stablecoin/regime_v2/"
GCR = ROOT + "main/" + SUBDIR
COMMITS = "https://api.github.com/repos/evsayar33-oss/global_capital_radar/commits?"
AUDIT = "https://raw.githubusercontent.com/evsayar33-oss/quant_superlab/main/decisions/usd/fiscal_regime_audit.json"
AXES = {"temel_islem": ["USD_EXTERNAL_FX", "USD_DOMESTIC_REAL_VALUE", "USD_OFFICIAL_RESERVE_DEMAND",
                       "USD_PRIVATE_GLOBAL_DEMAND", "USD_STABLECOIN_DEMAND", "UST_SHORT_END_DEMAND",
                       "UST_DURATION_RISK", "USD_FUNDING_STRESS", "US_FISCAL_SUSTAINABILITY"]}
LIMIT = 2 * 1024 * 1024

def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()

def valid(value, schema):
    return (value.get("schema") == schema and value.get("research_only") is True
            and value.get("trade_authorized") is False and value.get("paper_approved") is False
            and value.get("sha256") == digest({k:v for k,v in value.items() if k != "sha256"}))

def read(url):
    with urlopen(Request(url, headers={"User-Agent":"public-fiscal-research/2"}), timeout=10) as response:
        payload = response.read(LIMIT+1)
    if len(payload)>LIMIT:
        raise ValueError("bounded receipt exceeded")
    return json.loads(payload)

def clock(text):
    result = datetime.fromisoformat(text)
    if result.utcoffset() != timedelta(0):
        raise ValueError("non UTC clock")
    return result

def matched(event, summary, audited):
    return (valid(event,"GCR.usd-regime.v2") and valid(summary,"GCR.usd-regime.v2")
            and audited.get("source_event_sha256")==event["sha256"]
            and audited.get("source_summary_sha256")==summary["sha256"]
            and summary.get("latest_event_sha256")==event["sha256"])

def audited_snapshot(audited, reader):
    """Bounded last-audited fallback: at most five source revisions before the
    audit clock. Accept only the exact independently recorded content digests."""
    commits = reader(COMMITS+urlencode({"path":SUBDIR+"latest.json",
                                        "until":audited["checked_at"],"per_page":5}))
    if not isinstance(commits,list):
        return None
    for commit in commits[:5]:
        sha = commit.get("sha","")
        if not re.fullmatch(r"[a-f0-9]{40}",sha):
            continue
        base = ROOT+sha+"/"+SUBDIR
        event = reader(base+"latest.json")
        if not valid(event,"GCR.usd-regime.v2") or event["sha256"] != audited["source_event_sha256"]:
            continue
        summary=reader(base+"summary.json")
        if matched(event,summary,audited):
            return event,summary
    return None

def reference(repo, now, reader=read):
    base={"repo":repo,"research_only":True,"trade_authorized":False,"paper_approved":False,
          "direction_authorized":False,"status":"UNVERIFIED_OR_MISSING","selected_axes":AXES[repo]}
    try:
        # The independent audit fixes the only acceptable event and summary.
        audited=reader(AUDIT)
        if not valid(audited,"QS.usd-regime-audit.v2") or audited.get("status")!="VERIFIED_RESEARCH_ONLY":
            return base
        audit_time=clock(audited["checked_at"])
        if not timedelta(0)<=now-audit_time<=timedelta(days=3):
            return {**base,"status":"STALE_OR_FUTURE"}
        event,summary=reader(GCR+"latest.json"),reader(GCR+"summary.json")
        if not matched(event,summary,audited):
            snapshot=audited_snapshot(audited, reader)
            if snapshot is None:
                return {**base,"status":"WAITING_MATCHED_INDEPENDENT_AUDIT"}
            event,summary=snapshot
        event_time=clock(event["observed_at"])
        if not event_time<=audit_time<=now or now-event_time>timedelta(days=3):
            return {**base,"status":"STALE_OR_FUTURE"}
        key=digest({"features":event["features"],"event_keys":event["event_keys"],"marks":event["market_values"],
                    "errors":event["source_errors"],"source_periods":{k:[v["period_end"],v["values"]]
                    for k,v in event["sources"].items()}})[:16]
        url=GCR+"events/"+event["observed_at"][:10]+"-"+key+".json"
        if reader(url)!=event:
            return base
        selected={k:event["regimes"][k] for k in AXES[repo]}
        return {**base,"status":"VERIFIED_RESEARCH_ONLY","source_status":event["status"],
                "source_event_sha256":event["sha256"],"source_summary_sha256":summary["sha256"],
                "audit_sha256":audited["sha256"],"event_url":url,"observed_at":event["observed_at"],
                "audit_checked_at":audited["checked_at"],"context":selected,"missing_features":event["missing_features"],
                "feature_event_keys":{k:v for k,v in event["event_keys"].items()
                                      if any(k in axis["available"] for axis in selected.values())}}
    except (OSError,ValueError,TypeError,KeyError,AttributeError):
        return base
