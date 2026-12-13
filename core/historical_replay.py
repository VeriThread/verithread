#!/usr/bin/env python3
"""Verithread historical Swap-log replay — paper/shadow/read-only only.

Decisive experiment from the Dec 11, 2026 stopping-point reviews
(Claude + Gemini): replay 48h (extendable toward 7d) of Swap logs
for the pinned Uniswap/Aero pools on Base, reconstruct each pool's
price after every swap from sqrtPriceX96/liquidity/tick in the log,
compute the band-adjusted excess gap per route
(excess_bps = |gap_bps| - feeA_bps - feeB_bps), simulate the exact
two-leg atomic route (leg1 output feeds leg2) with the
swap_math_multitick primitives, apply the full cost stack, and check
whether the gap was still present >=2 blocks later and whether a
transaction touching both pools captured it in blocks +1..+3.

Exact vs approximated — stated plainly:
- Prices/gaps/excess: EXACT from log sqrtPriceX96 (post-swap state).
- Two-leg simulation for every trigger: constant-liquidity exact
  SwapMath (SyntheticPoolState with the log's sqrt/liquidity/tick
  and no initialized ticks). SwapMath arithmetic/rounding/fees are
  exact; the tick-liquidity profile is APPROXIMATED as constant at
  the active liquidity, because full tick state cannot be
  reconstructed from Swap logs alone. For the top would-fire
  candidates, an exact multi-tick re-simulation is run against
  pinned-block eth_call state (slot0/liquidity/tickBitmap/ticks at
  the trigger block) — that one is exact, tick crossings included.
- Aero dynamic fee at historical blocks: NOT in the Swap log.
  Primary scenario uses the Dec 11, 2026 live calm samples per pool
  (labelled assumption); stress scenario uses 8.3 bps. fee() is
  also sampled at spaced historical blocks (eth_call) to bound the
  assumption. Uniswap fees are fixed tiers (exact); the NVDAc/WETH
  Uniswap fee was read live Dec 12, 2026 (3000 pips = 30 bps).
- Gas: 500k units (paper assumption) at 0.006 gwei (Dec 11 live
  sample) in net_pre; a 15 gwei stress gas scenario is reported
  separately. Priority scenarios: phi = 0.5 / 0.76 of net_pre
  (Claude prior), plus the flat $12.50 dynamic-threshold comparison.

RPC discipline: public endpoint base-rpc.publicnode.com only
(mainnet.base.org getLogs quota-blocked Dec 12, 2026; keyed
secure-entry values tested invalid, not used). Requests are paced, chunks adapt (grow on fast
success, shrink on error), 429 gets long backoff and persistent
429 aborts the fetch with partial coverage reported — never
invented. Raw logs are cached resumably (gzip JSON per chunk +
coverage manifest) under the data dir.

No live execution, deployment, Sepolia, signing, wallet, spending,
scheduled runs, or Supabase writes. No Solidity change.
"""
import bisect
import collections
import gzip
import json
import math
import os
import statistics
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import swap_math_multitick as sm
from paper_arbitrage import keccak256

PAPER_ONLY = True
PUBLIC_RPC = "https://base-rpc.publicnode.com"  # public, no key; verified getLogs Dec 12 2026
ENV_RPCS = [  # (name, host, env var) — values never printed
    ("chainstack", "base-mainnet.core.chainstack.com",
     "VERITHREAD_CHAINSTACK_RPC_URL"),
    ("alchemy", "base-mainnet.g.alchemy.com",
     "VERITHREAD_ALCHEMY_RPC_URL"),
    ("drpc", "lb.drpc.live", "VERITHREAD_DRPC_RPC_URL"),
]
DATA_DIR = os.path.expanduser(
    "~/workspace/verithread-core/historical-replay")

SWAP_TOPIC = "0x" + keccak256(
    b"Swap(address,address,int256,int256,uint160,uint128,int24)").hex()

TOKENS = {  # symbol -> (address lower, decimals)
    "WETH": ("0x4200000000000000000000000000000000000006", 18),
    "USDC": ("0x833589fcd6edb6e08f4c7c32d4f71b54bda02913", 6),
    "cbBTC": ("0xcbb7c0000ab88b473b1f5afd9ef808440eed33bf", 8),
    "NVDAc": ("0xb20000000000000000000078ee7ce2fe4908108c", 8),
}

# Pinned pools. token0/token1 by address order (verified in
# quoter_parity.py; NVDAc/WETH verified live Dec 12, 2026:
# token0=WETH, token1=NVDAc, fee=3000 pips, tickSpacing=60).
# fee_pips: fixed Uniswap tier, or None for Aero dynamic.
# aero_fee_calm_pips: Dec 11, 2026 live fee() samples (assumption
# for historical blocks, labelled everywhere it is used).
POOLS = {
    "uni_weth_usdc_30": {
        "name": "WETH/USDC Uni 0.3%",
        "address": "0x6c561b446416e1a00e8e93e221854d6ea4171372",
        "venue": "uniswap", "token0": "WETH", "token1": "USDC",
        "base": "WETH", "quote": "USDC", "fee_pips": 3000,
        "tick_spacing": 60},
    "uni_weth_usdc_05": {
        "name": "WETH/USDC Uni 0.05% exec",
        "address": "0xd0b53d9277642d899df5c87a3966a349a798f224",
        "venue": "uniswap", "token0": "WETH", "token1": "USDC",
        "base": "WETH", "quote": "USDC", "fee_pips": 500,
        "tick_spacing": 10},
    "aero_weth_usdc": {
        "name": "WETH/USDC Aero",
        "address": "0x4a7af46bc8abc00048c6c7920a1488daf568366c",
        "venue": "aero", "token0": "WETH", "token1": "USDC",
        "base": "WETH", "quote": "USDC", "fee_pips": None,
        "aero_fee_calm_pips": 301, "tick_spacing": 50},
    "uni_cbbtc_usdc": {
        "name": "cbBTC/USDC Uni 0.05%",
        "address": "0xfbb6eed8e7aa03b138556eedaf5d271a5e1e43ef",
        "venue": "uniswap", "token0": "USDC", "token1": "cbBTC",
        "base": "cbBTC", "quote": "USDC", "fee_pips": 500,
        "tick_spacing": 10},
    "aero_cbbtc_usdc": {
        "name": "cbBTC/USDC Aero",
        "address": "0x42609aa1e58c5dd7e5a012dc74118fff975f0eac",
        "venue": "aero", "token0": "USDC", "token1": "cbBTC",
        "base": "cbBTC", "quote": "USDC", "fee_pips": None,
        "aero_fee_calm_pips": 198, "tick_spacing": 50},
    "uni_cbbtc_weth": {
        "name": "cbBTC/WETH Uni 0.05%",
        "address": "0x7aea2e8a3843516afa07293a10ac8e49906dabd1",
        "venue": "uniswap", "token0": "WETH", "token1": "cbBTC",
        "base": "cbBTC", "quote": "WETH", "fee_pips": 500,
        "tick_spacing": 10},
    "aero_cbbtc_weth": {
        "name": "cbBTC/WETH Aero tick-10",
        "address": "0xbb5507daae822ba89c4da61bbfdf4b49a1666bac",
        "venue": "aero", "token0": "WETH", "token1": "cbBTC",
        "base": "cbBTC", "quote": "WETH", "fee_pips": None,
        "aero_fee_calm_pips": 441, "tick_spacing": 10},
    "aero_nvdac_usdc": {
        "name": "NVDAc/USDC Aero",
        "address": "0xf668e21993f0acd7ab00bb1cfbaed0df28a3c8ec",
        "venue": "aero", "token0": "USDC", "token1": "NVDAc",
        "base": "NVDAc", "quote": "USDC", "fee_pips": None,
        "aero_fee_calm_pips": 338, "tick_spacing": 10},
    "uni_nvdac_weth": {
        "name": "NVDAc/WETH Uni 0.3%",
        "address": "0x8e740d5fa742b763cd82159894b9919ed57e4f70",
        "venue": "uniswap", "token0": "WETH", "token1": "NVDAc",
        "base": "NVDAc", "quote": "WETH", "fee_pips": 3000,
        "tick_spacing": 60},
}
ADDR_TO_POOL = {p["address"]: k for k, p in POOLS.items()}

