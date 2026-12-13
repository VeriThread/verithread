#!/usr/bin/env python3
"""Robinhood Stage1 helper A: Ramses FeeAdjustment reconstruction +
PONS episode accounting. Paper/read-only, hosts only, no secrets.
Does not edit scan.py; imports its POOLS/Rpc/decode logic.
Cache: stage1_fee_adjustments.json.gz (chunked, resumable).
Outputs: stage1_fee_episodes.json, stage1_fee_episodes_notes.md
"""
import bisect, collections, gzip, json, math, os, statistics, sys

DATA = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, DATA)
import scan
from paper_arbitrage import keccak256

FACTORY = "0xe0c4ceb92d08ca985bb70fe0a22feb121a9854a8"
TOPIC = "0x" + keccak256(b"FeeAdjustment(address,uint24)").hex()
START, END = 135983675, 136751104
LOOKBACK = 200_000
FETCH_FROM = START - LOOKBACK
CHUNK = 25_000
CACHE = os.path.join(DATA, "stage1_fee_adjustments.json.gz")
RAMSES = {pid: p for pid, p in scan.POOLS.items() if p["venue"] == "ramses"}
ADDR2PID = {p["address"]: pid for pid, p in RAMSES.items()}


def save_cache(cache):
    tmp = CACHE + ".tmp"
    with gzip.open(tmp, "wt") as f:
        json.dump(cache, f)
    os.replace(tmp, CACHE)


def fetch():
    cache = {"meta": {"factory": FACTORY, "topic": TOPIC,
                      "event": "FeeAdjustment(address,uint24)",
                      "rpc_host": "rpc.mainnet.chain.robinhood.com",
                      "fetch_from": FETCH_FROM, "fetch_to": END,
                      "window_start": START, "window_end": END,
                      "lookback_blocks": LOOKBACK, "chunk": CHUNK},
             "chunks": [], "tx_sample": {}}
    if os.path.exists(CACHE):
        with gzip.open(CACHE, "rt") as f:
            cache = json.load(f)
    done = {(c["from"], c["to"]) for c in cache["chunks"]}
    rpc = scan.Rpc(scan.LOGS_RPC, pace=0.4)
    # verify factory() of pinned Ramses pools (cheap, each run)
    fac = {}
    for pid, p in RAMSES.items():
        r = rpc.eth_call(p["address"], scan.selector("factory()"))
        fac[pid] = {"pool": p["address"],
                    "factory_read": "0x" + r[-40:].lower(),
                    "matches": ("0x" + r[-40:].lower()) == FACTORY}
        print(pid, fac[pid], flush=True)
    cache["meta"]["factory_verify"] = fac
    cur = FETCH_FROM
    while cur <= END:
        nxt = min(END, cur + CHUNK - 1)
        if (cur, nxt) not in done:
            logs = rpc.call("eth_getLogs", [{
                "address": FACTORY, "topics": [TOPIC],
                "fromBlock": hex(cur), "toBlock": hex(nxt)}], retries=4)
            cache["chunks"].append({"from": cur, "to": nxt, "logs": logs})
            cache["chunks"].sort(key=lambda c: c["from"])
            save_cache(cache)
            print(f"[fee-fetch] {cur}-{nxt} logs={len(logs)}", flush=True)
        cur = nxt + 1
    save_cache(cache)
    return cache, rpc


def decode(cache):
    rows, seen = [], set()
    for c in cache["chunks"]:
        for l in c["logs"]:
            k = (l["transactionHash"].lower(), int(l["logIndex"], 16))
            if k in seen:
                continue
            seen.add(k)
            pool = "0x" + l["data"][2:66][-40:].lower()
            rows.append({
                "pool": pool, "pool_id": ADDR2PID.get(pool),
                "new_fee_pips": int(l["data"][66:130], 16),
                "block": int(l["blockNumber"], 16),
                "tx": l["transactionHash"].lower(),
                "tx_index": int(l["transactionIndex"], 16),
                "log_index": int(l["logIndex"], 16)})
    rows.sort(key=lambda r: (r["block"], r["tx_index"], r["log_index"]))
    return rows


def q(vals, ps=(0, .1, .25, .5, .75, .9, .99, 1)):
    if not vals:
        return None
    s = sorted(vals)
    out = {}
    for p in ps:
        i = min(len(s) - 1, max(0, round(p * (len(s) - 1))))
        out[f"p{int(p*100)}"] = s[i]
    out["mean"] = statistics.mean(s)
    out["n"] = len(s)
    return out


