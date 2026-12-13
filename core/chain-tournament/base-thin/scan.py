#!/usr/bin/env python3
"""Base thin/new Aero 24h tournament scan. Paper/read-only.
Actual Aero fee() at trigger via archive eth_call batch (never median).
Episodes not rows. Exact quoter two-leg re-sim stratified sample.
Bars (task, pre-written): advance exact +2 >=$2 in >=10% episodes,
median positive >=$2, >=20 episodes; kill <3% or median negative
across strata or <10 episodes.
"""
import json, math, os, statistics, time, urllib.request, urllib.error, collections, itertools, gzip, subprocess
RPC="https://base-rpc.publicnode.com"
DIR=os.path.dirname(os.path.abspath(__file__))
SWAP="0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"  # verified Swap topic
# correct topic computed in historical_replay; hardcode verified:
# Actually use known Uniswap V3 Swap topic:
UNI_QUOTER="0x3d4e44Eb1374240CE5F1B871ab261CD16335B76a"
METAQUOTER="0x1dDfeC5058180C207F55BB77D95AcDd0d8227868"
def _curl(payload):
 r=subprocess.run(["curl","-s","--max-time","90",RPC,"-H","content-type: application/json","-d",json.dumps(payload)],capture_output=True,text=True)
 if r.returncode!=0: raise RuntimeError(r.stderr[:300])
 return json.loads(r.stdout)
def rpc(method,params,retries=5):
 for i in range(retries):
  try:
   r=_curl({"jsonrpc":"2.0","id":1,"method":method,"params":params})
   if "error" in r: raise RuntimeError(str(r["error"])[:300])
   return r["result"]
  except Exception as e:
   if i==retries-1: raise
   time.sleep(20 if "429" in str(e) else 3*(i+1))
def batch(calls):
 out=[]
 for s in range(0,len(calls),25):
  chunk=calls[s:s+25]
  for attempt in range(5):
   try:
    r=_curl([{"jsonrpc":"2.0","id":i,"method":m,"params":p} for i,(m,p) in enumerate(chunk)])
    r=sorted(r,key=lambda x:x["id"])
    vals=[]
    for (m,p),x in zip(chunk,r):
     v=x.get("result")
     if v is None:
      try: v=rpc(m,p)
      except Exception: v=None
     vals.append(v)
    out += vals; break
   except Exception as e:
    if attempt==4: raise
    time.sleep(20 if "429" in str(e) else 3*(attempt+1))
  time.sleep(0.3)
 return out
