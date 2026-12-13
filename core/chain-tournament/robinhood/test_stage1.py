#!/usr/bin/env python3
"""Stage1 unit tests: fee tape, corrected excess, episode/sample invariants."""
import gzip, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scan, stage1_exact as s1

def test_fee_tape_seed():
    tape=s1.load_fee_tape()
    # both PONS pools at 12000 at window start (seed 2353 blocks before)
    assert s1.fee_at(tape,"ramses_pons_weth",135983675)==12000
    assert s1.fee_at(tape,"ramses_pons_usdg",135983675)==12000
    assert s1.fee_at(tape,"ramses_eth",135983675)==175

def test_corrected_survivors():
    sample,wf,tape=s1.select_sample()
    pons=[t for t in wf if t["route"].startswith("PONS")]
    surv=[t for t in pons if t["corrected_excess_bps"]>0]
    assert len(surv)==26, len(surv)
    assert len(sample)>=150
    # every episode first row in sample
    eps={}
    for t in wf: eps.setdefault((t["route"],t["episode"]),[]).append(t)
    sample_keys={(t["route"],t["block"]) for t in sample}
    for v in eps.values():
        first=sorted(v,key=lambda x:x["block"])[0]
        assert (first["route"],first["block"]) in sample_keys

def test_keeper_no_raises_plus5():
    sample,wf,tape=s1.select_sample()
    assert all(t["keeper"]["5"]["raises"]==0 for t in wf)

if __name__=="__main__":
    test_fee_tape_seed(); print("fee tape ok")
    test_corrected_survivors(); print("sample ok")
    test_keeper_no_raises_plus5(); print("keeper ok")
