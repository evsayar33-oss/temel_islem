"""Read-only, commit-pinned macro and market evidence export for sibling projects."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from urllib.request import Request, urlopen

BASE = "https://raw.githubusercontent.com/evsayar33-oss/temel_islem/"
PATHS = {
    "coverage": "coverage/latest.json",
    "official": "scenarios/official_releases.jsonl",
    "macro_expectations": "consensus/official_macro.jsonl",
    "labor_expectations": "consensus/bls_consensus.jsonl",
    "labor_reactions": "scenarios/crypto_employment.jsonl",
    "macro_reactions": "scenarios/official_macro.jsonl",
    "prospective": "research_reviews/prospective/latest.json",
}
PROFILES = {
    "crypto": {"BTC", "ETH", "ALT_BASKET", "SOL", "XRP", "ADA", "LINK", "ZQ",
               "BTC_spot_flow", "BTC_perp_flow", "ETH_spot_flow", "ETH_perp_flow"},
    "cross_asset": {"SP500", "NQ", "XAU", "XAG", "OIL", "WTI", "BTC", "ETH", "ALT_BASKET", "ZQ"},
    "research": None,
    "macro": {"SP500", "NQ", "XAU", "XAG", "OIL", "WTI", "BTC", "ETH", "ZQ"},
}
LIMIT = 8_000_000


def read(url):
    with urlopen(Request(url, headers={"User-Agent": "TemelIslem-evidence-bridge"}), timeout=12) as stream:
        raw = stream.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("upstream archive exceeds read limit")
    return raw


def stamp(value):
    moment = datetime.fromisoformat(value)
    if moment.utcoffset() is None:
        raise ValueError("timestamp lacks UTC offset")
    return moment


def fresh(row, field, now):
    return stamp(row[field]) <= now


def filter_rows(key, rows, assets, now):
    valid = []
    for row in rows:
        try:
            if key == "official":
                if (not fresh(row, "first_seen_at", now)
                        or stamp(row["release"]["release_at"]) > stamp(row["first_seen_at"])):
                    continue
            elif key.endswith("_expectations"):
                observed = row.get("observed_at")
                if not observed or not stamp(observed) < stamp(row["release_at"]) or not stamp(observed) <= now:
                    continue
                kind = row.get("record", row.get("kind", "")).upper()
                if kind not in ("EXPECTATION", "SURPRISE"):
                    continue
                if kind == "SURPRISE" and stamp(row["release_at"]) > now:
                    continue
            elif key.endswith("_reactions"):
                if (assets is not None and row["instrument"] not in assets) or not fresh(row, "observed_at", now):
                    continue
                if stamp(row["release_at"]) > stamp(row["observed_at"]) or row["data"]["status"] != "OBSERVED":
                    continue
            valid.append(row)
        except (ValueError, TypeError, KeyError, AttributeError):
            continue
    if key.endswith("_expectations"):
        order = lambda row: (row["release_at"], row["observed_at"])
    else:
        order = lambda row: row.get("observed_at", row.get("first_seen_at", ""))
    # Preserve only the newest bounded rows. The immutable file reference
    # allows a consumer to audit older data without copying the entire ledger.
    return sorted(valid, key=order)[-240:]


def export(commit, profile, now, reader=read):
    if re.fullmatch(r"[0-9a-f]{40}", commit) is None:
        raise ValueError("evidence must be pinned to a full commit")
    assets = PROFILES[profile]
    def fetch(item):
        key, path = item
        url = BASE + commit + "/" + path
        try:
            raw = reader(url)
            digest = hashlib.sha256(raw).hexdigest()
            if path.endswith(".jsonl"):
                original = [json.loads(row) for row in raw.splitlines() if row.strip()]
                data = filter_rows(key, original, assets, now)
                return key, {"status": "OBSERVED", "url": url, "sha256": digest,
                             "total_rows": len(original), "selected_rows": len(data)}, data
            data = json.loads(raw)
            if key == "coverage":
                observed = stamp(data["observed_at"])
                if observed > now:
                    raise ValueError("future coverage receipt")
                age = (now - observed).total_seconds()
                data["age_seconds"] = int(age)
                if assets is not None:
                    data["cells"] = {interval: {asset: row for asset, row in frame.items() if asset in assets}
                                     for interval, frame in data["cells"].items()}
                status = "CURRENT" if age <= 90 * 60 else "STALE"
            else:
                if any(data.get(k) is not False for k in ("direction_authorized", "paper_approved", "trade_authorized")):
                    raise ValueError("unexpected prospective evidence scope")
                if data.get("research_only") is not True:
                    raise ValueError("expected research-only evidence")
                observed = date.fromisoformat(data["as_of_utc"])
                if observed > now.date():
                    raise ValueError("future research review")
                status = "OBSERVED"
            return key, {"status": status, "url": url, "sha256": digest}, data
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            return key, {"status": "UNAVAILABLE", "url": url, "error_type": type(error).__name__,
                         "http_status": getattr(error, "code", None)}, None
    result = {"schema": "temel-evidence-bridge-v1", "profile": profile, "source_commit": commit,
              "generated_at": now.isoformat(), "research_only": True, "trade_authorized": False,
              "sources": {}, "evidence": {}}
    with ThreadPoolExecutor(max_workers=5) as pool:
        for key, health, data in pool.map(fetch, PATHS.items()):
            result["sources"][key] = health
            if data is not None:
                result["evidence"][key] = data
    result["status"] = ("UNAVAILABLE" if not result["evidence"] else "PARTIAL"
                        if any(row["status"] in ("UNAVAILABLE", "STALE")
                               for row in result["sources"].values()) else "AVAILABLE")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--profile", choices=PROFILES, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    report = export(args.commit, args.profile, datetime.now(timezone.utc))
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "evidence.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    lines = ["## Temel İşlem araştırma kanıtı", "",
             f"Profil **{args.profile}** · Durum **{report['status']}** · Kanıt `{args.commit}`", "",
             "| Kaynak | Durum | Aktarılan kayıt |", "|---|---|---:|"]
    for key, source in report["sources"].items():
        lines.append(f"| {key} | {source['status']} | {source.get('selected_rows', '—')} |")
    (args.out / "summary.md").write_text("\n".join(lines) + "\n")
    if report["status"] == "UNAVAILABLE":
        raise SystemExit("No upstream evidence could be validated")


if __name__ == "__main__":
    main()
