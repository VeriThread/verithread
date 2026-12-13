#!/usr/bin/env python3
"""Stage1 episode assignment from cached logs. Paper/read-only."""
import collections, gzip, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scan

def main():
    meta = scan.load_meta(); scan.apply_meta(meta)
    window = json.load(open(os.path.join(scan.DATA_DIR, "window.json")))
    seed_fees = json.load(open(os.path.join(scan.DATA_DIR, "seed_fees.json")))
    logs, _ = scan.load_logs(window)
    swaps = [scan.decode_swap_log(l) for l in logs]
    swaps.sort(key=lambda s: (s["block"], s["tx_index"], s["log_index"]))
    seen=set(); uniq=[]
    for s in swaps:
        k=(s["pool"],s["block"],s["tx"],s["log_index"])
        if k not in seen: seen.add(k); uniq.append(s)
    swaps=uniq
    fees={pid: scan.fee_pips(pid, seed_fees) for pid in scan.POOLS}
    start=window["start"]
    seed={}
    for pid in scan.POOLS:
        c=seed_fees[f"seed:{pid}:{start-1}"]
        seed[pid]={"sqrt_price_x96":c["sqrt_price_x96"],"tick":c["tick"],
                   "liquidity":c["liquidity"],"price":c["price"],"block":start-1}
    wf=[json.loads(l) for l in gzip.open(os.path.join(scan.DATA_DIR,"triggers.jsonl.gz"),"rt")]
    wf_key={}
    for t in wf: wf_key.setdefault((t["route"],t["block"],t["tx"]),[]).append(t)
    episodes=[]  # per route excess>0 contiguous evaluations
    for route_id,pa,pb in scan.ROUTES:
        fa,fb=fees[pa]/100.0,fees[pb]/100.0
        cur={pa:seed[pa],pb:seed[pb]}
        ep=None; ep_idx=-1
        for s in swaps:
            if s["pool"] not in (pa,pb): continue
            cur[s["pool"]]={"sqrt_price_x96":s["sqrt_price_x96"],"tick":s["tick"],
                            "liquidity":s["liquidity"],"price":s["price"],"block":s["block"]}
            gap=scan.gap_bps(cur[pa]["price"],cur[pb]["price"])
            exc=scan.excess_bps(gap,fa,fb)
            if exc>0:
                if ep is None:
                    ep_idx+=1
                    ep={"route":route_id,"episode":ep_idx,"start_block":s["block"],
                        "end_block":s["block"],"evals":0,"max_excess_bps":exc,"wf_rows":[]}
                    episodes.append(ep)
                ep["end_block"]=s["block"]; ep["evals"]+=1
                ep["max_excess_bps"]=max(ep["max_excess_bps"],exc)
                q=wf_key.get((route_id,s["block"],s["tx"]))
                t=q.pop(0) if q else None
                if t is not None:
                    t["episode"]=ep_idx
                    ep["wf_rows"].append({"block":s["block"],"tx":s["tx"],
                        "approx_net":t["approx_best"]["net_morpho0_usd"],
                        "excess_bps":t["excess_bps"],"excess_plus5":t["excess_plus5"],
                        "captured":bool(t["capture"])})
            else:
                ep=None
    out={"episodes":episodes,
         "summary":{}}
    for route_id,_,_ in scan.ROUTES:
        eps=[e for e in episodes if e["route"]==route_id]
        wfe=[e for e in eps if e["wf_rows"]]
        out["summary"][route_id]={
            "excess_episodes":len(eps),"wf_episodes":len(wfe),
            "wf_rows":sum(len(e["wf_rows"]) for e in wfe),
            "wf_rows_per_episode": (sum(len(e["wf_rows"]) for e in wfe)/len(wfe) if wfe else None),
            "median_episode_evals": sorted(e["evals"] for e in eps)[len(eps)//2] if eps else None,
            "max_episode_wf_rows": max((len(e["wf_rows"]) for e in wfe),default=0)}
    with open(os.path.join(scan.DATA_DIR,"stage1_episodes.json"),"w") as f:
        json.dump(out,f,indent=1)
    with gzip.open(os.path.join(scan.DATA_DIR,"stage1_triggers_episodes.jsonl.gz"),"wt") as f:
        for t in wf: f.write(json.dumps(t)+"\n")
    print(json.dumps(out["summary"],indent=1))
    missing=[t for t in wf if "episode" not in t]
    print("wf missing episode",len(missing))

if __name__=="__main__":
    main()