# Routes: (route_id, pool_a, pool_b). Price compared is base/quote;
# for NVDAc the WETH-quoted pool is converted to USD with the
# contemporaneous WETH/USDC exec-pool price (cross-quote, labelled;
# execution would need a third conversion leg, charged 5 bps in
# the simulation).
ROUTES = [
    ("ETH uni0.05-aero", "uni_weth_usdc_05", "aero_weth_usdc"),
    ("ETH uni0.3-aero", "uni_weth_usdc_30", "aero_weth_usdc"),
    ("ETH uni0.3-uni0.05", "uni_weth_usdc_30", "uni_weth_usdc_05"),
    ("BTC uni-aero", "uni_cbbtc_usdc", "aero_cbbtc_usdc"),
    ("BTCETH uni-aero", "uni_cbbtc_weth", "aero_cbbtc_weth"),
    ("NVDAc aero-uniWETH", "aero_nvdac_usdc", "uni_nvdac_weth"),
]

AAVE_FEE_BPS = 5.0            # verified live Dec 11, 2026
BUFFER_BPS = 2.0              # Claude 1-2 bps stale-state buffer
AERO_STRESS_PIPS = 830        # 8.3 bps volatile model (REPORTED)
GAS_UNITS = 500000            # paper assumption
GAS_GWEI_CALM = 0.006         # Dec 11 live sample
GAS_GWEI_STRESS = 15.0        # Claude revert-cost scenario
FLAT_DYNAMIC_USD = 12.50      # shadow dynamic threshold comparison
PHIS = (0.5, 0.76)
SIZES_USD = [500, 1000, 2500, 5000, 7500, 10000]
DIAG_SIZES_USD = [25000, 50000, 100000]  # diagnostic only, labelled
SIM_EXCESS_MIN_BPS = 6.0      # below this net>=$2 is arithmetically
                              # impossible at $10k after Aave+buffer


def pool_fee_pips(pool_id, scenario="calm"):
    p = POOLS[pool_id]
    if p["fee_pips"] is not None:
        return p["fee_pips"]
    return p["aero_fee_calm_pips"] if scenario == "calm" \
        else AERO_STRESS_PIPS


def pool_fee_bps(pool_id, scenario="calm"):
    return pool_fee_pips(pool_id, scenario) / 100.0


# ---------------------------------------------------------------------------
# Price reconstruction (exact from sqrtPriceX96)
# ---------------------------------------------------------------------------
def price_base_in_quote(pool_id, sqrt_price_x96):
    """Human price of base token in quote token from sqrtPriceX96.

    ratio = (sqrt/Q96)^2 = token1_raw per token0_raw;
    human token1 per token0 = ratio * 10^(dec0-dec1).
    If base is token0 that is already quote-per-base; if base is
    token1 it is base-per-quote and must be inverted."""
    p = POOLS[pool_id]
    dec0 = TOKENS[p["token0"]][1]
    dec1 = TOKENS[p["token1"]][1]
    ratio = (sqrt_price_x96 / sm.Q96) ** 2
    t1_per_t0 = ratio * 10 ** (dec0 - dec1)
    if p["base"] == p["token0"]:
        return t1_per_t0
    return 1.0 / t1_per_t0


def gap_bps(price_a, price_b):
    """Signed log gap in bps: positive when A is more expensive."""
    return 10000.0 * math.log(price_a / price_b)


def excess_bps(gap, fee_a_bps, fee_b_bps):
    return abs(gap) - fee_a_bps - fee_b_bps


# ---------------------------------------------------------------------------
# Log decoding
# ---------------------------------------------------------------------------
def _word(data_hex, i):
    return int(data_hex[2 + i * 64: 2 + (i + 1) * 64], 16)


def _signed_word(data_hex, i, bits=256):
    v = _word(data_hex, i)
    return v - 2 ** bits if v >= 2 ** (bits - 1) else v


def decode_swap_log(log):
    """Decode a V3/Slipstream Swap log. Data words:
    amount0 int256, amount1 int256, sqrtPriceX96 uint160,
    liquidity uint128, tick int24. Topics: sender, recipient."""
    data = log["data"]
    pool_id = ADDR_TO_POOL[log["address"].lower()]
    sqrt_p = _word(data, 2)
    return {
        "pool": pool_id,
        "block": int(log["blockNumber"], 16),
        "tx": log["transactionHash"].lower(),
        "tx_index": int(log["transactionIndex"], 16),
        "log_index": int(log["logIndex"], 16),
        "sender": "0x" + log["topics"][1][-40:].lower(),
        "recipient": "0x" + log["topics"][2][-40:].lower(),
        "amount0": _signed_word(data, 0),
        "amount1": _signed_word(data, 1),
        "sqrt_price_x96": sqrt_p,
        "liquidity": _word(data, 3),
        "tick": _signed_word(data, 4),
        "price": price_base_in_quote(pool_id, sqrt_p),
    }


# ---------------------------------------------------------------------------
# Paced RPC client (public endpoint only unless env configured)
# ---------------------------------------------------------------------------
class RateLimited(Exception):
    pass


class Rpc:
    def __init__(self, pace_s=0.8, max_429_waits=2):
        self.endpoints = [("public (base-rpc.publicnode.com)",
                           PUBLIC_RPC)]
        self.pace_s = pace_s
        self.max_429_waits = max_429_waits
        self.last_call = 0.0
        self.stats = collections.Counter()
        self.errors = []

    def endpoint_names(self):
        return [n for n, _ in self.endpoints]

    def call(self, method, params, timeout=60):
        """One JSON-RPC call with pacing. 429 -> long backoff, then
        RateLimited after max_429_waits (caller stops, reports
        partial). Transient disconnects retry a few times."""
        waits_429 = 0
        transient = 0
        while True:
            gap = time.time() - self.last_call
            if gap < self.pace_s:
                time.sleep(self.pace_s - gap)
            self.last_call = time.time()
            last_err = None
            for name, url in self.endpoints:
                try:
                    # curl --compressed: urllib gets truncated
                    # chunked responses from this endpoint
                    # (IncompleteRead, observed Dec 12, 2026).
                    import subprocess
                    proc = subprocess.run(
                        ["curl", "-sS", "--compressed",
                         "-H", "Content-Type: application/json",
                         "-A", "Verithread-replay/1.0 (read-only)",
                         "-w", "\n%{http_code}",
                         "--data-binary", "@-", url],
                        input=json.dumps(
                            {"jsonrpc": "2.0", "id": 1,
                             "method": method,
                             "params": params}).encode(),
                        capture_output=True, timeout=timeout)
                    body, _, code = proc.stdout.rpartition(b"\n")
                    if int(code or 0) in (429, 403):
                        raise urllib.error.HTTPError(
                            url, int(code), "rate limited", None, None)
                    if proc.returncode != 0 or int(code or 0) != 200:
                        raise RuntimeError(
                            f"curl rc={proc.returncode} "
                            f"http={code.decode(errors='replace')} "
                            f"{proc.stderr[:160]!r}")
                    d = json.loads(body)
                    self.stats[f"ok:{method}"] += 1
                    if "error" in d:
                        raise RuntimeError(
                            f"{method} rpc error: "
                            f"{str(d['error'])[:200]}")
                    return d["result"]
                except urllib.error.HTTPError as e:
                    last_err = e
                    if e.code in (429, 403):
                        self.stats["http_429"] += 1
                        break  # back off, do not hammer failovers
                    self.stats[f"http_{e.code}"] += 1
                except RuntimeError:
                    raise
                except Exception as e:  # disconnect/timeout/etc
                    last_err = e
                    self.stats[f"transient:{type(e).__name__}"] += 1
            if isinstance(last_err, urllib.error.HTTPError) \
                    and last_err.code in (429, 403):
                waits_429 += 1
                if waits_429 > self.max_429_waits:
                    raise RateLimited(
                        f"persistent {last_err.code} on {method} after "
                        f"{self.max_429_waits} long backoffs")
                wait = 20 * (2 ** (waits_429 - 1))
                self.errors.append(
                    f"429 on {method}, backing off {wait}s "
                    f"(wait {waits_429}/{self.max_429_waits})")
                print(f"[rpc] 429 on {method}; backoff {wait}s",
                      flush=True)
                time.sleep(wait)
                continue
            transient += 1
            if transient > 6:
                raise RuntimeError(
                    f"{method} failed after retries: "
                    f"{type(last_err).__name__}: {last_err}")
            time.sleep(min(1.5 * transient, 8.0))

    def eth_call(self, to, data, block):
        return self.call("eth_call",
                         [{"to": to, "data": data}, block])


