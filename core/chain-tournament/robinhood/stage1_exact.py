#!/usr/bin/env python3
"""Robinhood Stage1 stratified exact recheck. Paper/read-only.

Sample: every wf-episode first row (66), every corrected-excess>0 PONS row,
stratified extra rows by route x approx-net band x corrected-excess band,
all ETH wf rows; deduped by (route,block,buy,sell). Target >=150 triggers.
Exact: ArchivePoolState tick-state at trigger/+1/+2/+5, sizes
500/1000/2500/5000, Morpho0 primary + 5bp sensitivity, 2bp buffer,
gas 500k*0.020gwei + L1 data fee estimate labelled (see report).
Resumable: stage1_exact_results.json checkpointed per candidate.
"""
import bisect, collections, gzip, json, math, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scan

SIZES=[500,1000,2500,5000]
LAGS=[0,1,2,5]
# L1 data fee estimate: Arbitrum-style, ~16 gas/byte compressed approx;
# calldata ~500B, L1 base fee unknown historical; label estimate $0.01 flat
# sensitivity in analysis, not in primary net (primary = scan net_stack).
L1_DATA_FEE_EST_USD=0.01

def load_fee_tape():
    d=json.load(gzip.open(os.path.join(scan.DATA_DIR,"stage1_fee_adjustments.json.gz"),"rt"))
    tape=collections.defaultdict(list)  # pool addr -> [(block,logidx,fee)]
    for ch in d["chunks"]:
        for log in ch["logs"]:
            data=log["data"]
            pool="0x"+data[26:66].lower()
            fee=int(data[66:130],16)
            tape[pool].append((int(log["blockNumber"],16),int(log["logIndex"],16),fee,log["transactionHash"]))
    for pool in tape: tape[pool].sort()
    return tape

def fee_at(tape,pool_id,block):
    addr=scan.POOLS[pool_id]["address"]
    lst=tape.get(addr,[])
    i=bisect.bisect_right(lst,(block,10**9,10**9,""))-1
    return lst[i][2] if i>=0 else None

def fee_changes_between(tape,pool_id,b0,b1):
    addr=scan.POOLS[pool_id]["address"]
    return [x for x in tape.get(addr,[]) if b0 < x[0] <= b1]

def corrected_excess(t,tape,fees_median):
    # replace Ramses median fee with reconstructed; other leg median/fixed
    route=dict((r,(a,b)) for r,a,b in scan.ROUTES)[t["route"]]
    fa=fees_median[route[0]]/100.0; fb=fees_median[route[1]]/100.0
    for pid,slot in ((route[0],"a"),(route[1],"b")):
        if scan.POOLS[pid]["venue"]=="ramses":
            f=fee_at(tape,pid,t["block"])
            if f is not None:
                if slot=="a": fa=f/100.0
                else: fb=f/100.0
    return abs(t["gap_bps"])-fa-fb, fa, fb

