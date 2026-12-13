#!/usr/bin/env python3
"""Base thin/new Aero (MetaDEX CL) + Uniswap V3 pool screening.
Paper/read-only. Public DexScreener API + public Base RPC (host only in reports)
+ Sourcify verified-ABI lookup. No keys, no signing, no spending.
Rules carried in: actual fee at trigger (never median), episodes not rows,
capture counts are lower bounds, advance/kill bars written before scan.
"""
import json, re, time, collections, datetime, os
import requests

OUT = os.path.dirname(os.path.abspath(__file__))
RPC = "https://base-rpc.publicnode.com"
AERO_FACTORY = "0x9cb220581b91b0c83223012fe69688b92ad07a76"
UNI_FACTORY = "0x33128a8fc17869897dce68ed026d694621f6fdfd"
WETH = "0x4200000000000000000000000000000000000006"
USDC = "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913"
SEEDS = ["AERO","VIRTUAL","DEGEN","BRETT","TOSHI","MORPHO","AAVE","LINK",
         "wstETH","weETH","USDbC","EURC","cbETH","UNI","PYTH","WELL","SEAM",
         "EXTRA","DAI","ZORA","CLANKER","SNX","CRV","LDO","INJ","PENDLE","ENA",
         "AIXBT","MOG","KAITO","TIBBIR","BANKR","REI","MAMO","AVNT","tBTC","USDT",
         "USDS","GHO","OP","ARB","PEPE","WBTC","COMP","SKY","GRT","FET","RENDER",
         "cbSOL","SOL","HYPE","KEYCAT","DOGINME","GAME","LUNA","VVV","FLOCK","COOKIE"]
EXCLUDE_PAIRS = {frozenset([WETH, USDC])}  # majors; cbBTC/NVDAc never seeded
S = requests.Session(); S.headers["User-Agent"] = "Mozilla/5.0 (verithread-screen; read-only)"

def get(url, **kw):
    for i in range(4):
        try:
            r = S.get(url, timeout=30, **kw)
            if r.status_code == 429:
                time.sleep(2*(i+1)); continue
            return r
        except Exception:
            time.sleep(1*(i+1))
    return None

def rpc(method, params):
    for i in range(5):
        try:
            r = S.post(RPC, json={"jsonrpc":"2.0","id":1,"method":method,"params":params}, timeout=25)
            j = r.json()
            if "result" in j: return j["result"]
            if j.get("error",{}).get("code") in (-32000,): return None  # execution revert
        except Exception:
            pass
        time.sleep(0.6*(i+1))
    return None

SEL = {"token0":"0x0dfe1681","token1":"0xd21220a7","fee":"0xddca3f43",
       "tickSpacing":"0xd0c93a7c","factory":"0xc45a0155","liquidity":"0x1a686502",
       "slot0":"0x3850c7bd","symbol":"0x95d89b41","decimals":"0x313ce567"}

def eth_call(addr, sel, block="latest"):
    return rpc("eth_call", [{"to": addr, "data": sel}, block])

def as_addr(v): return ("0x"+v[-40:]).lower() if v and len(v) >= 42 else None
def as_int(v):
    if not v or v == "0x": return None
    n = int(v, 16)
    return n - 2**256 if n > 2**255 else n
def as_str(v):
    if not v or len(v) < 130: return None
    try:
        ln = int(v[66:130], 16); return bytes.fromhex(v[130:130+2*ln]).decode(errors="replace")
    except Exception: return None

snapshot = datetime.datetime.now(datetime.timezone.utc)
block_hex = rpc("eth_blockNumber", [])
block = int(block_hex, 16) if block_hex else None
print("snapshot", snapshot.isoformat(), "block", block)

# ---- 1. resolve canonical token per seed via DexScreener search ----
search_pairs = {}
canonical = {}
for sym in SEEDS:
    cand = collections.Counter(); cand_vol = collections.Counter(); names = {}
    for q in (f"{sym}/WETH", f"{sym}/USDC"):
        r = get("https://api.dexscreener.com/latest/dex/search", params={"q": q})
        pairs = (r.json().get("pairs") or []) if r and r.ok else []
        for p in pairs:
            if p.get("chainId") != "base": continue
            search_pairs[p["pairAddress"].lower()] = p
            for side in ("baseToken","quoteToken"):
                t = p[side]
                if t["symbol"] == sym:
                    a = t["address"].lower(); cand[a] += 1
                    cand_vol[a] += (p.get("volume") or {}).get("h24") or 0
                    names[a] = t.get("name")
        time.sleep(0.12)
    if cand:
        # most pairs, then most 24h vol (fake-liquidity impostors have ~0 vol / few pairs)
        best = max(cand, key=lambda a: (cand[a], cand_vol[a]))
        canonical[sym] = {"address": best, "name": names.get(best),
                          "search_pair_mentions": cand[best],
                          "rival_addresses": {a: c for a, c in cand.items() if a != best}}
        print(sym, best, cand[best], "rivals", len(cand)-1)
    else:
        print(sym, "NOT FOUND")

