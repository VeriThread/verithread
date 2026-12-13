#!/usr/bin/env python3
"""Robinhood Chain 24h tournament scan — paper/read-only only.

Standardized scan per chain-tournament-24h-protocol-2026-12-12.md.
Reuses Verithread exact V3 SwapMath (swap_math_multitick) and the
historical_replay instrument design: prices exact from Swap-log
sqrtPriceX96, excess = |gap| - feeA - feeB, approx two-leg sim
(constant-liquidity, upper bound), exact pinned-block re-simulation
of top candidates via archive eth_call tick state.

Endpoints (hosts only, public, no key):
- logs/headers/tx: rpc.mainnet.chain.robinhood.com (official;
  getLogs cap ~10,000 matched logs/query, no archive state)
- archive eth_call: robinhood.drpc.org (keyless archive verified
  Dec 12, 2026; getLogs unusable there, not used for logs)

V4 pools excluded (singleton/hooks, fees unverified) — stated in
report. Dynamic-fee pools (Aero/Ramses): fee() sampled across the
window via archive eth_call; median used primary, max as stress.
Fee units assumed pips (1e-6) as in Slipstream; labelled assumption
until quoter parity.

No execution, deployment, signing, spending, signups, scheduled
runs, or Supabase writes. No secrets.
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

CORE = os.path.expanduser("~/workspace/verithread/core")
sys.path.insert(0, CORE)
import swap_math_multitick as sm
from paper_arbitrage import keccak256

PAPER_ONLY = True
LOGS_RPC = "https://rpc.mainnet.chain.robinhood.com"
ARCHIVE_RPC = "https://robinhood.rpc.pinax.network"  # keyless
# archive eth_call verified Dec 12; robinhood.drpc.org also works
# keyless but flaky under load (400s/resets), used for seed/fees
DATA_DIR = os.path.dirname(os.path.abspath(__file__))
SWAP_TOPIC = "0x" + keccak256(
    b"Swap(address,address,int256,int256,uint160,uint128,int24)").hex()

TOKENS = {  # symbol -> (address lower, decimals) verified on-chain Dec 12
    "WETH": ("0x0bd7d308f8e1639fab988df18a8011f41eacad73", 18),
    "USDG": ("0x5fc5360d0400a0fd4f2af552add042d716f1d168", 6),
    "cbBTC": ("0xcec185eb182c47d1ba1efc84e6959e18cd620be4", 8),
    "PONS": ("0x39dbed3a2bd333467115de45665cc57f813c4571", 18),
}
ADDR_TO_TOKEN = {v[0]: k for k, v in TOKENS.items()}

# Pinned Dec 12, 2026 ~20:50 EST from DexScreener/GeckoTerminal
# snapshot + on-chain fee()/factory() reads (see pools-endpoint
# notes). token0/token1 re-verified on-chain by `meta` step.
# fee_pips None = dynamic (Aero/Ramses), sampled.
POOLS = {
    "uni_eth_1": {"name": "WETH/USDG UniV3 1bp", "venue": "uniswap",
        "address": "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
        "base": "WETH", "quote": "USDG", "fee_pips": 100,
        "tick_spacing": 1, "liq_usd": 7.94e6, "vol24_usd": 14.22e6},
    "uni_eth_5": {"name": "WETH/USDG UniV3 5bp", "venue": "uniswap",
        "address": "0x69bfa f19c9f377bb306a89aed9f6b07e2c1a8d9a".replace(" ", ""),
        "base": "WETH", "quote": "USDG", "fee_pips": 500,
        "tick_spacing": 10, "liq_usd": 0.69e6, "vol24_usd": 0.72e6},
    "aero_eth": {"name": "WETH/USDG Aero", "venue": "aero",
        "address": "0x7615926023bb149f36095645c2a81dc367d39750",
        "base": "WETH", "quote": "USDG", "fee_pips": None,
        "tick_spacing": 50, "liq_usd": 0.70e6, "vol24_usd": 16.74e6},
    "ramses_eth": {"name": "WETH/USDG Ramses", "venue": "ramses",
        "address": "0xfae65eaa11943f45e83d5b45dc7a7c801c51bfb0",
        "base": "WETH", "quote": "USDG", "fee_pips": None,
        "tick_spacing": 1, "liq_usd": 0.43e6, "vol24_usd": 2.45e6},
    "uni_btc": {"name": "cbBTC/USDG UniV3 5bp", "venue": "uniswap",
        "address": "0x9664d869540e9d0a76f12c6623946c6d5d201e09",
        "base": "cbBTC", "quote": "USDG", "fee_pips": 500,
        "tick_spacing": 10, "liq_usd": 0.152e6, "vol24_usd": 0.187e6},
    "ramses_btc": {"name": "cbBTC/USDG Ramses", "venue": "ramses",
        "address": "0x78b4382721830f573916858c3ff10f6072d09897",
        "base": "cbBTC", "quote": "USDG", "fee_pips": None,
        "tick_spacing": 10, "liq_usd": 0.019e6, "vol24_usd": 0.041e6},
    "uni_pons_weth": {"name": "PONS/WETH UniV3 30bp", "venue": "uniswap",
        "address": "0xed50bdee a8adc232f159486192a4157281d722ff".replace(" ", ""),
        "base": "PONS", "quote": "WETH", "fee_pips": 3000,
        "tick_spacing": 60, "liq_usd": 0.84e6, "vol24_usd": 2.96e6},
    "ramses_pons_weth": {"name": "PONS/WETH Ramses", "venue": "ramses",
        "address": "0x51b6ca77dea e9f17c1d89edfb301ae50053c57a5".replace(" ", ""),
        "base": "PONS", "quote": "WETH", "fee_pips": None,
        "tick_spacing": 100, "liq_usd": 0.36e6, "vol24_usd": 4.10e6},
    "aero_pons_usdg": {"name": "PONS/USDG Aero", "venue": "aero",
        "address": "0xd75790f3a3f639fedb7406df6dabb5bb8605949b",
        "base": "PONS", "quote": "USDG", "fee_pips": None,
        "tick_spacing": 100, "liq_usd": 0.22e6, "vol24_usd": 3.78e6},
    "ramses_pons_usdg": {"name": "PONS/USDG Ramses", "venue": "ramses",
        "address": "0xf2a0be59ab76b96f957bd5e5b967f2b75e8db269",
        "base": "PONS", "quote": "USDG", "fee_pips": None,
        "tick_spacing": None, "liq_usd": 0.41e6, "vol24_usd": 1.60e6},
}
ADDR_TO_POOL = {p["address"]: k for k, p in POOLS.items()}

ROUTES = [
    ("ETH uni1-aero", "uni_eth_1", "aero_eth"),
    ("ETH uni1-ramses", "uni_eth_1", "ramses_eth"),
    ("ETH uni1-uni5", "uni_eth_1", "uni_eth_5"),
    ("ETH aero-ramses", "aero_eth", "ramses_eth"),
    ("BTC uni-ramses", "uni_btc", "ramses_btc"),
    ("PONS/WETH uni-ramses", "uni_pons_weth", "ramses_pons_weth"),
    ("PONS/USDG aero-ramses", "aero_pons_usdg", "ramses_pons_usdg"),
]

BUFFER_BPS = 2.0
GAS_UNITS = 500000
GAS_GWEI = 0.020          # baseFee sample Dec 12 ~20:49 EST
SIZES_USD = [500, 2500, 10000]
APPROX_SIZES_USD = [500, 1000, 2500, 5000, 10000]
LAGS_BLOCKS = [5, 10]     # ~0.56s / ~1.12s at 112ms; Base +2
                          # Flashblocks = 400ms ~ +4 blocks here;
                          # +5 primary, +10 stress. Stated.
SIM_EXCESS_MIN_BPS = 4.0  # below: net>=$2 impossible at $10k
                          # after 2bp buffer alone (2bp=$2)


def selector(sig):
    return "0x" + keccak256(sig.encode()).hex()[:8]


class Rpc:
    def __init__(self, url, pace=0.35):
        self.url = url
        self.pace = pace
        self.calls = 0
        self.errors = collections.Counter()

    def call(self, method, params, retries=4):
        last = None
        for attempt in range(retries):
            time.sleep(self.pace)
            body = json.dumps({"jsonrpc": "2.0", "id": 1,
                               "method": method,
                               "params": params}).encode()
            req = urllib.request.Request(
                self.url, data=body,
                headers={"Content-Type": "application/json",
                         "User-Agent": "verithread-replay/1.0"})
            try:
                self.calls += 1
                with urllib.request.urlopen(req, timeout=60) as r:
                    out = json.load(r)
                if "error" in out:
                    msg = str(out["error"])[:200]
                    self.errors[msg[:60]] += 1
                    raise RuntimeError(f"{method}: {msg}")
                return out["result"]
            except urllib.error.HTTPError as e:
                last = e
                self.errors[f"HTTP {e.code}"] += 1
                wait = 20 if e.code == 429 else 3 * (attempt + 1)
                print(f"[rpc] HTTP {e.code} {method}, backoff {wait}s",
                      flush=True)
                time.sleep(wait)
            except RuntimeError:
                raise
            except Exception as e:  # connection resets etc.
                last = e
                self.errors[type(e).__name__] += 1
                time.sleep(3 * (attempt + 1))
        raise RuntimeError(f"{method} failed after retries: {last}")

    def eth_call(self, to, data, block="latest"):
        return self.call("eth_call",
                         [{"to": to, "data": data}, block])

    def batch_eth_call(self, calls, block):
        """calls: list of (to, data). Returns list of results."""
        out = []
        for i in range(0, len(calls), 20):
            chunk = calls[i:i + 20]
            for attempt in range(4):
                time.sleep(self.pace)
                body = json.dumps([
                    {"jsonrpc": "2.0", "id": j, "method": "eth_call",
                     "params": [{"to": to, "data": data}, block]}
                    for j, (to, data) in enumerate(chunk)]).encode()
                req = urllib.request.Request(
                    self.url, data=body,
                    headers={"Content-Type": "application/json",
                             "User-Agent": "verithread-replay/1.0"})
                try:
                    self.calls += len(chunk)
                    with urllib.request.urlopen(req, timeout=60) as r:
                        resp = json.load(r)
                    resp.sort(key=lambda x: x["id"])
                    for item in resp:
                        if "error" in item:
                            raise RuntimeError(str(item["error"])[:160])
                        out.append(item["result"])
                    break
                except urllib.error.HTTPError as e:
                    self.errors[f"HTTP {e.code}"] += 1
                    if e.code in (400, 403):
                        # batch unsupported here: sequential fallback
                        for to, data in chunk:
                            out.append(self.eth_call(to, data, block))
                        break
                    wait = 20 if e.code == 429 else 3 * (attempt + 1)
                    print(f"[rpc] batch HTTP {e.code}, backoff {wait}s",
                          flush=True)
                    time.sleep(wait)
                except RuntimeError:
                    raise
                except Exception as e:
                    self.errors[type(e).__name__] += 1
                    time.sleep(3 * (attempt + 1))
            else:
                raise RuntimeError("batch eth_call failed")
        return out


def _word(data_hex, i):
    return int(data_hex[2 + i * 64:2 + (i + 1) * 64], 16)


def _signed_word(data_hex, i, bits=256):
    v = _word(data_hex, i)
    return v - 2 ** bits if v >= 2 ** (bits - 1) else v


def price_base_in_quote(pool, sqrt_price_x96):
    dec0 = TOKENS[pool["token0"]][1]
    dec1 = TOKENS[pool["token1"]][1]
    ratio = (sqrt_price_x96 / sm.Q96) ** 2
    t1_per_t0 = ratio * 10 ** (dec0 - dec1)
    if pool["base"] == pool["token0"]:
        return t1_per_t0
    return 1.0 / t1_per_t0


def gap_bps(price_a, price_b):
    return 10000.0 * math.log(price_a / price_b)


def excess_bps(gap, fee_a_bps, fee_b_bps):
    return abs(gap) - fee_a_bps - fee_b_bps


def decode_swap_log(log):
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
        "price": price_base_in_quote(POOLS[pool_id], sqrt_p),
    }


# ---------------------------------------------------------------- meta
def load_meta():
    path = os.path.join(DATA_DIR, "meta.json")
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    return {}


def apply_meta(meta):
    for pid, m in meta.get("pools", {}).items():
        POOLS[pid]["token0"] = m["token0"]
        POOLS[pid]["token1"] = m["token1"]
        if POOLS[pid]["tick_spacing"] is None:
            POOLS[pid]["tick_spacing"] = m["tick_spacing"]


def step_meta():
    rpc = Rpc(LOGS_RPC)
    meta = {"pools": {}}
    for pid, p in POOLS.items():
        t0 = rpc.eth_call(p["address"], selector("token0()"))
        t1 = rpc.eth_call(p["address"], selector("token1()"))
        fee = rpc.eth_call(p["address"], selector("fee()"))
        ts = rpc.eth_call(p["address"], selector("tickSpacing()"))
        a0 = "0x" + t0[-40:].lower()
        a1 = "0x" + t1[-40:].lower()
        meta["pools"][pid] = {
            "token0": ADDR_TO_TOKEN.get(a0, a0),
            "token1": ADDR_TO_TOKEN.get(a1, a1),
            "token0_addr": a0, "token1_addr": a1,
            "fee_raw_latest": int(fee, 16),
            "tick_spacing": int(ts, 16)}
        print(pid, meta["pools"][pid], flush=True)
    # Morpho singleton reported address: verify code + flashFee=0
    morpho = "0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010"
    code = rpc.call("eth_getCode", [morpho, "latest"])
    meta["morpho"] = {"address": morpho,
                      "code_bytes": (len(code) - 2) // 2}
    try:
        # flashFee(address,uint256) ERC-3156 style probe
        data = selector("flashFee(address,uint256)") + \
            TOKENS["USDG"][0][2:].rjust(64, "0") + \
            (10 ** 9).to_bytes(32, "big").hex()
        r = rpc.eth_call(morpho, data)
        meta["morpho"]["flashFee_usdg_1000"] = int(r, 16)
    except Exception as e:
        meta["morpho"]["flashFee_error"] = str(e)[:160]
    # USDG balance held by Morpho (flash depth upper bound)
    try:
        data = selector("balanceOf(address)") + morpho[2:].rjust(64, "0")
        r = rpc.eth_call(TOKENS["USDG"][0], data)
        meta["morpho"]["usdg_balance"] = int(r, 16) / 1e6
        data = selector("balanceOf(address)") + morpho[2:].rjust(64, "0")
        r = rpc.eth_call(TOKENS["WETH"][0], data)
        meta["morpho"]["weth_balance"] = int(r, 16) / 1e18
    except Exception as e:
        meta["morpho"]["balance_error"] = str(e)[:160]
    print("morpho", meta["morpho"], flush=True)
    with open(os.path.join(DATA_DIR, "meta.json"), "w") as f:
        json.dump(meta, f, indent=1)
    return meta


# ---------------------------------------------------------------- fetch
def block_ts(rpc, n):
    b = rpc.call("eth_getBlockByNumber", [hex(n), False])
    return int(b["timestamp"], 16)


def find_window(rpc, hours=24):
    head = int(rpc.call("eth_blockNumber", []), 16)
    head_ts = block_ts(rpc, head)
    target = head_ts - hours * 3600
    lo, hi = head - 2_000_000, head
    while lo < hi:  # first block with ts > target
        mid = (lo + hi) // 2
        if block_ts(rpc, mid) <= target:
            lo = mid + 1
        else:
            hi = mid
    start = lo
    return {"start": start, "end": head, "head_ts": head_ts,
            "start_ts": block_ts(rpc, start)}


def step_fetch():
    rpc = Rpc(LOGS_RPC, pace=0.4)
    wpath = os.path.join(DATA_DIR, "window.json")
    if os.path.exists(wpath):
        with open(wpath) as f:
            window = json.load(f)
    else:
        window = find_window(rpc, 24)
        with open(wpath, "w") as f:
            json.dump(window, f, indent=1)
    start, end = window["start"], window["end"]
    print(f"[window] {start}-{end} blocks={end-start+1} "
          f"span_h={(window['head_ts']-window['start_ts'])/3600:.3f}",
          flush=True)
    manifest_path = os.path.join(DATA_DIR, "manifest.json")
    manifest = {"chunks": []}
    if os.path.exists(manifest_path):
        with open(manifest_path) as f:
            manifest = json.load(f)
    done = {(c["from"], c["to"]) for c in manifest["chunks"]}
    addresses = [p["address"] for p in POOLS.values()]
    chunk = 25000
    cur = start
    # resume: skip covered prefix
    covered = sorted(done)
    for a, b in covered:
        if a <= cur <= b + 1:
            cur = max(cur, b + 1)
    stats = {"requests": 0, "cap_shrinks": 0, "logs": 0}
    while cur <= end:
        nxt = min(end, cur + chunk - 1)
        if (cur, nxt) in done:
            cur = nxt + 1
            continue
        try:
            stats["requests"] += 1
            logs = rpc.call("eth_getLogs", [{
                "fromBlock": hex(cur), "toBlock": hex(nxt),
                "address": addresses, "topics": [SWAP_TOPIC]}],
                retries=3)
        except RuntimeError as e:
            if "exceeds limit" in str(e) and chunk > 1000:
                chunk //= 2
                stats["cap_shrinks"] += 1
                print(f"[fetch] cap hit, chunk->{chunk}", flush=True)
                continue
            raise
        fname = f"logs_{cur}_{nxt}.json.gz"
        with gzip.open(os.path.join(DATA_DIR, fname), "wt") as f:
            json.dump(logs, f)
        manifest["chunks"].append(
            {"from": cur, "to": nxt, "file": fname,
             "logs": len(logs)})
        with open(manifest_path, "w") as f:
            json.dump(manifest, f, indent=1)
        stats["logs"] += len(logs)
        print(f"[fetch] {cur}-{nxt} logs={len(logs)} "
              f"progress={(nxt-start+1)/(end-start+1):.1%}",
              flush=True)
        cur = nxt + 1
        if len(logs) < 3000 and chunk < 50000:
            chunk = min(50000, chunk * 2)
    total_logs = sum(c["logs"] for c in manifest["chunks"])
    print(f"[fetch] done chunks={len(manifest['chunks'])} "
          f"logs={total_logs} stats={stats} errors={dict(rpc.errors)}",
          flush=True)
    return window, manifest


def load_logs(window):
    with open(os.path.join(DATA_DIR, "manifest.json")) as f:
        manifest = json.load(f)
    logs = []
    for c in manifest["chunks"]:
        with gzip.open(os.path.join(DATA_DIR, c["file"]), "rt") as f:
            logs.extend(json.load(f))
    return logs, manifest


# ------------------------------------------------- seed + dynamic fees
def step_seed_fees(window):
    """Seed slot0 at start-1 + dynamic fee() samples every ~2h,
    via archive endpoint. Cached."""
    path = os.path.join(DATA_DIR, "seed_fees.json")
    cache = {}
    if os.path.exists(path):
        with open(path) as f:
            cache = json.load(f)
    rpc = Rpc(ARCHIVE_RPC, pace=0.4)
    start, end = window["start"], window["end"]

    def save():
        with open(path, "w") as f:
            json.dump(cache, f, indent=1)

    for pid, p in POOLS.items():
        key = f"seed:{pid}:{start-1}"
        if key not in cache:
            s0 = rpc.eth_call(p["address"], selector("slot0()"),
                              hex(start - 1))
            liq = rpc.eth_call(p["address"], selector("liquidity()"),
                               hex(start - 1))
            sqrt_p = int(s0[2:66], 16)
            cache[key] = {"sqrt_price_x96": sqrt_p,
                          "tick": _signed_word(s0, 1),
                          "liquidity": int(liq, 16),
                          "price": price_base_in_quote(p, sqrt_p)}
            save()
            print(f"[seed] {pid} price={cache[key]['price']:.6g}",
                  flush=True)
    step = max(1, (end - start) // 12)
    sample_blocks = list(range(start, end + 1, step))
    if sample_blocks[-1] != end:
        sample_blocks.append(end)
    for pid, p in POOLS.items():
        if p["fee_pips"] is not None:
            continue
        for b in sample_blocks:
            key = f"fee:{pid}:{b}"
            if key not in cache:
                try:
                    r = rpc.eth_call(p["address"], selector("fee()"),
                                     hex(b))
                    cache[key] = int(r, 16)
                except Exception as e:
                    cache[key] = {"error": str(e)[:120]}
                save()
    print(f"[seed] archive calls={rpc.calls} "
          f"errors={dict(rpc.errors)}", flush=True)
    return cache


def fee_pips(pool_id, seed_fees, scenario="median"):
    p = POOLS[pool_id]
    if p["fee_pips"] is not None:
        return p["fee_pips"]
    vals = [v for k, v in seed_fees.items()
            if k.startswith(f"fee:{pool_id}:")
            and isinstance(v, int)]
    if not vals:
        return None
    if scenario == "max":
        return max(vals)
    return int(statistics.median(vals))


def fee_range(pool_id, seed_fees):
    vals = [v for k, v in seed_fees.items()
            if k.startswith(f"fee:{pool_id}:")
            and isinstance(v, int)]
    if not vals:
        return None
    return {"n": len(vals), "min": min(vals), "max": max(vals),
            "median": statistics.median(vals)}


# ---------------------------------------------------------------- sim
def _usd_to_raw(token, usd, eth_price):
    if token == "USDG":
        return int(usd * 10 ** 6)
    if token == "WETH":
        return int(usd / eth_price * 10 ** 18)
    raise ValueError(token)


def _raw_to_usd(token, raw, eth_price):
    if token == "USDG":
        return raw / 10 ** 6
    if token == "WETH":
        return raw / 10 ** 18 * eth_price
    raise ValueError(token)


def simulate_two_leg(buy_id, sell_id, buy_snap, sell_snap, size_usd,
                     eth_price, fees_pips, buy_state=None,
                     sell_state=None):
    bp, sp = POOLS[buy_id], POOLS[sell_id]
    base = bp["base"]
    assert sp["base"] == base and bp["quote"] == sp["quote"]
    if buy_state is None:
        buy_state = sm.SyntheticPoolState(
            buy_snap["sqrt_price_x96"], buy_snap["tick"],
            buy_snap["liquidity"], bp["tick_spacing"],
            fees_pips[buy_id], {})
    if sell_state is None:
        sell_state = sm.SyntheticPoolState(
            sell_snap["sqrt_price_x96"], sell_snap["tick"],
            sell_snap["liquidity"], sp["tick_spacing"],
            fees_pips[sell_id], {})
    amount_in = _usd_to_raw(bp["quote"], size_usd, eth_price)
    leg1 = sm.simulate_exact_input(
        buy_state, amount_in,
        zero_for_one=(bp["quote"] == bp["token0"]))
    leg2 = sm.simulate_exact_input(
        sell_state, leg1["amount_out"],
        zero_for_one=(base == sp["token0"]))
    out_usd = _raw_to_usd(sp["quote"], leg2["amount_out"], eth_price)
    return {"size_usd": size_usd,
            "gross_profit_usd": out_usd - size_usd,
            "leg1_partial": leg1["partial_fill"],
            "leg2_partial": leg2["partial_fill"]}


def net_stack(gross_usd, size_usd, eth_price):
    buffer_usd = size_usd * BUFFER_BPS / 10000.0
    gas = GAS_UNITS * GAS_GWEI * 1e-9 * eth_price
    net0 = gross_usd - buffer_usd - gas          # Morpho 0% flash
    net5 = net0 - size_usd * 5.0 / 10000.0       # Aave-style 5bp
    return {"buffer_usd": buffer_usd, "gas_usd": gas,
            "net_morpho0_usd": net0, "net_aave5_usd": net5,
            "net_phi_0.5_usd": net0 * 0.5 if net0 > 0 else net0,
            "net_phi_0.76_usd": net0 * 0.24 if net0 > 0 else net0}


def best_approx(buy_id, sell_id, buy_snap, sell_snap, eth_price,
                fees_pips):
    best = None
    for size in APPROX_SIZES_USD:
        sim = simulate_two_leg(buy_id, sell_id, buy_snap, sell_snap,
                               size, eth_price, fees_pips)
        row = {**sim, **net_stack(sim["gross_profit_usd"], size,
                                  eth_price)}
        if best is None or row["net_morpho0_usd"] > \
                best["net_morpho0_usd"]:
            best = row
    return best


def state_at_block(blocks, snaps, seed_snap, block):
    i = bisect.bisect_right(blocks, block) - 1
    return snaps[i] if i >= 0 else seed_snap


def count_episodes(series):
    eps, in_ep = 0, False
    for e in series:
        if e > 0 and not in_ep:
            eps += 1
            in_ep = True
        elif e <= 0:
            in_ep = False
    return eps


# ---------------------------------------------------------------- analyze
def step_analyze(window, seed_fees):
    logs, manifest = load_logs(window)
    swaps = [decode_swap_log(l) for l in logs]
    swaps.sort(key=lambda s: (s["block"], s["tx_index"],
                              s["log_index"]))
    seen, uniq = set(), []
    for s in swaps:
        k = (s["pool"], s["block"], s["tx"], s["log_index"])
        if k not in seen:
            seen.add(k)
            uniq.append(s)
    swaps = uniq
    start, end = window["start"], window["end"]
    fees = {pid: fee_pips(pid, seed_fees) for pid in POOLS}
    fees_max = {pid: fee_pips(pid, seed_fees, "max") for pid in POOLS}
    print("[fees] median pips", fees)
    print("[fees] max pips", fees_max)

    seed = {}
    for pid in POOLS:
        c = seed_fees[f"seed:{pid}:{start-1}"]
        seed[pid] = {"sqrt_price_x96": c["sqrt_price_x96"],
                     "tick": c["tick"], "liquidity": c["liquidity"],
                     "price": c["price"], "block": start - 1}
    # per-pool sorted snapshots for lag state
    pool_blocks = {pid: [] for pid in POOLS}
    pool_snaps = {pid: [] for pid in POOLS}
    for s in swaps:
        pool_blocks[s["pool"]].append(s["block"])
        pool_snaps[s["pool"]].append(
            {"sqrt_price_x96": s["sqrt_price_x96"],
             "tick": s["tick"], "liquidity": s["liquidity"],
             "price": s["price"], "block": s["block"]})
    # tx -> pools touched (capture detection)
    tx_pools = collections.defaultdict(set)
    tx_block = {}
    for s in swaps:
        tx_pools[s["tx"]].add(s["pool"])
        tx_block[s["tx"]] = s["block"]

    eth_seed_price = seed["uni_eth_1"]["price"]
    routes_out = {}
    triggers_all = []
    for route_id, pa, pb in ROUTES:
        both_blocks = sorted(
            tx_block[tx] for tx, ps in tx_pools.items()
            if pa in ps and pb in ps)
        both_txs = sorted(
            ((tx_block[tx], tx) for tx, ps in tx_pools.items()
             if pa in ps and pb in ps))
        fa, fb = fees[pa] / 100.0, fees[pb] / 100.0
        excess_series = []
        triggers = []
        # evaluate on every swap in either pool, state = latest
        # snapshot of each pool at that moment (post-swap)
        cur = {pa: seed[pa], pb: seed[pb]}
        eth_price = eth_seed_price
        for s in swaps:
            if s["pool"] == "uni_eth_1":
                eth_price = s["price"]
            if s["pool"] not in (pa, pb):
                continue
            cur[s["pool"]] = {"sqrt_price_x96": s["sqrt_price_x96"],
                              "tick": s["tick"],
                              "liquidity": s["liquidity"],
                              "price": s["price"],
                              "block": s["block"]}
            gap = gap_bps(cur[pa]["price"], cur[pb]["price"])
            exc = excess_bps(gap, fa, fb)
            excess_series.append(exc)
            if exc <= 0:
                continue
            # buy cheap, sell expensive
            if gap > 0:
                buy_id, sell_id = pb, pa
            else:
                buy_id, sell_id = pa, pb
            trig = {"route": route_id, "block": s["block"],
                    "tx": s["tx"], "gap_bps": gap,
                    "excess_bps": exc, "buy": buy_id,
                    "sell": sell_id, "eth_price": eth_price}
            # lag excess
            for lag in LAGS_BLOCKS:
                sa = state_at_block(pool_blocks[pa], pool_snaps[pa],
                                    seed[pa], s["block"] + lag)
                sb = state_at_block(pool_blocks[pb], pool_snaps[pb],
                                    seed[pb], s["block"] + lag)
                trig[f"excess_plus{lag}"] = excess_bps(
                    gap_bps(sa["price"], sb["price"]), fa, fb)
            # capture: tx touching both pools in +1..+10
            i = bisect.bisect_right(both_blocks, s["block"])
            cap = None
            if i < len(both_blocks) and \
                    both_blocks[i] <= s["block"] + 10:
                cap = {"block": both_blocks[i],
                       "lag": both_blocks[i] - s["block"],
                       "tx": both_txs[i][1]}
            trig["capture"] = cap
            if exc > SIM_EXCESS_MIN_BPS:
                best = best_approx(buy_id, sell_id, cur[buy_id],
                                   cur[sell_id], eth_price, fees)
                trig["approx_best"] = best
            triggers.append(trig)
        wf2 = [t for t in triggers if t.get("approx_best") and
               t["approx_best"]["net_morpho0_usd"] >= 2]
        wf10 = [t for t in triggers if t.get("approx_best") and
                t["approx_best"]["net_morpho0_usd"] >= 10]
        def cap_wf(wfs, lag):
            return [t for t in wfs if t[f"excess_plus{lag}"] > 0]
        routes_out[route_id] = {
            "pool_a": pa, "pool_b": pb,
            "fee_a_bps": fa, "fee_b_bps": fb,
            "evaluations": len(excess_series),
            "excess_triggers": len(triggers),
            "episodes": count_episodes(excess_series),
            "max_excess_bps": max(excess_series) if excess_series
                              else None,
            "approx_wf_ge2": len(wf2), "approx_wf_ge10": len(wf10),
            "approx_wf_ge2_cap5": len(cap_wf(wf2, 5)),
            "approx_wf_ge10_cap5": len(cap_wf(wf10, 5)),
            "approx_wf_ge2_cap10": len(cap_wf(wf2, 10)),
            "approx_wf_ge10_cap10": len(cap_wf(wf10, 10)),
            "best_approx_net": max(
                (t["approx_best"]["net_morpho0_usd"]
                 for t in triggers if t.get("approx_best")),
                default=None),
            "capture_lags": dict(collections.Counter(
                t["capture"]["lag"] for t in wf2 if t["capture"])),
            "both_pool_txs": len(both_blocks),
        }
        triggers_all.extend(triggers)
        print(route_id, json.dumps(routes_out[route_id]), flush=True)

    per_pool = dict(collections.Counter(s["pool"] for s in swaps))
    summary = {
        "window": window, "blocks": end - start + 1,
        "swap_logs": len(swaps), "per_pool": per_pool,
        "fees_median_pips": fees, "fees_max_pips": fees_max,
        "fee_ranges": {pid: fee_range(pid, seed_fees)
                       for pid in POOLS
                       if POOLS[pid]["fee_pips"] is None},
        "routes": routes_out,
        "eth_price_start": eth_seed_price,
        "eth_price_end": pool_snaps["uni_eth_1"][-1]["price"]
        if pool_snaps["uni_eth_1"] else None,
    }
    with open(os.path.join(DATA_DIR, "summary.json"), "w") as f:
        json.dump(summary, f, indent=1)
    # save would-fire triggers for exact recheck
    wf = [t for t in triggers_all if t.get("approx_best") and
          t["approx_best"]["net_morpho0_usd"] >= 2]
    wf.sort(key=lambda t: -t["approx_best"]["net_morpho0_usd"])
    with gzip.open(os.path.join(DATA_DIR, "triggers.jsonl.gz"),
                   "wt") as f:
        for t in wf:
            f.write(json.dumps(t) + "\n")
    print(f"[analyze] swaps={len(swaps)} approx wf>=2 total={len(wf)}",
          flush=True)
    return summary, wf


# ---------------------------------------------------------------- exact
class ArchivePoolState:
    """Exact tick state at pinned block via archive eth_call."""
    def __init__(self, rpc, pool_id, block):
        self.rpc = rpc
        self.pool_id = pool_id
        self.address = POOLS[pool_id]["address"]
        self.block = block
        self._bitmap = {}
        self._ticks = {}
        s0 = self._call(selector("slot0()"))
        self.sqrt_price_x96 = int(s0[2:66], 16)
        self.tick = _signed_word(s0, 1)
        self.liquidity = int(self._call(selector("liquidity()")), 16)
        self.tick_spacing = int(
            self._call(selector("tickSpacing()")), 16)
        self.fee_pips = int(self._call(selector("fee()")), 16)
        self._prefetch()

    def _prefetch(self, tick_radius=8000):
        """Batch-fetch bitmap words + initialized ticks around
        current tick so SwapMath walks need no sequential calls."""
        spacing = self.tick_spacing
        tick_radius = min(3000, 2000 * spacing)
        word_lo = (self.tick - tick_radius) // spacing // 256
        word_hi = (self.tick + tick_radius) // spacing // 256
        words = list(range(word_lo, word_hi + 1))
        results = self.rpc.batch_eth_call(
            [(self.address,
              selector("tickBitmap(int16)") + self._enc(w))
             for w in words], hex(self.block))
        ticks = []
        for w, r in zip(words, results):
            word = int(r, 16)
            self._bitmap[w] = word
            for bit in range(256):
                if word >> bit & 1:
                    ticks.append(((w * 256) + bit) * spacing)
        if ticks:
            results = self.rpc.batch_eth_call(
                [(self.address,
                  selector("ticks(int24)") + self._enc(t))
                 for t in ticks], hex(self.block))
            for t, r in zip(ticks, results):
                self._ticks[t] = _signed_word(r, 1)

    def _call(self, data):
        return self.rpc.eth_call(self.address, data, hex(self.block))

    @staticmethod
    def _enc(v):
        return (v % 2 ** 256).to_bytes(32, "big").hex()

    def get_bitmap_word(self, word_pos):
        if word_pos not in self._bitmap:
            self._bitmap[word_pos] = int(self._call(
                selector("tickBitmap(int16)") + self._enc(word_pos)),
                16)
        return self._bitmap[word_pos]

    def get_liquidity_net(self, tick):
        if tick not in self._ticks:
            raw = self._call(selector("ticks(int24)") +
                             self._enc(tick))
            self._ticks[tick] = _signed_word(raw, 1)
        return self._ticks[tick]


def step_exact(wf, cap=25):
    """Exact re-sim at trigger block (block-end state) and at
    trigger+5 (lag state), top candidates deduped by
    (route, block)."""
    rpc = Rpc("https://robinhood.drpc.org", pace=0.2)
    # Stratified sample: largest approx nets + spread down the
    # ranked list (exact archive calls are rate-limited keyless).
    idx = [0, 1, 2, 4, 9, 24, 49, 99, 199, 399, 699, 999, 1334]
    seen = set()
    cands = []
    for i in idx:
        if i >= len(wf):
            continue
        t = wf[i]
        k = (t["route"], t["block"])
        if k in seen:
            continue
        seen.add(k)
        cands.append(t)
    print(f"[exact] candidates={len(cands)} of wf={len(wf)}",
          flush=True)
    out_path = os.path.join(DATA_DIR, "exact_recheck.json")
    results = []
    if os.path.exists(out_path):
        with open(out_path) as f:
            results = json.load(f)
    done = {(r["route"], r["block"]) for r in results}
    for i, t in enumerate(cands):
        if (t["route"], t["block"]) in done:
            continue
        row = {"route": t["route"], "block": t["block"],
               "buy": t["buy"], "sell": t["sell"],
               "approx_net": t["approx_best"]["net_morpho0_usd"],
               "approx_size": t["approx_best"]["size_usd"],
               "excess_bps": t["excess_bps"],
               "excess_plus5": t["excess_plus5"],
               "excess_plus10": t["excess_plus10"],
               "capture": t["capture"]}
        for label, blk in (("exact_at_trigger", t["block"]),
                           ("exact_at_plus5", t["block"] + 5)):
            try:
                buy_state = ArchivePoolState(rpc, t["buy"], blk)
                sell_state = ArchivePoolState(rpc, t["sell"], blk)
                fees = {t["buy"]: buy_state.fee_pips,
                        t["sell"]: sell_state.fee_pips}
                sizes = sorted(set(SIZES_USD +
                                   [t["approx_best"]["size_usd"]]))
                best = None
                per_size = {}
                for size in sizes:
                    sim = simulate_two_leg(
                        t["buy"], t["sell"], None, None, size,
                        t["eth_price"], fees,
                        buy_state=buy_state, sell_state=sell_state)
                    net = net_stack(sim["gross_profit_usd"], size,
                                    t["eth_price"])
                    per_size[str(size)] = net["net_morpho0_usd"]
                    if best is None or net["net_morpho0_usd"] > \
                            best["net_morpho0_usd"]:
                        best = {**sim, **net}
                row[label] = {"best_net_morpho0": best["net_morpho0_usd"],
                              "best_net_aave5": best["net_aave5_usd"],
                              "best_size": best["size_usd"],
                              "per_size_net": per_size,
                              "fee_buy_pips": buy_state.fee_pips,
                              "fee_sell_pips": sell_state.fee_pips}
            except Exception as e:
                row[label] = {"error": str(e)[:200]}
        results.append(row)
        with open(out_path, "w") as f:
            json.dump(results, f, indent=1)
        print(f"[exact] {i+1}/{len(cands)} {t['route']} "
              f"blk={t['block']} approx={row['approx_net']:.2f} "
              f"exact={row['exact_at_trigger'].get('best_net_morpho0')} "
              f"exact+5={row['exact_at_plus5'].get('best_net_morpho0')}",
              flush=True)
    print(f"[exact] archive calls={rpc.calls} "
          f"errors={dict(rpc.errors)}", flush=True)
    return results


# ---------------------------------------------------------------- winners
def step_winners(wf, exact_results, cap=80):
    """Capture tx sender/contract/priority for would-fires."""
    rpc = Rpc(LOGS_RPC, pace=0.35)
    cap_txs = []
    seen = set()
    for t in wf:
        if t["capture"] and t["capture"]["tx"] not in seen:
            seen.add(t["capture"]["tx"])
            cap_txs.append((t["route"], t["block"], t["capture"]))
        if len(cap_txs) >= cap:
            break
    out = []
    for route, blk, capd in cap_txs:
        txh = capd["tx"]
        try:
            tx = rpc.call("eth_getTransactionByHash", [txh])
            rcpt = rpc.call("eth_getTransactionReceipt", [txh])
            blkobj = rpc.call("eth_getBlockByNumber",
                              [hex(capd["block"]), False])
            base_fee = int(blkobj.get("baseFeePerGas", "0x0"), 16)
            eff = int(rcpt.get("effectiveGasPrice", "0x0"), 16)
            out.append({
                "route": route, "trigger_block": blk,
                "capture_block": capd["block"], "lag": capd["lag"],
                "tx": txh, "from": tx["from"].lower(),
                "to": (tx.get("to") or "").lower(),
                "input_selector": (tx.get("input") or "0x")[:10],
                "gas_used": int(rcpt["gasUsed"], 16),
                "status": int(rcpt["status"], 16),
                "base_fee_gwei": base_fee / 1e9,
                "effective_gas_gwei": eff / 1e9,
                "priority_gwei": max(0, eff - base_fee) / 1e9,
                "max_priority_gwei": int(
                    tx.get("maxPriorityFeePerGas", "0x0"), 16) / 1e9,
            })
        except Exception as e:
            out.append({"route": route, "tx": txh,
                        "error": str(e)[:160]})
        print(f"[winners] {len(out)}/{len(cap_txs)} "
              f"{out[-1].get('from', '?')[:12]} "
              f"prio={out[-1].get('priority_gwei')}", flush=True)
    with open(os.path.join(DATA_DIR, "winners.json"), "w") as f:
        json.dump(out, f, indent=1)
    ok = [o for o in out if "from" in o]
    print("[winners] senders",
          collections.Counter(o["from"] for o in ok).most_common(10))
    print("[winners] contracts",
          collections.Counter(o["to"] for o in ok).most_common(10))
    if ok:
        prios = sorted(o["priority_gwei"] for o in ok)
        print(f"[winners] priority gwei median="
              f"{statistics.median(prios):.4f} max={prios[-1]:.4f} "
              f"zero={sum(1 for p in prios if p == 0)}/{len(prios)}")
    return out


def main(argv):
    meta = load_meta()
    if "meta" in argv or not meta:
        meta = step_meta()
    apply_meta(meta)
    window = None
    if "fetch" in argv:
        window, _ = step_fetch()
    if window is None:
        with open(os.path.join(DATA_DIR, "window.json")) as f:
            window = json.load(f)
    if "loadwf" in argv:
        wf = []
        with gzip.open(os.path.join(DATA_DIR, "triggers.jsonl.gz"),
                       "rt") as f:
            for line in f:
                wf.append(json.loads(line))
        print(f"[loadwf] {len(wf)} triggers")
    else:
        seed_fees = step_seed_fees(window)
        summary, wf = step_analyze(window, seed_fees)
    if "exact" in argv:
        exact = step_exact(wf)
    else:
        exact = []
    if "winners" in argv:
        step_winners(wf, exact)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