def select_sample():
    meta=scan.load_meta(); scan.apply_meta(meta)
    seed_fees=json.load(open(os.path.join(scan.DATA_DIR,"seed_fees.json")))
    fees_median={pid:scan.fee_pips(pid,seed_fees) for pid in scan.POOLS}
    tape=load_fee_tape()
    wf=[json.loads(l) for l in gzip.open(os.path.join(scan.DATA_DIR,"stage1_triggers_episodes.jsonl.gz"),"rt")]
    for t in wf:
        ce,fa,fb=corrected_excess(t,tape,fees_median)
        t["corrected_excess_bps"]=ce; t["fee_a_bps_corr"]=fa; t["fee_b_bps_corr"]=fb
        # keeper raises within +1/+2/+5 on Ramses leg(s)
        route=dict((r,(a,b)) for r,a,b in scan.ROUTES)[t["route"]]
        t["keeper"]={}
        for lag in (1,2,5):
            raises=0; changes=0
            for pid in route:
                if scan.POOLS[pid]["venue"]!="ramses": continue
                f0=fee_at(tape,pid,t["block"])
                for (blk,li,fee,tx) in fee_changes_between(tape,pid,t["block"],t["block"]+lag):
                    changes+=1
                    if f0 is not None and fee>f0: raises+=1
            t["keeper"][str(lag)]={"changes":changes,"raises":raises}
    selected={}; reasons=collections.defaultdict(list)
    def add(t,why):
        k=(t["route"],t["block"],t["buy"],t["sell"])
        if k not in selected: selected[k]=t
        reasons[k].append(why)
    # episode first rows
    eps={}
    for t in wf: eps.setdefault((t["route"],t["episode"]),[]).append(t)
    for k,v in eps.items():
        add(sorted(v,key=lambda x:(x["block"],x["tx"]))[0],"episode_first")
        add(max(v,key=lambda x:x["approx_best"]["net_morpho0_usd"]),"episode_best_approx")
    # corrected survivors all
    for t in wf:
        if t["corrected_excess_bps"]>0: add(t,"corrected_survivor")
    # all ETH
    for t in wf:
        if t["route"].startswith("ETH"): add(t,"eth_control")
    # stratified extras: route x approx band x corrected band, evenly by block
    def band(v,cuts):
        for i,c in enumerate(cuts):
            if v<c: return i
        return len(cuts)
    strata=collections.defaultdict(list)
    for t in wf:
        if not t["route"].startswith("PONS"): continue
        key=(t["route"],band(t["approx_best"]["net_morpho0_usd"],[2.5,3,4,6,10]),
             band(t["corrected_excess_bps"],[-80,-40,-10,0,20]))
        strata[key].append(t)
    # round-robin strata until >=170 selected or exhausted
    for key in strata: strata[key].sort(key=lambda x:x["block"])
    idx={k:0 for k in strata}
    # evenly spaced picks: step through each stratum at deciles first
    order=[]
    for key,rows in sorted(strata.items()):
        picks=[]
        for q in [0,.1,.25,.5,.75,.9,.99]:
            picks.append(rows[int(q*(len(rows)-1))])
        order.append((key,picks))
    round_i=0
    while len(selected)<175 and round_i<20:
        progressed=False
        for key,picks in order:
            if round_i<len(picks):
                before=len(selected); add(picks[round_i],f"stratum{key}")
                progressed=progressed or len(selected)>before
            if len(selected)>=175: break
        if not progressed: break
        round_i+=1
    sample=sorted(selected.values(),key=lambda t:(t["route"],t["block"]))
    for t in sample:
        t["sample_reasons"]=sorted(set(reasons[(t["route"],t["block"],t["buy"],t["sell"])]))
    with open(os.path.join(scan.DATA_DIR,"stage1_sample.json"),"w") as f:
        json.dump({"sample":sample,"wf_total":len(wf),
                   "strata_counts":{str(k):len(v) for k,v in strata.items()}},f,indent=1)
    # keeper stats over all wf + episodes first
    stats={}
    for lag in ("1","2","5"):
        stats[lag]={"wf_raise_rate":sum(1 for t in wf if t["keeper"][lag]["raises"]>0)/len(wf),
                    "wf_change_rate":sum(1 for t in wf if t["keeper"][lag]["changes"]>0)/len(wf)}
    print(f"sample={len(sample)} routes={collections.Counter(t['route'] for t in sample)}")
    print(f"corrected survivors in wf={sum(1 for t in wf if t['corrected_excess_bps']>0)} "
          f"by route={collections.Counter(t['route'] for t in wf if t['corrected_excess_bps']>0)}")
    print("keeper",stats)
    return sample,wf,tape

class LazyArchivePoolState(scan.ArchivePoolState):
    """No tick prefetch; SwapMath fetches bitmap/ticks on demand.
    Validated: reproduces known candidate exact nets to full precision,
    52 calls / 23s per candidate all lags vs 86 calls/39s for one pool
    state with prefetch."""
    def _prefetch(self, tick_radius=8000):
        pass