allowed_tokens = {v["address"]: k for k, v in canonical.items()}
allowed_tokens[WETH] = "WETH"; allowed_tokens[USDC] = "USDC"

# ---- 2. all pairs for canonical tokens (token-pairs endpoint) ----
all_pairs = {}
for sym, info in canonical.items():
    r = get(f"https://api.dexscreener.com/token-pairs/v1/base/{info['address']}")
    pairs = r.json() if r and r.ok and isinstance(r.json(), list) else []
    if isinstance(pairs, dict): pairs = pairs.get("pairs") or []
    for p in pairs:
        if p.get("chainId") == "base":
            all_pairs[p["pairAddress"].lower()] = p
    print(sym, "token-pairs", len(pairs))
    time.sleep(0.15)
# merge search-found (dedup by address; token-pairs fresher, keep existing)
for a, p in search_pairs.items():
    all_pairs.setdefault(a, p)

denominator = {
    "seed_symbols": SEEDS,
    "canonical_resolved": len(canonical),
    "unique_base_pairs_seen_search_plus_token_pairs": len(all_pairs),
}

# ---- 3. filter to Aero-MetaDEX-candidate / Uniswap-V3, allowed token pairs ----
def liq(p): return (p.get("liquidity") or {}).get("usd") or 0
def vol(p): return (p.get("volume") or {}).get("h24") or 0

stage = collections.Counter()
routes = collections.defaultdict(list)
for p in all_pairs.values():
    stage["seen"] += 1
    dex = p.get("dexId"); labels = p.get("labels") or []
    if dex == "aero":
        venue = "aero_metadex_candidate"
    elif dex == "uniswap" and "v3" in labels:
        venue = "uniswap_v3"
    else:
        stage[f"excluded_dex_{dex}"] += 1; continue
    b, q = p["baseToken"]["address"].lower(), p["quoteToken"]["address"].lower()
    if b not in allowed_tokens or q not in allowed_tokens:
        stage["excluded_token_not_in_seed_set"] += 1; continue
    if frozenset([b, q]) in EXCLUDE_PAIRS:
        stage["excluded_major_pair"] += 1; continue
    if b == q:
        stage["excluded_self_pair"] += 1; continue
    stage["venue_and_token_ok"] += 1
    key = tuple(sorted([b, q]))
    routes[key].append({**p, "_venue": venue})

# routes need >=2 pools, >=1 aero candidate, and (uni pool or >=2 aero)
cand_routes = {}
for key, ps in routes.items():
    venues = [p["_venue"] for p in ps]
    if len(ps) >= 2 and "aero_metadex_candidate" in venues:
        cand_routes[key] = sorted(ps, key=lambda p: -vol(p))
stage["routes_with_second_venue"] = len(cand_routes)
print(stage)
for key, ps in sorted(cand_routes.items(), key=lambda kv: -sum(vol(p) for p in kv[1])):
    syms = "/".join(sorted([allowed_tokens[key[0]], allowed_tokens[key[1]]]))
    print(f"\n{syms} pools={len(ps)}")
    for p in ps:
        print(f"  {p['_venue']:24s} {p['pairAddress']} liq=${liq(p):,.0f} vol24=${vol(p):,.0f} created={p.get('pairCreatedAt')}")

json.dump({"snapshot_utc": snapshot.isoformat(), "block": block,
           "canonical": canonical, "denominator": denominator,
           "stage_counts": dict(stage),
           "candidate_routes": {"/".join(sorted([allowed_tokens[k[0]], allowed_tokens[k[1]]])): [
               {"pair": p["pairAddress"], "venue": p["_venue"], "liq_usd": liq(p),
                "vol24_usd": vol(p), "created_ms": p.get("pairCreatedAt"),
                "base": p["baseToken"], "quote": p["quoteToken"]} for p in ps]
               for k, ps in cand_routes.items()}},
          open(os.path.join(OUT, "_screen_raw.json"), "w"), indent=1)
print("\nwrote _screen_raw.json")
