"""Forward-only, public market data, simulated spot fills. No trading endpoints."""
import json, math, os, random, statistics, sys, urllib.request
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from pathlib import Path
from skill_context import collect, historical, risk_gate

ROOT = Path(__file__).resolve().parent
STATE = ROOT / "state.json"
SYMBOLS = ("BTCUSDT","ETHUSDT","SOLUSDT","BNBUSDT","XRPUSDT")
BASE = "https://data-api.binance.vision/api/v3/"
FEE, SLIP = .001, .0005
HOUR = 3600000
def utc():
    return datetime.now(timezone.utc)
def api(endpoint):
    req = urllib.request.Request(BASE + endpoint, headers={"User-Agent":"crypto-paper-research/1.0"})
    with urllib.request.urlopen(req, timeout=20) as response:
        return json.load(response)
def market(symbol, now):
    rows = api("klines?symbol="+symbol+"&interval=1h&limit=1000")
    cutoff = int(now.timestamp()*1000)
    rows = [r for r in rows if int(r[6]) < cutoff]
    bars = [(int(r[0]), *map(float, r[1:6])) for r in rows]
    if len(bars)<200 or any(b[0]-a[0]!=HOUR for a,b in zip(bars,bars[1:])):
        raise ValueError("missing or nonconsecutive bars")
    if bars[-1][0] != (cutoff//HOUR-1)*HOUR:
        raise ValueError("stale completed candle")
    for _,o,h,l,c,v in bars:
        if not all(math.isfinite(x) for x in (o,h,l,c,v)) or min(o,h,l,c)<=0 or v<0 or h<max(o,c,l) or l>min(o,c,h):
            raise ValueError("invalid OHLCV")
    quote = float(api("ticker/price?symbol="+symbol)["price"])
    if not math.isfinite(quote) or quote <= 0: raise ValueError("invalid quote")
    return bars, quote
def ema(xs,n):
    a=2/(n+1); y=statistics.mean(xs[:n])
    for x in xs[n:]: y=a*x+(1-a)*y
    return y
def rsi(xs,n=14):
    ds=[b-a for a,b in zip(xs,xs[1:])]
    g=statistics.mean([max(x,0) for x in ds[:n]])
    l=statistics.mean([max(-x,0) for x in ds[:n]])
    for d in ds[n:]:
        g=(g*(n-1)+max(d,0))/n; l=(l*(n-1)+max(-d,0))/n
    return 50 if g==l==0 else (100 if l==0 else 100-100/(1+g/l))
def scan(bars):
    xs=[b[4] for b in bars]; vol=[b[5] for b in bars]
    baseline=statistics.mean(vol[-21:-1])
    vr=vol[-1]/baseline if baseline else 0
    e=ema(xs,50); r=rsi(xs)
    breakout=xs[-1]/max(b[2] for b in bars[-21:-1])-1
    return {"ema50":e,"rsi14":r,"volume_ratio":vr,"breakout":breakout,
        "signal":xs[-1]>e and breakout>0 and 50<=r<=75 and vr>=1.2}
def plan(cash,equity,quote):
    entry=quote*(1+SLIP); stop=entry*.98
    cost=entry*(1+FEE)
    stop_net=stop*(1-SLIP)*(1-FEE)
    risk=cost-stop_net
    target=(cost+2*risk)/((1-SLIP)*(1-FEE))
    qty=min(equity*.01/risk,cash/cost)
    if qty*entry<5: return None
    return {"entry":entry,"stop":stop,"target":target,"qty":qty,"cost":qty*cost,"planned_risk":qty*risk}
def time_machine(bars, quote, p):
    # Exploratory IID historical return bootstrap. Not calibrated odds or a backtest.
    xs=[b[4] for b in bars]
    changes=[math.log(b/a) for a,b in zip(xs,xs[1:])]
    rng=random.Random(2718); up=down=0
    for _ in range(10000):
        v=quote
        for i in range(24):
            v*=math.exp(rng.choice(changes))
            if v<=p["stop"]: down+=1; break
            if v>=p["target"]: up+=1; break
    return {"paths":10000,"hours":24,"target_first":up,"stop_first":down,"neither":10000-up-down,"method":"IID bootstrap, close-only diagnostic; not calibrated"}
def initial(now):
    return {"initial_usd":100.0,"cash":100.0,"position":None,"equity":100.0,"peak":100.0,
      "drawdown":0.0,"max_drawdown":0.0,"day":now.astimezone(ZoneInfo("Africa/Casablanca")).date().isoformat(),
      "day_start_equity":100.0,"started_at":now.isoformat(),"last_bar":None,"trades":[],"runs":[]}
def step(state, data, errors, now, context=None):
    stamp=now.isoformat(); day=now.astimezone(ZoneInfo("Africa/Casablanca")).date().isoformat()
    bar=int(now.timestamp()*1000)//HOUR*HOUR-HOUR
    if state["last_bar"] is not None and bar<=state["last_bar"]: return state
    pos=state["position"]; cash=state["cash"]; marks={}
    for s,(bars,q) in data.items():
        marks[s]={"quote":q,**scan(bars)}
    equity=cash if not pos else cash+pos["qty"]*data[pos["symbol"]][1]*(1-SLIP)*(1-FEE) if pos["symbol"] in data else None
    if day!=state["day"] and equity is not None:
        state["day"]=day; state["day_start_equity"]=equity
    gap=state["last_bar"] is not None and bar-state["last_bar"]!=HOUR
    action="WAIT"; diagnostic=None; risk_checks={}; alerts=[]
    if pos and pos["symbol"] in data:
        q=data[pos["symbol"]][1]
        reason="stop" if q<=pos["stop"] else "target" if q>=pos["target"] else None
        if reason is None and equity is not None and day==state["day"] and equity<=state["day_start_equity"]*.98:
            reason="daily_loss_guard"
        if reason:
            fill=q*(1-SLIP); gross=pos["qty"]*fill; fee=gross*FEE; proceeds=gross-fee
            state["trades"].append({"at":stamp,"side":"SELL","symbol":pos["symbol"],"price":fill,"qty":pos["qty"],"fee":fee,"net_pnl":proceeds-pos["cost"],"reason":reason})
            cash+=proceeds; pos=None; equity=cash; action="SELL"
            alerts.append({"type":"EXIT","symbol":state["trades"][-1]["symbol"],"reason":reason,"at":stamp})
    if action=="WAIT" and not pos and not gap and not errors and state["last_bar"] is not None and equity is not None and day==state["day"] and equity>state["day_start_equity"]*.98:
        candidates=sorted((s for s in marks if marks[s]["signal"]),key=lambda s:(-marks[s]["volume_ratio"],s))
        for s in candidates:
            bars,q=data[s]
            if abs(q/bars[-1][4]-1)>.005: continue
            p=plan(cash,equity,q)
            if not p: continue
            risk_checks[s]=risk_gate(p,cash,equity,state["day_start_equity"],FEE,SLIP)
            if risk_checks[s]!="PASS": continue
            diagnostic=time_machine(bars,q,p)
            diagnostic["historical"]=historical(bars,scan,plan,FEE,SLIP)
            pos={"symbol":s,**p,"opened_at":stamp}
            cash-=p["cost"]; equity=cash+p["qty"]*q*(1-SLIP)*(1-FEE)
            state["trades"].append({"at":stamp,"side":"BUY","symbol":s,"price":p["entry"],"qty":p["qty"],"fee":p["qty"]*p["entry"]*FEE,"stop":p["stop"],"target":p["target"],"planned_risk":p["planned_risk"]})
            action="BUY"; alerts.append({"type":"ENTRY","symbol":s,"stop":p["stop"],"target":p["target"],"at":stamp}); break
    state.update(cash=cash,position=pos,equity=equity,last_bar=bar)
    if equity is not None:
        state["peak"]=max(state["peak"],equity)
        state["drawdown"]=1-equity/state["peak"]
        state["max_drawdown"]=max(state["max_drawdown"],state["drawdown"])
    state["runs"].append({"at":stamp,"local_day":day,"bar_open_ms":bar,"action":action,"equity":equity,"data_errors":errors,"missed_bar_gap":gap,
       "marks":marks,"monte_carlo":diagnostic,"news":context.get("news",{}) if context else "not collected","fundamentals":context.get("fundamentals",{}) if context else "not collected","whales":context.get("whales",{}) if context else "not collected","fresh_news":context.get("fresh_news",[]) if context else [],"risk_checks":risk_checks,"alerts":alerts,"alert_mode":"sampled hourly; not continuous","context_policy":"advisory only; no inferred sentiment or wallet identity"})
    return state
def main():
    now=utc(); s=json.loads(STATE.read_text()) if STATE.exists() else initial(now)
    context=collect(now,s.get("latest_skill_context"))
    s["latest_skill_context"]=context
    now=utc()
    data={}; errors={}
    for symbol in SYMBOLS:
        try: data[symbol]=market(symbol,now)
        except Exception as e: errors[symbol]=str(e)
    s=step(s,data,errors,now,context)
    tmp=STATE.with_suffix(".tmp"); tmp.write_text(json.dumps(s,indent=2,allow_nan=False)+"\n"); os.replace(tmp,STATE)
    print(json.dumps(s["runs"][-1] if s["runs"] else {},indent=2))
if __name__=="__main__": main()
