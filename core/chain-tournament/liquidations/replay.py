#!/usr/bin/env python3
"""Liquidation auction-remainder replay (paper/read-only, public RPC only).

Decodes the 63 Morpho/Aave liquidation episodes cached by probe.py
(blocks 66,791,576-69,815,575, 7d), fetches tx+receipt+block for every
unique tx, values debt/bonus in USD, estimates exact unwind via Uniswap
V3 QuoterV2 eth_call at block-1 where a direct pool exists (else a
labelled fee+impact estimate), and scores pre-written advance/kill bars.

Episode = one liquidation event (borrower + market/pair + tx).
Net remainder UPPER BOUND = bonus - allocated gas - swap cost - flash,
BEFORE any Atlas/SVR auction bid (bid is offchain / bonded-balance
settled and unobservable keyless). Bid scenarios at 80/90/95% of bonus
proxy the auction/lag haircut; they are scenarios, not measurements.

Resumable: replay_cache.json stores every RPC result keyed by request;
re-running reuses it. Rate-polite: sequential curl, 0.25s sleep.
No keys, signups, spending, or transactions.
"""
import collections, datetime, json, os, statistics, subprocess, sys, time

RPC = "https://base-rpc.publicnode.com"
DIR = os.path.dirname(os.path.abspath(__file__))
PROBE_CACHE = os.path.join(DIR, "cache.json")
REPLAY_CACHE = os.path.join(DIR, "replay_cache.json")
OUT = os.path.join(DIR, "summary_replay.json")
MORPHO = "0xbbbbbbbbbb9cc5e90e3b3af64bdaf62c37eeffcb"
AAVE_POOL = "0xa238dd80c259a72e81d7e4664a9801593f98d1c5"
ATLAS = "0x583dcfef0d240dc80753f0f0b26513fee27d9b77"
DAPP_CONTROL = "0xa5e1a36938769cbd5a26f5e19d8fcb379f597c83"
WETH = "0x4200000000000000000000000000000000000006"
USDC = "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913"
# Pinned in spread-monitor reports: Uniswap V3 WETH/USDC 0.3% on Base,
# token0=WETH token1=USDC (verified onchain in-run below).
WETH_USDC_POOL = "0x6c561b446416e1a00e8e93e221854d6ea4171372"
UNI_FACTORY = "0x33128a8fc17869897dce68ed026d694621f6fdfd"
AERO_FACTORY = "0x9cb220581b91b0c83223012fe69688b92ad07a76"  # MetaDEX03 CLFactory (pinned Dec 11)
SIM_CALLER = "0x000000000000000000000000000000000000dead"
# 10-byte callback that reverts with its own calldata, so an eth_call
# pool.swap simulation returns exact amount deltas in the revert data.
CALLBACK_CODE = "0x366000600037366000fd"
STABLE_PAR = {"USDC", "USDbC", "GHO", "EURC", "MAI"}  # EURC/GHO/MAI approx-par, labelled
MAJOR_COLLATERAL = {"WETH", "cbBTC", "wstETH", "weETH", "wrsETH", "tBTC",
                    "USDC", "USDbC", "GHO", "EURC"}
TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"

sys.path.insert(0, DIR)
from probe import keccak256  # pure-python keccak, shared with probe

def sel(sig): return "0x" + keccak256(sig.encode()).hex()[:8]
ANSWER_UPDATED_TOPIC = "0x" + keccak256(b"AnswerUpdated(int256,uint256,uint256)").hex()

# ---------------- pure helpers (unit-tested) ----------------
def lif(lltv):
    """Morpho liquidation incentive factor. beta=0.3, cap M=1.15."""
    return min(1.15, 1.0 / (1.0 - 0.3 * (1.0 - lltv)))

def decode_aave_config(data):
    """Aave V3 ReserveConfigurationMap bitfields (verified vs WETH:
    LTV 8100, LT 8400, bonus 10500, decimals 18, protocol fee 1000)."""
    return {
        "ltv_bps": data & 0xFFFF,
        "liquidation_threshold_bps": (data >> 16) & 0xFFFF,
        "liquidation_bonus_bps": (data >> 32) & 0xFFFF,
        "decimals": (data >> 48) & 0xFF,
        "reserve_factor_bps": (data >> 64) & 0xFFFF,
        "liquidation_protocol_fee_bps": (data >> 152) & 0xFFFF,
    }

def aave_net_bonus_frac(bonus_bps, protocol_fee_bps):
    """Liquidator keeps bonus minus protocol fee share of the bonus."""
    return (bonus_bps / 10000.0 - 1.0) * (1.0 - protocol_fee_bps / 10000.0)

