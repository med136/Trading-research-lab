"""Public crypto adaptations of news, analyst and disclosures/large-flow skills.
Context is advisory, not a directional prediction. No credentials or order API."""
import json, math, re, urllib.request, xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

ASSETS={"BTCUSDT":("btc-bitcoin","bitcoin","btc"),"ETHUSDT":("eth-ethereum","ethereum","eth"),"SOLUSDT":("sol-solana","solana","sol"),"BNBUSDT":("bnb-binance-coin","binance","bnb"),"XRPUSDT":("xrp-xrp","ripple","xrp")}
FEEDS=("https://cointelegraph.com/rss","https://www.coindesk.com/arc/outboundfeeds/rss/")
BASE="https://data-api.binance.vision/api/v3/"
def fetch(url):
    req=urllib.request.Request(url,headers={"User-Agent":"CryptoPaperResearch/2.0","Accept":"*/*"})
    with urllib.request.urlopen(req,timeout=12) as r:
        raw=r.read(4_000_001)
    if len(raw)>4_000_000: raise ValueError("response too large")
    return raw
def jget(url): return json.loads(fetch(url))
def iso(s): return datetime.fromisoformat(s.replace("Z","+00:00"))
def safe(fn,*args):
    try: return {"status":"ok","data":fn(*args)}
    except Exception as e: return {"status":"unavailable","error":str(e)[:240]}
def news(url,now):
    root=ET.fromstring(fetch(url))
    if root.tag!="rss" or root.find("channel") is None: raise ValueError("unexpected RSS format")
    items=[]
    for i in root.findall("./channel/item"):
        title=(i.findtext("title") or "").strip()
        link=(i.findtext("link") or "").strip()
        try: stamp=parsedate_to_datetime(i.findtext("pubDate")).astimezone(timezone.utc)
        except (ValueError,TypeError,AttributeError): continue
        if not title or not link.startswith(("https://","http://")) or not 0<=(now-stamp).total_seconds()<=43200: continue
        touched=[s for s,(_,name,ticker) in ASSETS.items() if re.search(r"\b(?:"+re.escape(name)+"|"+ticker+r")\b",title,re.I)]
        tags=[t for t,pat in {"security":r"\bhack|exploit|breach","regulatory":r"\bsec\b|regulat|lawsuit","macro":r"\bfed\b|inflation|interest rate","liquidity":r"liquidat|insolven|bankrupt|depeg"}.items() if re.search(pat,title,re.I)]
        items.append({"title":title[:250],"url":link,"published":stamp.isoformat(),"symbols":touched,"tags":tags})
    return {"source":url,"headlines":sorted(items,key=lambda i:i["published"],reverse=True)[:20],"note":"unverified headlines; not sentiment or confirmed events"}
def fundamentals(symbol,now):
    id=ASSETS[symbol][0]
    d=jget("https://api.coinpaprika.com/v1/tickers/"+id)
    if d.get("id")!=id: raise ValueError("asset identity mismatch")
    age=(now-iso(d["last_updated"])).total_seconds()
    if not -60<=age<=7200: raise ValueError("stale fundamental snapshot")
    q=d["quotes"]["USD"]
    def positive(v):
        if v is None: return None
        v=float(v)
        return v if math.isfinite(v) and v>0 else None
    circ=positive(d.get("circulating_supply")); total=positive(d.get("total_supply")); maximum=positive(d.get("max_supply"))
    cap=positive(q.get("market_cap")); vol=positive(q.get("volume_24h")); price=positive(q.get("price"))
    if cap is None or price is None: raise ValueError("missing market cap or price")
    return {"source":"https://api.coinpaprika.com/v1/tickers/"+id,"asof":d["last_updated"],"market_cap_usd":cap,"volume_24h_usd":vol,"circulating_supply":circ,"total_supply":total,"max_supply":maximum,"circulating_to_max":circ/maximum if circ and maximum else None,"volume_to_cap":vol/cap if vol else None,"note":"market/token supply metrics; missing supply remains null; not earnings or intrinsic valuation"}
