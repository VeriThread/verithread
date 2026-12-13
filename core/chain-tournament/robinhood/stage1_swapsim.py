#!/usr/bin/env python3
"""Stage1 exact via pool swap() eth_call simulation (state-override
callback revert), Pinax sequential pace 0.1. Exact, venue-universal.
Validated $0 diff vs ArchivePoolState exact on 3 candidates (engine notes).
Resumable checkpoint stage1_swapsim_results.json. Paper/read-only."""
import json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scan, stage1_exact as s1
from stage1_engine_test import CountingRpc, two_leg_swap_sim

def main():
    meta=scan.load_meta(); scan.apply_meta(meta)
    sample,wf,tape=s1.select_sample()
    out_path=os.path.join(scan.DATA_DIR,"stage1_swapsim_results.json")
    results=json.load(open(out_path)) if os.path.exists(out_path) else []
    done={(r["route"],r["block"],r["buy"],r["sell"]) for r in results}
    rpc=CountingRpc("https://robinhood.rpc.pinax.network",pace=0.1,chunk=20)
    todo=[t for t in sample if (t["route"],t["block"],t["buy"],t["sell"]) not in done]
    print(f"swapsim todo={len(todo)} done={len(done)}",flush=True)
    for i,t in enumerate(todo):
        t0=time.time()
        row={k:t[k] for k in ("route","block","tx","buy","sell","gap_bps","excess_bps",
             "excess_plus5","excess_plus10","corrected_excess_bps","episode","eth_price","capture","sample_reasons")}
        row["approx_net"]=t["approx_best"]["net_morpho0_usd"]
        row["approx_size"]=t["approx_best"]["size_usd"]
        row["keeper"]=t["keeper"]
        for lag in s1.LAGS:
            blk=t["block"]+lag
            label=f"exact_plus{lag}" if lag else "exact_trigger"
            try:
                r=two_leg_swap_sim(rpc,t["buy"],t["sell"],blk,s1.SIZES,t["eth_price"])
                per={}
                best=None
                for size in s1.SIZES:
                    ps=r["per_size"][str(size)]
                    net0=ps["net_morpho0_usd"]
                    per[str(size)]={"net_morpho0":net0,
                                    "net_aave5":net0-size*5/10000.0,
                                    "net_morpho0_minus_l1est":net0-s1.L1_DATA_FEE_EST_USD,
                                    "gross":ps["gross_usd"],"partial":ps["partial_fill"]}
                    if best is None or net0>best[1]: best=(size,net0,net0-size*5/10000.0)
                row[label]={"block":blk,"ms_lag_est":round(lag*112.6),
                            "best_size":best[0],"best_net_morpho0":best[1],
                            "best_net_aave5":best[2],"per_size":per,
                            "fee_buy_pips":r.get("fee_buy_pips"),
                            "fee_sell_pips":r.get("fee_sell_pips"),"engine":"swap-sim-pinax"}
            except Exception as e:
                row[label]={"block":blk,"error":str(e)[:240]}
        results.append(row)
        with open(out_path,"w") as f: json.dump(results,f,indent=1)
        def g(l):
            r=row.get(f"exact_plus{l}" if l else "exact_trigger",{})
            return round(r["best_net_morpho0"],2) if "best_net_morpho0" in r else "ERR"
        print(f"[{i+1}/{len(todo)}] {t['route']} blk={t['block']} ep={t['episode']} "
              f"approx={row['approx_net']:.2f} corrExc={t['corrected_excess_bps']:.1f} "
              f"exact0={g(0)} +1={g(1)} +2={g(2)} +5={g(5)} {time.time()-t0:.1f}s "
              f"http={rpc.http_requests} err={dict(rpc.errors)}",flush=True)
    print(f"done {len(results)} {rpc.stats()}")

if __name__=="__main__":
    main()
