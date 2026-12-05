"""Public read-only fiscal context, separate from all trading and strategy gates."""
import hashlib,json
from datetime import datetime,timezone,timedelta
from urllib.request import urlopen,Request

GCR='https://raw.githubusercontent.com/evsayar33-oss/global_capital_radar/main/history/usd_fiscal_stablecoin/regime_v2/'
AUDIT='https://raw.githubusercontent.com/evsayar33-oss/quant_superlab/main/decisions/usd/fiscal_regime_audit.json'
AXES={'temel_islem':['USD_EXTERNAL_FX','USD_DOMESTIC_REAL_VALUE','USD_OFFICIAL_RESERVE_DEMAND','USD_PRIVATE_GLOBAL_DEMAND','USD_STABLECOIN_DEMAND','UST_SHORT_END_DEMAND','UST_DURATION_RISK','USD_FUNDING_STRESS','US_FISCAL_SUSTAINABILITY']}
LIMIT=2*1024*1024
def digest(x):return hashlib.sha256(json.dumps(x,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
def valid(x,s):return x.get('schema')==s and x.get('research_only') is True and x.get('trade_authorized') is False and x.get('paper_approved') is False and x.get('sha256')==digest({k:v for k,v in x.items() if k!='sha256'})
def read(url):
 with urlopen(Request(url,headers={'User-Agent':'public-fiscal-research/2'}),timeout=10) as r:b=r.read(LIMIT+1)
 if len(b)>LIMIT:raise ValueError('bounded receipt exceeded')
 return json.loads(b)
def clock(x):
 d=datetime.fromisoformat(x)
 if d.utcoffset()!=timedelta(0):raise ValueError('non UTC clock')
 return d
def reference(repo,now,reader=read):
 base={'repo':repo,'research_only':True,'trade_authorized':False,'paper_approved':False,'direction_authorized':False,'status':'UNVERIFIED_OR_MISSING','selected_axes':AXES[repo]}
 try:
  r,a,s=reader(GCR+'latest.json'),reader(AUDIT),reader(GCR+'summary.json')
  if not valid(r,'GCR.usd-regime.v2') or not valid(s,'GCR.usd-regime.v2') or not valid(a,'QS.usd-regime-audit.v2'):return base
  if a.get('status')!='VERIFIED_RESEARCH_ONLY' or a.get('source_event_sha256')!=r['sha256'] or a.get('source_summary_sha256')!=s['sha256'] or s.get('latest_event_sha256')!=r['sha256']:return {**base,'status':'WAITING_MATCHED_INDEPENDENT_AUDIT'}
  t,at=clock(r['observed_at']),clock(a['checked_at'])
  if not t<=at<=now or now-t>timedelta(days=3):return {**base,'status':'STALE_OR_FUTURE'}
  key=digest({'features':r['features'],'event_keys':r['event_keys'],'marks':r['market_values'],'errors':r['source_errors'],'source_periods':{k:[v['period_end'],v['values']] for k,v in r['sources'].items()}})[:16]
  u=GCR+'events/'+r['observed_at'][:10]+'-'+key+'.json'
  if reader(u)!=r:return base
  return {**base,'status':'VERIFIED_RESEARCH_ONLY','source_status':r['status'],'source_event_sha256':r['sha256'],'source_summary_sha256':s['sha256'],'audit_sha256':a['sha256'],'event_url':u,'observed_at':r['observed_at'],'audit_checked_at':a['checked_at'],'context':{k:r['regimes'][k] for k in AXES[repo]},'missing_features':r['missing_features'],'feature_event_keys':{k:v for k,v in r['event_keys'].items() if any(k in r['regimes'][axis]['available'] for axis in AXES[repo])}}
 except (OSError,ValueError,TypeError,KeyError,AttributeError):return base
