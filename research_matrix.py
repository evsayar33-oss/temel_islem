"""Frozen prospective research rules. One compact input/mask per original observation.
These are hypotheses about future candle sign, NOT trade or causal signals."""
from collections import defaultdict
import hashlib
import inspect
import json
from datetime import datetime, timezone
from math import isfinite
from statistics import median

VERSION = 1
FACTORS = ("dollar_index","treasury_10y_futures","implied_volatility","fed_funds_expectation_proxy",
           "equity_risk_proxy","wti","gasoline","copper")
RULES = ("persistence","reversal","breakout","breakout_reverse","large_move_continue","large_move_reverse",
         "volume_confirm","volume_reverse") + tuple(
    f"{lane}_flow_{limit}_{way}" for lane in ("spot","futures") for limit in (10,20,35)
    for way in ("continue","reverse")) + (
    "spot_lagged","spot_lagged_reverse","futures_lagged","futures_lagged_reverse",
    "flow_agreement","flow_agreement_reverse","flow_disagreement_spot","flow_disagreement_futures",
    "breakout_flow_agreement","breakout_flow_conflict","event_direction","event_reverse") + tuple(
    f"{factor}_{way}" for factor in FACTORS for way in ("component_continue","component_reverse")) + (
    "factor_consensus","factor_consensus_reverse","technical_factor_agreement","technical_factor_conflict")
COSTS = (0, 2, 5, 10)

def sign(x):
    return (x > 0) - (x < 0)

def number(x):
    return round(x, 6) if type(x) in (float,int) and isfinite(x) else None

def inputs(report, primary=None):
    candle = report["candle"]
    drivers = report["drivers"]
    tech = drivers.get("technical", {})
    primary = primary or ("spot" if "spot" in report.get("source_status",{}) and report["source_status"]["spot"].get("provider") == "Binance Spot" else "futures")
    data = {"r": number(candle["return_bps"]), "b": tech.get("direction",0),
            "m": number(tech.get("median_abs_move_bps")),
            "v": number(drivers.get(primary,{}).get("volume_vs_prior_20_median"))}
    for lane, short in (("spot","s"),("futures","f")):
        data[short] = number(drivers.get(lane,{}).get("taker_imbalance"))
        model = report.get("preceding_flow_associations",{}).get(lane,{})
        data[short+"b"] = number(model.get("beta")) if model.get("status")=="PRIOR_ASSOCIATION_VALIDATED" else None
    # Current factor components are descriptive; extending their direction is a new,
    # deliberately unvalidated forward hypothesis, not a contemporaneous model result.
    data["x"] = {str(i):[number(model.get(k)) for k in ("estimated_component_bps","beta","factor_value","holdout_improvement","training_samples","winning_folds")]
                 for i,k in enumerate(FACTORS)
                 if (model:=report.get("cross_market_associations",{}).get(k,{})).get("status")=="PRIOR_ASSOCIATION_VALIDATED"}
    events = {item["id"]:item for driver in drivers.values() for item in driver.get("events",[])
              if item.get("direction") in (-1,1)}
    directions = {item["direction"] for item in events.values()}
    data["e"] = next(iter(directions)) if len(directions)==1 else 0
    if events:
        data["ei"] = sorted(events)
    return data

def masks(data):
    signals = {}
    r,b,m,v = (data[k] for k in ("r","b","m","v"))
    z = sign(r)
    def pair(name, inverse, value):
        if value:
            signals[name], signals[inverse] = value, -value
    pair("persistence","reversal",z)
    pair("breakout","breakout_reverse",b)
    if m is not None and m>0 and abs(r)>=2*m:
        pair("large_move_continue","large_move_reverse",z)
    if v is not None and v>=1.5:
        pair("volume_confirm","volume_reverse",z)
    for lane,short in (("spot","s"),("futures","f")):
        p = data[short]
        if p is None:
            continue
        for limit in (10,20,35):
            if abs(p)>=limit/100:
                pair(f"{lane}_flow_{limit}_continue",f"{lane}_flow_{limit}_reverse",sign(p))
        if data[short+"b"] is not None and abs(p)>=.1:
            pair(lane+"_lagged",lane+"_lagged_reverse",sign(p*data[short+"b"]))
    s,f = (sign(data[k]) if data[k] is not None and abs(data[k])>=.1 else 0 for k in ("s","f"))
    if s and f:
        if s==f:
            pair("flow_agreement","flow_agreement_reverse",s)
        else:
            signals.update(flow_disagreement_spot=s, flow_disagreement_futures=f)
    if b and (s or f):
        if all(x==b for x in (s,f) if x):
            signals["breakout_flow_agreement"]=b
        elif any(x==-b for x in (s,f)):
            signals["breakout_flow_conflict"]=-b
    pair("event_direction","event_reverse",data["e"])
    factors=[]
    for i,k in enumerate(FACTORS):
        item=data["x"].get(str(i))
        x=item[0] if item else None
        if x is not None and x:
            d=sign(x); factors.append(d)
            pair(k+"_component_continue",k+"_component_reverse",d)
    if len(factors)>=2 and abs(sum(factors))==len(factors):
        d=factors[0]
        pair("factor_consensus","factor_consensus_reverse",d)
        if b:
            signals["technical_factor_agreement" if b==d else "technical_factor_conflict"]=d
    return tuple(sum(1<<i for i,k in enumerate(RULES) if signals.get(k)==d) for d in (1,-1))

