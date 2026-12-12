#!/usr/bin/env python3
"""Verithread Quoter parity — paper only, read-only, no execution.

M1 gate (the gate before any live step): prove the local V3 SwapMath
matches the on-chain Quoter, per pool, before any execution pool is
trusted. Production execution still uses its own amountOutMinimum
and the on-chain profit revert — parity is a TEST, not a production
dependency (Copilot).

What this module does:
- `local_quote()` — exact single-tick V3 SwapMath (Python Fraction,
  exact rational arithmetic, Uniswap rounding: fee floored, sqrtNext
  ceiled for token0-in / floored for token1-in, amountOut floored).
  Calibrated live Dec 11, 2026 against QuoterV2 on the WETH/USDC
  0.3% pool: 4/4 quotes matched EXACTLY (0 wei diff, identical
  sqrtPriceX96After), both directions, $0.001 and $100 sizes.
- `quoter_quote()` — QuoterV2 `quoteExactInputSingle` via eth_call
  on the public RPC (with the paper engine's RPC failover; no key).
- `run_parity_matrix()` — across sizes 0.01%-100% of $10k notional,
  both directions, all four Uniswap pools; unit fixtures assert
  <= 1 wei; larger sizes are recorded with their tick move.
- Aero pools: PINNED Dec 11, 2026 via the Dromos Metaquoter
  0x1ddfec5058180c207f55bb77d95acdd0d8227868 ("Dromos: Metaquoter",
  Basescan-verified, created block 52881662, ~51 days ago at the
  Oct 2026 Aero merger). Documentary source:
  dromos-labs/metadex-slipstream-public, deployment-addresses/
  cl-base.json, which lists the Metaquoter alongside clFactory
  0x9CB2... (the MetaDEX03 factory). The Metaquoter takes the POOL
  ADDRESS directly — quoteExactInputSingleV3(pool, tokenIn,
  amountIn, sqrtPriceLimitX96) — and validates it through the
  Dromos FactoryRegistry 0x7b2A2c12dC5Ea2a31455952a05031C3E4BB28F3E:
  live, isTargetFactoryApproved(0x9CB2...) = true,
  targetFactoriesAt(2) = 0x9CB2..., targetToFactory() = 0x9CB2...
  for all four pinned pools. No factory address or fee tier is
  hardcoded in the quoter. The fee is read live from the pool's
  fee() at the same pinned block as the quote and fed into
  local_quote() — never a hardcoded 5 bps or the 8.3 bps volatile
  model. Calibration Dec 11, 2026, block 69225561: 3/3 probes
  matched EXACTLY (0 wei diff, identical sqrtPriceX96After), both
  directions, 0.001 and 0.1 WETH. The legacy MixedQuoterV3
  0xCd2A7D98... is RULED OUT: its constructor holds exactly the
  three legacy factories (factory 0xf8f2..., legacy 0x5e7B...,
  legacy2 0xaDe6...) — no slot for 0x9CB2... — and its quotes are
  the wrong (Gauges V3) pool. Caveat from source: Metaquoter
  quotes can be partial fills with no signal except
  sqrtPriceX96After; the parity check uses the sqrt match, so a
  partial fill would fail it.

Parity gate (Claude/Copilot): require <= 1 wei on unit fixtures and
a bounded bps tolerance on realistic amounts; assert ticks crossed
and rounding direction. One subtlety found in calibration:
QuoterV2 reports initializedTicksCrossed=1 even when
sqrtPriceX96After stays in the SAME tick (it appears to count the
tick the swap starts in). The single-tick parity gate therefore
uses tickAfter == tickBefore (computed from the sqrt prices), NOT
ticksCrossed == 0.

Multi-tick parity (M1-full integration, Dec 11, 2026 evening):
`check_multitick_parity()` / `run_multitick_matrix()` (CLI mode
`multitick`) assert the full multi-tick model
(swap_math_multitick.simulate_exact_input against LivePoolState at
one pinned block) at sizes that cross initialized ticks, for the
covered pools/sizes in MULTITICK_MATRIX. The gate there is exact:
0 wei amountOut diff AND identical sqrtPriceX96After; partial-fill
remainders are reported, never hidden. For those covered
pools/sizes the old "multi-tick recorded, not asserted" labelling
is RETIRED — they are asserted in `multitick` mode. The
single-tick `matrix` mode still labels its own multi-tick rows
"single-tick model does not apply" (that model genuinely does not
apply there) and points at `multitick` mode for the assertion.
The `unit` mode is unchanged and stays fast: 16 in-tick fixtures
(8 Uniswap + 8 Aero), no multi-tick state fetch.

QuoterV2 on Base (verified Dec 11, 2026, Uniswap docs + BaseScan):
0x3d4e44Eb1374240CE5F1B871ab261CD16335B76a.
USDC on Base: 0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913 (6 dec).
WETH: 0x4200000000000000000000000000000000000006 (18 dec).
cbBTC: 0xcbb7c0000ab88b473b1f5afd9ef808440eed33bf (8 dec).

CLI:
    python3 quoter_parity.py matrix [--eth-price USD] [--btc-price USD]
    python3 quoter_parity.py multitick [--eth-price USD] [--btc-price USD]
    python3 quoter_parity.py unit
    python3 quoter_parity.py quote --pool ADDR --token-in ADDR \
        --token-out ADDR --amount N --fee F
"""
import json
import math
import os
import sys
from datetime import datetime, timezone
from fractions import Fraction

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import spread_monitor
import swap_math_multitick as sm
from paper_arbitrage import (keccak256, _rpc_with_failover,
                             rpc_failover_status)

# ---------------------------------------------------------------------------
# Paper-only switch. No execution code exists in this module.
PAPER_ONLY = True