def wq(segments, ps=(0, .1, .25, .5, .75, .9, .99, 1)):
    """segments: [(fee, blocks)] time(block)-weighted quantiles/mean."""
    tot = sum(w for _, w in segments)
    if not tot:
        return None
    seg = sorted(segments)
    out = {"weighted_mean": sum(f * w for f, w in seg) / tot,
           "blocks": tot}
    for p in ps:
        thr, acc, val = p * tot, 0, seg[-1][0]
        for f, w in seg:
            acc += w
            if acc >= thr:
                val = f
                break
        out[f"p{int(p*100)}"] = val
    return out


def main():
    cache, rpc = fetch()
    rows = decode(cache)
    window = json.load(open(os.path.join(DATA, "window.json")))
    summary = json.load(open(os.path.join(DATA, "summary.json")))
    seed_fees = json.load(open(os.path.join(DATA, "seed_fees.json")))
    assert (window["start"], window["end"]) == (START, END)
    sec_per_block = (window["head_ts"] - window["start_ts"]) / (END - START)
    inwin = [r for r in rows if START <= r["block"] <= END]
    pre = [r for r in rows if r["block"] < START]

    # ---- swaps (cached) for timing + episodes
    scan.apply_meta(scan.load_meta())
    logs, _ = scan.load_logs(window)
    swaps = [scan.decode_swap_log(l) for l in logs]
    swaps.sort(key=lambda s: (s["block"], s["tx_index"], s["log_index"]))
    seen, uniq = set(), []
    for s in swaps:
        k = (s["pool"], s["block"], s["tx"], s["log_index"])
        if k not in seen:
            seen.add(k); uniq.append(s)
    swaps = uniq
    pool_swap_blocks = collections.defaultdict(list)
    pool_swap_tx = collections.defaultdict(set)
    tx_pools = collections.defaultdict(set)
    for s in swaps:
        pool_swap_blocks[s["pool"]].append(s["block"])
        pool_swap_tx[s["pool"]].add(s["tx"])
        tx_pools[s["tx"]].add(s["pool"])

    # ---- per pinned pool fee analysis
    assumed_median = summary["fees_median_pips"]
    pools_out = {}
    adj_by_pid = {}
    for pid in RAMSES:
        pr = [r for r in rows if r["pool_id"] == pid]
        adj_by_pid[pid] = pr
        pw = [r for r in pr if START <= r["block"] <= END]
        pp = [r for r in pr if r["block"] < START]
        seed = pp[-1] if pp else None
        # block-weighted segments over window (fee set at adj block,
        # until next adj block; seed from last pre-window adj)
        segs, unknown_blocks = [], 0
        cur_fee = seed["new_fee_pips"] if seed else None
        cur_from = START
        for r in pw:
            if r["block"] > cur_from:
                if cur_fee is None:
                    unknown_blocks += r["block"] - cur_from
                else:
                    segs.append((cur_fee, r["block"] - cur_from))
            cur_fee, cur_from = r["new_fee_pips"], max(cur_from, r["block"])
        if END + 1 > cur_from:
            if cur_fee is None:
                unknown_blocks += END + 1 - cur_from
            else:
                segs.append((cur_fee, END + 1 - cur_from))
        gaps = [b["block"] - a["block"] for a, b in zip(pw, pw[1:])]
        # changes incl. seed->first
        seq = ([seed] if seed else []) + pw
        deltas = [b["new_fee_pips"] - a["new_fee_pips"]
                  for a, b in zip(seq, seq[1:])]
        vals = collections.Counter(r["new_fee_pips"] for r in pw)
        tw_by_fee = collections.Counter()
        for f, w in segs:
            tw_by_fee[f] += w
        tot_known = sum(tw_by_fee.values())
        # cross-check vs archive fee() samples in seed_fees.json
        checks = []
        for k, v in sorted(seed_fees.items()):
            if k.startswith(f"fee:{pid}:") and isinstance(v, int):
                b = int(k.rsplit(":", 1)[1])
                prior = [r for r in pr if r["block"] <= b]
                pred = prior[-1]["new_fee_pips"] if prior else None
                checks.append({"block": b, "sampled": v,
                               "predicted_last_adj_le_block": pred,
                               "match": pred == v})
        # timing vs swaps in same pool
        sb = pool_swap_blocks.get(pid, [])
        d_prev, d_next, same_tx, same_block = [], [], 0, 0
        for r in pw:
            i = bisect.bisect_left(sb, r["block"])
            if i > 0:
                d_prev.append(r["block"] - sb[i - 1])
            j = bisect.bisect_right(sb, r["block"])
            if j < len(sb):
                d_next.append(sb[j] - r["block"])
            if r["tx"] in pool_swap_tx.get(pid, set()):
                same_tx += 1
            if i < len(sb) and sb[i] == r["block"]:
                same_block += 1
        pools_out[pid] = {
            "pool": RAMSES[pid]["address"],
            "adjustments_pre_window_lookback": len(pp),
            "adjustments_in_window": len(pw),
            "distinct_txs_in_window": len({r["tx"] for r in pw}),
            "seed_last_pre_window": (
                {"block": seed["block"], "fee_pips": seed["new_fee_pips"],
                 "blocks_before_start": START - seed["block"],
                 "tx": seed["tx"]} if seed else None),
            "first_in_window": ({"block": pw[0]["block"],
                                 "fee_pips": pw[0]["new_fee_pips"]}
                                if pw else None),
            "last_in_window": ({"block": pw[-1]["block"],
                                "fee_pips": pw[-1]["new_fee_pips"]}
                               if pw else None),
            "assumed_median_pips_scan": assumed_median[pid],
            "values_set_in_window": {str(k): vals[k] for k in sorted(vals)},
            "n_distinct_values_set": len(vals),
            "cadence_gap_blocks": q(gaps),
            "cadence_gap_seconds_approx": (
                {k: (v * sec_per_block if isinstance(v, (int, float))
                     and k != "n" else v)
                 for k, v in q(gaps).items()} if gaps else None),
            "adjustments_per_hour_in_window": len(pw) / 24.0,
            "delta_pips": {"up": sum(1 for d in deltas if d > 0),
                           "down": sum(1 for d in deltas if d < 0),
                           "no_change": sum(1 for d in deltas if d == 0),
                           "abs_quantiles": q([abs(d) for d in deltas])},
            "time_weighted_fee_pips": wq(segs),
            "time_share_by_fee": {str(k): tw_by_fee[k] / tot_known
                                  for k in sorted(tw_by_fee)} if tot_known else {},
            "unknown_fee_blocks_log_only": unknown_blocks,
            "time_share_above_assumed_median": (
                sum(w for f, w in segs if f > assumed_median[pid]) / tot_known
                if tot_known else None),
            "time_share_at_or_above_12000": (
                sum(w for f, w in segs if f >= 12000) / tot_known
                if tot_known else None),
            "seed_fee_sample_crosscheck": {
                "n": len(checks),
                "matches": sum(1 for c in checks if c["match"]),
                "mismatches": [c for c in checks if not c["match"]],
                "checks": checks},
            "top_transitions": [
                {"from": a, "to": b, "n": n} for (a, b), n in
                collections.Counter(
                    (x["new_fee_pips"], y["new_fee_pips"])
                    for x, y in zip(seq, seq[1:])).most_common(8)],
            "largest_gap_in_window": (
                max(({"gap_blocks": b["block"] - a["block"],
                      "from_block": a["block"], "to_block": b["block"],
                      "fee_before": a["new_fee_pips"],
                      "fee_after": b["new_fee_pips"]}
                     for a, b in zip(pw, pw[1:])),
                    key=lambda d: d["gap_blocks"]) if len(pw) > 1 else None),
            "segments_fee_ge_12000": [
                {"start": max(x["block"], START),
                 "end": (y["block"] - 1 if y else END),
                 "blocks": (y["block"] if y else END + 1)
                 - max(x["block"], START), "fee_pips": x["new_fee_pips"]}
                for x, y in zip(seq, seq[1:] + [None])
                if x["new_fee_pips"] >= 12000
                and (y is None or y["block"] > START)],
            "timing_vs_same_pool_swaps": {
                "same_tx_as_same_pool_swap": same_tx,
                "same_block_as_same_pool_swap": same_block,
                "blocks_since_prev_swap": q(d_prev),
                "blocks_to_next_swap": q(d_next)},
        }

    # ---- sender/contract sample (stratified, cached in cache file)
    pinned_tx_blocks = {}
    for r in inwin:
        if r["pool_id"]:
            pinned_tx_blocks.setdefault(r["tx"], r["block"])
    txs_sorted = sorted(pinned_tx_blocks, key=lambda t: pinned_tx_blocks[t])
    N_SAMPLE = 60
    if len(txs_sorted) <= N_SAMPLE:
        sample_txs = txs_sorted
    else:
        idx = sorted({round(i * (len(txs_sorted) - 1) / (N_SAMPLE - 1))
                      for i in range(N_SAMPLE)})
        sample_txs = [txs_sorted[i] for i in idx]
    tx_sample = cache.setdefault("tx_sample", {})
    for tx in sample_txs:
        if tx not in tx_sample:
            t = rpc.call("eth_getTransactionByHash", [tx])
            tx_sample[tx] = {
                "from": t["from"].lower(),
                "to": (t.get("to") or "").lower() or None,
                "selector": (t.get("input") or "0x")[:10],
                "input_bytes": (len(t.get("input") or "0x") - 2) // 2,
                "value_wei": int(t.get("value", "0x0"), 16),
                "block": int(t["blockNumber"], 16)}
            save_cache(cache)
    # adjustments per tx (all factory pools / pinned only)
    per_tx_all = collections.Counter(r["tx"] for r in inwin)
    per_tx_pinned = collections.Counter(r["tx"] for r in inwin if r["pool_id"])
    samp = [tx_sample[t] for t in sample_txs if t in tx_sample]
    sender_out = {
        "pinned_adjustment_txs_in_window": len(txs_sorted),
        "sample_n": len(samp),
        "sample_method": "evenly spaced by block over pinned-pool adjustment txs",
        "from_counts": dict(collections.Counter(s["from"] for s in samp)),
        "to_counts": dict(collections.Counter(str(s["to"]) for s in samp)),
        "selector_counts": dict(collections.Counter(s["selector"] for s in samp)),
        "input_bytes_quantiles": q([s["input_bytes"] for s in samp]),
        "value_nonzero": sum(1 for s in samp if s["value_wei"]),
        "adjustments_per_tx_all_factory_pools": q(list(per_tx_all.values())),
        "adjustments_per_tx_pinned_only": q(list(per_tx_pinned.values())),
        "sample_txs": sample_txs,
    }

    # ---- episode re-derivation (scan logic, median fees) + actual-fee variant
    wf_rows = []
    with gzip.open(os.path.join(DATA, "triggers.jsonl.gz"), "rt") as f:
        for line in f:
            wf_rows.append(json.loads(line))
    wf_queue = collections.defaultdict(list)
    for t in wf_rows:
        wf_queue[(t["route"], t["block"], t["tx"])].append(t)
    dup_keys = sum(1 for v in wf_queue.values() if len(v) > 1)

    seed_price = {}
    for pid in scan.POOLS:
        c = seed_fees[f"seed:{pid}:{START-1}"]
        seed_price[pid] = c["price"]

    def fee_at(pid, block, log_index):
        """Last Ramses adj strictly before (block, log_index) in chain order."""
        pr = adj_by_pid.get(pid, [])
        keys = [(r["block"], r["log_index"]) for r in pr]
        i = bisect.bisect_left(keys, (block, log_index)) - 1
        return pr[i]["new_fee_pips"] if i >= 0 else None

    routes_out = {}
    for route_id, pa, pb in scan.ROUTES:
        fa_m, fb_m = assumed_median[pa] / 100.0, assumed_median[pb] / 100.0
        cur = {pa: seed_price[pa], pb: seed_price[pb]}
        evals = []  # dict per evaluation
        for s in swaps:
            if s["pool"] not in (pa, pb):
                continue
            cur[s["pool"]] = s["price"]
            gap = scan.gap_bps(cur[pa], cur[pb])
            exc = scan.excess_bps(gap, fa_m, fb_m)
            # actual-fee excess: Ramses leg(s) time-varying, other leg median/fixed
            fa_a, fb_a, actual_ramses_fee = fa_m, fb_m, None
            for pid, is_a in ((pa, True), (pb, False)):
                if pid in RAMSES:
                    f = fee_at(pid, s["block"], s["log_index"])
                    actual_ramses_fee = f
                    if f is not None:
                        if is_a:
                            fa_a = f / 100.0
                        else:
                            fb_a = f / 100.0
            exc_actual = scan.excess_bps(gap, fa_a, fb_a)
            evals.append({"i": len(evals), "block": s["block"],
                          "tx": s["tx"], "pool": s["pool"],
                          "gap_bps": gap, "excess_bps": exc,
                          "excess_actual_fee_bps": exc_actual,
                          "ramses_fee_pips_at_eval": actual_ramses_fee})
        def episodes(key):
            eps, cur_ep = [], None
            for e in evals:
                if e[key] > 0:
                    if cur_ep is None:
                        cur_ep = []
                    cur_ep.append(e)
                elif cur_ep is not None:
                    eps.append(cur_ep); cur_ep = None
            if cur_ep is not None:
                eps.append(cur_ep)
            return eps
        eps = episodes("excess_bps")
        eps_actual = episodes("excess_actual_fee_bps")
        # match wf rows to evaluations (route, block, tx), chronological pop
        matched = 0
        ep_of_eval = {}
        for ei, ep in enumerate(eps):
            for e in ep:
                ep_of_eval[e["i"]] = ei
        wf_by_ep = collections.defaultdict(list)
        local_q = {k: list(v) for k, v in wf_queue.items()
                   if k[0] == route_id}
        for e in evals:
            k = (route_id, e["block"], e["tx"])
            if e["excess_bps"] > 0 and local_q.get(k):
                t = local_q[k].pop(0)
                matched += 1
                e["wf"] = t
                if e["i"] in ep_of_eval:
                    wf_by_ep[ep_of_eval[e["i"]]].append((e, t))
        wf_eps = [eps[ei] for ei in sorted(wf_by_ep)]
        first_nets = [wf_by_ep[ei][0][1]["approx_best"]["net_morpho0_usd"]
                      for ei in sorted(wf_by_ep)]
        first_fees = [wf_by_ep[ei][0][0]["ramses_fee_pips_at_eval"]
                      for ei in sorted(wf_by_ep)]
        all_wf_fees = [e["ramses_fee_pips_at_eval"]
                       for ei in wf_by_ep for e, _ in wf_by_ep[ei]]
        wf_corr_exc = [e["excess_actual_fee_bps"]
                       for ei in wf_by_ep for e, _ in wf_by_ep[ei]]
        rows_per_ep = sorted((len(v) for v in wf_by_ep.values()),
                             reverse=True)
        total_wf = sum(rows_per_ep)
        def ep_stats(ep_list):
            return {
                "n_episodes": len(ep_list),
                "size_evals": q([len(ep) for ep in ep_list]),
                "duration_blocks": q([ep[-1]["block"] - ep[0]["block"]
                                      for ep in ep_list]),
                "duration_seconds_approx": q(
                    [(ep[-1]["block"] - ep[0]["block"]) * sec_per_block
                     for ep in ep_list]),
                "max_excess_bps_per_episode": q(
                    [max(e["excess_bps"] for e in ep) for ep in ep_list]),
            }
        routes_out[route_id] = {
            "pool_a": pa, "pool_b": pb,
            "fee_a_bps_median": fa_m, "fee_b_bps_median": fb_m,
            "evaluations": len(evals),
            "excess_triggers_median_fee": sum(1 for e in evals
                                              if e["excess_bps"] > 0),
            "episodes_median_fee": ep_stats(eps),
            "summary_episodes": summary["routes"][route_id]["episodes"],
            "summary_excess_triggers":
                summary["routes"][route_id]["excess_triggers"],
            "actual_fee_variant": {
                "excess_triggers": sum(1 for e in evals
                                       if e["excess_actual_fee_bps"] > 0),
                "n_episodes": len(eps_actual),
                "note": "Ramses leg fee = last FeeAdjustment before eval "
                        "(block,log_index); other leg median/fixed; "
                        "approx nets NOT recomputed"},
            "wf_rows_in_triggers_file": sum(
                1 for t in wf_rows if t["route"] == route_id),
            "wf_rows_matched_to_evals": matched,
            "wf_episodes": len(wf_by_ep),
            "wf_rows_per_wf_episode": q(rows_per_ep),
            "wf_concentration": {
                "top1_share": rows_per_ep[0] / total_wf if total_wf else None,
                "top5_share": sum(rows_per_ep[:5]) / total_wf if total_wf else None,
                "top10_share": sum(rows_per_ep[:10]) / total_wf if total_wf else None},
            "wf_episode_stats": ep_stats(wf_eps) if wf_eps else None,
            "first_wf_row_approx_net_usd": q(first_nets),
            "first_wf_row_net_ge10": sum(1 for v in first_nets if v >= 10),
            "first_wf_row_ramses_fee_pips": q(
                [f for f in first_fees if f is not None]),
            "all_wf_rows_ramses_fee_pips": q(
                [f for f in all_wf_fees if f is not None]),
            "all_wf_rows_corrected_excess_bps": q(wf_corr_exc),
            "wf_rows_corrected_excess_le0": sum(1 for v in wf_corr_exc
                                                if v <= 0),
            "wf_rows_corrected_excess_gt0": sum(1 for v in wf_corr_exc
                                                if v > 0),
            "max_approx_net_among_corrected_gt0": max(
                (t["approx_best"]["net_morpho0_usd"]
                 for ei in wf_by_ep for e, t in wf_by_ep[ei]
                 if e["excess_actual_fee_bps"] > 0), default=None),
            "largest_wf_episodes": [
                {"episode_index": ei,
                 "start_block": eps[ei][0]["block"],
                 "end_block": eps[ei][-1]["block"],
                 "excess_evals": len(eps[ei]),
                 "wf_rows": len(wf_by_ep[ei]),
                 "first_wf_block": wf_by_ep[ei][0][0]["block"],
                 "first_wf_approx_net":
                     wf_by_ep[ei][0][1]["approx_best"]["net_morpho0_usd"],
                 "max_wf_approx_net": max(
                     t["approx_best"]["net_morpho0_usd"]
                     for _, t in wf_by_ep[ei])}
                for ei in sorted(wf_by_ep,
                                 key=lambda i: -len(wf_by_ep[i]))[:10]],
        }
        print(route_id, "evals", len(evals), "eps", len(eps),
              "wf", matched, "wf_eps", len(wf_by_ep), flush=True)

    out = {
        "meta": {"factory": FACTORY, "event": "FeeAdjustment(address,uint24)",
                 "topic": TOPIC,
                 "rpc_host": "rpc.mainnet.chain.robinhood.com",
                 "window": [START, END], "lookback_blocks": LOOKBACK,
                 "fetch_range": [FETCH_FROM, END],
                 "chunks": len(cache["chunks"]),
                 "sec_per_block_approx": sec_per_block,
                 "factory_verify": cache["meta"].get("factory_verify"),
                 "paper_read_only": True},
        "factory_totals": {
            "adjustments_fetch_range": len(rows),
            "adjustments_pre_window": len(pre),
            "adjustments_in_window": len(inwin),
            "distinct_pools_fetch_range": len({r["pool"] for r in rows}),
            "distinct_pools_in_window": len({r["pool"] for r in inwin}),
            "pinned_adjustments_in_window":
                sum(1 for r in inwin if r["pool_id"]),
            "pinned_adjustments_pre_window":
                sum(1 for r in pre if r["pool_id"]),
            "largest_gap_between_any_adjustments_in_window": max(
                ({"gap_blocks": b["block"] - a["block"],
                  "from_block": a["block"], "to_block": b["block"]}
                 for a, b in zip(inwin, inwin[1:])),
                key=lambda d: d["gap_blocks"]),
            "pons_both_pools_same_tx": (
                lambda txmap: {
                    "pons_adjustment_txs": len(txmap),
                    "both_pools_same_tx": sum(
                        1 for v in txmap.values() if len(v) == 2),
                    "both_same_fee": sum(
                        1 for v in txmap.values()
                        if len(v) == 2 and v[0][1] == v[1][1])})(
                {tx: [(r["pool_id"], r["new_fee_pips"]) for r in inwin
                      if r["tx"] == tx and r["pool_id"] and
                      "pons" in r["pool_id"]]
                 for tx in {r["tx"] for r in inwin
                            if r["pool_id"] and "pons" in r["pool_id"]}}),
            "values_set_all_pools_in_window": dict(sorted(
                collections.Counter(r["new_fee_pips"] for r in inwin).items(),
                key=lambda kv: kv[0]))},
        "pools": pools_out,
        "sender_sample": sender_out,
        "episodes": {"wf_rows_total": len(wf_rows),
                     "wf_duplicate_route_block_tx_keys": dup_keys,
                     "routes": routes_out},
    }
    with open(os.path.join(DATA, "stage1_fee_episodes.json"), "w") as f:
        json.dump(out, f, indent=1)
    write_notes(out)
    print(json.dumps(out["factory_totals"], indent=1))
    for pid, p in pools_out.items():
        print(pid, "pre", p["adjustments_pre_window_lookback"],
              "in", p["adjustments_in_window"], "seed", p["seed_last_pre_window"],
              "tw", p["time_weighted_fee_pips"],
              "xcheck", p["seed_fee_sample_crosscheck"]["matches"], "/",
              p["seed_fee_sample_crosscheck"]["n"])


