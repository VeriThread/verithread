#!/usr/bin/env python3
"""Stage1 analysis: exact rates by lag/stratum/episode, EV, CIs."""
import collections, gzip, json, math, os, statistics, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scan

def wilson(k,n,z=1.96):
    if n==0: return (None,None)
    p=k/n; d=1+z*z/n; c=p+z*z/(2*n)
    m=z*math.sqrt(p*(1-p)/n+z*z/(4*n*n))
    return (max(0,(c-m)/d),min(1,(c+m)/d))

def rate(rows,lag,thr=2.0):
    label=f"exact_plus{lag}" if lag else "exact_trigger"
    vals=[r[label]["best_net_morpho0"] for r in rows if "best_net_morpho0" in r.get(label,{})]
    k=sum(1 for v in vals if v>=thr)
    return {"n":len(vals),"k_ge2":k,"rate":k/len(vals) if vals else None,
            "wilson95":wilson(k,len(vals)),
            "median":statistics.median(vals) if vals else None,
            "mean":statistics.mean(vals) if vals else None,
            "max":max(vals) if vals else None,
            "p90":sorted(vals)[int(.9*(len(vals)-1))] if vals else None,
            "errors":len(rows)-len(vals)}

def main():
    results=json.load(open(os.path.join(scan.DATA_DIR,"stage1_swapsim_results.json")))
    sample=json.load(open(os.path.join(scan.DATA_DIR,"stage1_sample.json")))["sample"]
    print(f"results={len(results)} sample={len(sample)}")
    out={"n_results":len(results),"lags":{},"by_route":{},"strata":{},"episodes":{}}
    for lag in (0,1,2,5): out["lags"][str(lag)]=rate(results,lag)
    for route in sorted(set(r["route"] for r in results)):
        rows=[r for r in results if r["route"]==route]
        out["by_route"][route]={str(lag):rate(rows,lag) for lag in (0,1,2,5)}
    # strata
    def stratum(r):
        if r["route"].startswith("ETH"): return "ETH control"
        if r["corrected_excess_bps"]>0: return "PONS corrected survivor"
        if r["corrected_excess_bps"]>-40: return "PONS corrected -40..0"
        return "PONS corrected <=-40"
    for s in sorted(set(stratum(r) for r in results)):
        rows=[r for r in results if stratum(r)==s]
        out["strata"][s]={str(lag):rate(rows,lag) for lag in (0,1,2,5)}
    # approx net bands PONS
    for lo,hi in [(2,2.5),(2.5,3),(3,4),(4,6),(6,10),(10,1e9)]:
        rows=[r for r in results if r["route"].startswith("PONS") and lo<=r["approx_net"]<hi]
        if rows: out["strata"][f"PONS approx {lo}-{hi}"]={str(lag):rate(rows,lag) for lag in (0,2,5)}
    # episode-first subset (sample reasons)
    firsts=[r for r in results if "episode_first" in r.get("sample_reasons",[])]
    out["episodes"]["first_rows_n"]=len(firsts)
    out["episodes"]["first"]={str(lag):rate(firsts,lag) for lag in (0,1,2,5)}
    pons_firsts=[r for r in firsts if r["route"].startswith("PONS")]
    out["episodes"]["pons_first_n"]=len(pons_firsts)
    out["episodes"]["pons_first"]={str(lag):rate(pons_firsts,lag) for lag in (0,1,2,5)}
    # episode any-positive in sample (best row per episode at lag)
    for lag in (0,1,2,5):
        label=f"exact_plus{lag}" if lag else "exact_trigger"
        eps={}
        for r in results:
            if r["route"].startswith("PONS") and "best_net_morpho0" in r.get(label,{}):
                k=(r["route"],r["episode"])
                eps[k]=max(eps.get(k,-1e18),r[label]["best_net_morpho0"])
        k=sum(1 for v in eps.values() if v>=2)
        out["episodes"][f"pons_any_sampled_plus{lag}"]={
            "episodes_sampled":len(eps),"k_ge2":k,"rate":k/len(eps) if eps else None,
            "wilson95":wilson(k,len(eps)),"median_episode_best":statistics.median(eps.values()) if eps else None}
    # EV episodes/day: PONS wf episodes 58/day; exact-positive episode rate x median net of positives
    for lag in (2,5):
        label=f"exact_plus{lag}"
        vals=[r[label]["best_net_morpho0"] for r in pons_firsts if "best_net_morpho0" in r.get(label,{})]
        pos=[v for v in vals if v>=2]
        rate_ep=len(pos)/len(vals) if vals else 0
        out["episodes"][f"ev_plus{lag}"]={
            "pons_wf_episodes_per_day":58,"episode_first_rate_ge2":rate_ep,
            "expected_positive_episodes_per_day":58*rate_ep,
            "median_positive_net":statistics.median(pos) if pos else None,
            "ev_usd_per_day_point":58*rate_ep*(statistics.median(pos) if pos else 0),
            "wilson95_rate":wilson(len(pos),len(vals))}
    # top exact rows
    out["top_exact_plus2"]=sorted(
        [{"route":r["route"],"block":r["block"],"episode":r["episode"],
          "approx":r["approx_net"],"corrExc":r["corrected_excess_bps"],
          "exact0":r["exact_trigger"].get("best_net_morpho0"),
          "exact2":r["exact_plus2"].get("best_net_morpho0"),
          "exact5":r["exact_plus5"].get("best_net_morpho0"),
          "captured":bool(r["capture"])} for r in results
         if "best_net_morpho0" in r.get("exact_plus2",{})],
        key=lambda x:-x["exact2"])[:15]
    with open(os.path.join(scan.DATA_DIR,"stage1_summary.json"),"w") as f:
        json.dump(out,f,indent=1,default=str)
    print(json.dumps(out,indent=1,default=str))

if __name__=="__main__":
    main()
