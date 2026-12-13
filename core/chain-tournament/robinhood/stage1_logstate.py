#!/usr/bin/env python3
"""Stage1 log-state actual-fee re-simulation (upper bound).
State = last Swap-log snapshot <= target block per pool (sqrt/tick/liquidity),
fee = reconstructed Ramses FeeAdjustment tape / fixed Uni / Aero nearest
fee() sample (PONS Aero constant 1548). Exact SwapMath, constant liquidity
(no tick crossing) => upper bound vs tick-state exact. Paper/read-only."""
import bisect, collections, gzip, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scan, stage1_exact as s1

def main():
    meta=scan.load_meta(); scan.apply_meta(meta)
    window=json.load(open(os.path.join(scan.DATA_DIR,"window.json")))
    seed_fees=json.load(open(os.path.join(scan.DATA_DIR,"seed_fees.json")))
    logs,_=scan.load_logs(window)
    swaps=[scan.decode_swap_log(l) for l in logs]
    swaps.sort(key=lambda s:(s["block"],s["tx_index"],s["log_index"]))
    seen=set(); uniq=[]
    for s in swaps:
        k=(s["pool"],s["block"],s["tx"],s["log_index"])
        if k not in seen: seen.add(k); uniq.append(s)
    swaps=uniq
    start=window["start"]
    seed={}
    for pid in scan.POOLS:
        c=seed_fees[f"seed:{pid}:{start-1}"]
        seed[pid]={"sqrt_price_x96":c["sqrt_price_x96"],"tick":c["tick"],
                   "liquidity":c["liquidity"],"price":c["price"],"block":start-1}
    pool_blocks={pid:[] for pid in scan.POOLS}; pool_snaps={pid:[] for pid in scan.POOLS}
    for s in swaps:
        pool_blocks[s["pool"]].append(s["block"])
        pool_snaps[s["pool"]].append({"sqrt_price_x96":s["sqrt_price_x96"],"tick":s["tick"],
            "liquidity":s["liquidity"],"price":s["price"],"block":s["block"]})
    tape=s1.load_fee_tape()
    # aero fee samples sorted
    aero_samples=collections.defaultdict(list)
    for k,v in seed_fees.items():
        if k.startswith("fee:") and isinstance(v,int):
            _,pid,blk=k.split(":"); aero_samples[pid].append((int(blk),v))
    for pid in aero_samples: aero_samples[pid].sort()
    def fee_at(pid,block):
        p=scan.POOLS[pid]
        if p["fee_pips"] is not None: return p["fee_pips"],"fixed"
        if p["venue"]=="ramses":
            f=s1.fee_at(tape,pid,block); return f,"fee_adjustment_tape"
        # aero nearest sample
        lst=aero_samples.get(pid,[])
        if not lst: return scan.fee_pips(pid,seed_fees),"median"
        best=min(lst,key=lambda x:abs(x[0]-block))
        return best[1],f"aero_nearest_sample@{best[0]}"
    sample=json.load(open(os.path.join(scan.DATA_DIR,"stage1_sample.json")))["sample"]
    # also all wf for corrected approx net distribution
    wf=[json.loads(l) for l in gzip.open(os.path.join(scan.DATA_DIR,"stage1_triggers_episodes.jsonl.gz"),"rt")]
    def resim(t,lag):
        blk=t["block"]+lag
        snaps={}; fees={}; fee_src={}
        for pid in (t["buy"],t["sell"]):
            snaps[pid]=scan.state_at_block(pool_blocks[pid],pool_snaps[pid],seed[pid],blk)
            fees[pid],fee_src[pid]=fee_at(pid,blk)
        per={}; best=None
        for size in s1.SIZES:
            sim=scan.simulate_two_leg(t["buy"],t["sell"],snaps[t["buy"]],snaps[t["sell"]],
                                      size,t["eth_price"],fees)
            net=scan.net_stack(sim["gross_profit_usd"],size,t["eth_price"])
            per[str(size)]={"net_morpho0":net["net_morpho0_usd"],"net_aave5":net["net_aave5_usd"],
                            "gross":sim["gross_profit_usd"]}
            if best is None or net["net_morpho0_usd"]>best[1]:
                best=(size,net["net_morpho0_usd"],net["net_aave5_usd"])
        return {"block":blk,"ms_lag_est":round(lag*112.6),"best_size":best[0],
                "best_net_morpho0":best[1],"best_net_aave5":best[2],"per_size":per,
                "fee_buy_pips":fees[t["buy"]],"fee_sell_pips":fees[t["sell"]],
                "fee_src_buy":fee_src[t["buy"]],"fee_src_sell":fee_src[t["sell"]],
                "state_block_buy":snaps[t["buy"]]["block"],"state_block_sell":snaps[t["sell"]]["block"]}
    out=[]
    for t in sample:
        row={k:t[k] for k in ("route","block","tx","buy","sell","episode","corrected_excess_bps","capture","sample_reasons")}
        row["approx_net_medianfee"]=t["approx_best"]["net_morpho0_usd"]
        for lag in s1.LAGS:
            row[f"logstate_plus{lag}" if lag else "logstate_trigger"]=resim(t,lag)
        out.append(row)
    with open(os.path.join(scan.DATA_DIR,"stage1_logstate_results.json"),"w") as f:
        json.dump(out,f,indent=1)
    # all-wf corrected resim at trigger/+2 (fast, local)
    allout=[]
    for t in wf:
        # corrected excess recompute
        ce,fa,fb=s1.corrected_excess(t,tape,{pid:scan.fee_pips(pid,seed_fees) for pid in scan.POOLS})
        t["corrected_excess_bps"]=ce
        r0=resim(t,0); r2=resim(t,2); r5=resim(t,5)
        allout.append({"route":t["route"],"block":t["block"],"episode":t["episode"],
            "corrected_excess_bps":ce,"approx_net_medianfee":t["approx_best"]["net_morpho0_usd"],
            "logstate_trigger_net":r0["best_net_morpho0"],"logstate_plus2_net":r2["best_net_morpho0"],
            "logstate_plus5_net":r5["best_net_morpho0"],"captured":bool(t["capture"])})
    with gzip.open(os.path.join(scan.DATA_DIR,"stage1_logstate_allwf.jsonl.gz"),"wt") as f:
        for r in allout: f.write(json.dumps(r)+"\n")
    for route in sorted(set(r["route"] for r in allout)):
        a=[r for r in allout if r["route"]==route]
        print(route,len(a),
              "corrExc>0",sum(1 for r in a if r["corrected_excess_bps"]>0),
              "logstate0>=2",sum(1 for r in a if r["logstate_trigger_net"]>=2),
              "+2>=2",sum(1 for r in a if r["logstate_plus2_net"]>=2),
              "+5>=2",sum(1 for r in a if r["logstate_plus5_net"]>=2),
              "best+2",round(max(r["logstate_plus2_net"] for r in a),2))
    print("sample",len(out))

if __name__=="__main__":
    main()
