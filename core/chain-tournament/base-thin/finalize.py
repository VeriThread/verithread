#!/usr/bin/env python3
"""Pin selected routes, verify on-chain, token ABI risk scan, emit reports."""
import json, os, re, time, datetime, collections
import requests
OUT = os.path.dirname(os.path.abspath(__file__))
RPC = "https://base-rpc.publicnode.com"
AERO_FACTORY = "0x9cb220581b91b0c83223012fe69688b92ad07a76"
UNI_FACTORY = "0x33128a8fc17869897dce68ed026d694621f6fdfd"
S = requests.Session(); S.headers["User-Agent"] = "Mozilla/5.0 (verithread-screen; read-only)"
raw = json.load(open(os.path.join(OUT, "_screen_raw.json")))

# route -> pool addresses to pin (selected from screening output; deviations flagged below)
PIN = {
 "USDC/VVV":      ["0x508678", None],  # placeholder replaced below by venue pick
}
# explicit selection by (route, venue, approx liq rank) resolved from raw to avoid typos:
# (route, [(venue, min_liq, max_liq), ...])
SELECT = [
 ("USDC/VVV",     [("aero_metadex_candidate",0,10**9), ("uniswap_v3",500_000,10**9)]),
 ("EURC/USDC",    [("aero_metadex_candidate",0,300_000), ("aero_metadex_candidate",300_000,10**9), ("uniswap_v3",0,10**9)]),
 ("AAVE/WETH",    [("aero_metadex_candidate",0,10**9), ("uniswap_v3",0,10**9)]),
 ("MORPHO/WETH",  [("uniswap_v3",100_000,10**9), ("aero_metadex_candidate",0,10**9)]),
 ("VIRTUAL/WETH", [("aero_metadex_candidate",100_000,10**9), ("uniswap_v3",100_000,10**9)]),
 ("WETH/cbETH",   [("aero_metadex_candidate",0,10**9), ("uniswap_v3",25_000,10**9)]),
 ("VVV/WETH",     [("uniswap_v3",500_000,10**9), ("aero_metadex_candidate",100_000,3_000_000)]),
 ("WETH/wstETH",  [("aero_metadex_candidate",0,10**9), ("uniswap_v3",0,10**9)]),
 ("LINK/WETH",    [("aero_metadex_candidate",0,10**9), ("uniswap_v3",10_000,10**9)]),
]
TIER = {"USDC/VVV":"strict","EURC/USDC":"strict","AAVE/WETH":"strict",
        "MORPHO/WETH":"strict","VIRTUAL/WETH":"strict",
        "WETH/cbETH":"near_second_venue_thin","VVV/WETH":"near_vol_just_under",
        "WETH/wstETH":"near_liq_and_uni_vol","LINK/WETH":"near_uni_vol"}

def rpc(method, params):
    for i in range(5):
        try:
            r = S.post(RPC, json={"jsonrpc":"2.0","id":1,"method":method,"params":params}, timeout=25)
            j = r.json()
            if "result" in j: return j["result"]
            if "revert" in str(j.get("error", {})).lower(): return None
        except Exception: time.sleep(0.6*(i+1))
    return None
SEL = {"token0":"0x0dfe1681","token1":"0xd21220a7","fee":"0xddca3f43","tickSpacing":"0xd0c93a7c",
       "factory":"0xc45a0155","liquidity":"0x1a686502","slot0":"0x3850c7bd",
       "symbol":"0x95d89b41","decimals":"0x313ce567"}
def call(addr, sel): return rpc("eth_call", [{"to": addr, "data": sel}, "latest"])
def as_addr(v): return ("0x"+v[-40:]).lower() if v and len(v) >= 42 else None
def as_int(v):
    if not v or v == "0x": return None
    n = int(v, 16); return n - 2**256 if n > 2**255 else n
def as_str(v):
    if not v or len(v) < 130: return None
    try:
        ln = int(v[66:130], 16); return bytes.fromhex(v[130:130+2*ln]).decode(errors="replace")
    except Exception: return None

# refresh DexScreener liq/vol for pinned pools in one pairs call
selected = []
for route, specs in SELECT:
    pools = raw["candidate_routes"][route]
    for venue, lo, hi in specs:
        m = [p for p in pools if p["venue"] == venue and lo <= p["liq_usd"] < hi]
        assert len(m) == 1, (route, venue, lo, hi, m)
        selected.append((route, m[0]))
addrs = ",".join(p["pair"] for _, p in selected)
r = S.get(f"https://api.dexscreener.com/latest/dex/pairs/base/{addrs}", timeout=30)
fresh = {p["pairAddress"].lower(): p for p in (r.json().get("pairs") or [])}
snap2 = datetime.datetime.now(datetime.timezone.utc)
block = int(rpc("eth_blockNumber", []), 16)
print("refresh", snap2.isoformat(), "block", block, "fresh pairs", len(fresh))