# Freeze the actual input and mask implementation, not just the rule names.
# A changed definition must not silently accrue evidence to an old lock.
RULE_SPEC_SHA256 = hashlib.sha256(json.dumps(
    [VERSION,RULES,FACTORS,*(inspect.getsource(f) for f in (sign,number,inputs,masks))],
    ensure_ascii=False,separators=(",",":")).encode()).hexdigest()

def lock(report, context=None, primary=None):
    data=inputs(report,primary)
    long,short=masks(data)
    row={"v":VERSION,"x":data,"l":long,"s":short,"rule_spec_sha256":RULE_SPEC_SHA256}
    if context:
        row["context"]=context
    return row

def validate(row):
    if row["v"] != VERSION or row.get("rule_spec_sha256",RULE_SPEC_SHA256)!=RULE_SPEC_SHA256:
        return False
    return (row["l"],row["s"])==masks(row["x"]) and not row["l"] & row["s"]

def performance(originals, outcomes, *, detail=True):
    """Separate provider, symbol, timeframe and rule. Day-level blocks mitigate
    clustered samples; never call an exploratory comparison proven or executable."""
    groups=defaultdict(lambda:defaultdict(lambda:[0,0.0,0,0,0]))
    macro=defaultdict(dict)
    observed=defaultdict(int)
    for key,row in originals.items():
        research=row.get("research")
        outcome=outcomes.get(key,{})
        if not research or research["v"]!=VERSION or outcome.get("status")!="GRADED":
            continue
        actual=outcome["return_bps"]
        day=row["observed_at"][:10]
        g=(row["asset"],row["interval"],*row["instrument"])
        observed[g]+=1
        context=research.get("context",{})
        if context.get("usd_event"):
            # Never multiply a slow macro release by the number of intraday bars.
            event=context["usd_event"]
            current=macro[g].get(event)
            sample=(row["observed_at"],actual,context.get("usd_receipt"))
            if current is None or sample[0]<current[0]:
                macro[g][event]=sample
        base=sign(row["anchor_return_bps"])
        for i,rule in enumerate(RULES):
            d=1 if research["l"]&(1<<i) else -1 if research["s"]&(1<<i) else 0
            if d:
                values=groups[(*g,rule)][day]
                values[0]+=1
                values[1]+=actual*d
                values[2]+=int(d==sign(actual))
                values[3]+=int(base==sign(actual))
                values[4]+=int(-base==sign(actual))
    results=[]
    for group,rows in sorted(groups.items()):
        days=sorted(rows)
        def stats(block):
            count=sum(x[0] for x in block)
            gross=sum(x[1] for x in block)/count
            return {"n":count,"hit":round(sum(x[2] for x in block)/count,6),
                    "persistence":round(sum(x[3] for x in block)/count,6),
                    "reversal":round(sum(x[4] for x in block)/count,6),
                    "net_bps":[round(gross-c,6) for c in COSTS]}
        all_stats=stats([rows[day] for day in days])
        bins=[days[len(days)*i//3:len(days)*(i+1)//3] for i in range(3)]
        blocks=[stats([rows[day] for day in dates]) for dates in bins if dates]
        enough=len(blocks)==3 and all(b["n"]>=20 for b in blocks)
        positive=enough and all(b["hit"]>max(.5,b["persistence"],b["reversal"]) and b["net_bps"][2]>0 for b in blocks)
        negative=enough and all(b["net_bps"][2]<=0 for b in blocks)
        status="POSITIVE_RESEARCH_CANDIDATE" if positive else "NEGATIVE_AT_5BPS" if negative else "MIXED" if enough else "INSUFFICIENT"
        # Inactive and unavailable rules cannot be distinguished from the frozen masks.
        # Denominator is all graded observations, not time in market.
        total=observed[group[:-1]]
        results.append({"group":list(group),"status":status,"days":len(days),**all_stats,"blocks":blocks,
                        "graded_observations":total,"active_among_graded_fraction":all_stats["n"]/total if total else None})
    return {"version":VERSION,"rule_count":len(RULES),"cost_scenarios_bps":list(COSTS),
            "research_only":True,"trade_authorized":False,"paper_approved":False,
            "causal_attribution":"UNRESOLVED","groups":results,
            "macro_cohorts":[{"group":list(g),"distinct_events":len(rows),
                              "mean_first_target_bps":round(sum(x[1] for x in rows.values())/len(rows),6),
                              "status":"DESCRIPTIVE_ONLY"} for g,rows in sorted(macro.items())]}


# Fixed feature thresholds: compare high/low states descriptively, not as a
# universal market direction. Each upstream source event counts at most once.
MACRO_THRESHOLDS = {
    "nominal_usd_7d_pct":0, "real_usd_3m_pct":0, "real_usd_12m_pct":0,
    "usd_purchasing_power_yoy_pct":0, "cofer_usd_share_change_pp":0,
    "foreign_official_tic_usd":0, "foreign_private_tic_usd":0,
    "stablecoin_supply_change_7d_pct":0, "issuer_direct_ust_delta_usd":0,
    "usdt_depeg_bp":0, "usdc_depeg_bp":0, "funding_stress_z":0,
    "term_curve_bp":0, "term_premium_pct":0, "primary_balance_gdp_pct":0,
    "r_minus_g_pp":0, "bill_absorption_pct":0, "net_bill_stock_change_usd":0,
    "auction_bid_to_cover":2, "token_hhi":.25, "inflation_expectation_pct":2,
    "real_yield_pct":0, "repo_policy_bp":0
}

def slow_cohorts(root, originals, outcomes):
    import json
    from hashlib import sha256
    from research_context import canonical
    cache, samples = {}, {}
    for key, row in sorted(originals.items(), key=lambda item:item[1]["observed_at"]):
        result=outcomes.get(key,{})
        if result.get("status")!="GRADED":
            continue
        ctx=row.get("research",{}).get("context",{})
        g=(row["asset"],row["interval"],*row["instrument"])
        candidates=[]
        for field,folder in (("usd_receipt","usd/receipts"),("fundamental_receipt","fundamentals")):
            rid=ctx.get(field)
            if not rid:
                continue
            path=root/"contexts"/folder/(rid+".json")
            if path not in cache:
                cache[path]=json.loads(path.read_text())
            receipt=cache[path]
            if field=="usd_receipt":
                for axis, data in receipt["context"].items():
                    for feature,value in data["available"].items():
                        eid=receipt.get("feature_event_keys",{}).get(feature)
                        if eid and feature in MACRO_THRESHOLDS and number(value) is not None:
                            candidates.append((axis+":"+feature,eid,sign(value-MACRO_THRESHOLDS[feature])))
            else:
                for category,value in receipt["values"].items():
                    if category=="oil_us_crude_inventory" and row["asset"]=="OIL":
                        z=number(value.get("scaled_deviation"))
                        if z is not None:
                            eid=sha256(canonical([value["series"],value["period_end"],z]).encode()).hexdigest()
                            candidates.append(("oil_inventory_median_deviation",eid,sign(z)))
                    if category=="us_inflation_and_labor":
                        for name,metric in value.get("metrics",{}).items():
                            if name not in ("cpi_monthly_pct","payroll_monthly_change") or metric.get("status")!="OBSERVED":
                                continue
                            eid=sha256(canonical([name,metric["period"],metric["value"]]).encode()).hexdigest()
                            candidates.append((name,eid,sign(metric["value"])))
        for feature,event,side in candidates:
            if side:
                samples.setdefault((*g,feature,event),(side,result["return_bps"]))
    groups=defaultdict(list)
    for (*g,feature,event),(side,value) in samples.items():
        groups[(*g,feature,side)].append(value)
    return [{"group":list(g[:-1]),"side":"ABOVE_THRESHOLD" if g[-1]>0 else "BELOW_THRESHOLD",
             "distinct_source_events":len(values),"mean_target_bps":round(sum(values)/len(values),6),
             "mean_abs_target_bps":round(sum(map(abs,values))/len(values),6),
             "status":"DESCRIPTIVE_ONLY"} for g,values in sorted(groups.items())]