def large_prints(symbol,now):
    rows=jget(BASE+"aggTrades?symbol="+symbol+"&limit=1000")
    if not isinstance(rows,list) or not rows: raise ValueError("empty aggregate trades")
    stamp=int(now.timestamp()*1000)
    parsed=[(int(r["a"]),int(r["T"]),float(r["p"])*float(r["q"]),r["m"]) for r in rows]
    if any(not math.isfinite(v) or v<=0 or not isinstance(m,bool) for _,_,v,m in parsed): raise ValueError("invalid aggregate trades")
    if not -60000<=stamp-max(t for _,t,_,_ in parsed)<=300000: raise ValueError("stale aggregate trades")
    large=[(i,t,v,m) for i,t,v,m in parsed if v>=100000]
    buy=sum(v for _,_,v,m in large if not m); sell=sum(v for _,_,v,m in large if m)
    return {"source":BASE+"aggTrades","sample_count":len(parsed),"first_ms":min(t for _,t,_,_ in parsed),"last_ms":max(t for _,t,_,_ in parsed),"threshold_usdt":100000,"large_count":len(large),"taker_buy_usdt":buy,"taker_sell_usdt":sell,"net_taker_usdt":buy-sell,"largest_usdt":max(v for _,_,v,_ in parsed),"note":"exchange aggregate-print proxy only; no wallet identity, no full-hour coverage"}
def collect(now,previous=None):
    tasks=[("news",url,news,(url,now)) for url in FEEDS]
    tasks += [("fundamentals",s,fundamentals,(s,now)) for s in ASSETS]
    tasks += [("whales",s,large_prints,(s,now)) for s in ASSETS]
    result={"news":{},"fundamentals":{},"whales":{}}
    with ThreadPoolExecutor(max_workers=5) as pool:
        futures=[(g,k,pool.submit(safe,fn,*args)) for g,k,fn,args in tasks]
        for g,k,f in futures: result[g][k]=f.result()
    seen=set((previous or {}).get("seen_news",[]))
    fresh=[]
    for feed in result["news"].values():
        if feed["status"]!="ok": continue
        for item in feed["data"]["headlines"]:
            if item["url"] not in seen: fresh.append(item); seen.add(item["url"])
    result["fresh_news"]=fresh
    old=(previous or {}).get("seen_news",[])
    result["seen_news"]=list(dict.fromkeys(old+[i["url"] for i in fresh]))[-500:]
    result["observed_at"]=datetime.now(timezone.utc).isoformat()
    return result

def risk_gate(p,cash,equity,day_start,fee,slip):
    """Independent exact ticket check; exits are never blocked."""
    if not p or not all(math.isfinite(p[k]) for k in ("entry","stop","target","qty","cost","planned_risk")): return "BLOCK invalid ticket"
    if not 0<p["stop"]<p["entry"]<p["target"] or p["qty"]<=0: return "BLOCK invalid bracket"
    cost=p["qty"]*p["entry"]*(1+fee)
    loss=cost-p["qty"]*p["stop"]*(1-slip)*(1-fee)
    gain=p["qty"]*p["target"]*(1-slip)*(1-fee)-cost
    if abs(cost-p["cost"])>1e-7 or abs(loss-p["planned_risk"])>1e-7: return "BLOCK inconsistent ticket"
    if cost>cash+1e-8 or p["qty"]*p["entry"]<5: return "BLOCK budget"
    if loss<=0 or loss>equity*.01+1e-8 or loss>equity-day_start*.98+1e-8: return "BLOCK loss budget"
    if gain+1e-8<2*loss: return "BLOCK reward/risk"
    return "PASS"

def historical(bars,scan,plan,fee,slip):
    """Independent historical signal episodes; not a portfolio backtest.
    Closed bar signal, next open entry proxy, then hourly close exits for 24h.
    Overlapping episodes allowed; no future bars used by scanner."""
    episodes=[]
    for i in range(199,len(bars)-25):
        if not scan(bars[max(0,i-249):i+1])["signal"]: continue
        quote=bars[i+1][1]
        if abs(quote/bars[i][4]-1)>.005: continue
        p=plan(100,100,quote)
        if not p: continue
        outcome="timeout"; exit_quote=bars[i+24][4]
        for b in bars[i+1:i+25]:
            q=b[4]
            if q<=p["stop"]: outcome="stop";exit_quote=q;break
            if q>=p["target"]: outcome="target";exit_quote=q;break
        net=p["qty"]*exit_quote*(1-slip)*(1-fee)-p["cost"]
        episodes.append((outcome,net/p["planned_risk"]))
    n=len(episodes)
    return {"episodes":n,"target":sum(x=="target" for x,_ in episodes),"stop":sum(x=="stop" for x,_ in episodes),"timeout":sum(x=="timeout" for x,_ in episodes),"mean_net_R":sum(r for _,r in episodes)/n if n else None,"bars":len(bars),"first_ms":bars[0][0],"last_ms":bars[-1][0],"method":"independent overlapping hourly episodes; next open proxy; 24h close-only; no portfolio or historical news"}
