#!/usr/bin/env python3
"""Verithread Aero data stack — READ-ONLY. No trades/sign/send/spend/keys.

Sees Aero (MetaDEX03, Base) as much as public data allows, all at once:
pool universe + live fee/liquidity, exact quotes at sizes (Dromos
Metaquoter eth_call), sell-back simulation (quote both directions),
Uniswap QuoterV2 venue comparison, DexScreener/GeckoTerminal liquidity &
volume cross-check, Clanker discovery (numeric fields only, text
quarantined), paper strategy scans (momentum / mean-reversion /
liquidity events) against pre-written bars, and a receipt/log schema
for any future Taylor-authorized trade.

Execution is NOT in this file. Native Wallet MCP `swap` is the only
proven headless execution route; Aero plugin execution is approval-mode.
This stack is the eyes/brain; it never touches funds.

Pinned Dec 11, 2026 (see ~/workspace/verithread/core/quoter_parity.py):
  Metaquoter 0x1ddfec5058180c207f55bb77d95acdd0d8227868
    quoteExactInputSingleV3(pool, tokenIn, amountIn, sqrtPriceLimitX96)
    selector 0x0a674142, fee read live from pool, partial-fill caveat.
  Uniswap QuoterV2 0x3d4e44Eb1374240CE5F1B871ab261CD16335B76a
  MetaDEX03 factory 0x9CB220581b91b0C83223012FE69688b92aD07a76

Public RPC only (mainnet.base.org, base-rpc.publicnode.com fallback).
No keyed endpoints, no API keys. DexScreener/GeckoTerminal/Clanker
public GET APIs, rate-limit polite, numeric fields only.

CLI:
  python3 aero_stack.py pools            # universe + onchain state
  python3 aero_stack.py quotes           # sizes x venues x round-trip
  python3 aero_stack.py scan             # pools+quotes+discovery, JSON out
  python3 aero_stack.py strategy         # paper scan vs bars (needs data/*.jsonl history or --seed)
  python3 aero_stack.py discover         # Clanker numeric-only snapshot
  python3 aero_stack.py snapshot         # append one observation row to data/observations.jsonl
"""
import json, math, os, sys, time, urllib.request, urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

READ_ONLY = True
BASE_CHAIN_ID = 8453
RPCS = ["https://mainnet.base.org", "https://base-rpc.publicnode.com"]
METAQUOTER = "0x1ddfec5058180c207f55bb77d95acdd0d8227868"
METADEX_FACTORY = "0x9cb220581b91b0c83223012fe69688b92ad07a76"
UNI_QUOTER_V2 = "0x3d4e44Eb1374240CE5F1B871ab261CD16335B76a"
SWAP_TOPIC0 = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "data")

# --- keccak256 (pure python, from paper_arbitrage.py lineage) ---
_RC = [0x0000000000000001,0x0000000000008082,0x800000000000808a,0x8000000080008000,
0x000000000000808b,0x0000000080000001,0x8000000080008081,0x8000000000008009,
0x000000000000008a,0x0000000000000088,0x0000000080008009,0x000000008000000a,
0x000000008000808b,0x800000000000008b,0x8000000000008089,0x8000000000008003,
0x8000000000008002,0x8000000000000080,0x000000000000800a,0x800000008000000a,
0x8000000080008081,0x8000000000008080,0x0000000080000001,0x8000000080008008]
_R = [[0,36,3,41,18],[1,44,10,45,2],[62,6,43,15,61],[28,55,25,21,56],[27,20,39,8,14]]
_M = (1 << 64) - 1
def _rol(x, n): return ((x << n) | (x >> (64 - n))) & _M if n else x
def _keccak_f(s):
    for rc in _RC:
        c = [s[x] ^ s[x+5] ^ s[x+10] ^ s[x+15] ^ s[x+20] for x in range(5)]
        d = [c[(x-1) % 5] ^ _rol(c[(x+1) % 5], 1) for x in range(5)]
        for x in range(5):
            for y in range(5): s[x+5*y] ^= d[x]
        b = [0]*25
        for x in range(5):
            for y in range(5): b[y + 5*((2*x+3*y) % 5)] = _rol(s[x+5*y], _R[x][y])
        for x in range(5):
            for y in range(5):
                s[x+5*y] = b[x+5*y] ^ ((~b[(x+1) % 5 + 5*y]) & b[(x+2) % 5 + 5*y]) & _M
        s[0] ^= rc
    return s