def selector(sig):
    return "0x" + keccak256(sig.encode()).hex()[:8]


# ---------------------------------------------------------------------------
# Fetch with adaptive chunking + resumable cache
# ---------------------------------------------------------------------------
def _manifest_path(data_dir):
    return os.path.join(data_dir, "manifest.json")


def load_manifest(data_dir):
    p = _manifest_path(data_dir)
    if os.path.exists(p):
        with open(p) as f:
            return json.load(f)
    return {"intervals": [], "chunks": []}


def save_manifest(data_dir, manifest):
    with open(_manifest_path(data_dir), "w") as f:
        json.dump(manifest, f, indent=1)


def uncovered_intervals(manifest, start, end):
    """Sub-intervals of [start, end] not covered by cached chunks."""
    covered = sorted((c["from"], c["to"]) for c in manifest["chunks"])
    out = []
    cur = start
    for a, b in covered:
        if b < cur:
            continue
        if a > cur:
            out.append((cur, min(a - 1, end)))
        cur = max(cur, b + 1)
        if cur > end:
            break
    if cur <= end:
        out.append((cur, end))
    return [(a, b) for a, b in out if a <= b]


def fetch_logs(rpc, data_dir, start, end, chunk_init=5000,
               chunk_max=20000, chunk_min=250, time_budget_s=None):
    """Adaptive eth_getLogs over all pinned pools. Returns stats;
    on persistent 429 / budget exhaustion returns partial coverage
    honestly (manifest records exactly what is cached)."""
    os.makedirs(os.path.join(data_dir, "logs"), exist_ok=True)
    manifest = load_manifest(data_dir)
    addresses = [p["address"] for p in POOLS.values()]
    stats = {"requests": 0, "logs": 0, "errors": [],
             "chunk_history": [], "stopped": None}
    t0 = time.time()
    chunk = chunk_init
    for iv_start, iv_end in uncovered_intervals(manifest, start, end):
        cur = iv_start
        while cur <= iv_end:
            if time_budget_s and time.time() - t0 > time_budget_s:
                stats["stopped"] = "time budget"
                save_manifest(data_dir, manifest)
                return stats
            to = min(cur + chunk - 1, iv_end)
            t_req = time.time()
            try:
                logs = rpc.call("eth_getLogs", [{
                    "fromBlock": hex(cur), "toBlock": hex(to),
                    "address": addresses, "topics": [SWAP_TOPIC]}])
            except RateLimited as e:
                # Persistent 429 at this chunk size after long
                # backoffs: shrink the chunk (adaptive) and retry;
                # only stop when 429 persists at minimum chunk.
                stats["errors"].append(
                    f"429 chunk {cur}-{to} ({chunk} blocks): {e}")
                if chunk <= chunk_min:
                    stats["stopped"] = (
                        f"rate limited at minimum chunk "
                        f"{chunk_min}: {e}")
                    save_manifest(data_dir, manifest)
                    return stats
                chunk = max(chunk_min, chunk // 2)
                print(f"[fetch] 429 at {cur}-{to}; chunk -> {chunk}",
                      flush=True)
                continue
            except Exception as e:
                stats["errors"].append(
                    f"chunk {cur}-{to} ({chunk} blocks): "
                    f"{type(e).__name__}: {str(e)[:160]}")
                stats["chunk_history"].append(
                    {"from": cur, "to": to, "ok": False,
                     "error": str(e)[:160]})
                if chunk <= chunk_min:
                    stats["stopped"] = (
                        f"chunk failed at minimum size {chunk_min}: "
                        f"{e}")
                    save_manifest(data_dir, manifest)
                    return stats
                chunk = max(chunk_min, chunk // 2)
                print(f"[fetch] error {cur}-{to}: {str(e)[:100]}; "
                      f"chunk -> {chunk}", flush=True)
                continue
            dt = time.time() - t_req
            fname = f"logs_{cur}_{to}.json.gz"
            with gzip.open(os.path.join(data_dir, "logs", fname),
                           "wt") as f:
                json.dump(logs, f)
            manifest["chunks"].append(
                {"from": cur, "to": to, "file": fname,
                 "logs": len(logs)})
            save_manifest(data_dir, manifest)
            stats["requests"] += 1
            stats["logs"] += len(logs)
            stats["chunk_history"].append(
                {"from": cur, "to": to, "ok": True,
                 "logs": len(logs), "seconds": round(dt, 2)})
            done = to - start + 1
            total = end - start + 1
            print(f"[fetch] {cur}-{to} logs={len(logs)} {dt:.1f}s "
                  f"chunk={chunk} progress={done}/{total} "
                  f"({100*done/total:.1f}%) elapsed="
                  f"{time.time()-t0:.0f}s", flush=True)
            cur = to + 1
            # Grow on fast success, hold on slow success.
            if dt < 4 and chunk < chunk_max:
                chunk = min(chunk_max, int(chunk * 1.5))
    return stats


def load_cached_logs(data_dir, start, end):
    manifest = load_manifest(data_dir)
    logs = []
    for c in manifest["chunks"]:
        if c["to"] < start or c["from"] > end:
            continue
        with gzip.open(os.path.join(data_dir, "logs", c["file"]),
                       "rt") as f:
            for log in json.load(f):
                b = int(log["blockNumber"], 16)
                if start <= b <= end:
                    logs.append(log)
    return logs, manifest


def cache_size_bytes(data_dir):
    total = 0
    for root, _dirs, files in os.walk(data_dir):
        for fn in files:
            total += os.path.getsize(os.path.join(root, fn))
    return total


# ---------------------------------------------------------------------------
# Seed state + Aero fee samples (pinned-block eth_call, cached)
# ---------------------------------------------------------------------------
def fetch_seed_and_fees(rpc, data_dir, start, end):
    """slot0+liquidity at start-1 per pool (seed prices so triggers
    work from block one), pool metadata at end, Aero fee() samples
    every ~6h. Cached in seed_state.json; resumable by key."""
    path = os.path.join(data_dir, "seed_state.json")
    cache = {}
    if os.path.exists(path):
        with open(path) as f:
            cache = json.load(f)

    def save():
        with open(path, "w") as f:
            json.dump(cache, f, indent=1)

    seed_block = start - 1
    for pool_id, p in POOLS.items():
        key = f"seed:{pool_id}:{seed_block}"
        if key not in cache:
            s0 = rpc.eth_call(p["address"], selector("slot0()"),
                              hex(seed_block))
            liq = rpc.eth_call(p["address"], selector("liquidity()"),
                               hex(seed_block))
            sqrt_p = int(s0[2:66], 16)
            tick = _signed_word(s0, 1)
            cache[key] = {"sqrt_price_x96": sqrt_p, "tick": tick,
                          "liquidity": int(liq, 16),
                          "price": price_base_in_quote(pool_id, sqrt_p)}
            save()
            print(f"[seed] {pool_id} price={cache[key]['price']:.6g}",
                  flush=True)
    for pool_id, p in POOLS.items():
        key = f"meta:{pool_id}:{end}"
        if key not in cache:
            meta = {}
            for sig in ("token0()", "token1()", "fee()",
                        "tickSpacing()"):
                r = rpc.eth_call(p["address"], selector(sig), hex(end))
                meta[sig] = r
            cache[key] = {
                "token0": "0x" + meta["token0()"][-40:].lower(),
                "token1": "0x" + meta["token1()"][-40:].lower(),
                "fee_pips_at_end": int(meta["fee()"], 16),
                "tick_spacing": int(meta["tickSpacing()"], 16)}
            save()
            print(f"[meta] {pool_id} {cache[key]}", flush=True)
    # Aero fee samples every ~6h (108k blocks at 200ms).
    sample_blocks = list(range(start, end + 1, 108000))
    if sample_blocks[-1] != end:
        sample_blocks.append(end)
    for pool_id, p in POOLS.items():
        if p["fee_pips"] is not None:
            continue
        for b in sample_blocks:
            key = f"aero_fee:{pool_id}:{b}"
            if key not in cache:
                r = rpc.eth_call(p["address"], selector("fee()"),
                                 hex(b))
                cache[key] = int(r, 16)
                save()
    print("[seed] done", flush=True)
    return cache


# ---------------------------------------------------------------------------
# Two-leg simulation (constant-liquidity exact SwapMath approx;
# exact multi-tick for candidates via HistoricalLiveState)
# ---------------------------------------------------------------------------
def _state_from_snapshot(pool_id, snap, fee_scenario="calm"):
    return sm.SyntheticPoolState(
        snap["sqrt_price_x96"], snap["tick"], snap["liquidity"],
        POOLS[pool_id]["tick_spacing"],
        pool_fee_pips(pool_id, fee_scenario), {})


def _usd_to_raw(token, usd, eth_price):
    if token == "USDC":
        return int(usd * 10 ** 6)
    if token == "WETH":
        return int(usd / eth_price * 10 ** 18)
    raise ValueError(f"cannot fund leg in {token}")


def _raw_to_usd(token, raw, eth_price):
    if token == "USDC":
        return raw / 10 ** 6
    if token == "WETH":
        return raw / 10 ** 18 * eth_price
    raise ValueError(f"cannot value {token}")


def simulate_two_leg(buy_pool, sell_pool, buy_snap, sell_snap,
                     size_usd, eth_price, fee_scenario="calm",
                     buy_state=None, sell_state=None):
    """Buy base on buy_pool with size_usd of its quote token, sell
    the received base on sell_pool for its quote token. Fees and
    price impact are inside the SwapMath simulation. Returns dict
    with gross profit USD (before Aave/buffer/gas/priority) and
    leg details. Cross-quote routes (USDC vs WETH) charge a 5 bps
    conversion leg on the WETH side, labelled."""
    bp, sp = POOLS[buy_pool], POOLS[sell_pool]
    base = bp["base"]
    assert sp["base"] == base
    buy_state = buy_state or _state_from_snapshot(
        buy_pool, buy_snap, fee_scenario)
    sell_state = sell_state or _state_from_snapshot(
        sell_pool, sell_snap, fee_scenario)
    amount_in = _usd_to_raw(bp["quote"], size_usd, eth_price)
    leg1 = sm.simulate_exact_input(
        buy_state, amount_in,
        zero_for_one=(bp["quote"] == bp["token0"]))
    base_out = leg1["amount_out"]
    leg2 = sm.simulate_exact_input(
        sell_state, base_out,
        zero_for_one=(base == sp["token0"]))
    out_usd = _raw_to_usd(sp["quote"], leg2["amount_out"], eth_price)
    conversion_bps = 0.0
    if bp["quote"] != sp["quote"]:
        conversion_bps = 5.0  # WETH<->USDC conversion leg, labelled
        out_usd *= (1 - conversion_bps / 10000.0)
    return {
        "size_usd": size_usd,
        "gross_profit_usd": out_usd - size_usd,
        "out_usd": out_usd,
        "base_out_raw": base_out,
        "leg1_partial": leg1["partial_fill"],
        "leg2_partial": leg2["partial_fill"],
        "leg1_fee_raw": leg1["fee_total"],
        "leg2_fee_raw": leg2["fee_total"],
        "conversion_bps": conversion_bps,
    }


def net_scenarios(gross_usd, size_usd, eth_price):
    """Full cost stack on top of simulated gross (DEX fees+impact
    already inside gross)."""
    aave = size_usd * AAVE_FEE_BPS / 10000.0
    buffer_usd = size_usd * BUFFER_BPS / 10000.0
    gas_calm = GAS_UNITS * GAS_GWEI_CALM * 1e-9 * eth_price
    gas_stress = GAS_UNITS * GAS_GWEI_STRESS * 1e-9 * eth_price
    net_pre = gross_usd - aave - buffer_usd - gas_calm
    return {
        "aave_usd": aave, "buffer_usd": buffer_usd,
        "gas_calm_usd": gas_calm, "gas_stress_usd": gas_stress,
        "net_pre_usd": net_pre,
        "net_phi_0.5_usd": net_pre * (1 - 0.5) if net_pre > 0
                           else net_pre,
        "net_phi_0.76_usd": net_pre * (1 - 0.76) if net_pre > 0
                            else net_pre,
        "net_flat_12.50_usd": net_pre - FLAT_DYNAMIC_USD,
        "net_gas_stress_usd": gross_usd - aave - buffer_usd
                              - gas_stress,
    }


def best_size(buy_pool, sell_pool, buy_snap, sell_snap, eth_price,
              sizes=SIZES_USD, fee_scenario="calm"):
    best = None
    for size in sizes:
        sim = simulate_two_leg(buy_pool, sell_pool, buy_snap,
                               sell_snap, size, eth_price,
                               fee_scenario)
        net = net_scenarios(sim["gross_profit_usd"], size, eth_price)
        row = {**sim, **net}
        if best is None or row["net_pre_usd"] > best["net_pre_usd"]:
            best = row
    return best


# ---------------------------------------------------------------------------
# Capturable / capture logic (pure, unit-tested)
# ---------------------------------------------------------------------------
def state_at_block(sorted_blocks, sorted_snaps, seed_snap, block):
    """Snapshot as of end of `block` (last swap <= block, else seed)."""
    i = bisect.bisect_right(sorted_blocks, block) - 1
    return sorted_snaps[i] if i >= 0 else seed_snap


def capturable(excess_at_plus2, excess_at_plus3=None):
    """Claude definition: gap still present >=2 blocks after the
    trigger observation."""
    return excess_at_plus2 is not None and excess_at_plus2 > 0


def first_capture_block(both_pool_tx_blocks, trigger_block, window=3):
    """First block in (trigger, trigger+window] containing a tx
    touching both pools, else None. both_pool_tx_blocks sorted."""
    i = bisect.bisect_right(both_pool_tx_blocks, trigger_block)
    if i < len(both_pool_tx_blocks) and \
            both_pool_tx_blocks[i] <= trigger_block + window:
        return both_pool_tx_blocks[i]
    return None


def count_episodes(excess_series):
    """Episodes of excess>0 separated by at least one excess<=0
    evaluation."""
    episodes = 0
    in_ep = False
    for e in excess_series:
        if e > 0 and not in_ep:
            episodes += 1
            in_ep = True
        elif e <= 0:
            in_ep = False
    return episodes


def percentiles(values, qs=(50, 90, 99, 99.9)):
    if not values:
        return {str(q): None for q in qs} | {"max": None, "n": 0}
    s = sorted(values)
    out = {}
    for q in qs:
        idx = min(len(s) - 1, int(q / 100.0 * len(s)))
        out[str(q)] = s[idx]
    out["max"] = s[-1]
    out["n"] = len(s)
    out["mean"] = statistics.fmean(s)
    return out


# ---------------------------------------------------------------------------
# Exact candidate re-simulation at pinned historical block
# ---------------------------------------------------------------------------
class HistoricalLiveState:
    """LivePoolState equivalent using this module's paced RPC, at a
    pinned historical block. Exact tick state via eth_call."""

    def __init__(self, rpc, pool_id, block):
        self.rpc = rpc
        self.pool_id = pool_id
        self.address = POOLS[pool_id]["address"]
        self.block = block
        self._bitmap = {}
        self._ticks = {}
        self.calls = 0
        s0 = self._call(selector("slot0()"))
        self.sqrt_price_x96 = int(s0[2:66], 16)
        self.tick = _signed_word(s0, 1)
        self.liquidity = int(self._call(selector("liquidity()")), 16)
        self.tick_spacing = int(
            self._call(selector("tickSpacing()")), 16)
        self.fee_pips = int(self._call(selector("fee()")), 16)

    def _call(self, data):
        self.calls += 1
        return self.rpc.eth_call(self.address, data, hex(self.block))

    @staticmethod
    def _enc_signed(v):
        return (v % 2 ** 256).to_bytes(32, "big").hex()

    def get_bitmap_word(self, word_pos):
        if word_pos not in self._bitmap:
            data = selector("tickBitmap(int16)") + \
                self._enc_signed(word_pos)
            self._bitmap[word_pos] = int(self._call(data), 16)
        return self._bitmap[word_pos]

    def get_liquidity_net(self, tick):
        if tick not in self._ticks:
            data = selector("ticks(int24)") + self._enc_signed(tick)
            raw = self._call(data)
            net = _signed_word(raw, 1)
            self._ticks[tick] = net
        return self._ticks[tick]


# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------
def analyze(data_dir, start, end, seed_cache):
    raw_logs, manifest = load_cached_logs(data_dir, start, end)
    swaps = [decode_swap_log(l) for l in raw_logs]
    swaps.sort(key=lambda s: (s["block"], s["tx_index"],
                              s["log_index"]))
    # Dedupe (overlapping cached chunks after resume).
    seen = set()
    uniq = []
    for s in swaps:
        k = (s["pool"], s["block"], s["tx"], s["log_index"])
        if k not in seen:
            seen.add(k)
            uniq.append(s)
    swaps = uniq

    seed = {}
    for pool_id in POOLS:
        c = seed_cache[f"seed:{pool_id}:{start - 1}"]
        seed[pool_id] = {"sqrt_price_x96": c["sqrt_price_x96"],
                         "tick": c["tick"],
                         "liquidity": c["liquidity"],
                         "price": c["price"], "block": start - 1}
    state = {pid: dict(seed[pid]) for pid in POOLS}
    last_swap_block = {pid: None for pid in POOLS}

    # Per-pool sorted snapshots for state_at_block lookups.
    pool_blocks = {pid: [] for pid in POOLS}
    pool_snaps = {pid: [] for pid in POOLS}
    for s in swaps:
        pool_blocks[s["pool"]].append(s["block"])
        pool_snaps[s["pool"]].append(
            {"sqrt_price_x96": s["sqrt_price_x96"], "tick": s["tick"],
             "liquidity": s["liquidity"], "price": s["price"],
             "block": s["block"]})

    # Tx -> pools touched (capture detection from logs alone).
    tx_pools = collections.defaultdict(set)
    tx_block = {}
    tx_recipients = collections.defaultdict(set)
    for s in swaps:
        tx_pools[s["tx"]].add(s["pool"])
        tx_block[s["tx"]] = s["block"]
        tx_recipients[s["tx"]].add(s["recipient"])
    both_pool_txs = {}   # route -> sorted [(block, tx)]
    for route_id, pa, pb in ROUTES:
        lst = sorted((tx_block[tx], tx) for tx, ps in tx_pools.items()
                     if pa in ps and pb in ps)
        both_pool_txs[route_id] = lst

    pool_routes = collections.defaultdict(list)
    for route in ROUTES:
        pool_routes[route[1]].append(route)
        pool_routes[route[2]].append(route)

    def route_prices(pa, pb, snap_a, snap_b, eth_price):
        """Comparable base prices (USD for NVDAc cross-quote)."""
        price_a, price_b = snap_a["price"], snap_b["price"]
        if POOLS[pa]["quote"] != POOLS[pb]["quote"]:
            # Convert WETH-quoted side to USD.
            if POOLS[pa]["quote"] == "WETH":
                price_a *= eth_price
            if POOLS[pb]["quote"] == "WETH":
                price_b *= eth_price
        return price_a, price_b

    def excess_for(route, snap_a, snap_b, eth_price,
                   scenario="calm"):
        _rid, pa, pb = route
        price_a, price_b = route_prices(pa, pb, snap_a, snap_b,
                                        eth_price)
        gap = gap_bps(price_a, price_b)
        exc = excess_bps(gap, pool_fee_bps(pa, scenario),
                         pool_fee_bps(pb, scenario))
        return gap, exc, price_a, price_b

    route_stats = {}
    triggers = []  # excess>0 triggers, enriched below
    for route_id, pa, pb in ROUTES:
        route_stats[route_id] = {
            "pool_a": pa, "pool_b": pb,
            "fee_a_bps_calm": pool_fee_bps(pa),
            "fee_b_bps_calm": pool_fee_bps(pb),
            "fee_a_bps_stress": pool_fee_bps(pa, "stress"),
            "fee_b_bps_stress": pool_fee_bps(pb, "stress"),
            "evaluations": 0, "excess_series": [],
            "gap_abs": [], "excess_pos": [],
            "both_pool_txs_total": len(both_pool_txs[route_id]),
        }

    for s in swaps:
        pid = s["pool"]
        state[pid] = {"sqrt_price_x96": s["sqrt_price_x96"],
                      "tick": s["tick"], "liquidity": s["liquidity"],
                      "price": s["price"], "block": s["block"]}
        last_swap_block[pid] = s["block"]
        eth_price = state["uni_weth_usdc_05"]["price"]
        for route in pool_routes[pid]:
            route_id, pa, pb = route
            rs = route_stats[route_id]
            gap, exc, price_a, price_b = excess_for(
                route, state[pa], state[pb], eth_price)
            _g, exc_stress, _pa, _pb = excess_for(
                route, state[pa], state[pb], eth_price, "stress")
            rs["evaluations"] += 1
            rs["excess_series"].append(exc)
            rs["gap_abs"].append(abs(gap))
            if exc > 0:
                rs["excess_pos"].append(exc)
                # Buy on cheaper pool, sell on expensive.
                if price_a < price_b:
                    buy, sell = pa, pb
                else:
                    buy, sell = pb, pa
                trig = {
                    "route": route_id, "block": s["block"],
                    "trigger_pool": pid, "trigger_tx": s["tx"],
                    "gap_bps": gap, "excess_bps": exc,
                    "excess_stress_bps": exc_stress,
                    "price_a": price_a, "price_b": price_b,
                    "buy_pool": buy, "sell_pool": sell,
                    "eth_price": eth_price,
                    "age_a_blocks": s["block"] - state[pa]["block"],
                    "age_b_blocks": s["block"] - state[pb]["block"],
                    "trigger_tx_touches_both":
                        pa in tx_pools[s["tx"]]
                        and pb in tx_pools[s["tx"]],
                    "_buy_snap": dict(state[buy]),
                    "_sell_snap": dict(state[sell]),
                }
                # Best-size simulation only where net>=$2 is
                # arithmetically possible (see SIM_EXCESS_MIN_BPS).
                if exc > SIM_EXCESS_MIN_BPS:
                    best = best_size(buy, sell, state[buy],
                                     state[sell], eth_price)
                    diag = best_size(buy, sell, state[buy],
                                     state[sell], eth_price,
                                     DIAG_SIZES_USD)
                    trig["best"] = {k: v for k, v in best.items()
                                    if k != "base_out_raw"}
                    trig["best_diag_large"] = {
                        k: diag[k] for k in
                        ("size_usd", "gross_profit_usd", "net_pre_usd",
                         "net_phi_0.5_usd", "net_phi_0.76_usd",
                         "net_flat_12.50_usd")}
                triggers.append(trig)

    # Capturable + capture enrichment for excess>0 triggers.
    for trig in triggers:
        route = next(r for r in ROUTES if r[0] == trig["route"])
        _rid, pa, pb = route
        b = trig["block"]
        for delta in (1, 2, 3):
            snap_a = state_at_block(pool_blocks[pa], pool_snaps[pa],
                                    seed[pa], b + delta)
            snap_b = state_at_block(pool_blocks[pb], pool_snaps[pb],
                                    seed[pb], b + delta)
            eth_snap = state_at_block(
                pool_blocks["uni_weth_usdc_05"],
                pool_snaps["uni_weth_usdc_05"],
                seed["uni_weth_usdc_05"], b + delta)
            _gap, exc, _pa, _pb = excess_for(
                route, snap_a, snap_b, eth_snap["price"])
            trig[f"excess_plus{delta}_bps"] = exc
        trig["capturable_plus2"] = capturable(
            trig["excess_plus2_bps"], trig["excess_plus3_bps"])
        blocks = [x[0] for x in both_pool_txs[trig["route"]]]
        cap_block = first_capture_block(blocks, b, window=3)
        trig["capture_block"] = cap_block
        trig["capture_lag_blocks"] = (cap_block - b
                                      if cap_block else None)
        if cap_block:
            cap_txs = [tx for blk, tx in both_pool_txs[trig["route"]]
                       if blk == cap_block]
            trig["capture_txs"] = cap_txs
            trig["capture_recipients"] = sorted(
                {r for tx in cap_txs for r in tx_recipients[tx]})
        trig["capturable_no_capture_1_2"] = bool(
            trig["capturable_plus2"]
            and (cap_block is None or cap_block > b + 2))

    # Per-route aggregates.
    summary_routes = {}
    for route_id, pa, pb in ROUTES:
        rs = route_stats[route_id]
        trigs = [t for t in triggers if t["route"] == route_id]
        simmed = [t for t in trigs if "best" in t]

        def count(pred, pool=simmed):
            return sum(1 for t in pool if pred(t["best"]))

        wf = {
            "net_pre_ge_2": count(lambda b: b["net_pre_usd"] >= 2),
            "net_pre_ge_10": count(lambda b: b["net_pre_usd"] >= 10),
            "net_pre_ge_12.50_dynamic": count(
                lambda b: b["net_pre_usd"] >= FLAT_DYNAMIC_USD),
            "net_flat_ge_2": count(
                lambda b: b["net_flat_12.50_usd"] >= 2),
            "net_flat_ge_10": count(
                lambda b: b["net_flat_12.50_usd"] >= 10),
            "net_phi_0.5_ge_2": count(
                lambda b: b["net_phi_0.5_usd"] >= 2),
            "net_phi_0.5_ge_10": count(
                lambda b: b["net_phi_0.5_usd"] >= 10),
            "net_phi_0.76_ge_2": count(
                lambda b: b["net_phi_0.76_usd"] >= 2),
            "net_phi_0.76_ge_10": count(
                lambda b: b["net_phi_0.76_usd"] >= 10),
            "net_gas_stress_ge_10": count(
                lambda b: b["net_gas_stress_usd"] >= 10),
            "diag_large_net_pre_ge_10": sum(
                1 for t in simmed
                if t["best_diag_large"]["net_pre_usd"] >= 10),
        }
        # Would-fire AND capturable (the Claude evidence unit).
        def wf_cap(threshold_key, threshold):
            return sum(1 for t in simmed
                       if t["best"][threshold_key] >= threshold
                       and t["capturable_plus2"])

        def wf_cap_nocap(threshold_key, threshold):
            return sum(1 for t in simmed
                       if t["best"][threshold_key] >= threshold
                       and t["capturable_no_capture_1_2"])

        lags = [t["capture_lag_blocks"] for t in trigs
                if t["capture_lag_blocks"] is not None]
        recipients = collections.Counter()
        for t in trigs:
            for r in t.get("capture_recipients", []):
                recipients[r] += 1
        summary_routes[route_id] = {
            "pool_a": POOLS[pa]["name"], "pool_b": POOLS[pb]["name"],
            "fee_a_bps_calm": rs["fee_a_bps_calm"],
            "fee_b_bps_calm": rs["fee_b_bps_calm"],
            "fee_a_bps_stress": rs["fee_a_bps_stress"],
            "fee_b_bps_stress": rs["fee_b_bps_stress"],
            "evaluations": rs["evaluations"],
            "gap_abs_bps_pct": percentiles(rs["gap_abs"]),
            "excess_gt0_triggers": len(trigs),
            "excess_gt0_episodes": count_episodes(rs["excess_series"]),
            "excess_stress_gt0_triggers": sum(
                1 for t in trigs if t["excess_stress_bps"] > 0),
            "excess_bps_pct_when_pos": percentiles(rs["excess_pos"]),
            "simulated_triggers_excess_gt6bps": len(simmed),
            "would_fire": wf,
            "would_fire_and_capturable_plus2": {
                "net_pre_ge_2": wf_cap("net_pre_usd", 2),
                "net_pre_ge_10": wf_cap("net_pre_usd", 10),
                "net_phi_0.5_ge_10": wf_cap("net_phi_0.5_usd", 10),
                "net_phi_0.76_ge_10": wf_cap("net_phi_0.76_usd", 10),
            },
            "would_fire_capturable_no_bothpool_tx_1_2": {
                "net_pre_ge_2": wf_cap_nocap("net_pre_usd", 2),
                "net_pre_ge_10": wf_cap_nocap("net_pre_usd", 10),
            },
            "capturable_plus2_of_excess_gt0": sum(
                1 for t in trigs if t["capturable_plus2"]),
            "capture_tx_in_1_3_of_excess_gt0": len(lags),
            "capture_lag_blocks_dist": dict(
                collections.Counter(lags)),
            "both_pool_txs_in_window_total":
                rs["both_pool_txs_total"],
            "top_capture_recipients": recipients.most_common(10),
            "best_net_pre_usd_pct": percentiles(
                [t["best"]["net_pre_usd"] for t in simmed]),
            "best_size_usd_dist": dict(collections.Counter(
                t["best"]["size_usd"] for t in simmed)),
            "trigger_tx_touches_both": sum(
                1 for t in trigs if t["trigger_tx_touches_both"]),
        }

    pool_counts = collections.Counter(s["pool"] for s in swaps)
    summary = {
        "window": {"start_block": start, "end_block": end,
                   "blocks": end - start + 1},
        "total_swaps": len(swaps),
        "swaps_per_pool": {POOLS[pid]["name"]: pool_counts.get(pid, 0)
                           for pid in POOLS},
        "routes": summary_routes,
        "manifest_chunks": len(manifest["chunks"]),
    }
    return summary, triggers, swaps


def enrich_capture_priority(rpc, data_dir, triggers, cap=40):
    """Sample capture txs: tx.from, priority fee, gas. Cached.
    Priority ratio is rough: priority USD paid / (excess fraction
    x capture-leg notional USD), labelled as such."""
    path = os.path.join(data_dir, "capture_tx.json")
    cache = {}
    if os.path.exists(path):
        with open(path) as f:
            cache = json.load(f)
    # Highest-excess captured triggers first (most informative).
    cand = [t for t in triggers if t.get("capture_txs")]
    cand.sort(key=lambda t: -t["excess_bps"])
    seen_tx = set()
    rows = []
    for t in cand:
        if len(rows) >= cap:
            break
        tx = t["capture_txs"][0]
        if tx in seen_tx:
            continue
        seen_tx.add(tx)
        if tx not in cache:
            try:
                txr = rpc.call("eth_getTransactionByHash", [tx])
                rcpt = rpc.call("eth_getTransactionReceipt", [tx])
                blk = rpc.call("eth_getBlockByNumber",
                               [hex(t["capture_block"]), False])
                cache[tx] = {
                    "from": txr["from"].lower(),
                    "to": (txr.get("to") or "").lower(),
                    "gas_used": int(rcpt["gasUsed"], 16),
                    "effective_gas_price_wei": int(
                        rcpt["effectiveGasPrice"], 16),
                    "base_fee_wei": int(blk["baseFeePerGas"], 16)
                    if blk.get("baseFeePerGas") else None,
                    "max_priority_fee_wei": int(
                        txr["maxPriorityFeePerGas"], 16)
                    if txr.get("maxPriorityFeePerGas") else None,
                }
                with open(path, "w") as f:
                    json.dump(cache, f, indent=1)
            except RateLimited:
                break
            except Exception as e:
                cache[tx] = {"error": f"{type(e).__name__}: {e}"[:160]}
                with open(path, "w") as f:
                    json.dump(cache, f, indent=1)
                continue
        info = cache[tx]
        if "error" in info:
            continue
        prio_wei = None
        if info["base_fee_wei"] is not None:
            prio_wei = max(0, info["effective_gas_price_wei"]
                           - info["base_fee_wei"])
        prio_usd = (prio_wei * info["gas_used"] / 1e18
                    * t["eth_price"]) if prio_wei is not None else None
        rows.append({
            "route": t["route"], "trigger_block": t["block"],
            "capture_block": t["capture_block"],
            "lag_blocks": t["capture_lag_blocks"],
            "excess_bps": t["excess_bps"], "tx": tx,
            "from": info["from"], "to": info["to"],
            "gas_used": info["gas_used"],
            "priority_gwei": prio_wei / 1e9
            if prio_wei is not None else None,
            "priority_usd": prio_usd,
            "best_net_pre_usd": t.get("best", {}).get("net_pre_usd"),
            "best_size_usd": t.get("best", {}).get("size_usd"),
        })
    return rows


def exact_candidate_check(rpc, triggers, cap=8, call_budget=600):
    """Re-simulate top would-fire candidates with exact pinned-block
    tick state. Returns comparison rows (approx vs exact)."""
    cand = [t for t in triggers if "best" in t]
    cand.sort(key=lambda t: -t["best"]["net_pre_usd"])
    rows = []
    calls = 0
    for t in cand[:cap]:
        if calls > call_budget:
            rows.append({"route": t["route"], "block": t["block"],
                         "skipped": "eth_call budget exhausted"})
            continue
        try:
            buy_state = HistoricalLiveState(rpc, t["buy_pool"],
                                            t["block"])
            sell_state = HistoricalLiveState(rpc, t["sell_pool"],
                                             t["block"])
            size = t["best"]["size_usd"]
            sim = simulate_two_leg(
                t["buy_pool"], t["sell_pool"], t["_buy_snap"],
                t["_sell_snap"], size, t["eth_price"],
                buy_state=buy_state, sell_state=sell_state)
            net = net_scenarios(sim["gross_profit_usd"], size,
                                t["eth_price"])
            calls += buy_state.calls + sell_state.calls
            rows.append({
                "route": t["route"], "block": t["block"],
                "size_usd": size,
                "approx_net_pre_usd": t["best"]["net_pre_usd"],
                "exact_net_pre_usd": net["net_pre_usd"],
                "approx_gross_usd": t["best"]["gross_profit_usd"],
                "exact_gross_usd": sim["gross_profit_usd"],
                "exact_buy_fee_pips": buy_state.fee_pips,
                "exact_sell_fee_pips": sell_state.fee_pips,
                "assumed_buy_fee_pips": pool_fee_pips(t["buy_pool"]),
                "assumed_sell_fee_pips": pool_fee_pips(t["sell_pool"]),
                "eth_calls": buy_state.calls + sell_state.calls,
            })
            print(f"[exact] {t['route']} block {t['block']} "
                  f"approx net ${t['best']['net_pre_usd']:.2f} "
                  f"exact net ${net['net_pre_usd']:.2f} "
                  f"fees exact {buy_state.fee_pips}/"
                  f"{sell_state.fee_pips} pips", flush=True)
        except RateLimited as e:
            rows.append({"route": t["route"], "block": t["block"],
                         "skipped": f"rate limited: {e}"})
            break
        except Exception as e:
            rows.append({"route": t["route"], "block": t["block"],
                         "error": f"{type(e).__name__}: {e}"[:200]})
    return rows


def main(argv):
    import argparse
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("mode", choices=["fetch", "analyze", "all"])
    ap.add_argument("--hours", type=float, default=48)
    ap.add_argument("--end-block", type=int, default=None)
    ap.add_argument("--start-block", type=int, default=None)
    ap.add_argument("--pace", type=float, default=0.8)
    ap.add_argument("--chunk-init", type=int, default=5000)
    ap.add_argument("--chunk-max", type=int, default=20000)
    ap.add_argument("--data-dir", default=DATA_DIR)
    ap.add_argument("--fetch-budget-s", type=float, default=None)
    ap.add_argument("--skip-exact", action="store_true")
    ap.add_argument("--skip-priority", action="store_true")
    args = ap.parse_args(argv)
    if not PAPER_ONLY:
        raise RuntimeError("PAPER_ONLY is False.")
    os.makedirs(args.data_dir, exist_ok=True)
    rpc = Rpc(pace_s=args.pace)
    print(f"[rpc] endpoints (names only): {rpc.endpoint_names()}",
          flush=True)

    window_path = os.path.join(args.data_dir, "window.json")
    if args.mode in ("fetch", "all"):
        if args.end_block:
            end = args.end_block
        else:
            head = int(rpc.call("eth_blockNumber", []), 16)
            end = head - 10
        blocks = int(args.hours * 3600 / 0.2)
        start = args.start_block or (end - blocks + 1)
        # Timestamps for actual span.
        ts = {}
        for label, b in (("start", start), ("end", end)):
            blk = rpc.call("eth_getBlockByNumber", [hex(b), False])
            ts[label] = int(blk["timestamp"], 16)
        window = {"start_block": start, "end_block": end,
                  "start_ts": ts["start"], "end_ts": ts["end"],
                  "span_hours": (ts["end"] - ts["start"]) / 3600.0,
                  "requested_hours": args.hours}
        with open(window_path, "w") as f:
            json.dump(window, f, indent=1)
        print(f"[window] {window}", flush=True)
        stats = fetch_logs(rpc, args.data_dir, start, end,
                           chunk_init=args.chunk_init,
                           chunk_max=args.chunk_max,
                           time_budget_s=args.fetch_budget_s)
        with open(os.path.join(args.data_dir, "fetch_stats.json"),
                  "w") as f:
            json.dump({**stats, "rpc_stats": dict(rpc.stats),
                       "rpc_errors": rpc.errors,
                       "cache_bytes": cache_size_bytes(args.data_dir)},
                      f, indent=1)
        print(f"[fetch] done stopped={stats['stopped']} "
              f"requests={stats['requests']} logs={stats['logs']} "
              f"errors={len(stats['errors'])}", flush=True)
        if stats["stopped"]:
            print("[fetch] PARTIAL coverage — see manifest",
                  flush=True)
            if args.mode == "fetch":
                return 2
        seed_cache = fetch_seed_and_fees(rpc, args.data_dir, start,
                                         end)
    else:
        with open(window_path) as f:
            window = json.load(f)
        start, end = window["start_block"], window["end_block"]
        with open(os.path.join(args.data_dir, "seed_state.json")) as f:
            seed_cache = json.load(f)

    if args.mode in ("analyze", "all"):
        # Restrict analysis to covered intervals if fetch partial:
        # analyze() itself only sees cached logs; coverage is
        # reported from the manifest.
        manifest = load_manifest(args.data_dir)
        gaps = uncovered_intervals(manifest, start, end)
        summary, triggers, _swaps = analyze(args.data_dir, start,
                                            end, seed_cache)
        summary["window"].update(window)
        summary["coverage_gaps"] = gaps
        summary["covered_blocks"] = (end - start + 1) - sum(
            b - a + 1 for a, b in gaps)
        # Aero fee samples summary.
        fee_samples = {}
        for k, v in seed_cache.items():
            if k.startswith("aero_fee:"):
                _t, pool_id, b = k.split(":")
                fee_samples.setdefault(pool_id, []).append(
                    (int(b), v))
        summary["aero_fee_samples_pips"] = {
            POOLS[pid]["name"]: {
                "samples": sorted(v),
                "min_bps": min(x[1] for x in v) / 100.0,
                "max_bps": max(x[1] for x in v) / 100.0,
                "assumed_calm_bps": pool_fee_bps(pid)}
            for pid, v in fee_samples.items()}
        summary["pool_metadata_at_end"] = {
            POOLS[pid]["name"]: seed_cache.get(f"meta:{pid}:{end}")
            for pid in POOLS}
        if not args.skip_priority:
            summary["capture_priority_sample"] = \
                enrich_capture_priority(rpc, args.data_dir, triggers)
        if not args.skip_exact:
            summary["exact_candidate_check"] = exact_candidate_check(
                rpc, triggers)
        summary["rpc_stats"] = dict(rpc.stats)
        summary["rpc_errors"] = rpc.errors
        summary["cache_bytes"] = cache_size_bytes(args.data_dir)
        with open(os.path.join(args.data_dir, "summary.json"),
                  "w") as f:
            json.dump(summary, f, indent=1, default=str)
        # Triggers (excess>0) without private snapshots.
        with gzip.open(os.path.join(args.data_dir,
                                    "triggers.jsonl.gz"), "wt") as f:
            for t in triggers:
                row = {k: v for k, v in t.items()
                       if not k.startswith("_")}
                f.write(json.dumps(row, default=str) + "\n")
        print(json.dumps(summary["routes"], indent=1, default=str))
        print(f"[analyze] swaps={summary['total_swaps']} "
              f"covered={summary['covered_blocks']}/"
              f"{end - start + 1} cache_bytes="
              f"{summary['cache_bytes']}", flush=True)
    return 0




# ---------------------------------------------------------------------------
# Fallback: sampled historical state replay (eth_call slot0)
# ---------------------------------------------------------------------------
# Used ONLY if eth_getLogs is rate-limit-blocked on the public
# endpoint (observed Dec 12, 2026: HTTP 429 "request limit reached"
# for every getLogs shape, single-block included, while eth_call /
# eth_blockNumber succeed). This is snapshot evidence, persistence-
# biased like polling shadow — it does NOT replace the Swap-log
# replay and cannot see transient intra-sample gaps or capture
# transactions. Labelled as such in every output.
def fetch_samples(rpc, data_dir, start, end, step_blocks=2500):
    """slot0 (+liquidity every sample; 18 eth_calls/sample, paced,
    resumable cache samples.jsonl). Returns list of sample dicts."""
    path = os.path.join(data_dir, "samples.jsonl")
    done = {}
    if os.path.exists(path):
        with open(path) as f:
            for line in f:
                row = json.loads(line)
                done[row["block"]] = row
    blocks = list(range(start, end + 1, step_blocks))
    if blocks[-1] != end:
        blocks.append(end)
    with open(path, "a") as out:
        for i, b in enumerate(blocks):
            if b in done:
                continue
            row = {"block": b, "pools": {}}
            for pool_id, p in POOLS.items():
                # slot0 only (9 calls/sample); liquidity is fetched
                # on demand for excess>6 candidate samples only.
                s0 = rpc.eth_call(p["address"], selector("slot0()"),
                                  hex(b))
                sqrt_p = int(s0[2:66], 16)
                row["pools"][pool_id] = {
                    "sqrt_price_x96": sqrt_p,
                    "tick": _signed_word(s0, 1),
                    "liquidity": None,
                    "price": price_base_in_quote(pool_id, sqrt_p)}
            out.write(json.dumps(row) + "\n")
            out.flush()
            done[b] = row
            if i % 25 == 0:
                print(f"[samples] {i}/{len(blocks)} block {b}",
                      flush=True)
    return [done[b] for b in blocks if b in done]


def analyze_samples(samples, step_blocks):
    """Route excess/would-fire at snapshot times only."""
    routes = {}
    for route_id, pa, pb in ROUTES:
        gaps, excesses, trigs = [], [], []
        for idx, row in enumerate(samples):
            snap_a, snap_b = row["pools"][pa], row["pools"][pb]
            eth_price = row["pools"]["uni_weth_usdc_05"]["price"]
            price_a, price_b = snap_a["price"], snap_b["price"]
            if POOLS[pa]["quote"] != POOLS[pb]["quote"]:
                if POOLS[pa]["quote"] == "WETH":
                    price_a *= eth_price
                if POOLS[pb]["quote"] == "WETH":
                    price_b *= eth_price
            gap = gap_bps(price_a, price_b)
            exc = excess_bps(gap, pool_fee_bps(pa), pool_fee_bps(pb))
            exc_stress = excess_bps(gap, pool_fee_bps(pa, "stress"),
                                    pool_fee_bps(pb, "stress"))
            gaps.append(abs(gap))
            excesses.append(exc)
            if exc > 0:
                buy, sell = (pa, pb) if price_a < price_b else (pb, pa)
                trig = {"route": route_id, "block": row["block"],
                        "sample_index": idx, "gap_bps": gap,
                        "excess_bps": exc,
                        "excess_stress_bps": exc_stress,
                        "buy_pool": buy, "sell_pool": sell,
                        "eth_price": eth_price}
                if exc > SIM_EXCESS_MIN_BPS and \
                        row["pools"][buy]["liquidity"] is not None \
                        and row["pools"][sell]["liquidity"] is not None:
                    best = best_size(buy, sell, row["pools"][buy],
                                     row["pools"][sell], eth_price)
                    trig["best"] = {k: v for k, v in best.items()
                                    if k != "base_out_raw"}
                trigs.append(trig)
        # Snapshot-persistence: excess still >0 at next sample.
        for t in trigs:
            nxt = t["sample_index"] + 1
            t["excess_next_sample_bps"] = (
                excesses[nxt] if nxt < len(excesses) else None)
            t["persist_next_sample"] = bool(
                t["excess_next_sample_bps"] is not None
                and t["excess_next_sample_bps"] > 0)
        simmed = [t for t in trigs if "best" in t]
        routes[route_id] = {
            "pool_a": POOLS[pa]["name"], "pool_b": POOLS[pb]["name"],
            "fee_a_bps_calm": pool_fee_bps(pa),
            "fee_b_bps_calm": pool_fee_bps(pb),
            "samples": len(samples),
            "gap_abs_bps_pct": percentiles(gaps),
            "excess_gt0_samples": len(trigs),
            "excess_gt0_episodes": count_episodes(excesses),
            "excess_stress_gt0_samples": sum(
                1 for t in trigs if t["excess_stress_bps"] > 0),
            "excess_bps_pct_when_pos": percentiles(
                [t["excess_bps"] for t in trigs]),
            "persist_next_sample_of_excess_gt0": sum(
                1 for t in trigs if t["persist_next_sample"]),
            "would_fire": {
                "net_pre_ge_2": sum(
                    1 for t in simmed
                    if t["best"]["net_pre_usd"] >= 2),
                "net_pre_ge_10": sum(
                    1 for t in simmed
                    if t["best"]["net_pre_usd"] >= 10),
                "net_pre_ge_12.50_dynamic": sum(
                    1 for t in simmed
                    if t["best"]["net_pre_usd"] >= FLAT_DYNAMIC_USD),
                "net_phi_0.5_ge_10": sum(
                    1 for t in simmed
                    if t["best"]["net_phi_0.5_usd"] >= 10),
                "net_phi_0.76_ge_10": sum(
                    1 for t in simmed
                    if t["best"]["net_phi_0.76_usd"] >= 10),
            },
            "best_net_pre_usd_pct": percentiles(
                [t["best"]["net_pre_usd"] for t in simmed]),
            "triggers": trigs,
        }
    return {"mode": "sampled_snapshot_fallback_NOT_swap_log_replay",
            "step_blocks": step_blocks,
            "step_seconds_at_200ms": step_blocks * 0.2,
            "samples": len(samples), "routes": routes}


def sampled_main(argv):
    """CLI: historical_replay.py sampled [--step 2500] [--pace 0.5]
    Reads window.json, fetches seed/fees + samples, writes
    sampled_summary.json. Fallback only — see module note above."""
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--step", type=int, default=2500)
    ap.add_argument("--pace", type=float, default=0.5)
    ap.add_argument("--data-dir", default=DATA_DIR)
    args = ap.parse_args(argv)
    with open(os.path.join(args.data_dir, "window.json")) as f:
        window = json.load(f)
    start, end = window["start_block"], window["end_block"]
    rpc = Rpc(pace_s=args.pace)
    print(f"[rpc] endpoints (names only): {rpc.endpoint_names()}",
          flush=True)
    seed_cache = fetch_seed_and_fees(rpc, args.data_dir, start, end)
    samples = fetch_samples(rpc, args.data_dir, start, end,
                            step_blocks=args.step)
    # On-demand liquidity for excess>6 candidate samples.
    prelim = analyze_samples(samples, args.step)
    by_block = {r["block"]: r for r in samples}
    need = set()
    for r in prelim["routes"].values():
        for t in r["triggers"]:
            if t["excess_bps"] > SIM_EXCESS_MIN_BPS:
                need.add((t["block"], t["buy_pool"]))
                need.add((t["block"], t["sell_pool"]))
    for b, pool_id in sorted(need):
        snap = by_block[b]["pools"][pool_id]
        if snap["liquidity"] is None:
            liq = rpc.eth_call(POOLS[pool_id]["address"],
                               selector("liquidity()"), hex(b))
            snap["liquidity"] = int(liq, 16)
    print(f"[samples] liquidity filled for {len(need)} "
          f"candidate pool-blocks", flush=True)
    summary = analyze_samples(samples, args.step)
    summary["window"] = window
    fee_samples = {}
    for k, v in seed_cache.items():
        if k.startswith("aero_fee:"):
            _t, pool_id, b = k.split(":")
            fee_samples.setdefault(pool_id, []).append((int(b), v))
    summary["aero_fee_samples_pips"] = {
        POOLS[pid]["name"]: {
            "samples": sorted(v),
            "min_bps": min(x[1] for x in v) / 100.0,
            "max_bps": max(x[1] for x in v) / 100.0,
            "assumed_calm_bps": pool_fee_bps(pid)}
        for pid, v in fee_samples.items()}
    summary["pool_metadata_at_end"] = {
        POOLS[pid]["name"]: seed_cache.get(f"meta:{pid}:{end}")
        for pid in POOLS}
    summary["seed_prices"] = {
        POOLS[pid]["name"]: seed_cache[f"seed:{pid}:{start - 1}"]
        ["price"] for pid in POOLS}
    summary["rpc_stats"] = dict(rpc.stats)
    summary["rpc_errors"] = rpc.errors
    summary["cache_bytes"] = cache_size_bytes(args.data_dir)
    with open(os.path.join(args.data_dir,
                           "sampled_summary.json"), "w") as f:
        json.dump(summary, f, indent=1, default=str)
    for route_id, r in summary["routes"].items():
        print(route_id, "samples", r["samples"], "excess>0",
              r["excess_gt0_samples"], "episodes",
              r["excess_gt0_episodes"], "would_fire", r["would_fire"],
              "gap_p99", r["gap_abs_bps_pct"]["99"], flush=True)
    print(f"[sampled] cache_bytes={summary['cache_bytes']} "
          f"rpc={dict(rpc.stats)}", flush=True)
    return 0


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "sampled":
        sys.exit(sampled_main(sys.argv[2:]))
    sys.exit(main(sys.argv[1:]))