def exact_candidate(rpc,t,state_cache):
    row={k:t[k] for k in ("route","block","tx","buy","sell","gap_bps","excess_bps",
         "excess_plus5","excess_plus10","corrected_excess_bps","episode","eth_price","capture","sample_reasons")}
    row["approx_net"]=t["approx_best"]["net_morpho0_usd"]
    row["approx_size"]=t["approx_best"]["size_usd"]
    row["keeper"]=t["keeper"]
    for lag in LAGS:
        blk=t["block"]+lag
        label=f"exact_plus{lag}" if lag else "exact_trigger"
        try:
            states={}
            for pid in (t["buy"],t["sell"]):
                key=(pid,blk)
                if key not in state_cache:
                    state_cache[key]=LazyArchivePoolState(rpc,pid,blk)
                states[pid]=state_cache[key]
            fees={pid:states[pid].fee_pips for pid in states}
            per={}
            best=None
            for size in SIZES:
                sim=scan.simulate_two_leg(t["buy"],t["sell"],None,None,size,
                        t["eth_price"],fees,buy_state=states[t["buy"]],sell_state=states[t["sell"]])
                net=scan.net_stack(sim["gross_profit_usd"],size,t["eth_price"])
                per[str(size)]={"net_morpho0":net["net_morpho0_usd"],
                                "net_aave5":net["net_aave5_usd"],
                                "net_morpho0_minus_l1est":net["net_morpho0_usd"]-L1_DATA_FEE_EST_USD,
                                "gross":sim["gross_profit_usd"],
                                "partial":bool(sim["leg1_partial"] or sim["leg2_partial"])}
                if best is None or net["net_morpho0_usd"]>best[1]:
                    best=(size,net["net_morpho0_usd"],net["net_aave5_usd"])
            row[label]={"block":blk,"ms_lag_est":round(lag*112.6),
                        "best_size":best[0],"best_net_morpho0":best[1],
                        "best_net_aave5":best[2],"per_size":per,
                        "fee_buy_pips":states[t["buy"]].fee_pips,
                        "fee_sell_pips":states[t["sell"]].fee_pips,
                        "tick_buy":states[t["buy"]].tick,"tick_sell":states[t["sell"]].tick}
        except Exception as e:
            row[label]={"block":blk,"error":str(e)[:240]}
    return row

def main():
    sample,wf,tape=select_sample()
    if "sample-only" in sys.argv: return
    out_path=os.path.join(scan.DATA_DIR,"stage1_exact_results.json")
    results=[]
    if os.path.exists(out_path):
        results=json.load(open(out_path))
    done={(r["route"],r["block"],r["buy"],r["sell"]) for r in results}
    # archive host: pinax primary (single calls ~0.7s, no 400s in test),
    # 4 workers, resumable checkpoint per candidate
    import concurrent.futures, threading
    lock=threading.Lock()
    def work(t):
        rpc=scan.Rpc("https://robinhood.rpc.pinax.network",pace=0.05)
        row=exact_candidate(rpc,t,{})
        if any("error" in row.get(f"exact_plus{l}" if l else "exact_trigger",{}) for l in LAGS):
            rpc2=scan.Rpc("https://robinhood.drpc.org",pace=0.2)
            row2=exact_candidate(rpc2,t,{})
            for l in LAGS:
                label=f"exact_plus{l}" if l else "exact_trigger"
                if "error" in row.get(label,{}) and "error" not in row2.get(label,{}):
                    row[label]=row2[label]; row[label]["host"]="drpc"
        row["_rpc_calls"]=rpc.calls; row["_rpc_errors"]=dict(rpc.errors)
        return row
    todo=[t for t in sample if (t["route"],t["block"],t["buy"],t["sell"]) not in done]
    print(f"exact todo={len(todo)} done={len(done)}",flush=True)
    done_n=0
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        futs={ex.submit(work,t):t for t in todo}
        for fut in concurrent.futures.as_completed(futs):
            t=futs[fut]; row=fut.result(); done_n+=1
            with lock:
                results.append(row)
                with open(out_path,"w") as f: json.dump(results,f,indent=1)
            def g(l):
                r=row.get(f"exact_plus{l}" if l else "exact_trigger",{})
                return round(r["best_net_morpho0"],2) if "best_net_morpho0" in r else "ERR"
            print(f"[{done_n}/{len(todo)}] {t['route']} blk={t['block']} ep={t['episode']} "
                  f"approx={row['approx_net']:.2f} corrExc={t['corrected_excess_bps']:.1f} "
                  f"exact0={g(0)} +1={g(1)} +2={g(2)} +5={g(5)} calls={row['_rpc_calls']}",flush=True)
    print(f"done results={len(results)}")

if __name__=="__main__":
    main()