def eth_price_from_slot0(sqrt_price_x96):
    """Pool token0=WETH(18) token1=USDC(6): USD per WETH."""
    return (sqrt_price_x96 / 2**96) ** 2 * 1e12

def parse_callback_deltas(err_data):
    """Revert data = 4-byte callback selector + int256 delta0 + int256
    delta1 + ... Strip the selector before word-splitting."""
    if not err_data or len(err_data) < 10 + 128: return None
    ws = words(err_data[10:] if err_data.startswith("0x") else err_data[8:])
    if len(ws) < 2: return None
    def signed(w):
        v = int(w, 16)
        return v - 2**256 if v >= 2**255 else v
    return signed(ws[0]), signed(ws[1])

def pct(n, d): return round(100.0 * n / d, 2) if d else None

def stats(vals):
    vals = sorted(vals)
    if not vals: return {"n": 0}
    def q(p): return vals[min(len(vals) - 1, int(p * len(vals)))]
    return {"n": len(vals), "sum": round(sum(vals), 4), "mean": round(statistics.mean(vals), 4),
            "median": round(statistics.median(vals), 4), "p25": round(q(0.25), 4),
            "p75": round(q(0.75), 4), "p90": round(q(0.90), 4),
            "min": round(vals[0], 4), "max": round(vals[-1], 4)}

def score_bars(episodes):
    """Pre-written bars. Advance: >=20 episodes AND exact lag-surviving
    net >=$2 in >=10% episodes AND median positive >=$2.
    Kill: <3%, median negative, or <10 episodes in 7d.
    'Lag-surviving' is proxied by bid scenarios (bid unobservable);
    scored at pre-bid upper bound and at 80/90/95% bid."""
    out = {}
    n = len(episodes)
    for label, key in [("pre_bid_upper_bound", "net_pre_bid_usd"),
                       ("bid_80pct_bonus", "net_bid80_usd"),
                       ("bid_90pct_bonus", "net_bid90_usd"),
                       ("bid_95pct_bonus", "net_bid95_usd")]:
        vals = [e[key] for e in episodes if e.get(key) is not None]
        ge2 = sum(1 for v in vals if v >= 2)
        pos = [v for v in vals if v > 0]
        out[label] = {
            "episodes_scored": len(vals), "net_ge_2_usd": ge2,
            "net_ge_2_pct": pct(ge2, len(vals)),
            "median_net_usd": round(statistics.median(vals), 4) if vals else None,
            "median_positive_net_usd": round(statistics.median(pos), 4) if pos else None,
            "positive_episodes": len(pos),
            "sum_net_usd": round(sum(vals), 2),
            "advance": bool(n >= 20 and vals and ge2 / len(vals) >= 0.10
                            and pos and statistics.median(pos) >= 2),
            "kill": bool(n < 10 or (vals and ge2 / len(vals) < 0.03)
                         or (vals and statistics.median(vals) < 0)),
        }
    return out

# ---------------- RPC with resumable cache ----------------
class Rpc:
    def __init__(self):
        self.cache = {}
        if os.path.exists(REPLAY_CACHE):
            self.cache = json.load(open(REPLAY_CACHE))
        self.fetched = 0; self.hits = 0; self.errors = []
    def save(self):
        tmp = REPLAY_CACHE + ".tmp"
        json.dump(self.cache, open(tmp, "w")); os.replace(tmp, REPLAY_CACHE)
    def call(self, method, params, allow_error=False):
        key = method + "|" + json.dumps(params, sort_keys=True)
        if key in self.cache:
            self.hits += 1; return self.cache[key]
        last = None
        for attempt in range(4):
            try:
                r = subprocess.run(["curl", "-sS", "--max-time", "60", RPC,
                                    "-H", "content-type: application/json",
                                    "-d", json.dumps({"jsonrpc": "2.0", "id": 1,
                                                      "method": method, "params": params})],
                                   capture_output=True, text=True)
                if r.returncode != 0: raise RuntimeError(r.stderr[:200])
                out = json.loads(r.stdout)
                if "error" in out:
                    if allow_error:
                        self.cache[key] = {"__error__": out["error"]}
                        self.fetched += 1; time.sleep(0.25); return self.cache[key]
                    raise RuntimeError(str(out["error"])[:300])
                self.cache[key] = out["result"]; self.fetched += 1
                if self.fetched % 25 == 0: self.save()
                time.sleep(0.25); return out["result"]
            except Exception as e:
                last = e; time.sleep(20 if "429" in str(e) else (2, 5, 10)[min(attempt, 2)])
        self.errors.append(f"{method} {params}: {last}")
        raise RuntimeError(f"{method} failed: {last}")
    def eth_call(self, to, data, block="latest", allow_error=False):
        return self.call("eth_call", [{"to": to, "data": data}, block], allow_error=allow_error)