Q96 = 2 ** 96
QUOTER_V2_BASE = "0x3d4e44Eb1374240CE5F1B871ab261CD16335B76a"
USDC_BASE = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
WETH_BASE = "0x4200000000000000000000000000000000000006"
CBTC_BASE = "0xcbb7c0000ab88b473b1f5afd9ef808440eed33bf"
NVDAC_BASE = "0xb20000000000000000000078ee7ce2fE4908108C"  # NVDAc, 8 dec, verified live Dec 11, 2026
# Dromos Metaquoter (Aero MetaDEX03) — pinned Dec 11, 2026, see docstring.
METAQUOTER = "0x1ddfec5058180c207f55bb77d95acdd0d8227868"
METADEX_FACTORY = "0x9CB220581b91b0C83223012FE69688b92aD07a76"
DROMOS_FACTORY_REGISTRY = "0x7b2A2c12dC5Ea2a31455952a05031C3E4BB28F3E"
DROMOS_SWAP_ROUTER = "0x9Ee35Bf1bd69a03c6F0393582030fCe8Bb93D418"  # Basescan "Dromos: Swap Router", execution router, not a quoter
# Live Aero fees observed Dec 11, 2026 (pips; 100 pips = 1 bps) — dynamic,
# read live per quote, NOT a default. The paper engine keeps modelling the
# volatile 8.3 bps case as its stress case; these calm readings do not
# replace it. WETH/USDC 301 @69224715, 343 @69225211, 301 @69225466/69225561;
# cbBTC/USDC 129 @69224715, 198 @69225211; cbBTC/WETH 441 @69224715/69225211;
# NVDAc/USDC 278 @69224715, 338 @69225211.
TOKENS = {
    "USDC": {"address": USDC_BASE, "decimals": 6},
    "WETH": {"address": WETH_BASE, "decimals": 18},
    "cbBTC": {"address": CBTC_BASE, "decimals": 8},
    "NVDAc": {"address": NVDAC_BASE, "decimals": 8},
}
# Uniswap V3 pools, from spread_monitor.py (pinned pair addresses).
# token0/token1 are by ADDRESS order (Uniswap sorts by address), NOT
# by the pair name: USDC (0x83..) < cbBTC (0xcb..), so in cbBTC pools
# USDC is token0; WETH (0x42..) is token0 in both WETH pools.
# Getting this wrong once made a BTC price come out 0.214 instead of
# ~46,700 in the Solidity test (a $1 cell became a ~$218k swap and
# panicked the Quoter callback) — fixed Dec 11, 2026. The code below
# asserts the order at runtime; directions and zeroForOne are always
# derived from addresses, never from these labels.
UNISWAP_POOLS = [
    {"name": "WETH/USDC 0.3%", "pool": "0x6c561B446416E1A00E8E93E221854d6eA4171372",
     "token0": "WETH", "token1": "USDC", "fee": 3000},
    {"name": "WETH/USDC 0.05%", "pool": "0xd0b53d9277642d899df5c87a3966a349a798f224",
     "token0": "WETH", "token1": "USDC", "fee": 500},
    {"name": "cbBTC/USDC 0.05%", "pool": "0xfBB6Eed8e7aa03B138556eeDaF5D271A5E1e43ef",
     "token0": "USDC", "token1": "cbBTC", "fee": 500},
    {"name": "cbBTC/WETH 0.05%", "pool": "0x7AeA2E8A3843516afa07293a10Ac8E49906dabD1",
     "token0": "WETH", "token1": "cbBTC", "fee": 500},
]
for _p in UNISWAP_POOLS:
    assert int(TOKENS[_p["token0"]]["address"], 16) < int(TOKENS[_p["token1"]]["address"], 16), \
        f"token0/token1 address order wrong for {_p['name']}"
# Aero pools (MetaDEX03, factory 0x9CB2...): fee is None — read live from
# the pool's fee() at the same pinned block as each quote. tick_spacing
# is the pool's live tickSpacing (50 = WETH/USDC, cbBTC/USDC; 10 =
# cbBTC/WETH, NVDAc/USDC). token0/token1 are by ADDRESS order.
AERO_POOLS = [
    {"name": "WETH/USDC Aero", "pool": "0x4A7af46bC8aBc00048c6c7920a1488DAF568366c",
     "token0": "WETH", "token1": "USDC", "fee": None, "tick_spacing": 50},
    {"name": "cbBTC/USDC Aero", "pool": "0x42609aA1E58C5dD7E5a012DC74118fFf975F0Eac",
     "token0": "USDC", "token1": "cbBTC", "fee": None, "tick_spacing": 50},
    {"name": "cbBTC/WETH Aero", "pool": "0xbB5507DaaE822ba89C4dA61BbfDf4b49a1666BAc",
     "token0": "WETH", "token1": "cbBTC", "fee": None, "tick_spacing": 10},
    {"name": "NVDAc/USDC Aero", "pool": "0xF668e21993f0ACd7ab00BB1cFbAeD0df28A3C8EC",
     "token0": "USDC", "token1": "NVDAc", "fee": None, "tick_spacing": 10},
]
for _p in AERO_POOLS:
    assert int(TOKENS[_p["token0"]]["address"], 16) < int(TOKENS[_p["token1"]]["address"], 16), \
        f"token0/token1 address order wrong for {_p['name']}"
SIZE_FRACTIONS = [0.0001, 0.001, 0.01, 0.05, 0.10, 0.25, 0.50, 1.00]
TARGET_NOTIONAL_USD = 10000.0
UNIT_FIXTURES = {"USDC": 1000, "WETH": 10 ** 12, "cbBTC": 100, "NVDAc": 100}
REPORT_DIR = os.path.expanduser("~/workspace/verithread-core/quoter-parity/reports")
# Multi-tick parity coverage (M1-full integration, Dec 11, 2026):
# (pool, venue, USD sizes, both directions). Sizes are chosen to
# cross initialized ticks where the pool's spacing/positions allow
# it; where a size stays in-tick it re-proves in-tick parity at
# that size under the same exact gate. NVDAc (watch-only) and
# cbBTC/WETH Aero are NOT covered here — see integration note.
MULTITICK_MATRIX = [
    (UNISWAP_POOLS[1], "uniswap", [10000, 100000, 500000]),   # WETH/USDC 0.05%
    (UNISWAP_POOLS[0], "uniswap", [10000, 100000, 500000]),   # WETH/USDC 0.3%
    (UNISWAP_POOLS[2], "uniswap", [10000, 50000, 100000]),    # cbBTC/USDC 0.05%
    (UNISWAP_POOLS[3], "uniswap", [10000, 50000, 100000]),    # cbBTC/WETH 0.05%
    (AERO_POOLS[0], "aero", [10000, 50000, 100000]),          # WETH/USDC Aero
    (AERO_POOLS[1], "aero", [10000, 50000, 100000]),          # cbBTC/USDC Aero
]


def _selector(sig):
    return "0x" + keccak256(sig.encode()).hex()[:8]


def _eth_call(to, data, block="latest"):
    """eth_call with a small retry loop (3 attempts, 1s/2s backoff).

    The public endpoint drops connections tonight (RemoteDisconnected
    — the same flakiness behind the 9 bps Aave fallbacks). A retry is
    the same endpoint answering on a later attempt, not a different
    source; every attempt and the final failure are still reported."""
    import time as _time
    last = None
    for attempt, wait in ((0, 0.0), (1, 1.0), (2, 2.0)):
        try:
            result, _name = _rpc_with_failover(
                "eth_call", [{"to": to, "data": data}, block])
            return result
        except Exception as e:
            last = e
            if wait:
                _time.sleep(wait)
    raise last