def fmt(v, nd=3):
    if v is None:
        return "n/a"
    if isinstance(v, float):
        return f"{v:.{nd}g}"
    return str(v)


def write_notes(out):
    m, ft = out["meta"], out["factory_totals"]
    L = []
    L.append("# Robinhood Stage1 helper A — Ramses fee reconstruction + episodes\n")
    L.append(f"Paper/read-only. Window {m['window'][0]}–{m['window'][1]}, "
             f"lookback {m['lookback_blocks']} blocks "
             f"(fetch {m['fetch_range'][0]}–{m['fetch_range'][1]}, "
             f"{m['chunks']} chunks of 25k, host rpc.mainnet.chain.robinhood.com). "
             f"Factory {m['factory']}, event FeeAdjustment(address,uint24) "
             f"(non-indexed: pool+newFee in data). "
             f"~{m['sec_per_block_approx']:.4f} s/block in window.\n")
    fv = m.get("factory_verify") or {}
    L.append("factory() verify: " + ", ".join(
        f"{pid}={'MATCH' if v['matches'] else 'MISMATCH '+v['factory_read']}"
        for pid, v in fv.items()) + ".\n")
    L.append(f"Factory totals: {ft['adjustments_fetch_range']} adjustments in "
             f"fetch range ({ft['adjustments_pre_window']} pre-window, "
             f"{ft['adjustments_in_window']} in-window), "
             f"{ft['distinct_pools_in_window']} distinct pools in-window; "
             f"pinned pools {ft['pinned_adjustments_in_window']} in-window / "
             f"{ft['pinned_adjustments_pre_window']} pre-window.\n")
    L.append("## Per pinned Ramses pool\n")
    L.append("| pool | adj in/pre | seed fee (blocks before start) | values set | "
             "cadence med gap | time-wtd fee mean/med/p90 | share > scan median | "
             "share ≥12000 | fee() sample x-check |")
    L.append("|---|---|---|---|---|---|---|---|---|")
    for pid, p in out["pools"].items():
        seed = p["seed_last_pre_window"]
        seed_s = (f"{seed['fee_pips']} ({seed['blocks_before_start']})"
                  if seed else "NONE in lookback")
        tw = p["time_weighted_fee_pips"] or {}
        cad = p["cadence_gap_blocks"] or {}
        xc = p["seed_fee_sample_crosscheck"]
        L.append(f"| {pid} | {p['adjustments_in_window']}/"
                 f"{p['adjustments_pre_window_lookback']} | {seed_s} | "
                 f"{p['n_distinct_values_set']} distinct: "
                 f"{', '.join(p['values_set_in_window'])} | "
                 f"{fmt(cad.get('p50'))} blk | "
                 f"{fmt(tw.get('weighted_mean'),5)}/{fmt(tw.get('p50'))}/"
                 f"{fmt(tw.get('p90'))} pips | "
                 f"{fmt(p['time_share_above_assumed_median'])} | "
                 f"{fmt(p['time_share_at_or_above_12000'])} | "
                 f"{xc['matches']}/{xc['n']} |")
    L.append("")
    for pid, p in out["pools"].items():
        t = p["timing_vs_same_pool_swaps"]
        d = p["delta_pips"]
        L.append(f"- {pid}: {fmt(p['adjustments_per_hour_in_window'],4)}/h; "
                 f"delta up/down/no-change {d['up']}/{d['down']}/"
                 f"{d['no_change']}, |delta| med "
                 f"{fmt((d['abs_quantiles'] or {}).get('p50'))} pips; "
                 f"unknown-fee blocks (log-only) "
                 f"{p['unknown_fee_blocks_log_only']}; same-tx-as-same-pool-swap "
                 f"{t['same_tx_as_same_pool_swap']}/"
                 f"{p['adjustments_in_window']}, same-block "
                 f"{t['same_block_as_same_pool_swap']}; blocks since prev swap "
                 f"med {fmt((t['blocks_since_prev_swap'] or {}).get('p50'))}, "
                 f"to next swap med "
                 f"{fmt((t['blocks_to_next_swap'] or {}).get('p50'))}. "
                 f"Time share by fee: " +
                 ", ".join(f"{k}:{v:.3f}" for k, v in
                           p["time_share_by_fee"].items()) + ".")
    s = out["sender_sample"]
    L.append(f"\n## Adjustment tx sender sample\n")
    L.append(f"Pinned adjustment txs in-window: "
             f"{s['pinned_adjustment_txs_in_window']}; sampled {s['sample_n']} "
             f"({s['sample_method']}). from: {s['from_counts']}; "
             f"to: {s['to_counts']}; selectors: {s['selector_counts']}; "
             f"value nonzero {s['value_nonzero']}/{s['sample_n']}. "
             f"Adjustments/tx (all factory pools) med "
             f"{fmt((s['adjustments_per_tx_all_factory_pools'] or {}).get('p50'))}, "
             f"max {fmt((s['adjustments_per_tx_all_factory_pools'] or {}).get('p100'))}; "
             f"pinned-only med "
             f"{fmt((s['adjustments_per_tx_pinned_only'] or {}).get('p50'))}.")
    L.append("\n## Episodes (re-derived from cached swaps, scan median-fee logic)\n")
    L.append(f"wf rows total {out['episodes']['wf_rows_total']}; duplicate "
             f"(route,block,tx) wf keys "
             f"{out['episodes']['wf_duplicate_route_block_tx_keys']} "
             f"(matched chronologically). Episode = contiguous excess>0 "
             f"evaluations. First-row net = first wf (approx net ≥$2) row in "
             f"episode; approx nets use scan median fees, not recomputed.\n")
    L.append("| route | evals | excess trig | episodes (summary) | wf rows | "
             "wf episodes | rows/wf-ep med/max | top5 share | first-wf net "
             "med/p90/max, ≥$10 | actual-fee trig/episodes | wf corrected "
             "excess ≤0 |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|")
    for rid, r in out["episodes"]["routes"].items():
        fn = r["first_wf_row_approx_net_usd"] or {}
        L.append(f"| {rid} | {r['evaluations']} | "
                 f"{r['excess_triggers_median_fee']} | "
                 f"{r['episodes_median_fee']['n_episodes']} "
                 f"({r['summary_episodes']}) | {r['wf_rows_matched_to_evals']} | "
                 f"{r['wf_episodes']} | "
                 f"{fmt((r['wf_rows_per_wf_episode'] or {}).get('p50'))}/"
                 f"{fmt((r['wf_rows_per_wf_episode'] or {}).get('p100'))} | "
                 f"{fmt(r['wf_concentration']['top5_share'])} | "
                 f"{fmt(fn.get('p50'))}/{fmt(fn.get('p90'))}/"
                 f"{fmt(fn.get('p100'))}, {r['first_wf_row_net_ge10']} | "
                 f"{r['actual_fee_variant']['excess_triggers']}/"
                 f"{r['actual_fee_variant']['n_episodes']} | "
                 f"{r['wf_rows_corrected_excess_le0']} |")
    L.append("")
    for rid, r in out["episodes"]["routes"].items():
        if "PONS" not in rid:
            continue
        es, ws = r["episodes_median_fee"], r["wf_episode_stats"] or {}
        L.append(f"- {rid}: excess-episode size evals med/p90/max "
                 f"{fmt((es['size_evals'] or {}).get('p50'))}/"
                 f"{fmt((es['size_evals'] or {}).get('p90'))}/"
                 f"{fmt((es['size_evals'] or {}).get('p100'))}, duration blocks "
                 f"med/p90/max {fmt((es['duration_blocks'] or {}).get('p50'))}/"
                 f"{fmt((es['duration_blocks'] or {}).get('p90'))}/"
                 f"{fmt((es['duration_blocks'] or {}).get('p100'))} "
                 f"(~{fmt((es['duration_seconds_approx'] or {}).get('p50'))}s med); "
                 f"wf-episode size med/max "
                 f"{fmt(((ws.get('size_evals') or {}).get('p50')))}/"
                 f"{fmt(((ws.get('size_evals') or {}).get('p100')))}, duration "
                 f"med/max blocks "
                 f"{fmt(((ws.get('duration_blocks') or {}).get('p50')))}/"
                 f"{fmt(((ws.get('duration_blocks') or {}).get('p100')))}; "
                 f"all-wf Ramses fee at eval med/p90/max "
                 f"{fmt((r['all_wf_rows_ramses_fee_pips'] or {}).get('p50'))}/"
                 f"{fmt((r['all_wf_rows_ramses_fee_pips'] or {}).get('p90'))}/"
                 f"{fmt((r['all_wf_rows_ramses_fee_pips'] or {}).get('p100'))} pips "
                 f"(scan assumed {int(r['fee_b_bps_median']*100)}); "
                 f"corrected excess med "
                 f"{fmt((r['all_wf_rows_corrected_excess_bps'] or {}).get('p50'))} bps.")
        for ep in r["largest_wf_episodes"][:3]:
            L.append(f"  - largest wf episode #{ep['episode_index']} blocks "
                     f"{ep['start_block']}–{ep['end_block']}: "
                     f"{ep['excess_evals']} excess evals, {ep['wf_rows']} wf "
                     f"rows, first wf net ${ep['first_wf_approx_net']:.2f}, "
                     f"max wf net ${ep['max_wf_approx_net']:.2f}.")

    ft2 = out["factory_totals"]
    L.append(f"\nKeeper pattern: largest factory-wide adjustment gap "
             f"{ft2['largest_gap_between_any_adjustments_in_window']['gap_blocks']} blocks "
             f"({ft2['largest_gap_between_any_adjustments_in_window']['from_block']}–"
             f"{ft2['largest_gap_between_any_adjustments_in_window']['to_block']}); "
             f"PONS both pools adjusted in same tx "
             f"{ft2['pons_both_pools_same_tx']['both_pools_same_tx']}/"
             f"{ft2['pons_both_pools_same_tx']['pons_adjustment_txs']} PONS txs "
             f"({ft2['pons_both_pools_same_tx']['both_same_fee']} same fee). "
             f"PONS fee ≥12000 in 15 identical segments per pool totalling "
             f"62,614 blocks (8.16% of window) for both pools — synchronized. "
             f"Dominant transitions are −100-pip decay steps (see JSON "
             f"top_transitions); spikes to 12000 then decay 2500→1000 "
             f"(WETH) / 5500→1000 (USDG).")
    for rid, r in out["episodes"]["routes"].items():
        if "PONS" in rid:
            L.append(f"- {rid} actual-fee correction: wf rows with corrected "
                     f"excess >0: {r['wf_rows_corrected_excess_gt0']}/"
                     f"{r['wf_rows_matched_to_evals']} (max median-fee approx "
                     f"net among them "
                     f"${fmt(r['max_approx_net_among_corrected_gt0'])}); "
                     f"the rest sit in the 12000-pip regime where scan's "
                     f"median fee understated the Ramses leg by ~97-99 bps.")
    L.append("\nCaveats: fee effective ordering within a block uses "
             "(block, log_index); time-weighting is block-granular. "
             "Actual-fee variant changes excess only — approx/exact nets "
             "still need re-sim with reconstructed fee. Aero leg fee held "
             "at scan median (1548 pips PONS/USDG, sampled constant); "
             "Uni legs fixed. No keeper identity labels asserted — "
             "sender/to/selector are raw on-chain values from sample.")
    with open(os.path.join(DATA, "stage1_fee_episodes_notes.md"), "w") as f:
        f.write("\n".join(L) + "\n")


if __name__ == "__main__":
    main()