routes_out, tokens = [], {}
for route, specs in SELECT:
    pools_out = []
    for rt, p in selected:
        if rt != route: continue
        addr = p["pair"]; f = fresh.get(addr.lower(), {})
        oc = {k: call(addr, SEL[k]) for k in ("token0","token1","fee","tickSpacing","factory","liquidity","slot0")}
        factory = as_addr(oc["factory"]); fee_raw = as_int(oc["fee"])
        venue = ("aero_metadex" if factory == AERO_FACTORY else
                 "uniswap_v3" if factory == UNI_FACTORY else f"OTHER:{factory}")
        slot0 = oc["slot0"] or ""
        tick = None
        if len(slot0) >= 130:
            tick = int(slot0[66:130], 16)
            if tick > 2**255: tick -= 2**256
        t0, t1 = as_addr(oc["token0"]), as_addr(oc["token1"])
        for t in (t0, t1): tokens.setdefault(t, {})
        pools_out.append({
            "pool": addr, "venue_verified_onchain": venue, "factory": factory,
            "token0": t0, "token1": t1,
            "fee_raw": fee_raw, "fee_bps_snapshot": (fee_raw/100 if fee_raw is not None else None),
            "fee_note": ("Aero dynamic fee, snapshot only; scan MUST use actual fee() at trigger block"
                         if venue == "aero_metadex" else "Uniswap V3 fixed fee tier"),
            "tick_spacing": as_int(oc["tickSpacing"]), "tick_snapshot": tick,
            "liquidity_units_onchain": as_int(oc["liquidity"]),
            "dexscreener_liq_usd": (f.get("liquidity") or {}).get("usd", p["liq_usd"]),
            "dexscreener_vol24_usd": (f.get("volume") or {}).get("h24", p["vol24_usd"]),
            "dexscreener_txns24": (f.get("txns") or {}).get("h24"),
            "pair_created_ms_dexscreener": p.get("created_ms"),
            "strict_pass_liq50k_3m_vol50k": bool(50_000 <= ((f.get("liquidity") or {}).get("usd") or 0) <= 3_000_000
                                                 and ((f.get("volume") or {}).get("h24") or 0) > 50_000),
        })
        print(route, venue, addr, "fee_bps", fee_raw/100 if fee_raw else None,
              "ts", pools_out[-1]["tick_spacing"], "liq", pools_out[-1]["dexscreener_liq_usd"],
              "vol", pools_out[-1]["dexscreener_vol24_usd"])
    routes_out.append({"route": route, "tier": TIER[route], "pools": pools_out})

# token identity + Sourcify ABI risk scan
RISK = re.compile(r"tax|blacklist|blocklist|freeze|pause|seize|wipe|fee", re.I)
def sourcify(addr, depth=0):
    try:
        r = S.get(f"https://sourcify.dev/server/v2/contract/8453/{addr}",
                  params={"fields": "abi,proxyResolution"}, timeout=25)
        if not r.ok: return {"verified": False, "http": r.status_code}
        j = r.json(); abi = j.get("abi") or []
        fns = [e["name"] for e in abi if e.get("type") == "function"]
        out = {"verified": True, "match": j.get("match"),
               "proxy": (j.get("proxyResolution") or {}).get("isProxy", False),
               "risk_functions": sorted({f for f in fns if RISK.search(f)}),
               "mint_or_owner_functions": sorted({f for f in fns if re.search(r"^(mint|owner|transferOwnership|renounceOwnership)$", f)})}
        impls = (j.get("proxyResolution") or {}).get("implementations") or []
        if impls and depth == 0:
            out["implementation"] = impls[0].get("address")
            out["implementation_abi"] = sourcify(impls[0]["address"], depth+1)
        return out
    except Exception as e:
        return {"verified": False, "error": type(e).__name__}

sym_by_addr = {v["address"]: k for k, v in raw["canonical"].items()}
sym_by_addr["0x4200000000000000000000000000000000000006"] = "WETH"
sym_by_addr["0x833589fcd6edb6e08f4c7c32d4f71b54bda02913"] = "USDC"
for addr in tokens:
    tokens[addr] = {"symbol_expected": sym_by_addr.get(addr),
                    "symbol_onchain": as_str(call(addr, SEL["symbol"])),
                    "decimals_onchain": as_int(call(addr, SEL["decimals"])),
                    "sourcify": sourcify(addr)}
    print("token", tokens[addr]["symbol_expected"], addr, tokens[addr]["symbol_onchain"],
          tokens[addr]["decimals_onchain"], tokens[addr]["sourcify"].get("verified"),
          tokens[addr]["sourcify"].get("risk_functions"))
    time.sleep(0.2)