def _block_number():
    import time as _time
    last = None
    for attempt, wait in ((0, 0.0), (1, 1.0), (2, 2.0)):
        try:
            block_hex, _name = _rpc_with_failover("eth_blockNumber", [])
            return int(block_hex, 16)
        except Exception as e:
            last = e
            if wait:
                _time.sleep(wait)
    raise last


def pool_slot0_liquidity(pool_address, block="latest"):
    """slot0 (sqrtPriceX96, tick) + liquidity() for a V3 pool, at a
    pinned block. Returns (sqrt_price_x96, tick, liquidity, block)."""
    s0 = _eth_call(pool_address, _selector("slot0()"), block)
    sqrt_price_x96 = int(s0[2:66], 16)
    tick = int(s0[66:130], 16)
    if tick >= 2 ** 255:
        tick -= 2 ** 256
    liquidity = int(_eth_call(pool_address, _selector("liquidity()"), block), 16)
    return sqrt_price_x96, tick, liquidity


def tick_from_sqrt_price(sqrt_price_x96):
    """Tick implied by a sqrt price (float approx — used only to
    decide whether a quote stayed in-tick, not for any amount)."""
    price = (sqrt_price_x96 / Q96) ** 2
    return math.floor(math.log(price) / math.log(1.0001))


def local_quote(sqrt_price_x96, liquidity, amount_in, fee_bps, zero_for_one):
    """Exact single-tick V3 SwapMath for an exact-input swap.

    Returns (sqrt_price_x96_next, amount_out). Rounding follows
    Uniswap: fee floored (amountIn * (1e6-fee) / 1e6), sqrtNext
    ceiled when token0 is input / floored when token1 is input,
    amountOut floored. Valid ONLY while the price stays in the
    current tick (no initialized tick crossed, liquidity constant).
    Calibrated live Dec 11, 2026: 0 wei diff vs QuoterV2 on 4/4
    quotes (both directions, $0.001 and $100) on WETH/USDC 0.3%."""
    amount_in_after_fee = (amount_in * (10 ** 6 - fee_bps)) // 10 ** 6
    if zero_for_one:
        # token0 -> token1, price down.
        nxt = Fraction(liquidity * sqrt_price_x96,
                       liquidity + Fraction(amount_in_after_fee * sqrt_price_x96, Q96))
        sqrt_next = -(-nxt.numerator // nxt.denominator)  # ceil
        out = Fraction(liquidity * (sqrt_price_x96 - sqrt_next), Q96)
        return sqrt_next, out.numerator // out.denominator
    # token1 -> token0, price up.
    nxt = Fraction(sqrt_price_x96, 1) + Fraction(amount_in_after_fee * Q96, liquidity)
    sqrt_next = nxt.numerator // nxt.denominator  # floor
    out = Fraction(liquidity * (sqrt_next - sqrt_price_x96) * Q96,
                   sqrt_price_x96 * sqrt_next)
    return sqrt_next, out.numerator // out.denominator


def quoter_quote(token_in, token_out, amount_in, fee_bps, block="latest"):
    """QuoterV2 quoteExactInputSingle via eth_call.

    Returns (amount_out, sqrt_price_x96_after, initialized_ticks_crossed,
    gas_estimate)."""
    sel = _selector("quoteExactInputSingle((address,address,uint256,uint24,uint160))")
    data = sel[2:]
    for addr in (token_in, token_out):
        data += int(addr, 16).to_bytes(32, "big").hex()
    data += amount_in.to_bytes(32, "big").hex()
    data += fee_bps.to_bytes(32, "big").hex()
    data += (0).to_bytes(32, "big").hex()
    res = _eth_call(QUOTER_V2_BASE, "0x" + data, block)
    raw = res[2:]
    return tuple(int(raw[i * 64:(i + 1) * 64], 16) for i in range(4))


def pool_fee(pool_address, block="latest"):
    """Live dynamic fee (pips; 100 pips = 1 bps) from a pool's fee(),
    at a pinned block. Aero fees move block to block (WETH/USDC read
    301, then 343, then 301 again within ~250 blocks on Dec 11, 2026),
    so the fee must be read at the SAME block as the quote."""
    return int(_eth_call(pool_address, _selector("fee()"), block), 16)


def aero_metaquoter_quote(pool_address, token_in, amount_in, block="latest"):
    """Dromos Metaquoter quoteExactInputSingleV3(pool, tokenIn,
    amountIn, sqrtPriceLimitX96) via eth_call. Selector 0x0a674142
    (per GBMRAFLI src/abi.ts). Returns (amount_out,
    sqrt_price_x96_after, initialized_ticks_crossed). NOTE: unlike
    Uniswap/Slipstream QuoterV2 this takes the POOL ADDRESS as its
    first argument — no fee, no tickSpacing. The pool is validated
    through the FactoryRegistry on-chain."""
    sel = _selector("quoteExactInputSingleV3(address,address,uint256,uint160)")
    data = sel[2:]
    data += int(pool_address, 16).to_bytes(32, "big").hex()
    data += int(token_in, 16).to_bytes(32, "big").hex()
    data += amount_in.to_bytes(32, "big").hex()
    data += (0).to_bytes(32, "big").hex()
    res = _eth_call(METAQUOTER, "0x" + data, block)
    raw = res[2:]
    return tuple(int(raw[i * 64:(i + 1) * 64], 16) for i in range(3))


def check_aero_parity(pool, token_in, token_out, amount_in, block="latest"):
    """One Aero parity check: Dromos Metaquoter vs local single-tick
    math, at a pinned block, with the fee read live from the pool at
    that same block. Same in-tick gate as check_parity (tickAfter ==
    tickBefore; the Metaquoter also reports ticksCrossed=1 on tiny
    quotes, the same starting-tick quirk as QuoterV2)."""
    sqrt_p, tick, liquidity = pool_slot0_liquidity(pool["pool"], block)
    zero_for_one = int(TOKENS[token_in]["address"], 16) < int(TOKENS[token_out]["address"], 16)
    fee_pips = pool_fee(pool["pool"], block)
    fee_bps = fee_pips / 100.0
    amount_out_q, sqrt_after, ticks_crossed = aero_metaquoter_quote(
        pool["pool"], TOKENS[token_in]["address"], amount_in, block)
    sqrt_next_local, amount_out_local = local_quote(
        sqrt_p, liquidity, amount_in, fee_pips, zero_for_one)
    tick_after = tick_from_sqrt_price(sqrt_after)
    in_tick = (tick_after == tick)
    diff_wei = amount_out_q - amount_out_local
    if in_tick:
        passed = abs(diff_wei) <= 1
        verdict = "PASS" if passed else "FAIL"
    else:
        passed = None
        verdict = ("MULTI-TICK — single-tick model does not apply; "
                   "asserted in multitick mode for covered pools/sizes")
    return {
        "pool": pool["name"], "pool_address": pool["pool"],
        "quoter": "dromos-metaquoter", "quoter_address": METAQUOTER,
        "factory": METADEX_FACTORY,
        "token_in": token_in, "token_out": token_out,
        "amount_in": amount_in, "fee_pips": fee_pips, "fee_bps": fee_bps,
        "tick_spacing": pool["tick_spacing"],
        "block": block, "tick_before": tick, "tick_after": tick_after,
        "in_tick": in_tick,
        "quoter_ticks_crossed": ticks_crossed,
        "quoter_amount_out": amount_out_q,
        "local_amount_out": amount_out_local,
        "diff_wei": diff_wei,
        "diff_bps": (round(abs(diff_wei) / amount_out_q * 10000, 4)
                     if amount_out_q else None),
        "sqrt_after_matches_local": sqrt_after == sqrt_next_local,
        "passed": passed, "verdict": verdict,
    }


def check_parity(pool, token_in, token_out, amount_in, block="latest"):
    """One parity check: Quoter vs local single-tick math, at a pinned
    block. Returns a result dict; the assertion (<= 1 wei) applies
    only when the quote stays in-tick."""
    sqrt_p, tick, liquidity = pool_slot0_liquidity(pool["pool"], block)
    zero_for_one = int(TOKENS[token_in]["address"], 16) < int(TOKENS[token_out]["address"], 16)
    amount_out_q, sqrt_after, ticks_crossed, gas = quoter_quote(
        TOKENS[token_in]["address"], TOKENS[token_out]["address"],
        amount_in, pool["fee"], block)
    sqrt_next_local, amount_out_local = local_quote(
        sqrt_p, liquidity, amount_in, pool["fee"], zero_for_one)
    tick_after = tick_from_sqrt_price(sqrt_after)
    in_tick = (tick_after == tick)
    diff_wei = amount_out_q - amount_out_local
    if in_tick:
        passed = abs(diff_wei) <= 1
        verdict = "PASS" if passed else "FAIL"
    else:
        passed = None
        verdict = ("MULTI-TICK — single-tick model does not apply; "
                   "asserted in multitick mode for covered pools/sizes")
    return {
        "pool": pool["name"], "pool_address": pool["pool"],
        "token_in": token_in, "token_out": token_out,
        "amount_in": amount_in, "fee_bps": pool["fee"],
        "block": block, "tick_before": tick, "tick_after": tick_after,
        "in_tick": in_tick,
        "quoter_ticks_crossed": ticks_crossed,
        "quoter_amount_out": amount_out_q,
        "local_amount_out": amount_out_local,
        "diff_wei": diff_wei,
        "diff_bps": (round(abs(diff_wei) / amount_out_q * 10000, 4)
                     if amount_out_q else None),
        "sqrt_after_matches_local": sqrt_after == sqrt_next_local,
        "gas_estimate": gas,
        "passed": passed, "verdict": verdict,
    }


def _block_int(block):
    """Normalize a block given as int, hex string, or 'latest' is
    NOT accepted here — multi-tick state and the quoter call must
    pin the SAME block, so 'latest' (which moves between calls)
    is refused rather than silently unpinning the check."""
    if isinstance(block, int):
        return block
    if isinstance(block, str) and block.startswith("0x"):
        return int(block, 16)
    raise ValueError(f"multi-tick parity needs a pinned block, got {block!r}")


def check_multitick_parity(pool, venue, token_in, token_out, amount_in,
                           block, state=None, quoter_fn=None):
    """One multi-tick parity check: full SwapMath
    (swap_math_multitick.simulate_exact_input against pool state
    fetched once at the pinned block) vs the on-chain quoter at
    the same block. Gate is exact at every size, in-tick or
    crossing: 0 wei amountOut diff AND identical
    sqrtPriceX96After. A partial fill is reported via
    partial_fill / amount_remaining; it does not by itself fail
    parity if the quoter returns the same partial result.

    `state` may be injected (one LivePoolState reused across
    sizes/directions, or a SyntheticPoolState in tests);
    `quoter_fn(token_in, token_out, amount_in)` returning
    (amount_out, sqrt_after, ticks_crossed) may be injected in
    tests so no network is touched. RPC failures propagate to
    the caller, which labels them errors — never fabricated."""
    block_int = _block_int(block)
    if token_in not in (pool["token0"], pool["token1"]) or \
            token_out not in (pool["token0"], pool["token1"]) or \
            token_in == token_out:
        raise ValueError(f"{token_in}->{token_out} is not a direction of "
                         f"{pool['name']} ({pool['token0']}/{pool['token1']})")
    zero_for_one = token_in == pool["token0"]
    if state is None:
        state = sm.LivePoolState(pool["pool"], block_int)
    sim = sm.simulate_exact_input(state, amount_in, zero_for_one)
    if quoter_fn is not None:
        amount_out_q, sqrt_after, ticks_crossed = quoter_fn(
            token_in, token_out, amount_in)
    elif venue == "uniswap":
        amount_out_q, sqrt_after, ticks_crossed, _gas = quoter_quote(
            TOKENS[token_in]["address"], TOKENS[token_out]["address"],
            amount_in, pool["fee"], hex(block_int))
    elif venue == "aero":
        amount_out_q, sqrt_after, ticks_crossed = aero_metaquoter_quote(
            pool["pool"], TOKENS[token_in]["address"],
            amount_in, hex(block_int))
    else:
        raise ValueError(f"unknown venue {venue!r}")
    diff_wei = amount_out_q - sim["amount_out"]
    sqrt_match = sqrt_after == sim["sqrt_price_x96_after"]
    passed = diff_wei == 0 and sqrt_match
    verdict = "PASS" if passed else "FAIL"
    if passed and sim["partial_fill"]:
        verdict = "PASS (partial fill — remainder reported)"
    return {
        "pool": pool["name"], "pool_address": pool["pool"],
        "venue": venue,
        "quoter": ("dromos-metaquoter" if venue == "aero" else "quoter-v2"),
        "token_in": token_in, "token_out": token_out,
        "amount_in": amount_in,
        "fee_pips": state.fee_pips, "fee_bps": state.fee_pips / 100.0,
        "tick_spacing": state.tick_spacing,
        "block": block_int,
        "tick_before": state.tick, "tick_after": sim["tick_after"],
        "local_initialized_crossed": len(sim["initialized_ticks_crossed"]),
        "local_crossed_ticks": sim["initialized_ticks_crossed"],
        "quoter_ticks_crossed": ticks_crossed,
        "quoter_amount_out": amount_out_q,
        "local_amount_out": sim["amount_out"],
        "diff_wei": diff_wei,
        "diff_bps": (round(abs(diff_wei) / amount_out_q * 10000, 4)
                     if amount_out_q else None),
        "sqrt_after_matches_local": sqrt_match,
        "sqrt_price_x96_after_local": sim["sqrt_price_x96_after"],
        "sqrt_price_x96_after_quoter": sqrt_after,
        "partial_fill": sim["partial_fill"],
        "amount_remaining": sim["amount_remaining"],
        "amount_in_consumed": sim["amount_in_consumed"],
        "fee_total": sim["fee_total"],
        "steps": sim["steps"],
        "passed": passed, "verdict": verdict,
    }


def _slot0_usd_prices(block):
    """ETH/USD and BTC/USD derived from pool slot0 at the pinned
    block (no external feed), for multi-tick matrix sizing."""
    sqrt_eth, _, _ = pool_slot0_liquidity(UNISWAP_POOLS[1]["pool"], hex(block))
    eth_usd = float(Fraction(sqrt_eth, Q96) ** 2 * 10 ** (18 - 6))
    sqrt_btc, _, _ = pool_slot0_liquidity(UNISWAP_POOLS[2]["pool"], hex(block))
    # cbBTC/USDC: token0=USDC, token1=cbBTC -> cbBTC per USDC; invert.
    btc_per_usdc = Fraction(sqrt_btc, Q96) ** 2 * 10 ** (6 - 8)
    btc_usd = float(1 / btc_per_usdc)
    return eth_usd, btc_usd


def run_multitick_matrix(eth_price=None, btc_price=None):
    """Live multi-tick parity matrix: every MULTITICK_MATRIX pool,
    both directions, every listed USD size, one pinned block,
    pool state fetched once per pool. Every completed check is
    asserted (0 wei + identical sqrtPriceX96After); RPC failures
    are labelled errors, listed, and never counted as passes.
    Writes JSON + MD reports next to the single-tick matrix
    reports. This is its own mode so `unit` stays fast."""
    if not PAPER_ONLY:
        raise RuntimeError("PAPER_ONLY is False.")
    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    block = _block_number()
    if eth_price is None or btc_price is None:
        eth_slot0, btc_slot0 = _slot0_usd_prices(block)
        eth_price = eth_price if eth_price is not None else eth_slot0
        btc_price = btc_price if btc_price is not None else btc_slot0
        price_source = "slot0-derived at pinned block"
    else:
        price_source = "passed in"
    results, errors = [], []
    pool_states = {}
    for pool, venue, sizes in MULTITICK_MATRIX:
        try:
            state = sm.LivePoolState(pool["pool"], block)
        except Exception as e:
            errors.append(f"{pool['name']} state: {type(e).__name__}: {e}")
            continue
        for usd in sizes:
            for token_in, token_out in ((pool["token0"], pool["token1"]),
                                        (pool["token1"], pool["token0"])):
                amount = amount_for_notional(token_in, usd,
                                             eth_price, btc_price)
                try:
                    r = check_multitick_parity(
                        pool, venue, token_in, token_out, amount,
                        block, state=state)
                except Exception as e:
                    errors.append(
                        f"{pool['name']} {token_in}->{token_out} ${usd:,}: "
                        f"{type(e).__name__}: {e}")
                    continue
                r["notional_usd"] = usd
                results.append(r)
        pool_states[pool["name"]] = {
            "pool_address": pool["pool"], "venue": venue,
            "tick": state.tick, "tick_spacing": state.tick_spacing,
            "fee_pips": state.fee_pips, "fee_bps": state.fee_pips / 100.0,
            "liquidity": state.liquidity,
            "state_rpc_calls": state.rpc_calls,
        }
    passed = [r for r in results if r["passed"]]
    failed = [r for r in results if not r["passed"]]
    report = {
        "run_id": f"quoter-parity-multitick-{stamp}",
        "generated_at_utc": now.isoformat(),
        "module": "quoter_parity.py (multitick mode)",
        "paper_only": True,
        "block": block,
        "eth_price_usd": eth_price, "btc_price_usd": btc_price,
        "price_source": price_source,
        "gate": ("exact 0 wei amountOut diff AND identical "
                 "sqrtPriceX96After at every size, in-tick or "
                 "crossing initialized ticks; partial-fill "
                 "remainders reported"),
        "coverage": [
            {"pool": p["name"], "venue": v, "sizes_usd": s}
            for p, v, s in MULTITICK_MATRIX],
        "not_covered": ("NVDAc/USDC Aero (watch-only) and "
                        "cbBTC/WETH Aero are not in MULTITICK_MATRIX"),
        "summary": {
            "checks": len(results), "passed": len(passed),
            "failed": len(failed), "errors": len(errors),
            "max_abs_diff_wei": max((abs(r["diff_wei"]) for r in results),
                                    default=None),
            "max_local_crossed": max(
                (r["local_initialized_crossed"] for r in results),
                default=None),
            "partial_fills": sum(1 for r in results if r["partial_fill"]),
        },
        "pool_states": pool_states,
        "results": results,
        "errors": errors,
        "rpc_failover": rpc_failover_status(),
    }
    os.makedirs(REPORT_DIR, exist_ok=True)
    json_path = os.path.join(REPORT_DIR, f"{stamp}-multitick.json")
    md_path = os.path.join(REPORT_DIR, f"{stamp}-multitick.md")
    with open(json_path, "w") as f:
        json.dump(report, f, indent=2)
    with open(md_path, "w") as f:
        f.write(markdown_multitick_summary(report))
    return report, json_path, md_path


def markdown_multitick_summary(report):
    s = report["summary"]
    lines = [
        f"# Quoter parity — multi-tick — {report['generated_at_utc']}",
        "",
        "> **PAPER ONLY — read-only Quoter calls, no funds, no orders, "
        "no wallet, nothing broadcast.**",
        "",
        f"Block `{report['block']}` — ETH ${report['eth_price_usd']:,.2f}, "
        f"BTC ${report['btc_price_usd']:,.2f} ({report['price_source']}). "
        f"Gate: {report['gate']}.",
        "",
        f"Checks: **{s['checks']}** — passed **{s['passed']}**, "
        f"failed **{s['failed']}**, errors **{s['errors']}**, "
        f"max |diff| **{s['max_abs_diff_wei']} wei**, max initialized "
        f"ticks crossed **{s['max_local_crossed']}**, partial fills "
        f"**{s['partial_fills']}**.",
        "",
        report["not_covered"] + ".",
        "",
        "| Pool | Direction | Notional | Fee (bps) | Diff (wei) | Sqrt match | Crossed (local/quoter) | Partial | Verdict |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in report["results"]:
        lines.append(
            f"| {r['pool']} | {r['token_in']}->{r['token_out']} | "
            f"${r['notional_usd']:,} | {r['fee_bps']} | {r['diff_wei']} | "
            f"{r['sqrt_after_matches_local']} | "
            f"{r['local_initialized_crossed']}/{r['quoter_ticks_crossed']} | "
            f"{r['partial_fill']} | {r['verdict']} |")
    if report["errors"]:
        lines += ["", "## Errors (labelled, not passes)", ""]
        lines += [f"- {e}" for e in report["errors"]]
    lines += ["", "> PAPER ONLY — parity is a test, not a production "
              "dependency.", ""]
    return "\n".join(lines)


def live_prices():
    """ETH/USD and BTC/USD from a live spread_monitor run (CEX medians),
    plus NVDAc/USD from the watch-only Aero DEX price (no CEX leg
    exists for NVDAc). Raises if no price is observed — no invented
    prices."""
    report, _, _ = spread_monitor.run_check(50.0)
    prices = {}
    for r in report["assets"]:
        if r["asset"] in ("ETH", "BTC") and r["cex_median_usd"]:
            prices[r["asset"]] = r["cex_median_usd"]
        if r["asset"] == "NVDAc" and r.get("dex_price_usd"):
            prices["NVDAc"] = r["dex_price_usd"]
    if "ETH" not in prices or "BTC" not in prices:
        raise RuntimeError("no live ETH/BTC price observed — pass --eth-price/--btc-price")
    return prices["ETH"], prices["BTC"], prices.get("NVDAc")


def amount_for_notional(token, notional_usd, eth_price, btc_price, nvdac_price=None):
    """Token base units for a USD notional."""
    if token == "USDC":
        return int(notional_usd * 10 ** 6)
    if token == "WETH":
        return int(notional_usd / eth_price * 10 ** 18)
    if token == "cbBTC":
        return int(notional_usd / btc_price * 10 ** 8)
    if token == "NVDAc":
        if nvdac_price is None:
            raise ValueError("no live NVDAc price observed — pass --nvdac-price")
        return int(notional_usd / nvdac_price * 10 ** 8)
    raise ValueError(f"unknown token {token}")


def run_parity_matrix(eth_price=None, btc_price=None, nvdac_price=None):
    """Full parity matrix: every Uniswap pool and every Aero
    (MetaDEX03) pool, both directions, every size fraction of $10k,
    plus unit fixtures. All reads pinned to one block (block number
    read once, then reused for the slot0 + Quoter calls). Aero fees
    are read live per pool at that block (see check_aero_parity)."""
    if not PAPER_ONLY:
        raise RuntimeError("PAPER_ONLY is False.")
    if eth_price is None or btc_price is None or nvdac_price is None:
        eth_live, btc_live, nvdac_live = live_prices()
        eth_price = eth_price if eth_price is not None else eth_live
        btc_price = btc_price if btc_price is not None else btc_live
        nvdac_price = nvdac_price if nvdac_price is not None else nvdac_live
    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    block = _block_number()
    results = []
    aero_results = []
    aero_fees_live = {}
    errors = []
    for pool in UNISWAP_POOLS:
        for token_in, token_out in ((pool["token0"], pool["token1"]),
                                    (pool["token1"], pool["token0"])):
            # Unit fixture first (the <= 1 wei assertion).
            try:
                results.append(check_parity(
                    pool, token_in, token_out,
                    UNIT_FIXTURES[token_in], block=hex(block)))
            except Exception as e:
                errors.append(f"{pool['name']} {token_in}->{token_out} unit: "
                              f"{type(e).__name__}: {e}")
            for frac in SIZE_FRACTIONS:
                try:
                    results.append(check_parity(
                        pool, token_in, token_out,
                        amount_for_notional(token_in, TARGET_NOTIONAL_USD * frac,
                                            eth_price, btc_price, nvdac_price),
                        block=hex(block)))
                except Exception as e:
                    errors.append(f"{pool['name']} {token_in}->{token_out} "
                                  f"{frac * 100:.2f}%: {type(e).__name__}: {e}")
    for pool in AERO_POOLS:
        try:
            aero_fees_live[pool["name"]] = {
                "fee_pips": pool_fee(pool["pool"], hex(block)),
                "pool_address": pool["pool"],
                "tick_spacing": pool["tick_spacing"],
            }
        except Exception as e:
            errors.append(f"{pool['name']} live fee read: {type(e).__name__}: {e}")
        for token_in, token_out in ((pool["token0"], pool["token1"]),
                                    (pool["token1"], pool["token0"])):
            try:
                aero_results.append(check_aero_parity(
                    pool, token_in, token_out,
                    UNIT_FIXTURES[token_in], block=hex(block)))
            except Exception as e:
                errors.append(f"{pool['name']} {token_in}->{token_out} unit: "
                              f"{type(e).__name__}: {e}")
            for frac in SIZE_FRACTIONS:
                try:
                    aero_results.append(check_aero_parity(
                        pool, token_in, token_out,
                        amount_for_notional(token_in, TARGET_NOTIONAL_USD * frac,
                                            eth_price, btc_price, nvdac_price),
                        block=hex(block)))
                except Exception as e:
                    errors.append(f"{pool['name']} {token_in}->{token_out} "
                                  f"{frac * 100:.2f}%: {type(e).__name__}: {e}")
    asserted = [r for r in results if r["passed"] is not None]
    passed = [r for r in asserted if r["passed"]]
    failed = [r for r in asserted if not r["passed"]]
    multi = [r for r in results if r["passed"] is None]
    aero_asserted = [r for r in aero_results if r["passed"] is not None]
    aero_passed = [r for r in aero_asserted if r["passed"]]
    aero_failed = [r for r in aero_asserted if not r["passed"]]
    aero_multi = [r for r in aero_results if r["passed"] is None]
    report = {
        "run_id": f"quoter-parity-{stamp}",
        "generated_at_utc": now.isoformat(),
        "module": "quoter_parity.py",
        "paper_only": True,
        "block": block,
        "eth_price_usd": eth_price,
        "btc_price_usd": btc_price,
        "nvdac_price_usd": nvdac_price,
        "target_notional_usd": TARGET_NOTIONAL_USD,
        "quoter_v2_base": QUOTER_V2_BASE,
        "gate": ("unit fixtures <= 1 wei; realistic amounts bounded bps "
                 "tolerance when in-tick; this single-tick matrix does "
                 "not assert its multi-tick rows (single-tick model "
                 "does not apply) — covered pools/sizes ARE asserted "
                 "exactly (0 wei + identical sqrtPriceX96After) in "
                 "`multitick` mode, see MULTITICK_MATRIX"),
        "note": ("QuoterV2 / Metaquoter report initializedTicksCrossed=1 "
                 "even when sqrtPriceX96After stays in the same tick; "
                 "the gate uses tickAfter == tickBefore, not "
                 "ticksCrossed == 0."),
        "summary": {
            "checks": len(results),
            "asserted_in_tick": len(asserted),
            "passed": len(passed),
            "failed": len(failed),
            "multi_tick_recorded": len(multi),
            "errors": len(errors),
        },
        "aero": {
            "quoter": "dromos-metaquoter",
            "quoter_address": METAQUOTER,
            "quoter_selector": "0x0a674142",
            "factory": METADEX_FACTORY,
            "factory_registry": DROMOS_FACTORY_REGISTRY,
            "pin": ("Dromos Metaquoter, Basescan-verified, created block "
                    "52881662; dromos-labs/metadex-slipstream-public "
                    "cl-base.json lists it alongside clFactory 0x9CB2...; "
                    "registry isTargetFactoryApproved(0x9CB2...) = true, "
                    "targetFactoriesAt(2) = 0x9CB2..., targetToFactory() = "
                    "0x9CB2... for all four pinned pools. MixedQuoterV3 "
                    "0xCd2A7D98... RULED OUT: its constructor holds only "
                    "the three legacy factories."),
            "live_fees_at_block": {
                name: {"fee_pips": v["fee_pips"], "fee_bps": v["fee_pips"] / 100.0,
                       "pool_address": v["pool_address"],
                       "tick_spacing": v["tick_spacing"]}
                for name, v in aero_fees_live.items()
            },
            "fee_model_note": ("Aero fees are dynamic and read live per "
                "quote at the pinned block. The paper engine keeps "
                "modelling the volatile 8.3 bps case as its stress case; "
                "tonight's calm live fees do NOT replace it as a default."),
            "summary": {
                "checks": len(aero_results),
                "asserted_in_tick": len(aero_asserted),
                "passed": len(aero_passed),
                "failed": len(aero_failed),
                "multi_tick_recorded": len(aero_multi),
            },
        },
        "results": results,
        "aero_results": aero_results,
        "errors": errors,
        "rpc_failover": rpc_failover_status(),
    }
    os.makedirs(REPORT_DIR, exist_ok=True)
    json_path = os.path.join(REPORT_DIR, f"{stamp}.json")
    md_path = os.path.join(REPORT_DIR, f"{stamp}.md")
    with open(json_path, "w") as f:
        json.dump(report, f, indent=2)
    with open(md_path, "w") as f:
        f.write(markdown_summary(report))
    return report, json_path, md_path


def markdown_summary(report):
    lines = [
        f"# Quoter parity — {report['generated_at_utc']}",
        "",
        "> **PAPER ONLY — read-only Quoter calls, no funds, no orders, "
        "no wallet, nothing broadcast.**",
        "",
        f"Block `{report['block']}` — ETH ${report['eth_price_usd']}, "
        f"BTC ${report['btc_price_usd']}, NVDAc "
        f"${report.get('nvdac_price_usd')}, target notional "
        f"${report['target_notional_usd']:,.0f}. QuoterV2 "
        f"`{report['quoter_v2_base']}`, Dromos Metaquoter "
        f"`{report['aero']['quoter_address']}`.",
        "",
        f"Uniswap checks: **{report['summary']['checks']}** — asserted "
        f"in-tick **{report['summary']['asserted_in_tick']}**, passed "
        f"**{report['summary']['passed']}**, failed "
        f"**{report['summary']['failed']}**, multi-tick (single-tick "
        f"model n/a; asserted in multitick mode for covered pools/sizes) "
        f"**{report['summary']['multi_tick_recorded']}**.",
        "",
        f"Errors (both venues, all RPC flakes, listed below): "
        f"**{report['summary']['errors']}**.",
        "",
        f"Aero (Metaquoter) checks: **{report['aero']['summary']['checks']}** "
        f"— asserted in-tick "
        f"**{report['aero']['summary']['asserted_in_tick']}**, passed "
        f"**{report['aero']['summary']['passed']}**, failed "
        f"**{report['aero']['summary']['failed']}**, multi-tick (single-tick "
        f"model n/a; asserted in multitick mode for covered pools/sizes) "
        f"**{report['aero']['summary']['multi_tick_recorded']}**.",
        "",
        "| Pool | Direction | Amount in | Quoter out | Local out | Diff (wei) | Tick | Verdict |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in report["results"]:
        lines.append(
            f"| {r['pool']} | {r['token_in']}->{r['token_out']} | "
            f"{r['amount_in']:,} | {r['quoter_amount_out']:,} | "
            f"{r['local_amount_out']:,} | {r['diff_wei']} | "
            f"{r['tick_before']}->{r['tick_after']} | {r['verdict']} |"
        )
    lines += [
        "",
        "## Aero — Dromos Metaquoter (pinned Dec 11, 2026)",
        "",
        f"Quoter `{report['aero']['quoter_address']}` "
        f"(selector `{report['aero']['quoter_selector']}`), factory "
        f"`{report['aero']['factory']}`, registry "
        f"`{report['aero']['factory_registry']}`. {report['aero']['pin']}",
        "",
        "Live fees at the pinned block (pips; 100 pips = 1 bps), read "
        "from each pool's `fee()` at the same block as its quotes:",
        "",
        "| Pool | Fee (pips) | Fee (bps) | tickSpacing |",
        "|---|---|---|---|",
    ]
    for name, v in report["aero"]["live_fees_at_block"].items():
        lines.append(
            f"| {name} | {v['fee_pips']} | {v['fee_bps']} | {v['tick_spacing']} |"
        )
    lines += [
        "",
        report["aero"]["fee_model_note"],
        "",
        "| Pool | Direction | Amount in | Fee (bps) | Metaquoter out | Local out | Diff (wei) | Tick | Verdict |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in report["aero_results"]:
        lines.append(
            f"| {r['pool']} | {r['token_in']}->{r['token_out']} | "
            f"{r['amount_in']:,} | {r['fee_bps']} | {r['quoter_amount_out']:,} | "
            f"{r['local_amount_out']:,} | {r['diff_wei']} | "
            f"{r['tick_before']}->{r['tick_after']} | {r['verdict']} |"
        )
    if report["errors"]:
        lines += ["", "## Errors", ""]
        for e in report["errors"]:
            lines.append(f"- {e}")
    lines += [
        "",
        "> PAPER ONLY — read-only Quoter calls. Parity is a test, not a "
        "production dependency.",
        "",
    ]
    return "\n".join(lines)


def main(argv):
    if len(argv) < 2:
        print("usage: quoter_parity.py matrix [--eth-price USD] [--btc-price USD] "
              "[--nvdac-price USD] | multitick [--eth-price USD] "
              "[--btc-price USD] | unit | quote --pool ADDR --token-in SYM "
              "--token-out SYM --amount N --fee F | aero-quote --pool ADDR "
              "--token-in SYM --amount N",
              file=sys.stderr)
        sys.exit(2)
    cmd = argv[1]
    if cmd == "matrix":
        eth_price = btc_price = nvdac_price = None
        if "--eth-price" in argv:
            eth_price = float(argv[argv.index("--eth-price") + 1])
        if "--btc-price" in argv:
            btc_price = float(argv[argv.index("--btc-price") + 1])
        if "--nvdac-price" in argv:
            nvdac_price = float(argv[argv.index("--nvdac-price") + 1])
        report, json_path, md_path = run_parity_matrix(eth_price, btc_price, nvdac_price)
        s = report["summary"]
        a = report["aero"]["summary"]
        print(f"block {report['block']}: Uniswap {s['checks']} checks, "
              f"{s['passed']}/{s['asserted_in_tick']} in-tick passed, "
              f"{s['failed']} failed, {s['multi_tick_recorded']} multi-tick; "
              f"Aero {a['checks']} checks, {a['passed']}/{a['asserted_in_tick']} "
              f"in-tick passed, {a['failed']} failed, "
              f"{a['multi_tick_recorded']} multi-tick; "
              f"{s['errors']} errors")
        for r in report["results"] + report["aero_results"]:
            if r["verdict"] != "PASS":
                print(f"  {r['pool']} {r['token_in']}->{r['token_out']} "
                      f"amt {r['amount_in']:,}: diff {r['diff_wei']} wei, "
                      f"tick {r['tick_before']}->{r['tick_after']}: {r['verdict']}")
        print(f"report: {json_path}")
        print(f"summary: {md_path}")
    elif cmd == "multitick":
        eth_price = btc_price = None
        if "--eth-price" in argv:
            eth_price = float(argv[argv.index("--eth-price") + 1])
        if "--btc-price" in argv:
            btc_price = float(argv[argv.index("--btc-price") + 1])
        report, json_path, md_path = run_multitick_matrix(eth_price, btc_price)
        s = report["summary"]
        print(f"block {report['block']}: multi-tick {s['passed']}/{s['checks']} "
              f"passed (0 wei + sqrt exact), {s['failed']} failed, "
              f"{s['errors']} errors, max crossed {s['max_local_crossed']}, "
              f"partial fills {s['partial_fills']}")
        for r in report["results"]:
            if not r["passed"] or r["partial_fill"]:
                print(f"  {r['pool']} {r['token_in']}->{r['token_out']} "
                      f"${r['notional_usd']:,}: diff {r['diff_wei']} wei, "
                      f"sqrt match {r['sqrt_after_matches_local']}, "
                      f"crossed {r['local_initialized_crossed']}, "
                      f"partial {r['partial_fill']} "
                      f"(remaining {r['amount_remaining']}): {r['verdict']}")
        for e in report["errors"]:
            print(f"  ERROR {e}")
        print(f"report: {json_path}")
        print(f"summary: {md_path}")
        if s["failed"] or s["errors"]:
            sys.exit(1)
    elif cmd == "unit":
        block = _block_number()
        n_pass = n_tot = 0
        for pool in UNISWAP_POOLS:
            for token_in, token_out in ((pool["token0"], pool["token1"]),
                                        (pool["token1"], pool["token0"])):
                r = check_parity(pool, token_in, token_out,
                                 UNIT_FIXTURES[token_in], block=hex(block))
                n_tot += 1
                n_pass += 1 if r["passed"] else 0
                print(f"{r['pool']} {token_in}->{token_out}: diff {r['diff_wei']} wei, "
                      f"sqrt match {r['sqrt_after_matches_local']}: {r['verdict']}")
        a_pass = a_tot = 0
        for pool in AERO_POOLS:
            for token_in, token_out in ((pool["token0"], pool["token1"]),
                                        (pool["token1"], pool["token0"])):
                r = check_aero_parity(pool, token_in, token_out,
                                      UNIT_FIXTURES[token_in], block=hex(block))
                a_tot += 1
                a_pass += 1 if r["passed"] else 0
                print(f"{r['pool']} {token_in}->{token_out}: diff {r['diff_wei']} wei, "
                      f"fee {r['fee_bps']} bps, "
                      f"sqrt match {r['sqrt_after_matches_local']}: {r['verdict']}")
        n_tot += a_tot
        n_pass += a_pass
        print(f"unit fixtures: {n_pass}/{n_tot} passed (<= 1 wei, in-tick) "
              f"— Uniswap {n_pass - a_pass}/{n_tot - a_tot}, Aero {a_pass}/{a_tot}")
    elif cmd == "quote":
        pool_addr = argv[argv.index("--pool") + 1]
        token_in = argv[argv.index("--token-in") + 1]
        token_out = argv[argv.index("--token-out") + 1]
        amount = int(argv[argv.index("--amount") + 1])
        fee = int(argv[argv.index("--fee") + 1])
        pool = {"name": pool_addr, "pool": pool_addr, "fee": fee}
        r = check_parity(pool, token_in, token_out, amount)
        print(json.dumps(r, indent=2))
    else:
        print(f"unknown command: {cmd}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main(sys.argv)