def enc_addr(a): return a.lower().replace("0x","").rjust(64,"0")
def enc_uint(x): return format(int(x),"064x")
def main():
 # fix swap topic via keccak from paper_arbitrage if available
 global SWAP
 import sys; sys.path.insert(0,os.path.expanduser("~/workspace/verithread/core"))
 try:
  from paper_arbitrage import keccak256
  SWAP="0x"+keccak256(b"Swap(address,address,int256,int256,uint160,uint128,int24)").hex()
 except Exception as e: print("keccak fallback",e)
 scr=json.load(open(os.path.join(DIR,"screening.json")))
 tokens={a.lower():v for a,v in scr["tokens"].items()} if isinstance(scr.get("tokens"),dict) else {}
 # tokens may be list
 if isinstance(scr.get("tokens"),list):
  tokens={t["address"].lower():t for t in scr["tokens"]}
 print("tokens",tokens)
 pools={}
 routes=[]
 for r in scr["pinned_routes"]:
  ps=[]
  for p in r["pools"]:
   pools[p["pool"].lower()]={**p,"route":r["route"]}
   ps.append(p["pool"].lower())
  for a,b in itertools.combinations(ps,2):
   routes.append({"route":r["route"],"tier":r["tier"],"a":a,"b":b})
 print("routes",len(routes),"pools",len(pools))
 latest=int(rpc("eth_blockNumber",[]),16)
 end=latest-5; start=end-432000+1
 _cache=os.path.join(DIR,"logs_cache.json.gz")
 if os.path.exists(_cache):
  _d=json.load(gzip.open(_cache,"rt")); start,end=_d["start"],_d["end"]
 print("window",start,end)
 cache=os.path.join(DIR,"logs_cache.json.gz")
 if os.path.exists(cache):
  data=json.load(gzip.open(cache,"rt"))
  if data["start"]!=start or data["end"]!=end: data=None
 else: data=None
 if not data:
  logs=[]; chunks=0; errors=0
  addrs=list(pools.keys())
  groups=[addrs[i:i+10] for i in range(0,len(addrs),10)]
  for s in range(start,end+1,5000):
   e=min(s+4999,end); ls=[]
   for g in groups:
    try: ls+=rpc("eth_getLogs",[{"fromBlock":hex(s),"toBlock":hex(e),"address":g,"topics":[SWAP]}])
    except Exception as ex:
     errors+=1; print("chunk err",s,ex)
   logs+=ls; chunks+=1
   if chunks%20==0: print(chunks,len(logs))
   time.sleep(0.4)
  data={"start":start,"end":end,"chunks":chunks,"errors":errors,"logs":logs}
  json.dump(data,gzip.open(cache,"wt"))
 logs=data["logs"]
 # dedupe
 seen=set(); uniq=[]
 for l in logs:
  k=(l["transactionHash"],l["logIndex"],l["address"].lower())
  if k not in seen: seen.add(k); uniq.append(l)
 logs=sorted(uniq,key=lambda x:(int(x["blockNumber"],16),int(x["logIndex"],16)))
 print("logs",len(logs),"chunks",data["chunks"],"errors",data["errors"])
 def dec(addr):
  t=tokens.get(addr.lower(),{})
  return t.get("decimals_onchain",t.get("decimals",18))
 def sym(addr):
  t=tokens.get(addr.lower(),{}); return t.get("symbol_onchain",t.get("symbol",addr[:8]))
 # pool state events
 events=collections.defaultdict(list)
 for l in logs:
  d=l["data"][2:]; words=[d[i:i+64] for i in range(0,len(d),64)]
  if len(words)<5: continue
  sqrt=int(words[2],16); liq=int(words[3],16)
  p=pools[l["address"].lower()]
  price=(sqrt/2**96)**2*10**(dec(p["token0"])-dec(p["token1"]))  # token1 per token0 human
  events[l["address"].lower()].append({"block":int(l["blockNumber"],16),"idx":int(l["logIndex"],16),"tx":l["transactionHash"],"price":price,"liq":liq,"sqrt":sqrt})
 for v in events.values(): v.sort(key=lambda x:(x["block"],x["idx"]))
 # seed state at start-1 via slot0 for pools with no early event? Use first event as start; evaluations only when both known.
 # Evaluate candidates: gap > fixed fees sum (aero fee >=0 unknown) -> fetch actual
 cand=[]
 route_stats={}
 for rt in routes:
  A=events.get(rt["a"],[]); B=events.get(rt["b"],[])
  # merged timeline
  i=j=0; sa=sb=None; evals=[]
  merged=sorted([(e["block"],e["idx"],"a",e) for e in A]+[(e["block"],e["idx"],"b",e) for e in B])
  for blk,idx,side,e in merged:
   if side=="a": sa=e
   else: sb=e
   if sa and sb:
    gap=10000*math.log(sa["price"]/sb["price"])  # signed bps a vs b
    evals.append({"block":blk,"gap_bps":gap,"pa":sa["price"],"pb":sb["price"],"tx":e["tx"]})
  rt["evals"]=evals
  fixed=sum(pools[x]["fee_bps_snapshot"] for x in (rt["a"],rt["b"]) if pools[x]["venue_verified_onchain"]=="uniswap_v3")
  for ev in evals:
   if abs(ev["gap_bps"])>fixed:  # could be excess>0 depending aero fee
    cand.append({**ev,"route":rt["route"],"tier":rt["tier"],"a":rt["a"],"b":rt["b"]})
 print("candidates gap>fixed",len(cand))
 # actual aero fees for candidates (unique pool,block)
 fee_keys=sorted({(x, c["block"]) for c in cand for x in (c["a"],c["b"]) if pools[x]["venue_verified_onchain"]!="uniswap_v3"})
 print("fee calls",len(fee_keys))
 fees={}
 _fc=os.path.join(DIR,"fee_cache.json")
 _cached=json.load(open(_fc)) if os.path.exists(_fc) else {}
 for p,b in fee_keys:
  if f"{p}:{b}" in _cached: fees[(p,b)]=_cached[f"{p}:{b}"]
 _missing=[k for k in fee_keys if k not in fees]
 print("fee cached",len(fees),"missing",len(_missing))
 if _missing:
  res=batch([("eth_call",[{"to":p,"data":"0xddca3f43"},hex(b)]) for p,b in _missing])
  for (p,b),r in zip(_missing,res):
   fees[(p,b)]=int(r,16)/100 if r else None
   if fees[(p,b)] is not None: _cached[f"{p}:{b}"]=fees[(p,b)]
  json.dump(_cached,open(_fc,"w"))
 print("fee none",sum(1 for v in fees.values() if v is None))
 for c in cand:
  fa=pools[c["a"]]["fee_bps_snapshot"] if pools[c["a"]]["venue_verified_onchain"]=="uniswap_v3" else fees.get((c["a"],c["block"]))
  fb=pools[c["b"]]["fee_bps_snapshot"] if pools[c["b"]]["venue_verified_onchain"]=="uniswap_v3" else fees.get((c["b"],c["block"]))
  c["fee_a_bps"]=fa; c["fee_b_bps"]=fb
  c["excess_bps"]=abs(c["gap_bps"])-(fa or 999)-(fb or 999)
 # approx net upper bound
 sizes=[500,1000,2500,5000,10000]
 for c in cand:
  best=-1e9; bs=None
  for s in sizes:
   net=s*c["excess_bps"]/10000 - s*0.0005 - 0.02 - s*0.0002  # Aave5bp gas buffer2bp
   if net>best: best,bs=net,s
  c["approx_net"]=best; c["approx_size"]=bs
 # episodes per route from evals with actual fee only for cand; non-cand excess<=0 guaranteed? gap<=fixed => excess<0 yes.
 # Build excess series: map block->excess for cand, others negative
 summary_routes=[]
 all_episodes=[]
 for rt in routes:
  cmap={c["block"]:c for c in cand if c["route"]==rt["route"] and c["a"]==rt["a"]}
  eps=[]; cur=None
  for ev in rt["evals"]:
   c=cmap.get(ev["block"])
   excess=c["excess_bps"] if c else -1
   if excess>0:
    if cur is None: cur={"route":rt["route"],"tier":rt["tier"],"a":rt["a"],"b":rt["b"],"start":ev["block"],"end":ev["block"],"rows":[]}
    cur["end"]=ev["block"]; cur["rows"].append(c)
   else:
    if cur: eps.append(cur); cur=None
  if cur: eps.append(cur)
  # would-fire episodes approx>=2
  wf=[e for e in eps if max(r["approx_net"] for r in e["rows"])>=2]
  for e in eps:
   e["best_approx"]=max(r["approx_net"] for r in e["rows"])
   e["first"]=e["rows"][0]
  all_episodes+=eps
  summary_routes.append({"route":rt["route"],"tier":rt["tier"],"a":rt["a"],"b":rt["b"],
   "evals":len(rt["evals"]),"excess_episodes":len(eps),"excess_rows":sum(len(e["rows"]) for e in eps),
   "wf_episodes_approx2":len(wf),"wf_rows_approx2":sum(1 for e in eps for r in e["rows"] if r["approx_net"]>=2),
   "wf_rows_approx10":sum(1 for e in eps for r in e["rows"] if r["approx_net"]>=10),
   "best_approx":max([e["best_approx"] for e in eps],default=None)})
  print(summary_routes[-1])
 # capture lower bound: tx touching both pools +1..+3 after episode first
 tx_pools=collections.defaultdict(set); tx_block={}
 for l in logs:
  tx_pools[l["transactionHash"]].add(l["address"].lower()); tx_block[l["transactionHash"]]=int(l["blockNumber"],16)
 captures=[]
 for e in all_episodes:
  if e["best_approx"]<2: continue
  for tx,ps in tx_pools.items():
   if e["a"] in ps and e["b"] in ps and 1<=tx_block[tx]-e["start"]<=3:
    captures.append({"route":e["route"],"episode_start":e["start"],"tx":tx,"lag":tx_block[tx]-e["start"]})
 # exact sample: all wf episodes first+best, plus stratified excess episodes smaller
 sample=[]
 wf_eps=[e for e in all_episodes if e["best_approx"]>=2]
 for e in wf_eps:
  sample.append(e["first"]); sample.append(max(e["rows"],key=lambda r:r["approx_net"]))
 # add up to 60 non-wf excess episodes stratified by best_approx
 non=sorted([e for e in all_episodes if e["best_approx"]<2],key=lambda e:-e["best_approx"])
 sample += [e["first"] for e in non[::max(1,len(non)//60)][:60]] if non else []
 # dedupe
 seen=set(); samp=[]
 for c in sample:
  k=(c["route"],c["a"],c["block"])
  if k not in seen: seen.add(k); samp.append(c)
 print("exact sample",len(samp),"wf episodes",len(wf_eps))
 # USD prices: stable=1, WETH read approx 1460 labelled; other token via pool price vs quote
 WETH_USD=1460.0
 def token_usd(addr,pool_addr,price):
  s=sym(addr)
  if s in ("USDC","EURC","USDT","DAI","USDbC"): return 1.0
  if s=="WETH": return WETH_USD
  p=pools[pool_addr]
  # price token1 per token0
  if addr.lower()==p["token0"].lower():
   return price*token_usd(p["token1"],pool_addr,price) if sym(p["token1"]) in ("USDC","EURC","WETH") else None
  else:
   return token_usd(p["token0"],pool_addr,price)/price if sym(p["token0"]) in ("USDC","EURC","WETH") else None
 def quote_call(pool,token_in,amount,block):
  p=pools[pool]
  if p["venue_verified_onchain"]=="uniswap_v3":
   # quoteExactInputSingle((tokenIn,tokenOut,amountIn,fee,sqrtPriceLimitX96)) selector c6a5026a
   token_out=p["token1"] if token_in.lower()==p["token0"].lower() else p["token0"]
   data="0xc6a5026a"+enc_addr(token_in)+enc_addr(token_out)+enc_uint(amount)+enc_uint(int(p["fee_bps_snapshot"]*100))+enc_uint(0)
   return ("eth_call",[{"to":UNI_QUOTER,"data":data},hex(block)])
  else:
   # quoteExactInputSingleV3(pool,tokenIn,amountIn,0) 0x0a674142
   data="0x0a674142"+enc_addr(pool)+enc_addr(token_in)+enc_uint(amount)+enc_uint(0)
   return ("eth_call",[{"to":METAQUOTER,"data":data},hex(block)])
 exact=[]
 # For each sample, lags 0,+2 ; direction buy token0 cheap / sell expensive and reverse token1
 jobs=[]
 for c in samp:
  for lag in (0,2):
   blk=c["block"]+lag
   if blk>end: continue
   for size in sizes:
    for dirn in (0,1):
     jobs.append((c,lag,size,dirn))
 # leg1 calls
 leg1=[]
 for c,lag,size,dirn in jobs:
  pA=pools[c["a"]]; 
  # dir0: input token1 into cheap pool (lower price token1/token0), output token0; then sell token0 expensive
  cheap,exp=(c["a"],c["b"]) if c["pa"]<c["pb"] else (c["b"],c["a"])
  start_pool=cheap if dirn==0 else exp
  other_pool=exp if dirn==0 else cheap
  token_in=pools[start_pool]["token1"] if dirn==0 else pools[start_pool]["token0"]
  price_in=token_usd(token_in,start_pool,c["pa"] if start_pool==c["a"] else c["pb"])
  if not price_in: leg1.append(None); continue
  amt=int(size/price_in*10**dec(token_in))
  leg1.append((start_pool,other_pool,token_in,amt,price_in))
 calls=[quote_call(l[0],l[2],l[3],c["block"]+lag) if l else ("eth_blockNumber",[]) for (c,lag,size,dirn),l in zip(jobs,leg1)]
 res1=batch(calls) if calls else []
 leg2=[]; calls2=[]
 for (c,lag,size,dirn),l,r in zip(jobs,leg1,res1):
  if not l or not r or r=="0x":
   leg2.append(None); calls2.append(("eth_blockNumber",[])); continue
  out1=int(r[2:66],16)
  token_mid=pools[l[0]]["token0"] if l[2].lower()==pools[l[0]]["token1"].lower() else pools[l[0]]["token1"]
  leg2.append((out1,token_mid))
  calls2.append(quote_call(l[1],token_mid,out1,c["block"]+lag))
 res2=batch(calls2) if calls2 else []
 best={}
 for (c,lag,size,dirn),l,r2 in zip(jobs,leg1,res2):
  if not l or not r2 or r2=="0x" or int(r2[2:66],16)==0: continue
  out2=int(r2[2:66],16)
  usd_out=out2/10**dec(l[2])*l[4]
  net=usd_out-size-size*0.0005-0.02-size*0.0002
  net_morpho=usd_out-size-0.02-size*0.0002
  k=(c["route"],c["a"],c["block"],lag)
  if k not in best or net>best[k]["exact_net"]:
   best[k]={"route":c["route"],"a":c["a"],"b":c["b"],"block":c["block"],"lag":lag,"size":size,"exact_net":net,"exact_net_morpho0":net_morpho,"approx_net":c["approx_net"],"excess_bps":c["excess_bps"],"fee_a_bps":c["fee_a_bps"],"fee_b_bps":c["fee_b_bps"]}
 exact=list(best.values())
 # episode exact +2: map sample block to episode
 ep_exact=[]
 for e in wf_eps:
  vals=[x for x in exact if x["route"]==e["route"] and x["a"]==e["a"] and x["lag"]==2 and e["start"]<=x["block"]<=e["end"]]
  if vals: ep_exact.append({"route":e["route"],"start":e["start"],"best_exact_2":max(v["exact_net"] for v in vals),"best_approx":e["best_approx"]})
 out={"window":[start,end],"latest":latest,"logs":len(logs),"chunks":data["chunks"],"errors":data["errors"],
  "pools":len(pools),"routes":summary_routes,"candidates":len(cand),"fee_calls":len(fee_keys),
  "episodes_total":len(all_episodes),"wf_episodes":len(wf_eps),"captures_lower_bound":captures,
  "exact_sample":len(samp),"exact":exact,"episode_exact_2":ep_exact,
  "per_pool_logs":dict(collections.Counter(l["address"].lower() for l in logs))}
 json.dump(out,open(os.path.join(DIR,"summary.json"),"w"),indent=1)
 print(json.dumps({k:out[k] for k in ("window","logs","episodes_total","wf_episodes","exact_sample")},indent=1))
 print("episode_exact_2",ep_exact)
 print("exact >=2 +2",[x for x in exact if x["lag"]==2 and x["exact_net"]>=2])
if __name__=="__main__": main()