def words(hexdata):
    d = hexdata[2:] if hexdata.startswith("0x") else hexdata
    return [d[i:i+64] for i in range(0, len(d) - len(d) % 64, 64)]
def wint(w): return int(w, 16)
def waddr(w): return "0x" + w[-40:].lower()
def topic_addr(t): return "0x" + t[-40:].lower()
def pad_addr(a): return a[2:].lower().rjust(64, "0")
def pad_uint(n): return format(n, "064x")

def main():
    t0 = time.time()
    rpc = Rpc()
    probe = json.load(open(PROBE_CACHE))
    tokens, markets = probe["tokens"], probe["markets"]
    logs = [x for v in probe["chunks"].values() for x in v]
    logs.sort(key=lambda x: (int(x["blockNumber"], 16), int(x["logIndex"], 16)))
    assert len(logs) == 63, len(logs)

    # verify pinned pool orientation + quoter presence (code check)
    t0addr = waddr(words(rpc.eth_call(WETH_USDC_POOL, sel("token0()")))[0])
    t1addr = waddr(words(rpc.eth_call(WETH_USDC_POOL, sel("token1()")))[0])
    pool_fee = wint(words(rpc.eth_call(WETH_USDC_POOL, sel("fee()")))[0])
    factory_code = rpc.call("eth_getCode", [UNI_FACTORY, "latest"])
    assert len(factory_code) > 2
    assert t0addr == WETH and t1addr == USDC, (t0addr, t1addr)

    # verify Morpho market params live vs probe cache (immutable params)
    market_check = {}
    for mid, m in markets.items():
        res = rpc.eth_call(MORPHO, sel("idToMarketParams(bytes32)") + mid[2:])
        ws = words(res)
        live = {"loan_token": waddr(ws[0]), "collateral_token": waddr(ws[1]),
                "oracle": waddr(ws[2]), "irm": waddr(ws[3]), "lltv_raw": wint(ws[4])}
        market_check[mid] = {"matches_probe_cache": all(
            live[k] == m[k] for k in live), **live}

    def token(addr):
        if addr not in tokens:
            sym = rpc.eth_call(addr, sel("symbol()"), allow_error=True)
            dec = rpc.eth_call(addr, sel("decimals()"), allow_error=True)
            symbol = "?"
            if isinstance(sym, str):
                ws = words(sym)
                try:
                    ln = wint(ws[1]); symbol = bytes.fromhex(ws[2])[:ln].decode()
                except Exception:
                    symbol = bytes.fromhex(ws[0]).rstrip(b"\0").decode(errors="replace")
            tokens[addr] = {"address": addr, "symbol": symbol,
                            "decimals": wint(words(dec)[0]) if isinstance(dec, str) else 18}
        return tokens[addr]

    eth_price_cache = {}
    def eth_price(block):
        if block not in eth_price_cache:
            res = rpc.eth_call(WETH_USDC_POOL, sel("slot0()"), hex(block), allow_error=True)
            eth_price_cache[block] = (eth_price_from_slot0(wint(words(res)[0]))
                                      if isinstance(res, str) else None)
        return eth_price_cache[block]

    pool_cache = {}
    def discover_pools(token_a, token_b):
        """Direct CL pools for a pair: Uniswap V3 fee tiers + Aero
        MetaDEX03 tick spacings, via factory getPool at latest."""
        key = tuple(sorted([token_a, token_b]))
        if key in pool_cache: return pool_cache[key]
        pools = []
        for fee in (100, 500, 3000, 10000):
            d = sel("getPool(address,address,uint24)") + pad_addr(token_a) + pad_addr(token_b) + pad_uint(fee)
            res = rpc.eth_call(UNI_FACTORY, d, allow_error=True)
            if isinstance(res, str) and waddr(words(res)[0]) != "0x" + "0" * 40:
                pools.append((waddr(words(res)[0]), f"uniswap fee {fee}"))
        for ts in (1, 10, 50, 100, 200):
            d = sel("getPool(address,address,int24)") + pad_addr(token_a) + pad_addr(token_b) + pad_uint(ts)
            res = rpc.eth_call(AERO_FACTORY, d, allow_error=True)
            if isinstance(res, str) and waddr(words(res)[0]) != "0x" + "0" * 40:
                pools.append((waddr(words(res)[0]), f"aero tickSpacing {ts}"))
        pool_cache[key] = pools
        return pools

    def quote(token_in, token_out, amount_in, block):
        """Exact swap simulation: eth_call pool.swap at `block` with a
        state-override callback that reverts with the amount deltas.
        Best output across discovered direct pools. Returns
        (amount_out, venue) or (None, None). Partial fills (input not
        fully consumed) are rejected."""
        best = (None, None)
        for pool, venue in discover_pools(token_in, token_out):
            t0 = rpc.eth_call(pool, sel("token0()"), allow_error=True)
            if not isinstance(t0, str): continue
            zero_for_one = waddr(words(t0)[0]) == token_in
            limit = 4295128739 + 1 if zero_for_one else 1461446703485210103287273052203988822378723970342 - 1
            data = (sel("swap(address,bool,int256,uint160,bytes)") + pad_addr(SIM_CALLER)
                    + pad_uint(1 if zero_for_one else 0) + pad_uint(amount_in)
                    + pad_uint(limit) + pad_uint(160) + pad_uint(0))
            res = rpc.call("eth_call", [{"from": SIM_CALLER, "to": pool, "data": data},
                                        hex(block), {SIM_CALLER: {"code": CALLBACK_CODE}}],
                           allow_error=True)
            if not (isinstance(res, dict) and "__error__" in res): continue
            deltas = parse_callback_deltas(res["__error__"].get("data") or "")
            if deltas is None: continue
            d0, d1 = deltas
            amt_in_used, amt_out = (d0, -d1) if zero_for_one else (d1, -d0)
            if 0 < amt_out < 2**160 and amount_in * 0.999 <= amt_in_used <= amount_in * 1.001:
                if best[0] is None or amt_out > best[0]:
                    best = (amt_out, f"{venue} pool {pool}")
        return best

    # fetch tx / receipt / block per unique tx
    tx_hashes = sorted(set(x["transactionHash"] for x in logs),
                       key=lambda h: min(int(x["blockNumber"], 16) for x in logs
                                         if x["transactionHash"] == h))
    txs = {}
    for h in tx_hashes:
        tx = rpc.call("eth_getTransactionByHash", [h])
        rcpt = rpc.call("eth_getTransactionReceipt", [h])
        blk = rpc.call("eth_getBlockByNumber", [tx["blockNumber"], False])
        txs[h] = {"tx": tx, "receipt": rcpt, "block": blk}
    rpc.save()

    liq_per_tx = collections.Counter(x["transactionHash"] for x in logs)
    code_cache = {}
    def is_contract(addr):
        if addr not in code_cache:
            code_cache[addr] = len(rpc.call("eth_getCode", [addr, "latest"])) > 2
        return code_cache[addr]

    episodes = []
    for log in logs:
        block = int(log["blockNumber"], 16)
        txh = log["transactionHash"]
        bundle = txs[txh]; tx, rcpt, blk = bundle["tx"], bundle["receipt"], bundle["block"]
        gas_used = int(rcpt["gasUsed"], 16)
        eff_price = int(rcpt.get("effectiveGasPrice") or tx.get("gasPrice") or "0x0", 16)
        base_fee = int(blk.get("baseFeePerGas") or "0x0", 16)
        eth_usd = eth_price(block - 1)
        gas_cost_tx_usd = gas_used * eff_price / 1e18 * (eth_usd or 0)
        n_liq = liq_per_tx[txh]
        gas_alloc_usd = gas_cost_tx_usd / n_liq

        # receipt-level classification
        rlogs = rcpt.get("logs", [])
        log_addrs = [l["address"].lower() for l in rlogs]
        transfers = []
        for l in rlogs:
            if l["topics"] and l["topics"][0].lower() == TRANSFER_TOPIC and len(l["topics"]) >= 3:
                tk = token(l["address"].lower())
                transfers.append({"token": l["address"].lower(), "symbol": tk["symbol"],
                                  "from": topic_addr(l["topics"][1]),
                                  "to": topic_addr(l["topics"][2]),
                                  "amount": wint(words(l["data"])[0]) / 10**tk["decimals"]
                                  if l["data"] != "0x" else 0,
                                  "log_index": int(l["logIndex"], 16)})
        oracle_updates = [int(l["logIndex"], 16) for l in rlogs
                          if l["topics"] and l["topics"][0].lower() == ANSWER_UPDATED_TOPIC]
        my_log_index = int(log["logIndex"], 16)

        ep = {"block": block, "log_index": my_log_index, "tx": txh,
              "tx_index": int(log["transactionIndex"], 16),
              "timestamp_utc": datetime.datetime.fromtimestamp(
                  int(log.get("blockTimestamp", "0x0"), 16), datetime.timezone.utc).isoformat()
              if log.get("blockTimestamp") else None,
              "eth_usd_pre_block": round(eth_usd, 2) if eth_usd else None,
              "gas_used_tx": gas_used, "effective_gas_price_gwei": round(eff_price / 1e9, 4),
              "base_fee_gwei": round(base_fee / 1e9, 4),
              "priority_gwei": round(max(eff_price - base_fee, 0) / 1e9, 4),
              "max_priority_fee_gwei": round(int(tx["maxPriorityFeePerGas"], 16) / 1e9, 4)
              if tx.get("maxPriorityFeePerGas") else None,
              "gas_cost_tx_usd": round(gas_cost_tx_usd, 4),
              "liquidations_in_tx": n_liq,
              "gas_allocated_usd": round(gas_alloc_usd, 4),
              "tx_from": tx["from"].lower(), "tx_to": (tx.get("to") or "").lower() or None,
              "tx_value_eth": int(tx.get("value") or "0x0", 16) / 1e18,
              "tx_status": int(rcpt["status"], 16) if rcpt.get("status") else None,
              "receipt_log_count": len(rlogs),
              "erc20_transfer_count": len(transfers),
              "atlas_tx_to": (tx.get("to") or "").lower() == ATLAS,
              "atlas_in_logs": ATLAS in log_addrs,
              "dapp_control_in_logs": DAPP_CONTROL in log_addrs,
              "oracle_update_in_tx": bool(oracle_updates),
              "oracle_update_before_liquidation": any(i < my_log_index for i in oracle_updates),
              "transfers": transfers}

        if log["address"].lower() == MORPHO:
            mid = log["topics"][1].lower()
            m = markets[mid]; ws = words(log["data"])
            loan, coll = token(m["loan_token"]), token(m["collateral_token"])
            repaid_raw, seized_raw, bad_raw = wint(ws[0]), wint(ws[2]), wint(ws[3])
            repaid = repaid_raw / 10**loan["decimals"]
            lltv = m["lltv_raw"] / 1e18; factor = lif(lltv)
            ep.update({"protocol": "morpho", "market_id": mid,
                       "caller": topic_addr(log["topics"][2]),
                       "borrower": topic_addr(log["topics"][3]),
                       "loan_token": m["loan_token"], "loan_symbol": loan["symbol"],
                       "collateral_token": m["collateral_token"],
                       "collateral_symbol": coll["symbol"], "oracle": m["oracle"],
                       "lltv_pct": round(lltv * 100, 2), "lif": round(factor, 6),
                       "repaid": repaid, "seized": seized_raw / 10**coll["decimals"],
                       "bad_debt": bad_raw / 10**loan["decimals"],
                       "bad_debt_event": bad_raw > 0, "flash_bps": 0})
            debt_usd, val_note = value_debt(loan["symbol"], repaid, eth_usd)
            if debt_usd is None:  # non-stable non-WETH loan: quoter to USDC
                out_amt, fee = quote(m["loan_token"], USDC, repaid_raw, block - 1)
                debt_usd = out_amt / 1e6 if out_amt else None
                val_note = f"exact pool sim loan->USDC ({fee})" if out_amt else "unvalued"
            ep["debt_usd"] = debt_usd; ep["valuation"] = val_note
            ep["bonus_usd"] = debt_usd * (factor - 1) if debt_usd is not None else None
            ep["collateral_value_implied_usd"] = debt_usd * factor if debt_usd is not None else None
            coll_raw, debt_raw_amt = seized_raw, repaid_raw
            coll_addr, debt_addr = m["collateral_token"], m["loan_token"]
            ep["liquidator"] = ep["caller"]
        else:
            coll_addr = topic_addr(log["topics"][1]); debt_addr = topic_addr(log["topics"][2])
            borrower = topic_addr(log["topics"][3]); ws = words(log["data"])
            debt_raw_amt, coll_raw = wint(ws[0]), wint(ws[1])
            liquidator = waddr(ws[2])
            coll, debt_tk = token(coll_addr), token(debt_addr)
            debt_amt = debt_raw_amt / 10**debt_tk["decimals"]
            cfg_res = rpc.eth_call(AAVE_POOL, sel("getConfiguration(address)") + pad_addr(coll_addr),
                                   hex(block - 1), allow_error=True)
            cfg = decode_aave_config(wint(words(cfg_res)[0])) if isinstance(cfg_res, str) else {}
            emode_res = rpc.eth_call(AAVE_POOL, sel("getUserEMode(address)") + pad_addr(borrower),
                                     hex(block - 1), allow_error=True)
            emode = wint(words(emode_res)[0]) if isinstance(emode_res, str) else None
            bonus_bps = cfg.get("liquidation_bonus_bps")
            emode_bonus_bps = None
            if emode:
                er = rpc.eth_call(AAVE_POOL, sel("getEModeCategoryData(uint8)") + pad_uint(emode),
                                  hex(block - 1), allow_error=True)
                if isinstance(er, str):
                    ews = words(er)
                    # struct may be returned bare or behind an offset word
                    off = 1 if len(ews) > 5 and wint(ews[0]) == 32 else 0
                    emode_bonus_bps = wint(ews[off + 2]) & 0xFFFF
                    if 10000 <= emode_bonus_bps <= 12000:
                        bonus_bps = emode_bonus_bps
            net_frac = (aave_net_bonus_frac(bonus_bps, cfg.get("liquidation_protocol_fee_bps", 1000))
                        if bonus_bps else None)
            ep.update({"protocol": "aave_v3", "borrower": borrower, "liquidator": liquidator,
                       "collateral_token": coll_addr, "collateral_symbol": coll["symbol"],
                       "debt_token": debt_addr, "loan_symbol": debt_tk["symbol"],
                       "repaid": debt_amt, "seized": coll_raw / 10**coll["decimals"],
                       "aave_config_pre_block": cfg, "emode_category": emode,
                       "emode_bonus_bps": emode_bonus_bps,
                       "bonus_bps_used": bonus_bps, "net_bonus_frac": net_frac,
                       "bad_debt_event": False, "flash_bps": 5})
            debt_usd, val_note = value_debt(debt_tk["symbol"], debt_amt, eth_usd)
            if debt_usd is None:
                out_amt, fee = quote(debt_addr, USDC, debt_raw_amt, block - 1)
                debt_usd = out_amt / 1e6 if out_amt else None
                val_note = f"exact pool sim debt->USDC ({fee})" if out_amt else "unvalued"
            ep["debt_usd"] = debt_usd; ep["valuation"] = val_note
            ep["bonus_usd"] = debt_usd * net_frac if (debt_usd is not None and net_frac is not None) else None
            ep["collateral_value_implied_usd"] = (debt_usd + ep["bonus_usd"]
                                                  if ep["bonus_usd"] is not None else None)
            loan = debt_tk

        # ---- exact unwind: collateral -> debt token ----
        swap_cost, swap_method = None, None
        if ep["debt_usd"] is not None and ep["collateral_value_implied_usd"] is not None:
            if coll_addr == debt_addr:
                swap_cost, swap_method = 0.0, "same-token, no swap"
            elif ep["collateral_value_implied_usd"] < 2:
                bps = 30 if ep["collateral_symbol"] in MAJOR_COLLATERAL else 100
                swap_cost = ep["collateral_value_implied_usd"] * bps / 10000
                swap_method = f"labelled estimate {bps}bp fee+impact (dust <$2, exact sim skipped)"
            else:
                out_amt, fee = quote(coll_addr, debt_addr, coll_raw, block - 1)
                if out_amt:
                    out_human = out_amt / 10**loan["decimals"]
                    out_usd, _ = value_debt(loan["symbol"], out_human, eth_usd)
                    if out_usd is None:
                        o2, _f = quote(debt_addr, USDC, out_amt, block - 1)
                        out_usd = o2 / 1e6 if o2 else None
                    if out_usd is not None:
                        swap_cost = ep["collateral_value_implied_usd"] - out_usd
                        swap_method = f"exact pool swap sim collateral->debt ({fee}) at block-1"
                if swap_cost is None:
                    bps = 30 if ep["collateral_symbol"] in MAJOR_COLLATERAL else 100
                    swap_cost = ep["collateral_value_implied_usd"] * bps / 10000
                    swap_method = f"labelled estimate {bps}bp fee+impact (no direct CL pool sim)"
        ep["swap_cost_usd"] = round(swap_cost, 4) if swap_cost is not None else None
        ep["swap_method"] = swap_method
        ep["flash_cost_usd"] = round(ep["debt_usd"] * ep["flash_bps"] / 10000, 4) \
            if ep["debt_usd"] is not None else None
        if ep["bonus_usd"] is not None and swap_cost is not None:
            net = ep["bonus_usd"] - gas_alloc_usd - swap_cost - ep["flash_cost_usd"]
            ep["net_pre_bid_usd"] = round(net, 4)
            for share in (80, 90, 95):
                ep[f"net_bid{share}_usd"] = round(net - ep["bonus_usd"] * share / 100, 4)
        else:
            ep["net_pre_bid_usd"] = None
            for share in (80, 90, 95): ep[f"net_bid{share}_usd"] = None
        for k in ("debt_usd", "bonus_usd", "collateral_value_implied_usd"):
            if ep.get(k) is not None: ep[k] = round(ep[k], 4)

        # bid-payment observability: transfers to parties other than the
        # obvious liquidation participants. Internal ETH / bonded-balance
        # settlement is NOT observable without traces (state, don't guess).
        known = {ep["liquidator"], ep["borrower"], MORPHO, AAVE_POOL,
                 ep["tx_from"], ep["tx_to"]}
        ep["transfers_to_other_parties"] = [t for t in transfers if t["to"] not in known]
        ep["liquidator_is_contract"] = is_contract(ep["liquidator"])
        ep["tx_to_is_contract"] = is_contract(ep["tx_to"]) if ep["tx_to"] else None
        episodes.append(ep)
    rpc.save()

    summary = build_summary(episodes, txs, rpc, market_check, pool_fee,
                            len(factory_code) // 2 - 1, t0)
    json.dump(summary, open(OUT, "w"), indent=1)
    print(json.dumps(summary["headline"], indent=1))
    print("rpc fetched", rpc.fetched, "cache hits", rpc.hits, "errors", rpc.errors)

def value_debt(symbol, amount, eth_usd):
    if symbol in STABLE_PAR:
        return amount, f"{symbol} at par (approx)" if symbol != "USDC" else "USDC at par"
    if symbol == "WETH":
        return (amount * eth_usd if eth_usd else None), "WETH x slot0 ETH/USD at block-1"
    return None, None

def build_summary(episodes, txs, rpc, market_check, pool_fee, quoter_bytes, t0):
    n = len(episodes)
    by_proto = {p: [e for e in episodes if e["protocol"] == p] for p in ("morpho", "aave_v3")}
    ex_bad = [e for e in episodes if not e["bad_debt_event"]]
    def conc(key, eps):
        c = collections.Counter(e[key] for e in eps)
        bonus = collections.Counter()
        for e in eps: bonus[e[key]] += e["bonus_usd"] or 0
        tot_b = sum(bonus.values()) or 1
        return [{"address": a, "episodes": c[a], "episode_share_pct": pct(c[a], len(eps)),
                 "bonus_usd": round(bonus[a], 2), "bonus_share_pct": round(100 * bonus[a] / tot_b, 2)}
                for a, _ in c.most_common(10)]
    tx_rows = []
    seen = {}
    for e in episodes: seen.setdefault(e["tx"], []).append(e)
    for h, eps in seen.items():
        e = eps[0]
        tx_rows.append({"tx": h, "block": e["block"], "liquidations": len(eps),
                        "protocols": sorted(set(x["protocol"] for x in eps)),
                        "from": e["tx_from"], "to": e["tx_to"], "status": e["tx_status"],
                        "gas_used": e["gas_used_tx"], "priority_gwei": e["priority_gwei"],
                        "gas_cost_usd": e["gas_cost_tx_usd"], "atlas": e["atlas_tx_to"] or e["atlas_in_logs"],
                        "oracle_update_in_tx": e["oracle_update_in_tx"],
                        "bonus_usd": round(sum(x["bonus_usd"] or 0 for x in eps), 2),
                        "net_pre_bid_usd": round(sum(x["net_pre_bid_usd"] or 0 for x in eps), 2)})
    headline = {
        "episodes": n, "days": 7, "episodes_per_day": round(n / 7, 2),
        "morpho_episodes": len(by_proto["morpho"]), "aave_episodes": len(by_proto["aave_v3"]),
        "unique_txs": len(seen),
        "bad_debt_episodes": sum(1 for e in episodes if e["bad_debt_event"]),
        "debt_usd": stats([e["debt_usd"] for e in episodes if e["debt_usd"] is not None]),
        "bonus_usd": stats([e["bonus_usd"] for e in episodes if e["bonus_usd"] is not None]),
        "bonus_ge_2": sum(1 for e in episodes if (e["bonus_usd"] or 0) >= 2),
        "bonus_ge_10": sum(1 for e in episodes if (e["bonus_usd"] or 0) >= 10),
        "bonus_ge_2_pct": pct(sum(1 for e in episodes if (e["bonus_usd"] or 0) >= 2), n),
        "bonus_ge_10_pct": pct(sum(1 for e in episodes if (e["bonus_usd"] or 0) >= 10), n),
        "net_pre_bid_usd": stats([e["net_pre_bid_usd"] for e in episodes if e["net_pre_bid_usd"] is not None]),
        "atlas_txs": sum(1 for t in tx_rows if t["atlas"]),
        "oracle_update_in_tx_txs": sum(1 for t in tx_rows if t["oracle_update_in_tx"]),
        "multi_liquidation_txs": sum(1 for t in tx_rows if t["liquidations"] > 1),
        "priority_gwei": stats([t["priority_gwei"] for t in tx_rows]),
        "gas_cost_tx_usd": stats([t["gas_cost_usd"] for t in tx_rows]),
        "bars_all_episodes": score_bars(episodes),
        "bars_ex_bad_debt": score_bars(ex_bad),
    }
    return {
        "replay": "Base Morpho+Aave liquidation auction-remainder replay, paper/read-only",
        "window_blocks": [66791576, 69815575], "window_utc": ["2026-12-06T09:18:10Z", "2026-12-13T09:18:10Z"],
        "episode_definition": "one liquidation event (borrower + market/pair + tx); 63 episodes in 49 txs",
        "bars_pre_written": {"advance": ">=20 episodes AND exact lag-surviving net >=$2 in >=10% episodes AND median positive >=$2",
                             "kill": "<3% net>=$2, OR median net negative, OR <10 episodes in 7d",
                             "lag_note": "true +lag re-simulation impossible post-liquidation; bid scenarios 80/90/95% of bonus proxy auction/lag haircut, pre-bid net is an upper bound"},
        "method": {"rpc": RPC, "pool_pinned": WETH_USDC_POOL, "pool_fee_pips": pool_fee,
                   "uni_factory": UNI_FACTORY, "aero_factory": AERO_FACTORY, "factory_code_bytes": quoter_bytes,
                   "market_params_verified_live": sum(1 for v in market_check.values() if v["matches_probe_cache"]),
                   "markets_total": len(market_check),
                   "gas_allocation": "tx gas cost split equally across liquidation events in tx",
                   "flash": "Morpho 0bp, Aave 5bp of debt (labelled assumption)",
                   "swap_exact_episodes": sum(1 for e in episodes if e["swap_method"] and e["swap_method"].startswith("exact")),
                   "swap_estimate_episodes": sum(1 for e in episodes if e["swap_method"] and e["swap_method"].startswith("labelled")),
                   "swap_same_token_episodes": sum(1 for e in episodes if e["swap_method"] and e["swap_method"].startswith("same")),
                   "rpc_fetched_this_run": rpc.fetched, "rpc_cache_hits": rpc.hits,
                   "rpc_errors": rpc.errors, "elapsed_seconds": round(time.time() - t0, 1)},
        "headline": headline,
        "by_protocol": {p: {"episodes": len(eps),
                            "debt_usd": stats([e["debt_usd"] for e in eps if e["debt_usd"] is not None]),
                            "bonus_usd": stats([e["bonus_usd"] for e in eps if e["bonus_usd"] is not None]),
                            "net_pre_bid_usd": stats([e["net_pre_bid_usd"] for e in eps if e["net_pre_bid_usd"] is not None]),
                            "pairs": collections.Counter(f"{e['collateral_symbol']}->{e['loan_symbol']}" for e in eps).most_common()}
                        for p, eps in by_proto.items()},
        "concentration": {"liquidator": conc("liquidator", episodes),
                          "tx_from": conc("tx_from", episodes),
                          "tx_to": conc("tx_to", episodes)},
        "top_episodes_by_bonus": sorted(
            [{k: e.get(k) for k in ("protocol", "block", "tx", "collateral_symbol", "loan_symbol",
                                     "debt_usd", "bonus_usd", "net_pre_bid_usd", "net_bid90_usd",
                                     "gas_allocated_usd", "swap_cost_usd", "swap_method",
                                     "priority_gwei", "liquidator", "tx_from", "tx_to",
                                     "atlas_tx_to", "oracle_update_in_tx", "bad_debt_event")}
             for e in episodes], key=lambda x: -(x["bonus_usd"] or 0))[:15],
        "txs": sorted(tx_rows, key=lambda x: x["block"]),
        "episodes": episodes,
    }

if __name__ == "__main__":
    main()