def keccak256(data: bytes) -> bytes:
    rate = 136; s = [0]*25
    padded = bytearray(data); padded.append(0x01)
    while len(padded) % rate != rate - 1: padded.append(0)
    padded.append(0x80)
    for off in range(0, len(padded), rate):
        blk = padded[off:off+rate]
        for i in range(rate // 8):
            s[i] ^= int.from_bytes(blk[i*8:(i+1)*8], "little")
        _keccak_f(s)
    out = b""
    while len(out) < 32:
        for i in range(rate // 8): out += s[i].to_bytes(8, "little")
        if len(out) < 32: _keccak_f(s)
    return out[:32]
def selector(sig): return "0x" + keccak256(sig.encode()).hex()[:8]

# --- transport (public, read-only) ---
def _http_json(url, payload=None, timeout=20):
    body = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=body, headers={
        "User-Agent": "verithread-aero-readonly/1.0", "Accept": "application/json",
        **({"Content-Type": "application/json"} if body else {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)

_rpc_id = [0]
def rpc(method, params):
    """Public RPC with fallback. Read methods only — enforced."""
    assert method.startswith(("eth_call", "eth_blockNumber", "eth_getLogs",
                              "eth_getBlockByNumber", "eth_gasPrice")), method
    last = None
    for attempt in range(3):
        for url in RPCS:
            try:
                _rpc_id[0] += 1
                out = _http_json(url, {"jsonrpc": "2.0", "id": _rpc_id[0],
                                       "method": method, "params": params})
                if "error" in out: raise RuntimeError(f"{method}: {out['error']}")
                return out["result"], url
            except Exception as e:
                last = e
        time.sleep(0.5 * (attempt + 1))
    raise last

def eth_call(to, data, block="latest"):
    return rpc("eth_call", [{"to": to, "data": data}, block])[0]

def block_number():
    return int(rpc("eth_blockNumber", [])[0], 16)

def _word_addr(a): return int(a, 16).to_bytes(32, "big").hex()
def _word_uint(n): return int(n).to_bytes(32, "big").hex()
def _words(hexres):
    raw = hexres[2:]
    return [int(raw[i*64:(i+1)*64], 16) for i in range(len(raw)//64)]
def _signed(n): return n - 2**256 if n >= 2**255 else n

# --- token / pool universe ---
# Addresses verified Dec 11-14, 2026 onchain / DexScreener. NVDAc is
# tokenized-stock watch-only (market-hours/oracle/eligibility risk).
TOKENS = {
    "USDC":    {"address": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", "decimals": 6},
    "WETH":    {"address": "0x4200000000000000000000000000000000000006", "decimals": 18},
    "cbBTC":   {"address": "0xcbb7c0000ab88b473b1f5afd9ef808440eed33bf", "decimals": 8},
    "cbETH":   {"address": "0x2Ae3F1Ec7F1F5012CFEab0185bfc7aa3cf0DEc22", "decimals": 18},
    "wstETH":  {"address": "0xc1CBa3fCea344f92D9239c08C0568f6F2F0ee452", "decimals": 18},
    "EURC":    {"address": "0x60a3E35Cc302bFA44Cb288Bc5a4F316Fdb1adb42", "decimals": 6},
    "VIRTUAL": {"address": "0x0b3e328455c4059EEb9e3f84b5543F74E24e7E1b", "decimals": 18},
    "NVDAc":   {"address": "0xb20000000000000000000078ee7ce2fE4908108C", "decimals": 8, "watch_only": True},
}
# Aero pools: pinned Dec 11 (first four) + liquid candidates found via
# DexScreener Dec 14, factory/fee verified live by `pools` before use.
# A pool is only quotable if factory()==MetaDEX03 and Metaquoter answers.
AERO_POOLS = [
    {"name": "WETH/USDC",   "pool": "0x4A7af46bC8aBc00048c6c7920a1488DAF568366c", "base": "WETH", "quote": "USDC"},
    {"name": "cbBTC/USDC",  "pool": "0x42609aA1E58C5dD7E5a012DC74118fFf975F0Eac", "base": "cbBTC", "quote": "USDC"},
    {"name": "cbBTC/WETH",  "pool": "0xbB5507DaaE822ba89C4dA61BbfDf4b49a1666BAc", "base": "cbBTC", "quote": "WETH"},
    {"name": "NVDAc/USDC",  "pool": "0xF668e21993f0ACd7ab00BB1cFbAeD0df28A3C8EC", "base": "NVDAc", "quote": "USDC", "watch_only": True},
    {"name": "WETH/USDC#2", "pool": "0x2A430bEbD2082d8e05D56d64DEDE8944279bbC24", "base": "WETH", "quote": "USDC"},
    {"name": "cbBTC/WETH#2","pool": "0xeC3c3755b9DED4a2960ef50C9b48C1694CE274C2", "base": "cbBTC", "quote": "WETH"},
    {"name": "cbBTC/USDC#2","pool": "0x784E539F15Ca2D19449a6311c5dAb6cF37d8f1ba", "base": "cbBTC", "quote": "USDC"},
    {"name": "cbETH/WETH",  "pool": "0x03bf20662F76312aEc31EF28d4a024E1ECa108Af", "base": "cbETH", "quote": "WETH"},
    {"name": "EURC/USDC",   "pool": "0xdc65a7a69E1d647b12E87de6C1C7a84Db80C0703", "base": "EURC", "quote": "USDC"},
    {"name": "EURC/USDC#2", "pool": "0x6eaEc4F69c92BD16a4B018Ceb6FE7A446A113598", "base": "EURC", "quote": "USDC"},
    {"name": "wstETH/WETH", "pool": "0x7f5964d8130D4F0c2ed9e7A4d6516bDdC218ce95", "base": "wstETH", "quote": "WETH"},
    {"name": "VIRTUAL/WETH","pool": "0x792f465e0434fB1028EA3BfeB05240CB839C4e04", "base": "VIRTUAL", "quote": "WETH"},
]
UNI_FEE_TIERS = [100, 500, 3000, 10000]
SIZES_USD = [10, 100, 1000, 10000]

# --- onchain reads ---
def pool_state(pool, block):
    """factory, token0/1, fee pips, tickSpacing, slot0, liquidity."""
    blk = hex(block)
    def call(sig): return eth_call(pool, selector(sig), blk)
    factory = "0x" + call("factory()")[-40:]
    t0 = "0x" + call("token0()")[-40:]; t1 = "0x" + call("token1()")[-40:]
    try: fee = int(call("fee()"), 16)
    except Exception: fee = None
    try: ts = _signed(int(call("tickSpacing()"), 16))
    except Exception: ts = None
    s0 = _words(call("slot0()"))
    liq = int(call("liquidity()"), 16)
    return {"factory": factory.lower(), "token0": t0.lower(), "token1": t1.lower(),
            "fee_pips": fee, "fee_bps": (fee/100.0 if fee is not None else None),
            "tick_spacing": ts, "sqrt_price_x96": s0[0], "tick": _signed(s0[1]),
            "liquidity": liq}

def aero_quote(pool, token_in_addr, amount_in, block):
    data = selector("quoteExactInputSingleV3(address,address,uint256,uint160)")[2:]
    data += _word_addr(pool) + _word_addr(token_in_addr) + _word_uint(amount_in) + _word_uint(0)
    w = _words(eth_call(METAQUOTER, "0x" + data, hex(block)))
    return {"amount_out": w[0], "sqrt_after": w[1], "ticks_crossed": w[2]}

def uni_quote(token_in, token_out, amount_in, fee, block):
    data = selector("quoteExactInputSingle((address,address,uint256,uint24,uint160))")[2:]
    data += _word_addr(token_in) + _word_addr(token_out) + _word_uint(amount_in) \
          + _word_uint(fee) + _word_uint(0)
    w = _words(eth_call(UNI_QUOTER_V2, "0x" + data, hex(block)))
    return {"amount_out": w[0], "sqrt_after": w[1], "ticks_crossed": w[2], "gas_est": w[3]}

def uni_best_quote(token_in, token_out, amount_in, block):
    best = None
    for fee in UNI_FEE_TIERS:
        try:
            q = uni_quote(token_in, token_out, amount_in, fee, block)
            if best is None or q["amount_out"] > best["amount_out"]:
                best = {**q, "fee_tier": fee}
        except Exception:
            continue
    return best

# --- offchain numeric data (text quarantined) ---
def dexscreener_pools(addresses):
    """Batch pair lookup; returns {pairAddress.lower(): numeric dict}."""
    out = {}
    for i in range(0, len(addresses), 30):
        chunk = ",".join(addresses[i:i+30])
        d = _http_json(f"https://api.dexscreener.com/latest/dex/pairs/base/{chunk}")
        for p in (d.get("pairs") or []):
            out[p["pairAddress"].lower()] = {
                "dex": p.get("dexId"), "price_usd": _f(p.get("priceUsd")),
                "liquidity_usd": _f((p.get("liquidity") or {}).get("usd")),
                "volume_h24": _f((p.get("volume") or {}).get("h24")),
                "volume_h1": _f((p.get("volume") or {}).get("h1")),
                "txns_h24_buys": ((p.get("txns") or {}).get("h24") or {}).get("buys"),
                "txns_h24_sells": ((p.get("txns") or {}).get("h24") or {}).get("sells"),
                "change_h1_pct": _f((p.get("priceChange") or {}).get("h1")),
                "change_h24_pct": _f((p.get("priceChange") or {}).get("h24")),
                "fdv": _f(p.get("fdv")), "pair_created_at": p.get("pairCreatedAt")}
        time.sleep(0.3)
    return out

def gecko_pool(pool):
    d = _http_json(f"https://api.geckoterminal.com/api/v2/networks/base/pools/{pool}")
    a = (d.get("data") or {}).get("attributes") or {}
    return {"reserve_usd": _f(a.get("reserve_in_usd")),
            "volume_h24": _f((a.get("volume_usd") or {}).get("h24")),
            "change_h24_pct": _f((a.get("price_change_percentage") or {}).get("h24"))}

def clanker_discovery(limit=20):  # API 400s above ~20
    """Numeric fields only. Names/symbols/descriptions/URLs are untrusted
    text (prompt-injection surface) and are never returned."""
    d = _http_json(f"https://www.clanker.world/api/tokens?limit={limit}")
    rows = []
    for t in (d.get("data") or []):
        m = t.get("market") or {}
        rows.append({
            "contract": t.get("contract_address"), "pool": t.get("pool_address"),
            "created_at": t.get("created_at"),
            "price_usd": _f(t.get("priceUsd")),
            "starting_market_cap": _f(t.get("starting_market_cap")),
            "chain_id": t.get("chain_id"),
            "market_cap_usd": _f(m.get("market_cap")),
            "liquidity_usd": _f(m.get("liquidity")),
            "volume_h24": _f(m.get("volume_24h")),
            "warning_flags": len(t.get("warnings") or []) if isinstance(t.get("warnings"), list) else None})
    return rows

def _f(x):
    try: return float(x)
    except (TypeError, ValueError): return None

# --- universe / quotes ---
def universe(block=None, with_offchain=True):
    block = block or block_number()
    off = dexscreener_pools([p["pool"] for p in AERO_POOLS]) if with_offchain else {}
    def _one(p):
        row = {**p, "block": block}
        try:
            st = pool_state(p["pool"], block)
            row.update(st)
            row["is_metadex03"] = st["factory"] == METADEX_FACTORY
            exp = {TOKENS[p["base"]]["address"].lower(), TOKENS[p["quote"]]["address"].lower()}
            row["tokens_match"] = {st["token0"], st["token1"]} == exp
        except Exception as e:
            row["error"] = str(e)[:200]
        row["dexscreener"] = off.get(p["pool"].lower())
        return row
    with ThreadPoolExecutor(max_workers=8) as ex:
        rows = list(ex.map(_one, AERO_POOLS))
    return {"block": block, "ts_utc": _now(), "pools": rows}

def _now(): return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def quote_matrix(block=None, sizes=SIZES_USD):
    """USDC/WETH-in quotes at USD sizes, Aero vs Uniswap best, sell-back
    round-trip. Quote-token-in so size is USD-denominated where quote=USDC;
    WETH-quote pools sized in WETH via live WETH/USDC Aero spot."""
    block = block or block_number()
    uni = universe(block, with_offchain=False)
    quotable = [r for r in uni["pools"] if r.get("is_metadex03") and r.get("tokens_match")]
    # WETH spot from pinned Aero pool, $1000 quote
    spot = None
    try:
        q = aero_quote(AERO_POOLS[0]["pool"], TOKENS["USDC"]["address"], 1000*10**6, block)
        spot = 1000 / (q["amount_out"]/1e18)
    except Exception:
        pass
    jobs = [(r, usd) for r in quotable for usd in sizes
            if r["quote"] == "USDC" or (r["quote"] == "WETH" and spot)]
    def _one(job):
        r, usd = job
        base, quote = r["base"], r["quote"]
        amt_in = int(usd * 10**6) if quote == "USDC" else int(usd/spot * 1e18)
        row = {"pool": r["name"], "pool_address": r["pool"], "base": base,
               "quote": quote, "size_usd": usd, "block": block,
               "fee_bps": r.get("fee_bps"), "watch_only": bool(r.get("watch_only"))}
        try:
            aq = aero_quote(r["pool"], TOKENS[quote]["address"], amt_in, block)
            row["aero_out"] = aq["amount_out"] / 10**TOKENS[base]["decimals"]
            # sell-back simulation: quote base -> quote, same pool/block
            sb = aero_quote(r["pool"], TOKENS[base]["address"], aq["amount_out"], block)
            back = sb["amount_out"] / 10**TOKENS[quote]["decimals"]
            row["aero_roundtrip_loss_bps"] = round((1 - back/(amt_in/10**TOKENS[quote]["decimals"]))*1e4, 2)
            row["aero_sellable"] = sb["amount_out"] > 0
        except Exception as e:
            row["aero_error"] = str(e)[:160]
        try:
            uq = uni_best_quote(TOKENS[quote]["address"], TOKENS[base]["address"], amt_in, block)
            if uq:
                row["uni_out"] = uq["amount_out"] / 10**TOKENS[base]["decimals"]
                row["uni_fee_tier"] = uq["fee_tier"]
                usb = uni_quote(TOKENS[base]["address"], TOKENS[quote]["address"],
                                uq["amount_out"], uq["fee_tier"], block)
                back = usb["amount_out"] / 10**TOKENS[quote]["decimals"]
                row["uni_roundtrip_loss_bps"] = round((1 - back/(amt_in/10**TOKENS[quote]["decimals"]))*1e4, 2)
        except Exception as e:
            row["uni_error"] = str(e)[:160]
        if row.get("aero_out") and row.get("uni_out"):
            row["aero_minus_uni_bps"] = round((row["aero_out"]/row["uni_out"]-1)*1e4, 2)
        return row

    with ThreadPoolExecutor(max_workers=12) as ex:
        rows = list(ex.map(_one, jobs))
    return {"block": block, "ts_utc": _now(), "weth_spot_usd": spot, "quotes": rows}

# --- paper strategy scan (bars pre-written in BARS.md) ---
BARS = {
    "advance_net_bps_after_costs": 10,      # repeatable, exact, after fees/impact/gas/lag
    "min_episodes": 30, "min_liquidity_usd": 25000, "min_volume_h24": 5000,
    "max_roundtrip_loss_bps": 50, "momentum_lookback_h": 1,
    "mean_reversion_z": 2.0, "liquidity_event_change_pct": 20,
}
def strategy_scan(observations):
    """Paper-only signals from observation rows (snapshot history).
    observations: list of {ts_utc, pool, price_usd, liquidity_usd, volume_h24,...}
    Returns signals + verdict vs bars. No orders, ever, from this file."""
    by_pool = {}
    for o in observations:
        if o.get("price_usd"): by_pool.setdefault(o["pool"], []).append(o)
    signals = []
    for pool, rows in by_pool.items():
        rows.sort(key=lambda r: r["ts_utc"])
        prices = [r["price_usd"] for r in rows]
        if len(prices) >= 3:
            ret = prices[-1]/prices[0] - 1
            mean = sum(prices)/len(prices)
            sd = (sum((p-mean)**2 for p in prices)/len(prices))**0.5
            z = (prices[-1]-mean)/sd if sd else 0
            signals.append({"pool": pool, "type": "momentum", "n": len(prices),
                            "return_pct": round(ret*100, 3)})
            signals.append({"pool": pool, "type": "mean_reversion", "n": len(prices),
                            "z": round(z, 2), "trigger": abs(z) >= BARS["mean_reversion_z"]})
        liqs = [r["liquidity_usd"] for r in rows if r.get("liquidity_usd")]
        if len(liqs) >= 2 and liqs[0]:
            chg = (liqs[-1]/liqs[0]-1)*100
            signals.append({"pool": pool, "type": "liquidity_event", "n": len(liqs),
                            "liquidity_change_pct": round(chg, 2),
                            "trigger": abs(chg) >= BARS["liquidity_event_change_pct"]})
    episodes = sum(1 for s in signals if s.get("trigger"))
    verdict = ("INSUFFICIENT DATA — need >=%d episodes with exact net >%d bps "
               "after costs; have %d triggers from %d observations"
               % (BARS["min_episodes"], BARS["advance_net_bps_after_costs"],
                  episodes, len(observations)))
    return {"bars": BARS, "signals": signals, "verdict": verdict}

def snapshot():
    """One observation row per quotable pool -> data/observations.jsonl"""
    uni = universe()
    rows = []
    for r in uni["pools"]:
        d = r.get("dexscreener") or {}
        rows.append({"ts_utc": uni["ts_utc"], "block": uni["block"], "pool": r["name"],
                     "pool_address": r["pool"], "fee_bps": r.get("fee_bps"),
                     "liquidity_onchain": r.get("liquidity"),
                     "price_usd": d.get("price_usd"), "liquidity_usd": d.get("liquidity_usd"),
                     "volume_h24": d.get("volume_h24"), "change_h1_pct": d.get("change_h1_pct"),
                     "is_metadex03": r.get("is_metadex03")})
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(os.path.join(DATA_DIR, "observations.jsonl"), "a") as f:
        for row in rows: f.write(json.dumps(row) + "\n")
    return rows

def load_observations():
    path = os.path.join(DATA_DIR, "observations.jsonl")
    if not os.path.exists(path): return []
    return [json.loads(l) for l in open(path) if l.strip()]

RECEIPT_SCHEMA = {
    "ts_utc": "ISO8601", "wallet": "0x…", "chain": "base", "venue": "wallet-mcp-swap|aero|uniswap",
    "pool": "0x…", "token_in": "0x…", "token_out": "0x…", "amount_in_usd": 0.0,
    "quoted_out": "decimal string", "actual_out": "decimal string",
    "quote_source": "metaquoter|quoterv2|native", "quote_block": 0,
    "fee_bps": 0.0, "roundtrip_loss_bps_pre": 0.0, "slippage_bps_realized": 0.0,
    "gas_usd": 0.0, "tx_hash": "0x…", "status": "confirmed|failed|unknown",
    "idempotency_key": "uuid", "remaining_cap_usd": 0.0,
    "hypothesis": "why this trade, pre-written", "taylor_approval": "event ref",
}

def main(argv):
    cmd = argv[1] if len(argv) > 1 else "scan"
    if cmd == "pools":
        print(json.dumps(universe(), indent=1, default=str))
    elif cmd == "quotes":
        print(json.dumps(quote_matrix(), indent=1, default=str))
    elif cmd == "discover":
        print(json.dumps(clanker_discovery(), indent=1, default=str))
    elif cmd == "snapshot":
        print(json.dumps(snapshot(), indent=1, default=str))
    elif cmd == "strategy":
        print(json.dumps(strategy_scan(load_observations()), indent=1, default=str))
    elif cmd == "scan":
        uni = universe(); qm = quote_matrix(uni["block"])
        try: disc = clanker_discovery(20)
        except Exception as e: disc = {"error": str(e)[:200]}
        out = {"universe": uni, "quotes": qm, "clanker_discovery_numeric": disc,
               "receipt_schema": RECEIPT_SCHEMA, "bars": BARS}
        os.makedirs(DATA_DIR, exist_ok=True)
        path = os.path.join(DATA_DIR, f"scan-{uni['block']}.json")
        with open(path, "w") as f: json.dump(out, f, indent=1, default=str)
        print(json.dumps(out, indent=1, default=str))
        print(f"# saved {path}", file=sys.stderr)
    else:
        print(__doc__); return 2
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv))