# why headline seeds screened out: venue counts in token-pairs for a few
screened_out = {}
for sym in ["AERO","DEGEN","BRETT","TOSHI","ZORA","CLANKER","SOL","REI","AVNT","weETH","USDbC"]:
    info = raw["canonical"].get(sym)
    if not info: continue
    r = S.get(f"https://api.dexscreener.com/token-pairs/v1/base/{info['address']}", timeout=25)
    pairs = r.json() if r.ok and isinstance(r.json(), list) else []
    c = collections.Counter(p.get("dexId") for p in pairs)
    best = {}
    for dex in ("aero", "uniswap"):
        cand = [p for p in pairs if p.get("dexId") == dex and (dex == "aero" or "v3" in (p.get("labels") or []))]
        if cand:
            b = max(cand, key=lambda p: (p.get("volume") or {}).get("h24") or 0)
            best[dex] = {"pair": b["pairAddress"], "quote": b["quoteToken"]["symbol"],
                         "liq_usd": (b.get("liquidity") or {}).get("usd"),
                         "vol24_usd": (b.get("volume") or {}).get("h24")}
    screened_out[sym] = {"token_pairs_dex_counts_top30": dict(c), "best_aero_or_univ3_by_vol": best}
    time.sleep(0.15)

doc = {
 "title": "Base thin/new Aero (MetaDEX CL) + Uniswap V3 — 24h tournament screening",
 "paper_only": True, "no_secrets_no_signups_no_spending": True,
 "screening_snapshot_utc": raw["snapshot_utc"], "screening_block": raw["block"],
 "pin_refresh_snapshot_utc": snap2.isoformat(), "pin_refresh_block": block,
 "sources": {"liquidity_volume": "DexScreener public API (search + token-pairs/v1/base + pairs/base), no key",
             "onchain": "public Base RPC, host base-rpc.publicnode.com only",
             "token_abi": "Sourcify public API v2, chain 8453 (verified ABI + proxy implementation)"},
 "criteria": {
   "liquidity_usd_roughly": [50_000, 3_000_000], "vol24_usd_gt": 50_000,
   "second_venue": "Aero MetaDEX factory 0x9CB220581b91b0C83223012FE69688b92aD07a76 vs Uniswap V3 factory 0x33128a8fC17869897dcE68Ed026d694621f6FDfD, or two Aero tick spacings; factory verified on-chain per pinned pool (DexScreener dexId 'aero' alone not trusted; legacy 'aerodrome' pools excluded)",
   "excluded": "WETH/USDC, cbBTC/USDC, cbBTC/WETH, NVDAc and all tokenized stocks/securities (never seeded); legacy Aerodrome slipstream/v2; Uniswap v2/v4; other DEXes",
   "strict_tier": "both/all pinned pools pass liq+vol at refresh snapshot",
   "near_tier": "route pinned despite one pool missing liq/vol, deviation named in tier; thin second venue is the hypothesis, but scan must report it as near, not strict",
 },
 "rules_carried_into_scan": [
   "Actual fee at trigger block mandatory (Aero fee() is dynamic); median-fee screens banned (Robinhood PONS kill).",
   "Headline counts are episodes, not rows; EV = episodes x capture rate x median positive net, with CI.",
   "Capture counts are lower bounds; state pool denominator and excluded venues (legacy Aerodrome, PancakeSwap etc. not in pinned set).",
   "Advance/kill bars below written before the 24h scan runs."],
 "advance_kill_bars_pre_written": {
   "advance_to_7d_replay": ">=3 exact episodes with net >=$2 surviving +2-block lag (sizes $500/$2,500/$10,000, full cost stack, actual fee at trigger), OR >=1 exact episode >=$10 at +2 blocks",
   "park_shadow_only": "1-2 exact episodes >=$2 at +2 blocks and none >=$10: no 7d replay yet, shadow/record only if Taylor approves",
   "kill": "zero exact episodes >=$2 at +2 blocks, or all would-fires vanish under actual-fee-at-trigger / are single stale-pool artifacts",
   "no_capital_gate": "passing 24h advances only to 7d replay; live execution/capital/deployment/Sepolia remain Taylor-gated regardless"},
 "denominator": {**raw["denominator"], "stage_counts": raw["stage_counts"],
   "candidate_routes_with_second_venue": len(raw["candidate_routes"]),
   "all_candidate_routes": {k: [{"pair": p["pair"], "venue": p["venue"],
       "liq_usd": round(p["liq_usd"]), "vol24_usd": round(p["vol24_usd"])} for p in v]
       for k, v in raw["candidate_routes"].items()},
   "limitations": ["DexScreener token-pairs returns at most ~30 pairs per token; denominator is pairs seen, not all Base pools",
                   "Seed-symbol universe (58 symbols), not an exhaustive Base pool census; new pools on unseeded tokens are out of scope for this screen",
                   "DexScreener liq/vol are third-party snapshots, refreshed at pin time; re-pull before scan",
                   "Canonical token per seed = most search-pair mentions then vol; low-mention seeds (ARB/PEPE/SKY etc.) resolved to lookalikes and produced no pinned routes — none pinned on weak identity"]},
 "pinned_routes": routes_out,
 "pinned_route_count": len(routes_out),
 "pinned_pool_count": sum(len(r["pools"]) for r in routes_out),
 "tokens": tokens,
 "screened_out_headline_seeds": screened_out,
}
json.dump(doc, open(os.path.join(OUT, "screening.json"), "w"), indent=1)
print("pinned", doc["pinned_route_count"], "routes", doc["pinned_pool_count"], "pools")
