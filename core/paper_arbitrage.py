#!/usr/bin/env python3
"""Verithread paper arbitrage engine for Base — observe, then simulate.

A redesign of the Warden / Base Program flash-loan system, rebuilt on
Verithread's infrastructure (GitHub + Supabase + this sandbox).
Observation and simulation ONLY.

What this module is:
- The spread monitor (spread_monitor.py) observes live CEX-vs-Base-DEX
  spreads with no keys. This module takes an observed spread and
  simulates a full flash-loan round trip against it: borrow, swap the
  DEX leg, price the CEX leg, repay + fee, minus gas — and prints the
  net in USD and bps, with every input and intermediate shown.
- Every simulation is appended to a paper ledger (ledger.jsonl). A
  simulated loss is recorded exactly like a simulated win.

What this module is NOT, by design:
- PAPER_ONLY = True, hard. There is no execution path in this file at
  all: no wallet, no key, no signing, no transaction-sending code, no
  broadcast, no DRY_RUN flag to flip. Flipping PAPER_ONLY to False is
  NOT supported and changes nothing — live execution requires a
  separate, explicitly authorized module and Taylor's go-ahead.
- No stubs: every number is either read live (fee, gas, prices) or an
  explicit, labeled assumption. Nothing is fabricated.

Corrected math (verified live 2026-12-01, this sandbox):
- Aave flash-loan fee: read on-chain at runtime from the Aave V3 Pool
  on Base (0xA238Dd80C259a72e81d7e4664a9801593F98d1c5, confirmed against
  the aave-address-book). FLASHLOAN_PREMIUM_TOTAL() returned 5, and
  PercentageMath divides by 1e4, so the fee is 0.05% (5 bps). This
  settles the Warden's 0.09% (TypeScript) vs 0.05% (contracts)
  discrepancy in favour of the contracts: the TypeScript value is wrong.
  If the chain read fails, the module falls back to the CONSERVATIVE
  (higher) 0.09% and flags it in every report — it never silently
  assumes the cheaper fee.
- Poll-window math (the M0 v0.6 break, documented): M0 v0.6 proposes
  "600 blocks, ~20 min at 2s". That was true before Base's Denim
  upgrade. Denim cut block time to 200ms, so 600 blocks is now ~2
  minutes, not ~20 — the v0.6 text is internally inconsistent. The fix:
  a ~20-minute window is 6,000 blocks at 0.2s; a 600-block window is
  ~2 minutes. This module reads live block timestamps and computes the
  window from them instead of trusting a constant.
- Gas: read live from the public Base RPC (eth_gasPrice), no key.
- Cost model split (Dec 11, 2026, per Claude): simulate() takes a route,
  "atomic" (DEX-DEX flash-loan round trip) or "cex-dex" (non-atomic,
  CEX leg priced, never executed). The Aave premium belongs ONLY in
  the atomic model; the CEX taker fee belongs ONLY in the CEX-DEX
  model. The old single model charged Aave + one DEX fee + one CEX
  fee on every simulation, which is neither route. paper_run() reports
  both routes for every observed spread.

CLI:
    python3 paper_arbitrage.py simulate [--size USD] [--threshold BPS] [--min-profit USD]
    python3 paper_arbitrage.py ledger
"""
import json
import os
import statistics
import sys
import urllib.request
import urllib.error
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import spread_monitor
import risk_assessment

# ---------------------------------------------------------------------------
# Hard paper-only switch. Flipping this does NOT enable live execution:
# there is no execution code in this module to enable. Live execution
# requires a separate, explicitly authorized module and Taylor's go-ahead.
PAPER_ONLY = True

BASE_RPC_URL = "https://mainnet.base.org"  # public endpoint, no key
# RPC failover (Dec 11, 2026): the public endpoint dropped the
# Aave-fee read twice tonight (RemoteDisconnected -> 9 bps fallback).
# The failover RPCs are console-verified (Chainstack / Alchemy / dRPC,
# Dec 11) but their keyed URLs are NOT recorded anywhere — Taylor
# enters secrets himself. Until he provides a keyed URL via one of
# these env vars, that endpoint is "not configured" and is skipped,
# never guessed. HOSTS ONLY below; no keyed URL is written in this
# file. Error messages name the endpoint, never the URL (it may
# contain a key).
RPC_FAILOVER = [
    {"name": "chainstack", "host": "base-mainnet.core.chainstack.com",
     "env": "VERITHREAD_CHAINSTACK_RPC_URL"},
    {"name": "alchemy", "host": "base-mainnet.g.alchemy.com",
     "env": "VERITHREAD_ALCHEMY_RPC_URL"},
    {"name": "drpc", "host": "lb.drpc.live",
     "env": "VERITHREAD_DRPC_RPC_URL"},
]

def rpc_endpoints():
    """Ordered RPC endpoints: public first, then each configured
    failover (env var set). Returns [(name, url)] with the URL from
    the environment at runtime only — never stored in this file."""
    eps = [("public (mainnet.base.org)", BASE_RPC_URL)]
    for f in RPC_FAILOVER:
        url = os.environ.get(f["env"])
        if url:
            eps.append((f["name"], url))
    return eps

def rpc_failover_status():
    """Host-only failover status for reports (no URLs, no keys)."""
    return [{"name": f["name"], "host": f["host"],
             "env": f["env"],
             "configured": bool(os.environ.get(f["env"]))}
            for f in RPC_FAILOVER]

AAVE_POOL_BASE = "0xA238Dd80C259a72e81d7e4664a9801593F98d1c5"  # Aave V3 Pool, Base
# FLASHLOAN_PREMIUM_TOTAL() selector (0x074b2e43), computed with the
# Keccak-256 below and validated against the empty-string test vector.
FLASHLOAN_PREMIUM_TOTAL_SELECTOR = "0x074b2e43"
PERCENTAGE_FACTOR = 10000  # Aave PercentageMath: premium = amount * value / 1e4

# Fallbacks, used ONLY when a live read fails, and always flagged.
# The fee fallback is the CONSERVATIVE (higher) 0.09% — the wrong
# TypeScript value is the safe one to assume when the chain is silent.
FALLBACK_AAVE_FEE_BPS = 9.0
FALLBACK_GAS_PRICE_GWEI = 0.01
FALLBACK_BLOCK_TIME_S = 0.2

# Per-leg fees (Dec 11, 2026): the flat 5 bps DEX fee below is now only
# a FALLBACK. simulate() takes leg1/leg2 fees, resolved in paper_run()
# from the per-pool fees spread_monitor.py already records. Aero legs
# are dynamic/unknown — model the volatile case (8.3 bps, REPORTED).
# ETH execution pool: WETH/USDC 0.05% (0xd0b53d9277642d899df5c87a3966
# a349a798f224, $4.3M Dec 11, address pinned in spread_monitor's
# UNISWAP_POOL_FEE_BPS) at 5 bps fixed tier, vs the 0.3% price-
# reference pool at 30 bps. Price-reference pool != execution pool:
# the spread is measured on the deepest pool; a leg would execute on
# the cheapest usable pool — Quoter parity per pool settles which.
ETH_EXECUTION_POOL_FEE_BPS = 5.0
ETH_EXECUTION_POOL_ADDRESS = "0xd0b53d9277642d899df5c87a3966a349a798f224"
ETH_EXECUTION_POOL_NOTE = ("WETH/USDC Uniswap V3 0.05%, $4.3M Dec 11 — "
                           "fee 5 bps fixed tier; address pinned in "
                           "spread_monitor.UNISWAP_POOL_FEE_BPS. Price "
                           "reference remains the 0.3% pool ($71.4M).")

DEFAULT_SIZE_USD = 10000.0
DEFAULT_THRESHOLD_BPS = 50.0
# Paper-test min-profit threshold, lowered Dec 11, 2026 per Taylor:
# $10 -> $2, paper only, to see the pipeline fire to the next stage.
# Live contract VerithreadArb.sol default remains $10 (10e6 USDC).
# $2 is BELOW a viable edge per Muse/Grok/Gemini/Copilot/Claude
# (dynamic threshold, priority + revert costs) — firing at $2 is a
# pipeline test, not evidence of a real edge.
DEFAULT_MIN_PROFIT_USD = 2.0
LIVE_MIN_PROFIT_USD = 10.0
DEFAULT_DEX_POOL_FEE_BPS = 5.0    # Uniswap V3 WETH/USDC 0.05% tier, per swap
DEFAULT_CEX_TAKER_FEE_BPS = 10.0  # assumption: ~0.10% taker; varies by venue/tier
DEFAULT_SLIPPAGE_BPS = 10.0       # assumption, not measured (Warden used 0.1%/hop)
DEFAULT_GAS_UNITS = 500000        # assumption: flash loan + 2 swaps, ~300-600k

# Schema v2 (Dec 12, 2026, fee-band + exact two-leg batch): additive
# report/ledger fields (excess_gap_bps, sanity_by_route, exact_two_leg
# primary net, proxy/old-floor diagnostics). v1 rows lack them; read
# with .get(). Atomic decision basis changes: exact two-leg primary
# (see exact_two_leg_sizing), proxy + 10 bps floor diagnostic only.
SCHEMA_VERSION = 2
EXACT_TWO_LEG_BUFFER_BPS = 2.0  # labelled buffer replacing 10 bps floor, atomic exact only
TOKEN_DECIMALS = {"USDC": 6, "WETH": 18, "cbBTC": 8, "NVDAc": 8}
REPORT_DIR = os.path.expanduser("~/workspace/verithread-core/paper-arbitrage/reports")
LEDGER_PATH = os.path.expanduser("~/workspace/verithread-core/paper-arbitrage/ledger.jsonl")
TIMEOUT = 20
USER_AGENT = "Verithread-paper-arbitrage/1.0 (paper only, no key)"


# --- minimal Keccak-256 (Ethereum variant), to compute the selector -------
_RC = [
    0x0000000000000001, 0x0000000000008082, 0x800000000000808A,
    0x8000000080008000, 0x000000000000808B, 0x0000000080000001,
    0x8000000080008081, 0x8000000000008009, 0x000000000000008A,
    0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
    0x000000008000808B, 0x800000000000008B, 0x8000000000008089,
    0x8000000000008003, 0x8000000000008002, 0x8000000000000080,
    0x000000000000800A, 0x800000008000000A, 0x8000000080008081,
    0x8000000000008080, 0x0000000080000001, 0x8000000080008008,
]
_R = [
    [0, 36, 3, 41, 18],
    [1, 44, 10, 45, 2],
    [62, 6, 43, 15, 61],
    [28, 55, 25, 21, 56],
    [27, 20, 39, 8, 14],
]
_MASK = (1 << 64) - 1


def _rol(x, n):
    return ((x << n) | (x >> (64 - n))) & _MASK if n else x


def _keccak_f(state):
    for rnd in range(24):
        c = [state[x] ^ state[x + 5] ^ state[x + 10] ^ state[x + 15] ^ state[x + 20]
             for x in range(5)]
        d = [c[(x - 1) % 5] ^ _rol(c[(x + 1) % 5], 1) for x in range(5)]
        for x in range(5):
            for y in range(5):
                state[x + 5 * y] ^= d[x]
        b = [0] * 25
        for x in range(5):
            for y in range(5):
                b[y + 5 * ((2 * x + 3 * y) % 5)] = _rol(state[x + 5 * y], _R[x][y])
        for x in range(5):
            for y in range(5):
                state[x + 5 * y] = b[x + 5 * y] ^ ((~b[(x + 1) % 5 + 5 * y]) & b[(x + 2) % 5 + 5 * y])
        state[0] ^= _RC[rnd]
    return state


def keccak256(data: bytes) -> bytes:
    state = [0] * 25
    rate = 136
    padded = bytearray(data)
    padded.append(0x01)
    while len(padded) % rate != rate - 1:
        padded.append(0x00)
    padded.append(0x80)
    for off in range(0, len(padded), rate):
        block = padded[off:off + rate]
        for i in range(rate // 8):
            state[i] ^= int.from_bytes(block[i * 8:(i + 1) * 8], "little")
        state = _keccak_f(state)
    return b"".join(state[i].to_bytes(8, "little") for i in range(4))


# ---------------------------------------------------------------------------
# Live chain reads (public RPC, no key, read-only)
# ---------------------------------------------------------------------------
def _rpc(method, params, url=None):
    body = json.dumps({"jsonrpc": "2.0", "id": 1,
                       "method": method, "params": params}).encode()
    req = urllib.request.Request(url or BASE_RPC_URL, data=body,
                                 headers={"Content-Type": "application/json",
                                          "User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        out = json.load(resp)
    if "error" in out:
        raise RuntimeError(f"RPC {method} error: {out['error']}")
    return out["result"]


def _rpc_with_failover(method, params):
    """Try the public endpoint, then each configured failover, in
    order. Returns (result, endpoint_name). Raises the last error if
    every endpoint fails. Endpoint names only are ever reported —
    never a URL (a failover URL may contain a key)."""
    last_error = None
    for name, url in rpc_endpoints():
        try:
            return _rpc(method, params, url=url), name
        except Exception as e:
            last_error = f"{name}: {type(e).__name__}: {e}"
    raise RuntimeError(last_error or "no RPC endpoint available")


def read_aave_fee_bps():
    """Read FLASHLOAN_PREMIUM_TOTAL() from the Aave V3 Pool on Base.

    Returns (fee_bps, raw_value, source, rpc_name). On failure on
    EVERY endpoint, returns the conservative fallback (9 bps) with
    source='fallback' — flagged everywhere it is used, and the
    report says so in plain language (CHAIN READ vs FALLBACK).
    """
    try:
        # Self-check: the selector must match the computed one.
        sel = "0x" + keccak256(b"FLASHLOAN_PREMIUM_TOTAL()").hex()[:8]
        if sel != FLASHLOAN_PREMIUM_TOTAL_SELECTOR:
            raise RuntimeError(f"selector self-check failed: {sel}")
        result, rpc_name = _rpc_with_failover(
            "eth_call", [{"to": AAVE_POOL_BASE,
                          "data": FLASHLOAN_PREMIUM_TOTAL_SELECTOR},
                         "latest"])
        raw = int(result, 16)
        # Aave PercentageMath: premium = amount * raw / 10000, so the
        # premium in basis points is exactly raw (raw=5 -> 5 bps = 0.05%).
        fee_bps = float(raw)
        return fee_bps, raw, "chain", rpc_name
    except Exception as e:
        return (FALLBACK_AAVE_FEE_BPS, None,
                f"fallback ({type(e).__name__}: {e})", "none — all endpoints failed")


def read_gas_price_gwei():
    """Live L2 gas price in gwei, or the fallback (flagged)."""
    try:
        result, rpc_name = _rpc_with_failover("eth_gasPrice", [])
        return int(result, 16) / 1e9, "chain", rpc_name
    except Exception as e:
        return FALLBACK_GAS_PRICE_GWEI, f"fallback ({type(e).__name__})", "none — all endpoints failed"


def read_block_time_s():
    """Measure Base block time from live block timestamps.

    Returns (seconds_per_block, latest_block, source, rpc_name).
    Falls back to the Denim 0.2s constant, flagged, if the read fails.
    """
    try:
        latest_hex, rpc_name = _rpc_with_failover("eth_blockNumber", [])
        latest = int(latest_hex, 16)
    except Exception as e:
        return (FALLBACK_BLOCK_TIME_S, None,
                f"fallback ({type(e).__name__})", "none — all endpoints failed")
    # The latest block number is independently useful: it pins the
    # live Aero fee() reads. A failed timestamp-span read (the public
    # endpoint intermittently truncates eth_getBlockByNumber) must
    # not discard a successfully read block number and silently
    # disable the live-fee route. Retry the span reads, and if they
    # still fail, keep `latest` with the flagged fallback block time.
    span = 10
    last_error = None
    for _attempt in range(3):
        try:
            block_now, _ = _rpc_with_failover(
                "eth_getBlockByNumber", [hex(latest), False])
            block_then, _ = _rpc_with_failover(
                "eth_getBlockByNumber", [hex(latest - span), False])
            t_now = int(block_now["timestamp"], 16)
            t_then = int(block_then["timestamp"], 16)
            return (t_now - t_then) / span, latest, "chain", rpc_name
        except Exception as e:
            last_error = e
    return (FALLBACK_BLOCK_TIME_S, latest,
            f"fallback block time ({type(last_error).__name__}: "
            f"{last_error}); latest block is a chain read",
            rpc_name)


def poll_window_math(blocks, block_time_s=None):
    """Correct poll-window math. The M0 v0.6 break, fixed here:

    M0 v0.6 proposes '600 blocks, ~20 min at 2s'. That was true before
    Base's Denim upgrade. Denim cut block time to ~0.2s, so 600 blocks
    is now ~2 minutes and a ~20-minute window is 6,000 blocks. The
    v0.6 text is internally inconsistent post-Denim; this function
    computes the window from the live block time instead of trusting
    the stale constant.
    """
    if block_time_s is None:
        block_time_s, _, _ = read_block_time_s()
    return {
        "blocks": blocks,
        "block_time_s": round(block_time_s, 3),
        "window_seconds": round(blocks * block_time_s, 1),
        "window_minutes": round(blocks * block_time_s / 60, 2),
        "blocks_for_20min": round(20 * 60 / block_time_s),
    }


# ---------------------------------------------------------------------------
# Per-leg fees (Dec 11, 2026)
# ---------------------------------------------------------------------------
def resolve_leg_fees(asset_report):
    """Resolve the two DEX leg fees for an asset from the per-pool fees
    spread_monitor.py already records.

    leg1 = primary DEX leg (the price-reference pool), leg2 = second
    venue (Aero for ETH/BTC). A None fee means the pool's fee is
    unknown: Aero Slipstream is dynamic, so the volatile case
    (8.3 bps, REPORTED) is modelled and flagged, never silently 5 bps.
    A pool with no recorded fee and no venue is assumed at the flat
    5 bps default and flagged UNVERIFIED. If there is no second venue
    recorded, the atomic second leg is assumed at the leg1 fee and
    flagged — an assumption, not a measurement.

    Returns (leg1_fee_bps, leg2_fee_bps, leg1_source, leg2_source).
    """
    def _fee(fee_bps, dex_id, leg_name):
        if fee_bps is not None:
            return float(fee_bps), f"{leg_name} pool fee recorded live"
        if (dex_id or "").lower() == "aero":
            return (float(spread_monitor.AERO_FEE_VOLATILE_BPS),
                    f"{leg_name} Aero dynamic Smart Fee unknown live — "
                    f"volatile case {spread_monitor.AERO_FEE_VOLATILE_BPS} bps "
                    "modelled (REPORTED)")
        return (DEFAULT_DEX_POOL_FEE_BPS,
                f"{leg_name} fee unknown — assumed {DEFAULT_DEX_POOL_FEE_BPS} bps, UNVERIFIED")

    leg1, leg1_source = _fee(asset_report.get("dex_fee_bps"),
                             asset_report.get("dex_id"), "leg1 (primary)")
    if asset_report.get("dex_secondary_price_usd") is not None or \
            asset_report.get("dex_secondary_fee_bps") is not None:
        leg2, leg2_source = _fee(asset_report.get("dex_secondary_fee_bps"),
                                 asset_report.get("dex_secondary_dex_id"),
                                 "leg2 (second venue)")
    else:
        leg2, leg2_source = (leg1, "no second venue recorded — second leg "
                             "assumed same fee as leg1, UNVERIFIED")
    return leg1, leg2, leg1_source, leg2_source


def execution_pool_alternative(asset, primary_fee_bps):
    """The execution-pool alternative for an asset, or None.

    Price-reference pool != execution pool. ETH is measured on the
    0.3% WETH/USDC pool (30 bps) but a leg could execute on the 0.05%
    pool (5 bps, $4.3M, address pinned). The alternative is reported
    alongside the reference-pool sim, never instead of it — which
    pool a leg actually uses is settled by Quoter parity (M1), not
    by assuming the cheap pool. Returns (fee_bps, note) or None."""
    if asset == "ETH" and primary_fee_bps is not None \
            and primary_fee_bps > ETH_EXECUTION_POOL_FEE_BPS:
        return ETH_EXECUTION_POOL_FEE_BPS, ETH_EXECUTION_POOL_NOTE
    return None


# ---------------------------------------------------------------------------
# Live Aero fees (Dec 11, 2026): the Dromos Metaquoter is pinned and
# Aero quoter parity passes, so the paper sim now reads each Aero
# pool's live dynamic fee from the pool's fee() instead of modelling
# every Aero leg at the flat 8.3 bps volatile case. The volatile case
# is KEPT as the stress case and reported alongside — the live-fee
# route never silently replaces it as the default.
#
# Circular-import note: quoter_parity.py imports this module
# (keccak256, _rpc_with_failover), so the import below is lazy,
# inside read_live_aero_fees() / aero_pool_addresses(), not at
# module top.
# ---------------------------------------------------------------------------
def aero_pool_addresses():
    """Every Aero pool address the watchlist uses (primary or
    secondary leg), with the asset and leg it serves.

    Returns {address_lower: {"asset": ..., "leg": "leg1"|"leg2",
    "name": ..., "pool_address": ...}} — names from
    quoter_parity.AERO_POOLS where the pool is pinned there, else
    "unpinned Aero pool". Pool addresses come from the watchlist
    config (spread_monitor.WATCHLIST), never from a DexScreener
    response — a pinned pool that disappears is a failure, not a
    silent swap to another pool."""
    from quoter_parity import AERO_POOLS
    names = {p["pool"].lower(): p["name"] for p in AERO_POOLS}
    out = {}
    for asset_cfg in spread_monitor.WATCHLIST:
        for leg, spec_key in (("leg1", "dex"), ("leg2", "dex_secondary")):
            spec = asset_cfg.get(spec_key)
            if not spec or (spec.get("dex_id") or "").lower() != "aero":
                continue
            addr = (spec.get("pair_address") or "").lower()
            if not addr:
                continue
            out[addr] = {"asset": asset_cfg["asset"], "leg": leg,
                         "name": names.get(addr, "unpinned Aero pool"),
                         "pool_address": spec["pair_address"]}
    return out


def read_live_aero_fees(block):
    """Read the live dynamic fee from every Aero pool the watchlist
    uses, at one pinned block.

    Returns {"fees": {address_lower: {...}}, "block": block,
    "rpc": ...}. Each fee entry has fee_pips / fee_bps (100 pips =
    1 bps), status "chain" or "fallback", and the error when it
    failed. A failed read NEVER silently becomes 5 bps or 8.3 bps
    as if it were a chain read — the caller models the volatile
    case and labels it FALLBACK. The block number is recorded on
    every entry, live or failed.
    """
    from quoter_parity import pool_fee
    pools = aero_pool_addresses()
    configured = [f for f in rpc_failover_status() if f["configured"]]
    if configured:
        rpc_label = ("public (mainnet.base.org) first, then configured "
                     "failover — the successful endpoint is not surfaced "
                     "by quoter_parity._eth_call, so the exact endpoint "
                     "of a successful read is not recorded")
    else:
        rpc_label = "public (mainnet.base.org) — no failover configured"
    fees = {}
    for addr, info in pools.items():
        try:
            pips = pool_fee(info["pool_address"], hex(block))
            fees[addr] = {
                "pool_address": info["pool_address"],
                "pool_name": info["name"],
                "asset": info["asset"],
                "leg": info["leg"],
                "fee_pips": int(pips),
                "fee_bps": round(int(pips) / 100.0, 2),
                "block": block,
                "status": "chain",
                "rpc": rpc_label,
                "error": None,
            }
        except Exception as e:
            fees[addr] = {
                "pool_address": info["pool_address"],
                "pool_name": info["name"],
                "asset": info["asset"],
                "leg": info["leg"],
                "fee_pips": None,
                "fee_bps": None,
                "block": block,
                "status": "fallback",
                "rpc": rpc_label,
                "error": f"{type(e).__name__}: {e}",
            }
    return {"fees": fees, "block": block, "rpc": rpc_label}


def resolve_leg_fees_live(asset_report, live_fees):
    """Resolve the two DEX leg fees for an asset, preferring a live
    fee() read for Aero legs.

    Starts from resolve_leg_fees() (the 8.3 bps volatile stress case
    for Aero legs), then overrides each Aero leg with its live read
    from live_fees (keyed by lowercase pool address, as returned by
    read_live_aero_fees()). A failed live read keeps the volatile
    case and says so in the source — FALLBACK, never a silent chain
    read. A pool with no live read attempted keeps the volatile case
    and says so. Non-Aero legs are unchanged (their fees are fixed
    tiers recorded by the monitor).

    Returns (leg1_fee_bps, leg2_fee_bps, leg1_source, leg2_source).
    """
    leg1, leg2, leg1_src, leg2_src = resolve_leg_fees(asset_report)
    cfg = next((a for a in spread_monitor.WATCHLIST
                if a["asset"] == asset_report["asset"]), None)
    if cfg is None:
        return leg1, leg2, leg1_src, leg2_src
    fees = (live_fees or {}).get("fees", {})
    # leg2 is only a real second venue when the monitor recorded one;
    # otherwise resolve_leg_fees() assumed leg2 == leg1, and this
    # override must not invent a second leg from the config alone.
    has_second_venue = (asset_report.get("dex_secondary_price_usd") is not None
                        or asset_report.get("dex_secondary_fee_bps") is not None)
    for leg, spec_key in (("leg1", "dex"), ("leg2", "dex_secondary")):
        if leg == "leg2" and not has_second_venue:
            continue
        spec = cfg.get(spec_key)
        if not spec or (spec.get("dex_id") or "").lower() != "aero":
            continue
        addr = (spec.get("pair_address") or "").lower()
        entry = fees.get(addr)
        if entry is None:
            # No live read attempted for this pool: keep the
            # resolve_leg_fees() value (the volatile case for Aero)
            # and say so — the fee is not a chain read.
            note = (f"{leg} Aero pool {spec.get('pair_address')} — no live "
                    "fee read attempted; volatile case "
                    f"{spread_monitor.AERO_FEE_VOLATILE_BPS} bps modelled (REPORTED)")
            if leg == "leg1":
                leg1_src = note
            else:
                leg2_src = note
            continue
        if entry["status"] == "chain":
            fee = entry["fee_bps"]
            note = (f"{leg} Aero fee LIVE: {entry['fee_pips']} pips = "
                    f"{entry['fee_bps']} bps, fee() read at block "
                    f"{entry['block']} via {entry['rpc']}")
        else:
            fee = float(spread_monitor.AERO_FEE_VOLATILE_BPS)
            note = (f"{leg} Aero LIVE fee() read FAILED at block "
                    f"{entry['block']} ({entry['error']}) — volatile case "
                    f"{spread_monitor.AERO_FEE_VOLATILE_BPS} bps modelled, "
                    "FALLBACK, NOT a chain read")
        if leg == "leg1":
            leg1, leg1_src = fee, note
        else:
            leg2, leg2_src = fee, note
    return leg1, leg2, leg1_src, leg2_src


# ---------------------------------------------------------------------------
# Simulation
# ---------------------------------------------------------------------------
def simulate(spread_bps, size_usd, aave_fee_bps, gas_price_gwei,
             eth_price_usd, dex_pool_fee_bps=DEFAULT_DEX_POOL_FEE_BPS,
             cex_taker_fee_bps=DEFAULT_CEX_TAKER_FEE_BPS,
             slippage_bps=DEFAULT_SLIPPAGE_BPS,
             gas_units=DEFAULT_GAS_UNITS, asset="ETH",
             min_profit_usd=DEFAULT_MIN_PROFIT_USD,
             route="atomic",
             leg1_fee_bps=None, leg2_fee_bps=None, leg_fee_sources=None):
    """Simulate one round trip against an observed spread, for one route.

    Routes (split Dec 11, 2026, per Claude — a flash loan cannot fund
    a CEX leg, so the Aave premium belongs only in the atomic model):
    - "atomic": DEX-DEX flash-loan round trip. Borrow from Aave, swap
      two DEX legs, repay. Costs: Aave premium + TWO DEX pool fees +
      slippage + gas. No CEX taker fee. No CEX leg is involved.
    - "cex-dex": non-atomic. Buy on DEX, sell on CEX (or vice versa).
      Costs: ONE DEX pool fee + CEX taker fee + slippage + gas.
      No Aave premium — there is no flash loan to repay, and the CEX
      leg needs real inventory, which is NOT modelled here (nor are
      transfer/withdrawal, custody, or stale-price risk).

    The spread is signed (DEX vs CEX median); either direction pays
    the same route costs in this model. The CEX leg is PRICED, never
    executed — there is no CEX account here.

    Per-leg fees (Dec 11, 2026): when leg1_fee_bps / leg2_fee_bps are
    given, the atomic route pays leg1 + leg2 and the cex-dex route
    pays leg1 only. dex_pool_fee_bps is then only the fallback used
    when a leg fee is missing. When no leg fees are given, both legs
    use dex_pool_fee_bps (the old flat-fee behaviour, flagged in the
    sources). A 30 bps leg is NEVER silently charged at 5 bps.

    Every intermediate is returned. A losing trade says so plainly.
    """
    if route not in ("atomic", "cex-dex"):
        raise ValueError(f"unknown route: {route!r} (expected 'atomic' or 'cex-dex')")
    if leg1_fee_bps is None:
        leg1_fee_bps = dex_pool_fee_bps
    if leg2_fee_bps is None:
        leg2_fee_bps = dex_pool_fee_bps
    if leg_fee_sources is None:
        leg_fee_sources = ("flat assumption: both legs at "
                           f"{dex_pool_fee_bps} bps (no per-pool fee given)")
    gross_usd = size_usd * spread_bps / 10000.0
    if route == "atomic":
        aave_fee_applied_bps = aave_fee_bps
        dex_legs = 2
        dex_fee_total_bps = leg1_fee_bps + leg2_fee_bps
        cex_taker_applied_bps = 0.0
        unmodelled = ("priority fee / revert cost not modelled; gas here is "
                      "base fee only. No CEX leg involved.")
    else:
        aave_fee_applied_bps = 0.0
        dex_legs = 1
        dex_fee_total_bps = leg1_fee_bps
        cex_taker_applied_bps = cex_taker_fee_bps
        unmodelled = ("CEX inventory, transfer/withdrawal, custody and "
                      "stale-price risk NOT modelled. No flash loan.")
    aave_fee_usd = size_usd * aave_fee_applied_bps / 10000.0
    dex_fee_usd = size_usd * dex_fee_total_bps / 10000.0
    cex_fee_usd = size_usd * cex_taker_applied_bps / 10000.0
    slippage_usd = size_usd * slippage_bps / 10000.0
    gas_eth = gas_units * gas_price_gwei * 1e-9
    gas_usd = gas_eth * eth_price_usd
    total_cost_usd = aave_fee_usd + dex_fee_usd + cex_fee_usd + slippage_usd + gas_usd
    net_usd = gross_usd - total_cost_usd
    net_bps = net_usd / size_usd * 10000.0 if size_usd else 0.0
    # Break-even spread: the spread at which net is exactly zero.
    breakeven_bps = (aave_fee_applied_bps + dex_fee_total_bps
                     + cex_taker_applied_bps + slippage_bps
                     + gas_usd / size_usd * 10000.0)
    # Fee band (Dec 12, 2026): excess = |gap| - fee_A - fee_B, logged
    # for every route. Atomic: leg1 + leg2 venue fees. CEX-DEX:
    # leg1 DEX fee + CEX taker fee (labelled; taker is an assumption).
    if route == "atomic":
        _fb = spread_monitor.fee_band(
            spread_bps, leg1_fee_bps, leg2_fee_bps,
            "leg1 (primary venue) fee", "leg2 (second venue) fee")
    else:
        _fb = spread_monitor.fee_band(
            spread_bps, leg1_fee_bps, cex_taker_applied_bps,
            "leg1 (DEX venue) fee",
            "CEX taker fee (assumption, not measured)")
    return {
        "asset": asset,
        "route": route,
        "size_usd": size_usd,
        "spread_bps_observed": spread_bps,
        "gross_gain_usd": round(gross_usd, 4),
        "aave_fee_bps": aave_fee_bps,
        "aave_fee_applied_bps": aave_fee_applied_bps,
        "aave_fee_usd": round(aave_fee_usd, 4),
        "dex_pool_fee_bps": leg1_fee_bps,
        "leg1_fee_bps": leg1_fee_bps,
        "leg2_fee_bps": leg2_fee_bps,
        "dex_fee_total_bps": dex_fee_total_bps,
        "leg_fee_sources": leg_fee_sources,
        "dex_legs": dex_legs,
        "dex_pool_fee_usd": round(dex_fee_usd, 4),
        "cex_taker_fee_bps": cex_taker_fee_bps,
        "cex_taker_fee_applied_bps": cex_taker_applied_bps,
        "cex_taker_fee_usd": round(cex_fee_usd, 4),
        "slippage_bps": slippage_bps,
        "slippage_usd": round(slippage_usd, 4),
        "gas_units": gas_units,
        "gas_price_gwei": gas_price_gwei,
        "gas_eth": round(gas_eth, 6),
        "eth_price_usd": eth_price_usd,
        "gas_usd": round(gas_usd, 4),
        "total_cost_usd": round(total_cost_usd, 4),
        "net_usd": round(net_usd, 4),
        "net_bps": round(net_bps, 2),
        "breakeven_spread_bps": round(breakeven_bps, 2),
        "fee_band": _fb,
        "excess_gap_bps": _fb["excess_gap_bps"],
        "excess_gap_status": _fb["excess_status"],
        "unmodelled": unmodelled,
        "profitable": net_usd > 0,
        "min_profit_usd": min_profit_usd,
        "fires_to_next_stage": net_usd >= min_profit_usd,
        "meets_live_min_profit": net_usd >= LIVE_MIN_PROFIT_USD,
        "verdict": ("PAPER PROFIT (simulated only)" if net_usd > 0
                    else "PAPER LOSS — fees and gas ate the spread"),
    }


def simulate_both(spread_bps, size_usd, aave_fee_bps, gas_price_gwei,
                  eth_price_usd, **kwargs):
    """Run simulate() for both routes on the same spread/size.

    Returns {"atomic": <sim dict>, "cex-dex": <sim dict>}. The two
    routes share the observed spread but have different cost stacks
    (see simulate()); reporting both is the point of the split.
    """
    return {
        "atomic": simulate(spread_bps, size_usd, aave_fee_bps, gas_price_gwei,
                           eth_price_usd, route="atomic", **kwargs),
        "cex-dex": simulate(spread_bps, size_usd, aave_fee_bps, gas_price_gwei,
                            eth_price_usd, route="cex-dex", **kwargs),
    }


# ---------------------------------------------------------------------------
# Sizing: per-pool depth cap + grid search (paper only, Dec 11, 2026)
# ---------------------------------------------------------------------------
SIZING_GRID_USD = [100.0, 250.0, 500.0, 1000.0, 2500.0, 5000.0, 10000.0]
MAX_IMPACT_FRACTION_OF_SPREAD = 1.0 / 3.0  # Claude: impact <= 1/3 gross spread
MAX_DEPTH_FRACTION = 0.01  # size <= ~1% of shallower pool's in-range depth


def estimate_impact_bps(size_usd, liquidity_usd):
    """Coarse price-impact proxy in bps, paper only.

    Constant-product proxy: impact ~ size / (reserve + size), with the
    pool's USD reserve approximated as liquidity_usd / 2. Total
    liquidity is NOT active in-range depth (Copilot/Claude), so this
    UNDERSTATES V3 impact — real impact must come from the Quoter /
    simulator at the proposed size (M1). Returns None when liquidity
    is unknown, so the caller treats impact as unmeasurable, not zero.
    """
    if liquidity_usd is None or liquidity_usd <= 0 or size_usd <= 0:
        return None
    return round(10000.0 * size_usd / (liquidity_usd / 2.0 + size_usd), 2)


def optimal_size_usd(spread_bps, liquidity_usd, route, aave_fee_bps,
                     gas_price_gwei, eth_price_usd, asset="ETH",
                     min_profit_usd=DEFAULT_MIN_PROFIT_USD, **sim_kwargs):
    """Grid-search the size that maximizes simulated net, under caps.

    - Candidates: $100-$10,000 grid.
    - Cap 1: size <= 1% of the pool's liquidity (proxy for in-range
      depth; see estimate_impact_bps caveat). Thin pools cap in the
      hundreds of dollars — or to zero if even $100 breaks the cap.
      The liquidity passed in is the OBSERVED DEX leg's liquidity;
      the second leg's depth is not measured, so this cap is a lower
      bound on the real constraint, not the full check.
    - Cap 2: modelled impact <= 1/3 of the gross spread.
    - Effective slippage for a candidate = max(flat 10 bps assumption,
      modelled impact). The flat 10 bps is an execution-noise floor;
      impact above it is additional, not double-counted below it.
    - A candidate that breaks a cap is recorded with its reason and
      never chosen. If no candidate passes, optimal size is 0 (skip).
    Returns a dict with the grid, the best candidate, and cap reasons.
    """
    spread_abs = abs(spread_bps)
    grid = []
    best = None
    for size in SIZING_GRID_USD:
        impact = estimate_impact_bps(size, liquidity_usd)
        reasons = []
        if liquidity_usd is None:
            # Depth unknown is not depth zero — but it is unverifiable,
            # so no size passes the cap. Sizing blind is how thin-pool
            # losses happen; the honest answer is SKIP, not $10k.
            reasons.append("liquidity unknown, cannot verify 1% depth cap")
        elif size > MAX_DEPTH_FRACTION * liquidity_usd:
            reasons.append(
                f"size ${size:,.0f} > 1% of liquidity ${liquidity_usd:,.0f}")
        if impact is not None and impact > MAX_IMPACT_FRACTION_OF_SPREAD * spread_abs:
            reasons.append(
                f"impact {impact} bps > 1/3 of spread {spread_abs} bps")
        eff_slippage = (max(DEFAULT_SLIPPAGE_BPS, impact)
                        if impact is not None else DEFAULT_SLIPPAGE_BPS)
        sim = simulate(spread_abs, size, aave_fee_bps, gas_price_gwei,
                       eth_price_usd, asset=asset,
                       min_profit_usd=min_profit_usd, route=route,
                       slippage_bps=eff_slippage, **sim_kwargs)
        row = {"size_usd": size, "impact_bps": impact,
               "effective_slippage_bps": eff_slippage,
               "net_usd": sim["net_usd"], "net_bps": sim["net_bps"],
               "breakeven_spread_bps": sim["breakeven_spread_bps"],
               "passes_caps": not reasons, "cap_reasons": reasons}
        grid.append(row)
        if not reasons and (best is None or row["net_usd"] > best["net_usd"]):
            best = row
    if best is None:
        all_reasons = sorted({r for g in grid for r in g["cap_reasons"]})
        return {"asset": asset, "route": route, "spread_bps": spread_bps,
                "decision_basis": ("proxy_diagnostic" if route == "atomic"
                                   else "proxy_primary_cex_dex"),
                "liquidity_usd": liquidity_usd, "grid": grid,
                "optimal_size_usd": 0.0, "optimal_net_usd": None,
                "optimal_impact_bps": None,
                "recommendation": "SKIP — no size passes the depth/impact caps",
                "size_cap_reason": "; ".join(all_reasons) or "no passing size"}
    if best["net_usd"] >= min_profit_usd:
        rec = (f"paper size candidate ${best['size_usd']:,.0f} "
               f"(net ${best['net_usd']}, meets ${min_profit_usd} paper min-profit)")
    else:
        rec = (f"best size ${best['size_usd']:,.0f} nets ${best['net_usd']} "
               f"(< ${min_profit_usd} paper min-profit) — do not fire")
    return {"asset": asset, "route": route, "spread_bps": spread_bps,
            "decision_basis": ("proxy_diagnostic" if route == "atomic"
                               else "proxy_primary_cex_dex"),
            "liquidity_usd": liquidity_usd, "grid": grid,
            "optimal_size_usd": best["size_usd"],
            "optimal_net_usd": best["net_usd"],
            "optimal_impact_bps": best["impact_bps"],
            "recommendation": rec, "size_cap_reason": ""}


# ---------------------------------------------------------------------------
# Exact-impact sizing (M1-full integration, Dec 11, 2026 evening)
#
# DECISION IMPACT — UPDATED Dec 12, 2026 (replay-first batch, per
# Claude/Gemini/Grok/Copilot stopping-point reviews): the exact
# TWO-LEG round trip (exact_two_leg_sizing below: leg1 exact output
# feeds leg2 exact multi-tick SwapMath, both pools at one pinned
# block, Aero fee live at that block) is now the PRIMARY atomic
# decision basis, with exact impact + 2 bps labelled buffer
# replacing the 10 bps floor on that route. The constant-product
# proxy, the one-leg exact sizing here, and the old 10 bps floor
# are diagnostics. CEX-DEX is labelling only (exact DEX math cannot
# see CEX drift/inventory). Without same-block exact state the
# atomic route cannot would_fire — disagreement alone is signal,
# but unverified signal does not fire.
# ---------------------------------------------------------------------------
def exact_pool_for_asset(asset):
    """The primary (leg1) pool dict for an asset, from the watchlist
    pinned pair address matched against quoter_parity's pinned
    pools. Returns (pool_dict, venue) or (None, None). Addresses
    come from config, never from a feed response."""
    from quoter_parity import UNISWAP_POOLS, AERO_POOLS
    cfg = next((a for a in spread_monitor.WATCHLIST
                if a["asset"] == asset), None)
    if cfg is None:
        return None, None
    addr = ((cfg.get("dex") or {}).get("pair_address") or "").lower()
    for venue, pools in (("uniswap", UNISWAP_POOLS), ("aero", AERO_POOLS)):
        for p in pools:
            if p["pool"].lower() == addr:
                return p, venue
    return None, None


def exact_pools_for_asset(asset):
    """Both pinned pools for an asset: {"leg1": (pool, venue),
    "leg2": (pool, venue)} matched by watchlist pair address against
    quoter_parity pinned pools; a leg is (None, None) when its pool
    is not pinned there (e.g. NVDAc/WETH Uniswap secondary — fee tier
    known, 30 bps, but observation-only and not in the quoter set)."""
    from quoter_parity import UNISWAP_POOLS, AERO_POOLS
    cfg = next((a for a in spread_monitor.WATCHLIST
                if a["asset"] == asset), None)
    out = {"leg1": (None, None), "leg2": (None, None)}
    if cfg is None:
        return out
    for leg, key in (("leg1", "dex"), ("leg2", "dex_secondary")):
        addr = ((cfg.get(key) or {}).get("pair_address") or "").lower()
        for venue, pools in (("uniswap", UNISWAP_POOLS),
                             ("aero", AERO_POOLS)):
            for pool in pools:
                if pool["pool"].lower() == addr:
                    out[leg] = (pool, venue)
    return out


def fetch_exact_pool_states(block):
    """Fetch LivePoolState for BOTH legs' pools per simulated asset
    at the run's pinned block (Dec 12, 2026: leg2 added for exact
    two-leg; leg1 keys unchanged for backward compatibility).
    Returns {asset: {...}} with leg1 status/state plus leg2_* keys
    and two_leg_status "chain" only when both states are chain reads
    at the same pinned block — that is the same-block verification
    the atomic sanity route requires. A failed fetch is labelled,
    never fabricated, and never blocks the proxy diagnostic."""
    import swap_math_multitick as sm
    out = {}
    for cfg in spread_monitor.WATCHLIST:
        if cfg.get("watch_only") or cfg.get("dex_dex_only"):
            continue
        asset = cfg["asset"]
        legs = exact_pools_for_asset(asset)
        entry = {"block": block}
        for leg in ("leg1", "leg2"):
            pool, venue = legs[leg]
            prefix = "" if leg == "leg1" else "leg2_"
            if pool is None:
                entry[prefix + "status"] = "error"
                entry[prefix + "pool"] = None
                entry[prefix + "venue"] = None
                entry[prefix + "state"] = None
                entry[prefix + "error"] = (
                    f"{leg} pool not in pinned quoter pools")
                continue
            try:
                state = sm.LivePoolState(pool["pool"], block)
                entry[prefix + "status"] = "chain"
                entry[prefix + "pool"] = pool
                entry[prefix + "venue"] = venue
                entry[prefix + "state"] = state
                entry[prefix + "error"] = None
            except Exception as e:
                entry[prefix + "status"] = "error"
                entry[prefix + "pool"] = pool
                entry[prefix + "venue"] = venue
                entry[prefix + "state"] = None
                entry[prefix + "error"] = f"{type(e).__name__}: {e}"
        entry["two_leg_status"] = (
            "chain" if entry.get("status") == "chain"
            and entry.get("leg2_status") == "chain" else "error")
        entry["same_block_verified"] = entry["two_leg_status"] == "chain"
        out[asset] = entry
    return out


def _exact_amount_in_raw(token, size_usd, asset_price_usd, eth_price_usd):
    """Raw base units for a USD size of `token` (USDC 6 dec,
    WETH 18, cbBTC/NVDAc 8). Prices are observed, never invented;
    a missing price raises so the caller labels it unavailable."""
    if token == "USDC":
        return int(size_usd * 10 ** 6)
    if token == "WETH":
        price = asset_price_usd or eth_price_usd
        if not price:
            raise ValueError("no ETH price observed for exact sizing")
        return int(size_usd / price * 10 ** 18)
    if token in ("cbBTC", "NVDAc"):
        if not asset_price_usd:
            raise ValueError(f"no {token} price observed for exact sizing")
        return int(size_usd / asset_price_usd * 10 ** 8)
    raise ValueError(f"unknown token {token} for exact sizing")


def _raw_to_usd(token, raw, asset_price_usd, eth_price_usd):
    if token == "USDC":
        return raw / 10 ** 6
    if token == "WETH":
        return raw / 10 ** 18 * (asset_price_usd or eth_price_usd or 0.0)
    return raw / 10 ** 8 * (asset_price_usd or 0.0)


def exact_impact_bps(state, sim):
    """Price impact of an exact simulation, in bps, EXCLUDING the
    pool fee: actual amount_out vs the spot-price amount_out for
    the fee-adjusted input actually consumed. Excluding the fee
    matters — simulate() already charges the leg fees, so an
    impact figure that included the fee would double-count it
    when used as slippage. Partial fills are measured on the
    filled portion only; the remainder is reported separately."""
    from fractions import Fraction
    effective_in = sim["amount_in_consumed"] - sim["fee_total"]
    if effective_in <= 0 or sim["amount_out"] <= 0:
        return None
    spot_raw = Fraction(state.sqrt_price_x96, 2 ** 96) ** 2  # token1/token0
    if sim["zero_for_one"]:
        expected_out = effective_in * spot_raw
    else:
        expected_out = effective_in / spot_raw
    if expected_out <= 0:
        return None
    return round(float((1 - Fraction(sim["amount_out"], 1) / expected_out)
                       * 10000), 4)


def exact_impact_sizing(spread_bps, liquidity_usd, route, aave_fee_bps,
                        gas_price_gwei, eth_price_usd, asset="ETH",
                        pool=None, venue=None, state=None,
                        state_status="unavailable", state_error=None,
                        block=None, asset_price_usd=None,
                        min_profit_usd=DEFAULT_MIN_PROFIT_USD, **sim_kwargs):
    """Grid-search size using exact multi-tick simulation of the
    primary pool at each candidate size, reported ALONGSIDE the
    proxy sizing (see decision-impact note above — this function
    changes no decision). Direction follows the observed spread
    sign: DEX cheaper (spread < 0) buys the asset with USDC;
    DEX dearer sells the asset for USDC. Same caps as the proxy
    (size <= 1% liquidity, impact <= 1/3 gross spread) plus:
    a partial fill never passes — its remainder is reported.
    Effective slippage: atomic exact route = exact impact +
    2 bps labelled buffer (Dec 12, 2026; the old max(10 bps floor,
    impact) is kept per-row as old_floor diagnostic). CEX-DEX keeps
    max(10 bps floor, impact) — labelling only, the floor there
    stands in for CEX drift/inventory risk exact DEX math cannot
    see. One-leg exact is diagnostic; atomic primary is the exact
    two-leg round trip (exact_two_leg_sizing)."""
    import swap_math_multitick as sm
    base = {
        "asset": asset, "route": route, "spread_bps": spread_bps,
        "liquidity_usd": liquidity_usd,
        "pool": pool["name"] if pool else None,
        "pool_address": pool["pool"] if pool else None,
        "venue": venue, "block": block,
        "state_status": state_status, "state_error": state_error,
        "decision_impact": ("one-leg exact diagnostic; atomic primary "
                            "is exact two-leg (exact_two_leg_sizing), "
                            "proxy + old 10 bps floor are diagnostics; "
                            "CEX-DEX labelling only"),
    }
    if state is None or pool is None:
        return {**base, "grid": [], "exact_optimal_size_usd": 0.0,
                "exact_optimal_net_usd": None,
                "exact_optimal_impact_bps": None,
                "recommendation": ("EXACT-IMPACT UNAVAILABLE — no pool "
                                   "state; atomic cannot fire, proxy diagnostic only"),
                "size_cap_reason": state_error or "no pool state fetched"}
    asset_token = next((t for t in (pool["token0"], pool["token1"])
                        if t != "USDC"), None)
    if asset_token is None or "USDC" not in (pool["token0"], pool["token1"]):
        return {**base, "grid": [], "exact_optimal_size_usd": 0.0,
                "exact_optimal_net_usd": None,
                "exact_optimal_impact_bps": None,
                "recommendation": ("EXACT-IMPACT UNAVAILABLE — primary pool "
                                   "is not a USDC pair; proxy unchanged"),
                "size_cap_reason": "non-USDC primary pool"}
    if spread_bps < 0:
        token_in, token_out = "USDC", asset_token
        direction = "buy asset on DEX (DEX cheaper than CEX)"
    else:
        token_in, token_out = asset_token, "USDC"
        direction = "sell asset on DEX (DEX dearer than CEX)"
    zero_for_one = token_in == pool["token0"]
    base.update({"token_in": token_in, "token_out": token_out,
                 "zero_for_one": zero_for_one, "direction": direction,
                 "fee_pips": state.fee_pips,
                 "fee_bps": state.fee_pips / 100.0,
                 "tick_before": state.tick,
                 "tick_spacing": state.tick_spacing})
    spread_abs = abs(spread_bps)
    grid, best = [], None
    for size in SIZING_GRID_USD:
        amount_in = _exact_amount_in_raw(token_in, size, asset_price_usd,
                                         eth_price_usd)
        sim = sm.simulate_exact_input(state, amount_in, zero_for_one)
        impact = exact_impact_bps(state, sim)
        reasons = []
        if liquidity_usd is None:
            reasons.append("liquidity unknown, cannot verify 1% depth cap")
        elif size > MAX_DEPTH_FRACTION * liquidity_usd:
            reasons.append(
                f"size ${size:,.0f} > 1% of liquidity ${liquidity_usd:,.0f}")
        if impact is None:
            reasons.append("exact impact unmeasurable (no filled output)")
        elif impact > MAX_IMPACT_FRACTION_OF_SPREAD * spread_abs:
            reasons.append(
                f"exact impact {impact} bps > 1/3 of spread {spread_abs} bps")
        if sim["partial_fill"]:
            reasons.append(
                f"partial fill: {sim['amount_remaining']} raw units "
                f"(~${_raw_to_usd(token_in, sim['amount_remaining'], asset_price_usd, eth_price_usd):,.2f}) "
                "unfilled at pool price limit / exhausted liquidity")
        if route == "atomic":
            eff_slippage = ((impact + EXACT_TWO_LEG_BUFFER_BPS)
                            if impact is not None
                            else DEFAULT_SLIPPAGE_BPS)
        else:
            eff_slippage = (max(DEFAULT_SLIPPAGE_BPS, impact)
                            if impact is not None
                            else DEFAULT_SLIPPAGE_BPS)
        old_floor_slippage = (max(DEFAULT_SLIPPAGE_BPS, impact)
                              if impact is not None
                              else DEFAULT_SLIPPAGE_BPS)
        net_sim = simulate(spread_abs, size, aave_fee_bps, gas_price_gwei,
                           eth_price_usd, asset=asset,
                           min_profit_usd=min_profit_usd, route=route,
                           slippage_bps=eff_slippage, **sim_kwargs)
        row = {"size_usd": size, "amount_in_raw": amount_in,
               "amount_out_raw": sim["amount_out"],
               "exact_impact_bps": impact,
               "proxy_impact_bps": estimate_impact_bps(size, liquidity_usd),
               "effective_slippage_bps": eff_slippage,
               "slippage_basis": ("exact_impact_plus_2bps_buffer"
                                  if route == "atomic" else
                                  "old_10bps_floor_cex_dex_labelling_only"),
               "old_floor_slippage_bps": old_floor_slippage,
               "old_floor_net_usd": round(
                   net_sim["net_usd"]
                   - size * (old_floor_slippage - eff_slippage) / 10000.0, 4),
               "net_usd": net_sim["net_usd"], "net_bps": net_sim["net_bps"],
               "breakeven_spread_bps": net_sim["breakeven_spread_bps"],
               "partial_fill": sim["partial_fill"],
               "amount_remaining_raw": sim["amount_remaining"],
               "amount_remaining_usd": round(
                   _raw_to_usd(token_in, sim["amount_remaining"],
                               asset_price_usd, eth_price_usd), 4),
               "initialized_ticks_crossed": len(
                   sim["initialized_ticks_crossed"]),
               "tick_after": sim["tick_after"], "steps": sim["steps"],
               "passes_caps": not reasons, "cap_reasons": reasons}
        grid.append(row)
        if not reasons and (best is None or row["net_usd"] > best["net_usd"]):
            best = row
    if best is None:
        all_reasons = sorted({r for g in grid for r in g["cap_reasons"]})
        return {**base, "grid": grid, "exact_optimal_size_usd": 0.0,
                "exact_optimal_net_usd": None,
                "exact_optimal_impact_bps": None,
                "recommendation": ("EXACT-IMPACT SKIP — no size passes "
                                   "depth/exact-impact/partial-fill caps "
                                   "(proxy diagnostic only)"),
                "size_cap_reason": "; ".join(all_reasons) or "no passing size"}
    if best["net_usd"] >= min_profit_usd:
        rec = (f"EXACT-IMPACT size candidate ${best['size_usd']:,.0f} "
               f"(net ${best['net_usd']}, exact impact "
               f"{best['exact_impact_bps']} bps; reported alongside, "
               "proxy diagnostic only)")
    else:
        rec = (f"EXACT-IMPACT best size ${best['size_usd']:,.0f} nets "
               f"${best['net_usd']} (< ${min_profit_usd} paper min-profit) "
               "— do not fire (proxy diagnostic only)")
    return {**base, "grid": grid,
            "exact_optimal_size_usd": best["size_usd"],
            "exact_optimal_net_usd": best["net_usd"],
            "exact_optimal_impact_bps": best["exact_impact_bps"],
            "exact_optimal_partial_fill": best["partial_fill"],
            "recommendation": rec, "size_cap_reason": ""}


# ---------------------------------------------------------------------------
# Route sanity + venue fees + exact two-leg (Dec 12, 2026)
# ---------------------------------------------------------------------------
def route_sanity(asset_report, exact_entry=None, leg1_fee_bps=None,
                 leg2_fee_bps=None):
    """Route-specific sanity verdicts for one asset report.

    CEX-DEX: legacy gate unchanged (>15 bps needs an agreeing second
    DEX; thin/stale/CEX-dispersion protections kept). Atomic:
    cross-venue disagreement is signal, never rejected for
    disagreement alone; >15 bps requires same-block verification —
    both pools' exact state chain-read at one pinned block
    (exact_entry from fetch_exact_pool_states) — before would_fire.
    Thin-pool protection kept on atomic too. Works on v1 asset
    reports (no sanity_by_route) by recomputing from raw fields.
    Returns {"atomic": {...}, "cex-dex": {...}} each with status,
    reason, same_block_verified, requires_same_block_verification,
    fee_band, excess_gap_bps, eligible_to_fire (status not rejected
    and no pending verification). Observation-only assets get
    status "observation_only" on both routes.
    """
    if asset_report.get("watch_only") or asset_report.get("dex_dex_only"):
        band = spread_monitor.fee_band(
            asset_report.get("dex_dex_spread_bps"),
            leg1_fee_bps if leg1_fee_bps is not None
            else asset_report.get("dex_fee_bps"),
            leg2_fee_bps if leg2_fee_bps is not None
            else asset_report.get("dex_secondary_fee_bps"),
            "primary venue fee", "second venue fee")
        obs = {"status": "observation_only",
               "reason": "observation only — never simulated, never fires",
               "same_block_verified": False,
               "requires_same_block_verification": False,
               "fee_band": band,
               "excess_gap_bps": band["excess_gap_bps"],
               "eligible_to_fire": False}
        return {"atomic": dict(obs), "cex-dex": dict(obs)}
    entry = exact_entry or {}
    verified = bool(entry.get("same_block_verified")
                    or entry.get("two_leg_status") == "chain")
    dex_price = asset_report.get("dex_price_usd")
    dex_price_2 = asset_report.get("dex_secondary_price_usd")
    if dex_price_2 is None:
        dex_price_2 = asset_report.get("dex_price_2_usd")
    common = dict(
        cex_median=asset_report.get("cex_median_usd"),
        cex_dispersion_bps=asset_report.get("cex_max_min_spread_bps"),
        fetch_span_s=asset_report.get("fetch_span_s"),
        liquidity_usd=asset_report.get("dex_liquidity_usd"))
    a_status, a_reason, a_det = spread_monitor.validate_spread_route(
        "atomic", dex_price, dex_price_2,
        secondary_liquidity_usd=asset_report.get(
            "dex_secondary_liquidity_usd"),
        same_block_verified=verified,
        dex_dex_gap_bps=asset_report.get("dex_dex_spread_bps"),
        fee_a_bps=(leg1_fee_bps if leg1_fee_bps is not None
                   else asset_report.get("dex_fee_bps")),
        fee_b_bps=(leg2_fee_bps if leg2_fee_bps is not None
                   else asset_report.get("dex_secondary_fee_bps")),
        **common)
    c_status, c_reason, c_det = spread_monitor.validate_spread_route(
        "cex-dex", dex_price, dex_price_2,
        fee_a_bps=(leg1_fee_bps if leg1_fee_bps is not None
                   else asset_report.get("dex_fee_bps")),
        fee_b_bps=DEFAULT_CEX_TAKER_FEE_BPS, **common)
    # Missing DEX-vs-CEX spread: CEX-DEX has nothing to validate.
    if asset_report.get("dex_vs_cex_spread_bps") is None \
            and c_status != "rejected":
        c_status, c_reason = "rejected", "missing DEX or CEX price"
    out = {}
    for route, status, reason, det in (
            ("atomic", a_status, a_reason, a_det),
            ("cex-dex", c_status, c_reason, c_det)):
        out[route] = {
            "status": status, "reason": reason,
            "same_block_verified": bool(det.get("same_block_verified")),
            "requires_same_block_verification": bool(
                det.get("requires_same_block_verification")),
            "fee_band": det.get("fee_band"),
            "excess_gap_bps": (det.get("fee_band") or {}).get(
                "excess_gap_bps"),
            "eligible_to_fire": (
                status != "rejected"
                and not det.get("requires_same_block_verification")),
        }
    return out


def venue_fees(asset_report, live_aero=None):
    """Both venues' fees for any asset incl. observation-only
    (NVDAc/BTCETH), on stress and live bases, with sources.

    Stress: recorded fixed tier, else Aero volatile 8.3 bps modelled.
    Live: Aero leg at its live fee() read when present, else None
    labelled unknown (never dressed as a chain read); fixed tiers
    as recorded. Returns {"stress": {...}, "live": {...}} with
    leg1/leg2 bps + sources + dex_dex fee band / excess per basis.
    These are venue fees for observation/logging; for tradable
    assets the simulated leg fees remain resolve_leg_fees[_live]."""
    cfg = next((a for a in spread_monitor.WATCHLIST
                if a["asset"] == asset_report.get("asset")), None)
    fees = (live_aero or {}).get("fees", {})
    out = {}
    for basis in ("stress", "live"):
        legs = {}
        for leg, spec_key, fee_key in (
                ("leg1", "dex", "dex_fee_bps"),
                ("leg2", "dex_secondary", "dex_secondary_fee_bps")):
            spec = (cfg or {}).get(spec_key) or {}
            dex_id = (spec.get("dex_id")
                      or asset_report.get(
                          "dex_id" if leg == "leg1"
                          else "dex_secondary_dex_id") or "")
            recorded = asset_report.get(fee_key)
            addr = (spec.get("pair_address") or "").lower()
            entry = fees.get(addr) if addr else None
            if basis == "live" and dex_id.lower() == "aero":
                if entry is not None and entry.get("status") == "chain":
                    fee = entry["fee_bps"]
                    src = (f"{leg} Aero fee LIVE: {entry['fee_pips']} "
                           f"pips = {fee} bps at block {entry['block']}")
                elif entry is not None:
                    fee = None
                    src = (f"{leg} Aero live fee() read FAILED at block "
                           f"{entry.get('block')} — fee unknown on live "
                           "basis, not assumed")
                else:
                    fee = None
                    src = (f"{leg} Aero dynamic fee — no live read; "
                           "unknown on live basis, not assumed")
            elif recorded is not None:
                fee = float(recorded)
                src = f"{leg} fixed tier recorded ({dex_id or 'venue'})"
            elif dex_id.lower() == "aero":
                fee = float(spread_monitor.AERO_FEE_VOLATILE_BPS)
                src = (f"{leg} Aero dynamic fee unknown live — volatile "
                       f"case {fee} bps modelled (REPORTED, stress)")
            else:
                fee = None
                src = f"{leg} fee unknown — not assumed"
            legs[leg] = (fee, src)
        band = spread_monitor.fee_band(
            asset_report.get("dex_dex_spread_bps"),
            legs["leg1"][0], legs["leg2"][0],
            "primary venue fee", "second venue fee")
        out[basis] = {
            "leg1_bps": legs["leg1"][0], "leg1_source": legs["leg1"][1],
            "leg2_bps": legs["leg2"][0], "leg2_source": legs["leg2"][1],
            "dex_dex_fee_band": band,
            "dex_dex_excess_gap_bps": band["excess_gap_bps"],
        }
    return out


def _pool_asset_price_usd(state, pool):
    """Spot asset price in USDC from pool slot0 sqrtPriceX96.
    Pool must be asset/USDC. Returns (asset_token, price_usd)."""
    from fractions import Fraction
    tokens = (pool["token0"], pool["token1"])
    if "USDC" not in tokens:
        raise ValueError(f"pool {pool['name']} is not a USDC pair")
    asset_token = tokens[1] if tokens[0] == "USDC" else tokens[0]
    raw = Fraction(state.sqrt_price_x96, 2 ** 96) ** 2  # token1/token0 raw
    dec0 = TOKEN_DECIMALS[tokens[0]]
    dec1 = TOKEN_DECIMALS[tokens[1]]
    # Whole-token price of token1 in token0, then orient to USDC/asset.
    price_t1_in_t0 = raw * Fraction(10 ** dec0, 10 ** dec1)
    if tokens[0] == "USDC":  # asset is token1; USDC per asset = 1/price
        return asset_token, float(1 / price_t1_in_t0)
    return asset_token, float(price_t1_in_t0)  # USDC (token1) per asset (token0)


def _state_with_fee(state, fee_pips):
    """Shallow copy of a pool state with a modelled fee (stress
    basis Aero leg at 830 pips). Bitmap/tick caches are shared via
    the copy's references for LivePoolState; synthetic states copy
    their tick dict reference (read-only in simulation)."""
    import copy
    clone = copy.copy(state)
    clone.fee_pips = int(fee_pips)
    return clone


def exact_two_leg_round_trip(state_a, pool_a, state_b, pool_b, size_usd,
                             aave_fee_bps, gas_price_gwei, eth_price_usd,
                             direction="a_to_b",
                             buffer_bps=EXACT_TWO_LEG_BUFFER_BPS,
                             gas_units=DEFAULT_GAS_UNITS):
    """Sequential exact round trip, one direction, pinned-block state.

    a_to_b: USDC -> asset on pool A (leg1 exact output), that exact
    asset amount -> USDC on pool B (leg2 exact multi-tick SwapMath).
    Pool fees are inside SwapMath (state.fee_pips; Aero = live
    dynamic fee at the pinned block unless a stress copy overrides
    it) and are NOT subtracted again. Net = final USDC (+ unspent
    leg1 remainder if partial) - size - Aave premium - gas - buffer
    (buffer_bps of size, labelled). Old-floor diagnostic net swaps
    the buffer for max(10 bps, exact impact). Partial fills are
    reported and never pass. Pure given states; no network."""
    import swap_math_multitick as sm
    if direction not in ("a_to_b", "b_to_a"):
        raise ValueError(f"unknown direction {direction!r}")
    first = (state_a, pool_a, "leg1") if direction == "a_to_b" \
        else (state_b, pool_b, "leg2")
    second = (state_b, pool_b, "leg2") if direction == "a_to_b" \
        else (state_a, pool_a, "leg1")
    asset_token, price_a = _pool_asset_price_usd(state_a, pool_a)
    _, price_b = _pool_asset_price_usd(state_b, pool_b)
    gap_bps = round((price_b - price_a) / price_a * 10000.0, 4) \
        if price_a else None
    band = spread_monitor.fee_band(
        gap_bps, state_a.fee_pips / 100.0, state_b.fee_pips / 100.0,
        "leg1 (primary venue) fee at pinned block",
        "leg2 (second venue) fee at pinned block")
    amount_in_raw = int(size_usd * 10 ** 6)  # USDC 6 dec
    legs = []
    current_raw = amount_in_raw
    current_token = "USDC"
    unspent_usdc_raw = 0
    for state, pool, leg_name in (first, second):
        token_out = asset_token if current_token == "USDC" else "USDC"
        zero_for_one = current_token == pool["token0"]
        sim = sm.simulate_exact_input(state, current_raw, zero_for_one)
        impact = exact_impact_bps(state, sim)
        legs.append({
            "leg": leg_name, "pool": pool["name"],
            "pool_address": pool["pool"],
            "token_in": current_token, "token_out": token_out,
            "zero_for_one": zero_for_one,
            "fee_pips": state.fee_pips,
            "fee_bps": state.fee_pips / 100.0,
            "amount_in_raw": current_raw,
            "amount_out_raw": sim["amount_out"],
            "amount_remaining_raw": sim["amount_remaining"],
            "partial_fill": sim["partial_fill"],
            "exact_impact_bps": impact,
            "fee_total_raw": sim["fee_total"],
            "tick_before": state.tick, "tick_after": sim["tick_after"],
            "initialized_ticks_crossed": len(
                sim["initialized_ticks_crossed"]),
            "steps": sim["steps"],
        })
        if current_token == "USDC":
            unspent_usdc_raw = sim["amount_remaining"]
        current_raw = sim["amount_out"]
        current_token = token_out
    final_usdc = (current_raw + unspent_usdc_raw) / 10 ** 6
    impacts = [l["exact_impact_bps"] for l in legs]
    exact_impact = (round(sum(impacts), 4)
                    if all(i is not None for i in impacts) else None)
    aave_usd = size_usd * aave_fee_bps / 10000.0
    gas_usd = gas_units * gas_price_gwei * 1e-9 * eth_price_usd
    buffer_usd = size_usd * buffer_bps / 10000.0
    net_usd = final_usdc - size_usd - aave_usd - gas_usd \
        - buffer_usd
    old_floor_bps = (max(DEFAULT_SLIPPAGE_BPS, exact_impact)
                     if exact_impact is not None else DEFAULT_SLIPPAGE_BPS)
    old_floor_net = final_usdc - size_usd - aave_usd - gas_usd \
        - size_usd * old_floor_bps / 10000.0
    partial = any(l["partial_fill"] for l in legs)
    return {
        "direction": direction,
        "size_usd": size_usd,
        "asset_token": asset_token,
        "price_leg1_usd": round(price_a, 6),
        "price_leg2_usd": round(price_b, 6),
        "same_block_gap_bps": gap_bps,
        "fee_band": band,
        "excess_gap_bps": band["excess_gap_bps"],
        "legs": legs,
        "final_usdc": round(final_usdc, 6),
        "gross_usd": round(final_usdc - size_usd, 4),
        "aave_fee_bps": aave_fee_bps, "aave_fee_usd": round(aave_usd, 4),
        "gas_usd": round(gas_usd, 4),
        "exact_impact_bps": exact_impact,
        "buffer_bps": buffer_bps, "buffer_usd": round(buffer_usd, 4),
        "slippage_basis": "exact_two_leg_impact_plus_2bps_buffer",
        "net_usd": round(net_usd, 4),
        "net_bps": round(net_usd / size_usd * 10000.0, 2) if size_usd else 0.0,
        "old_floor_slippage_bps": old_floor_bps,
        "old_floor_net_usd": round(old_floor_net, 4),
        "partial_fill": partial,
        "breakeven_gap_bps": round(
            state_a.fee_pips / 100.0 + state_b.fee_pips / 100.0
            + aave_fee_bps + (exact_impact or 0.0) + buffer_bps
            + (gas_usd / size_usd * 10000.0 if size_usd else 0.0), 2),
    }


def exact_two_leg_sizing(asset, liquidity_a_usd, liquidity_b_usd,
                         aave_fee_bps, gas_price_gwei, eth_price_usd,
                         exact_entry=None, fee_basis="live",
                         min_profit_usd=DEFAULT_MIN_PROFIT_USD):
    """Grid-search size on the exact two-leg round trip (both
    directions per size; best direction kept). PRIMARY atomic
    decision basis when both pool states are chain reads at one
    pinned block; otherwise unavailable and atomic cannot fire.
    Caps kept: size <= 1% of shallower venue liquidity (unknown
    liquidity fails the cap, labelled), exact impact <= 1/3 of
    |same-block gap| when a gap exists, partial fill never passes.
    Stress basis models the Aero leg at 8.3 bps (830 pips) on a
    state copy — labelled modelled, not a chain fee read."""
    entry = exact_entry or {}
    base = {"asset": asset, "route": "atomic", "fee_basis": fee_basis,
            "decision_basis": "exact_two_leg_primary",
            "block": entry.get("block"),
            "buffer_bps": EXACT_TWO_LEG_BUFFER_BPS,
            "pool_leg1": (entry.get("pool") or {}).get("name"),
            "pool_leg2": (entry.get("leg2_pool") or {}).get("name"),
            "venue_leg1": entry.get("venue"),
            "venue_leg2": entry.get("leg2_venue"),
            "state_status": entry.get("two_leg_status", "unavailable"),
            "same_block_verified": bool(entry.get("same_block_verified"))}
    state_a, state_b = entry.get("state"), entry.get("leg2_state")
    pool_a, pool_b = entry.get("pool"), entry.get("leg2_pool")
    if state_a is None or state_b is None or pool_a is None \
            or pool_b is None:
        err = entry.get("error") or entry.get("leg2_error") \
            or "exact two-leg state unavailable"
        return {**base, "grid": [], "exact_optimal_size_usd": 0.0,
                "exact_optimal_net_usd": None,
                "exact_optimal_impact_bps": None,
                "primary_net_usd": None, "primary_size_usd": 0.0,
                "recommendation": ("EXACT TWO-LEG UNAVAILABLE — "
                                   f"{err}; atomic cannot would_fire "
                                   "without same-block exact state "
                                   "(proxy is diagnostic only)"),
                "size_cap_reason": str(err)}
    # Stress basis: Aero leg(s) at volatile 8.3 bps modelled.
    fee_note = "pool fees at pinned block (Aero live dynamic fee)"
    if fee_basis == "stress":
        stress_pips = int(round(
            spread_monitor.AERO_FEE_VOLATILE_BPS * 100))
        if entry.get("venue") == "aero":
            state_a = _state_with_fee(state_a, stress_pips)
        if entry.get("leg2_venue") == "aero":
            state_b = _state_with_fee(state_b, stress_pips)
        fee_note = ("Aero leg modelled at volatile 8.3 bps stress "
                    "(830 pips, REPORTED) on pinned-block state; "
                    "not a chain fee read")
    base["fee_note"] = fee_note
    base["fee_leg1_bps"] = state_a.fee_pips / 100.0
    base["fee_leg2_bps"] = state_b.fee_pips / 100.0
    liqs = [x for x in (liquidity_a_usd, liquidity_b_usd) if x is not None]
    shallower = min(liqs) if liqs else None
    grid, best = [], None
    for size in SIZING_GRID_USD:
        trips = [exact_two_leg_round_trip(
            state_a, pool_a, state_b, pool_b, size, aave_fee_bps,
            gas_price_gwei, eth_price_usd, direction=d)
            for d in ("a_to_b", "b_to_a")]
        trip = max(trips, key=lambda t: t["net_usd"])
        reasons = []
        if shallower is None:
            reasons.append("venue liquidity unknown, cannot verify "
                           "1% depth cap")
        elif size > MAX_DEPTH_FRACTION * shallower:
            reasons.append(f"size ${size:,.0f} > 1% of shallower "
                           f"venue liquidity ${shallower:,.0f}")
        gap = trip["same_block_gap_bps"]
        if trip["exact_impact_bps"] is None:
            reasons.append("exact impact unmeasurable (no filled output)")
        elif gap is not None and abs(gap) > 0 and \
                trip["exact_impact_bps"] > \
                MAX_IMPACT_FRACTION_OF_SPREAD * abs(gap):
            reasons.append(
                f"exact impact {trip['exact_impact_bps']} bps > 1/3 "
                f"of same-block gap {gap} bps")
        if trip["partial_fill"]:
            reasons.append("partial fill on a leg — remainder reported "
                           "in legs; never passes")
        row = {"size_usd": size, "direction": trip["direction"],
               "same_block_gap_bps": gap,
               "excess_gap_bps": trip["excess_gap_bps"],
               "exact_impact_bps": trip["exact_impact_bps"],
               "buffer_bps": trip["buffer_bps"],
               "net_usd": trip["net_usd"], "net_bps": trip["net_bps"],
               "old_floor_net_usd": trip["old_floor_net_usd"],
               "old_floor_slippage_bps": trip["old_floor_slippage_bps"],
               "final_usdc": trip["final_usdc"],
               "partial_fill": trip["partial_fill"],
               "legs": trip["legs"],
               "both_directions_net_usd": {
                   t["direction"]: t["net_usd"] for t in trips},
               "passes_caps": not reasons, "cap_reasons": reasons}
        grid.append(row)
        if not reasons and (best is None
                            or row["net_usd"] > best["net_usd"]):
            best = row
    # Headline gap/excess from the largest grid row's trip shape.
    head = grid[-1] if grid else {}
    base.update({"same_block_gap_bps": head.get("same_block_gap_bps"),
                 "excess_gap_bps": head.get("excess_gap_bps"),
                 "grid": grid})
    if best is None:
        all_reasons = sorted({r for g in grid for r in g["cap_reasons"]})
        return {**base, "exact_optimal_size_usd": 0.0,
                "exact_optimal_net_usd": None,
                "exact_optimal_impact_bps": None,
                "primary_net_usd": None, "primary_size_usd": 0.0,
                "recommendation": ("EXACT TWO-LEG SKIP — no size "
                                   "passes depth/impact/partial-fill "
                                   "caps; atomic does not fire"),
                "size_cap_reason": "; ".join(all_reasons)}
    rec = (f"EXACT TWO-LEG primary size ${best['size_usd']:,.0f} "
           f"({best['direction']}) nets ${best['net_usd']} "
           f"(impact {best['exact_impact_bps']} bps + "
           f"{EXACT_TWO_LEG_BUFFER_BPS} bps buffer; old-floor "
           f"diagnostic ${best['old_floor_net_usd']})"
           + (" — meets paper gate" if best["net_usd"] >= min_profit_usd
              else f" — below ${min_profit_usd} paper gate, do not fire"))
    return {**base, "exact_optimal_size_usd": best["size_usd"],
            "exact_optimal_net_usd": best["net_usd"],
            "exact_optimal_impact_bps": best["exact_impact_bps"],
            "exact_optimal_direction": best["direction"],
            "primary_net_usd": best["net_usd"],
            "primary_size_usd": best["size_usd"],
            "old_floor_net_usd": best["old_floor_net_usd"],
            "recommendation": rec, "size_cap_reason": ""}



def append_ledger(entry):
    os.makedirs(os.path.dirname(LEDGER_PATH), exist_ok=True)
    with open(LEDGER_PATH, "a") as f:
        f.write(json.dumps(entry) + "\n")


def paper_run(size_usd=DEFAULT_SIZE_USD, threshold_bps=DEFAULT_THRESHOLD_BPS,
              min_profit_usd=DEFAULT_MIN_PROFIT_USD):
    """One paper run from live spreads. Writes JSON + MD reports and
    appends every simulation to the ledger."""
    if not PAPER_ONLY:
        raise RuntimeError("PAPER_ONLY is False — this module cannot run live.")
    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")

    # Live reads, each with a flagged fallback, over the RPC failover
    # list (public first, then configured keyed endpoints). The report
    # says in plain language whether the Aave fee was a CHAIN READ or
    # a FALLBACK — a 9 bps fallback must be unmissable, not buried.
    fee_bps, fee_raw, fee_source, fee_rpc = read_aave_fee_bps()
    gas_gwei, gas_source, gas_rpc = read_gas_price_gwei()
    block_time_s, latest_block, block_source, block_rpc = read_block_time_s()
    aave_fee_status = ("CHAIN READ" if fee_source == "chain"
                       else "FALLBACK — 9 bps, NOT a chain read")

    # Live Aero fees (Dec 11, 2026): read every Aero pool's fee()
    # at the run's block, pinned to the same block as the Aave/gas
    # reads above. The volatile 8.3 bps case is still simulated as
    # the stress case (the default `simulations` list); the live-fee
    # sims are reported ALONGSIDE it in `live_fee_simulations`,
    # never silently replacing the stress case. If the block read
    # failed, no live fee is attempted — a fee without a block
    # number is not recorded as a chain read.
    if latest_block is not None:
        live_aero = read_live_aero_fees(latest_block)
    else:
        live_aero = {"fees": {}, "block": None,
                     "rpc": "no block read — live Aero fees not attempted"}

    # Exact-impact sizing state (M1-full integration): primary-pool
    # state fetched ONCE per pool at the run's pinned block, reused
    # across sizes/routes/fee bases. Reported alongside the proxy
    # sizing; changes no decision (see exact_impact_sizing). A
    # failed fetch is labelled per asset and the run proceeds on
    # the proxy exactly as before.
    if latest_block is not None:
        exact_states = fetch_exact_pool_states(latest_block)
    else:
        exact_states = {}

    # Observation leg (reuses spread_monitor's feed logic by import).
    spread_report, _, _ = spread_monitor.run_check(threshold_bps)
    eth_price = None
    for r in spread_report["assets"]:
        if r["asset"] == "ETH" and r["cex_median_usd"]:
            eth_price = r["cex_median_usd"]
    if eth_price is None:
        # No ETH price observed; use the DEX price as a last resort.
        for r in spread_report["assets"]:
            if r["asset"] == "ETH" and r["dex_price_usd"]:
                eth_price = r["dex_price_usd"]
    if eth_price is None:
        raise RuntimeError("No ETH price observed — cannot price gas in USD.")

    simulations = []
    live_fee_simulations = []
    rejected = []
    observed_only = []
    for r in spread_report["assets"]:
        # Watch-only (NVDAc) and DEX-DEX-only (BTCETH) assets are
        # observed, never simulated: no CEX leg, no flash loan, no
        # trade. Record them so they are not silently dropped.
        if r.get("watch_only") or r.get("dex_dex_only"):
            observed_only.append({
                "asset": r["asset"],
                "watch_only": bool(r.get("watch_only")),
                "dex_dex_only": bool(r.get("dex_dex_only")),
                "dex_price_usd": r["dex_price_usd"],
                "dex_secondary_price_usd": r.get("dex_secondary_price_usd"),
                "dex_dex_spread_bps": r.get("dex_dex_spread_bps"),
                "dex_liquidity_usd": r["dex_liquidity_usd"],
                "dex_secondary_liquidity_usd": r.get("dex_secondary_liquidity_usd"),
                # Both venues' fees + band-adjusted excess, stress
                # and live bases (NVDAc: Aero dynamic + Uniswap
                # 0.3% = 30 bps fixed tier, verified Dec 12, 2026).
                "venue_fees": venue_fees(r, live_aero),
                "dex_fee_bps": r.get("dex_fee_bps"),
                "dex_secondary_fee_bps": r.get("dex_secondary_fee_bps"),
                "sanity_by_route": route_sanity(r),
                "reason": r.get("verdict_note", ""),
                "run_id": f"paper-{stamp}",
                "generated_at_utc": now.isoformat(),
                "paper_only": True,
            })
            continue
        spread = r["dex_vs_cex_spread_bps"]
        if spread is None:
            continue
        # Route-specific sanity (Dec 12, 2026): CEX-DEX keeps the
        # legacy >15 bps rejection; atomic disagreement is signal
        # flagged for same-block verification, not rejected. An
        # asset is skipped only when NO route is eligible (both
        # rejected, or atomic pending verification with CEX-DEX
        # rejected); the rejection is recorded per route either way
        # in each sim / the rejected list. Exact states were fetched
        # at the pinned block above, so verified atomic can proceed
        # even when CEX-DEX is rejected.
        _exact_entry0 = exact_states.get(r["asset"]) or {}
        _routes0 = route_sanity(r, exact_entry=_exact_entry0)
        if not any(v["eligible_to_fire"] for v in _routes0.values()):
            rej = {
                "asset": r["asset"],
                "observed_spread_bps": spread,
                "dex_dex_spread_bps": r.get("dex_dex_spread_bps"),
                "dex_price_usd": r["dex_price_usd"],
                "dex_price_2_usd": r.get("dex_price_2_usd"),
                "cex_median_usd": r["cex_median_usd"],
                "dex_liquidity_usd": r["dex_liquidity_usd"],
                "cex_max_min_spread_bps": r["cex_max_min_spread_bps"],
                "fetch_span_s": r.get("fetch_span_s"),
                "reason": r.get("sanity_reason"),
                "sanity_by_route": _routes0,
                "venue_fees": venue_fees(r, live_aero),
                "run_id": f"paper-{stamp}",
                "generated_at_utc": now.isoformat(),
                "fires_to_next_stage": False,
                "paper_only": True,
            }
            rejected.append(rej)
            append_ledger({
                "schema_version": SCHEMA_VERSION,
                "timestamp_utc": now.isoformat(),
                "run_id": f"paper-{stamp}",
                "pair": f"{r['asset']}/USD",
                "spread_bps": spread,
                "dex_dex_spread_bps": r.get("dex_dex_spread_bps"),
                "excess_gap_bps": _routes0["atomic"]["excess_gap_bps"],
                "sanity_by_route": {k: {"status": v["status"],
                                        "reason": v["reason"],
                                        "eligible_to_fire":
                                            v["eligible_to_fire"]}
                                    for k, v in _routes0.items()},
                "size_usd": size_usd,
                "aave_fee_bps": fee_bps,
                "aave_fee_source": fee_source,
                "gas_price_gwei": gas_gwei,
                "gas_source": gas_source,
                "net_usd": None,
                "net_bps": None,
                "profitable": False,
                "min_profit_usd": min_profit_usd,
                "fires_to_next_stage": False,
                "meets_live_min_profit": False,
                "above_threshold": abs(spread) >= threshold_bps,
                "rejected": True,
                "rejection_reason": r.get("sanity_reason"),
                "paper_only": True,
            })
            continue
        # Per-leg fees (Dec 11, 2026): resolve the two DEX leg fees
        # from the per-pool fees the monitor recorded. The atomic
        # route pays leg1 + leg2 (primary + second venue); the
        # cex-dex route pays leg1 only. A 30 bps leg is charged at
        # 30 bps — never silently at the flat 5 bps.
        # Two fee bases are simulated for every spread, side by side:
        # - "stress": the 8.3 bps volatile case for Aero legs (the
        #   default `simulations` list, unchanged behaviour).
        # - "live": Aero legs at their live fee() read at the run's
        #   block (`live_fee_simulations`), reported alongside the
        #   stress case, never replacing it as the default.
        leg1_fee, leg2_fee, leg1_src, leg2_src = resolve_leg_fees(r)
        leg_sources = f"leg1: {leg1_src}; leg2: {leg2_src}"
        live_leg1, live_leg2, live_leg1_src, live_leg2_src = \
            resolve_leg_fees_live(r, live_aero)
        live_leg_sources = f"leg1: {live_leg1_src}; leg2: {live_leg2_src}"
        exec_alt = execution_pool_alternative(r["asset"], leg1_fee)
        # Simulate the largest-magnitude direction; the sign tells which
        # side is cheap. Costs are symmetric in this model. Both routes
        # are simulated for every observed spread (cost-model split,
        # Dec 11, 2026): atomic DEX-DEX and non-atomic CEX-DEX have
        # different cost stacks and different break-evens.
        both = simulate_both(abs(spread), size_usd, fee_bps, gas_gwei,
                             eth_price, asset=r["asset"],
                             min_profit_usd=min_profit_usd,
                             leg1_fee_bps=leg1_fee, leg2_fee_bps=leg2_fee,
                             leg_fee_sources=leg_sources)
        both_live = simulate_both(abs(spread), size_usd, fee_bps, gas_gwei,
                                  eth_price, asset=r["asset"],
                                  min_profit_usd=min_profit_usd,
                                  leg1_fee_bps=live_leg1,
                                  leg2_fee_bps=live_leg2,
                                  leg_fee_sources=live_leg_sources)
        fee_bases = [
            ("stress", leg1_fee, leg2_fee, leg2_src, leg_sources,
             both, simulations),
            ("live", live_leg1, live_leg2, live_leg2_src, live_leg_sources,
             both_live, live_fee_simulations),
        ]
        for (fee_basis, f_leg1, f_leg2, f_leg2_src, f_sources,
             f_both, f_target) in fee_bases:
            for route_name in ("atomic", "cex-dex"):
                sim = f_both[route_name]
                sim["fee_basis"] = fee_basis
                sim["spread_sign"] = ("DEX cheaper than CEX" if spread < 0
                                      else "DEX dearer than CEX")
                sim["observed_spread_bps"] = spread
                sim["above_threshold"] = abs(spread) >= threshold_bps
                sim["sanity_status"] = r.get("sanity_status", "ok")
                sim["sanity_reason"] = r.get("sanity_reason", "")
                # Execution-pool alternative (ETH only): what the same
                # spread would net if leg1 executed on the 0.05% pool
                # (5 bps) instead of the 0.3% price-reference pool.
                # Reported alongside, never instead of, the reference sim
                # — Quoter parity (M1) settles which pool a leg uses.
                # The alternative keeps this fee basis's leg2 (live or
                # stress); leg1 is the same in both bases (Uniswap 30 bps
                # for ETH), so the alternative applies to both.
                if exec_alt is not None:
                    exec_fee, exec_note = exec_alt
                    exec_sim = simulate(
                        abs(spread), size_usd, fee_bps, gas_gwei, eth_price,
                        asset=r["asset"], min_profit_usd=min_profit_usd,
                        route=route_name, leg1_fee_bps=exec_fee,
                        leg2_fee_bps=f_leg2,
                        leg_fee_sources=f"leg1 (execution pool): {exec_note}; "
                                        f"leg2: {f_leg2_src}")
                    sim["execution_pool"] = {
                        "fee_bps": exec_fee,
                        "net_usd": exec_sim["net_usd"],
                        "net_bps": exec_sim["net_bps"],
                        "breakeven_spread_bps": exec_sim["breakeven_spread_bps"],
                        "note": exec_note,
                    }
                else:
                    sim["execution_pool"] = None
                # Depth-capped sizing (paper only): grid-search the size
                # that maximizes net under the 1% depth cap and the
                # impact <= 1/3 of spread cap, using this leg's liquidity.
                # The second leg's depth is not measured — see
                # optimal_size_usd. The $10k headline sim above is kept
                # for comparability with earlier runs; the optimal size is
                # reported alongside it, not instead of it. Sizing uses
                # the same per-leg fees as the headline sim.
                sizing = optimal_size_usd(
                    abs(spread), r["dex_liquidity_usd"], route_name, fee_bps,
                    gas_gwei, eth_price, asset=r["asset"],
                    min_profit_usd=min_profit_usd,
                    leg1_fee_bps=f_leg1, leg2_fee_bps=f_leg2,
                    leg_fee_sources=f_sources)
                sim["dex_liquidity_usd"] = r["dex_liquidity_usd"]
                sim["optimal_size_usd"] = sizing["optimal_size_usd"]
                sim["optimal_net_usd"] = sizing["optimal_net_usd"]
                sim["optimal_impact_bps"] = sizing["optimal_impact_bps"]
                sim["size_recommendation"] = sizing["recommendation"]
                sim["size_cap_reason"] = sizing["size_cap_reason"]
                sim["sizing_grid"] = sizing["grid"]
                # Exact-impact sizing alongside the proxy (decision
                # unchanged). Signed spread picks the direction.
                _exact_entry = exact_states.get(r["asset"]) or {}
                try:
                    exact_sizing = exact_impact_sizing(
                        spread, r["dex_liquidity_usd"], route_name,
                        fee_bps, gas_gwei, eth_price, asset=r["asset"],
                        pool=_exact_entry.get("pool"),
                        venue=_exact_entry.get("venue"),
                        state=_exact_entry.get("state"),
                        state_status=_exact_entry.get(
                            "status", "unavailable — no block read"),
                        state_error=_exact_entry.get("error"),
                        block=latest_block,
                        asset_price_usd=(r["dex_price_usd"]
                                         or r["cex_median_usd"]),
                        min_profit_usd=min_profit_usd,
                        leg1_fee_bps=f_leg1, leg2_fee_bps=f_leg2,
                        leg_fee_sources=f_sources)
                except Exception as e:
                    exact_sizing = {
                        "asset": r["asset"], "route": route_name,
                        "state_status": "error",
                        "state_error": f"{type(e).__name__}: {e}",
                        "grid": [], "exact_optimal_size_usd": 0.0,
                        "exact_optimal_net_usd": None,
                        "exact_optimal_impact_bps": None,
                        "recommendation": ("EXACT-IMPACT UNAVAILABLE — "
                                           f"{type(e).__name__}: {e}; "
                                           "diagnostic only"),
                        "decision_impact": ("one-leg exact diagnostic; "
                                            "atomic primary is exact "
                                            "two-leg"),
                    }
                sim["exact_impact_sizing"] = exact_sizing
                sim["exact_optimal_size_usd"] = \
                    exact_sizing["exact_optimal_size_usd"]
                sim["exact_optimal_net_usd"] = \
                    exact_sizing["exact_optimal_net_usd"]
                sim["exact_optimal_impact_bps"] = \
                    exact_sizing["exact_optimal_impact_bps"]
                # Route sanity + exact two-leg primary (Dec 12, 2026).
                _routes = route_sanity(
                    r, exact_entry=_exact_entry,
                    leg1_fee_bps=f_leg1, leg2_fee_bps=f_leg2)
                sim["sanity_by_route"] = _routes
                sim["route_sanity"] = _routes[route_name]
                sim["venue_fees"] = venue_fees(r, live_aero)
                sim["proxy_net_usd"] = sim["net_usd"]
                if route_name == "atomic":
                    try:
                        two_leg = exact_two_leg_sizing(
                            r["asset"], r["dex_liquidity_usd"],
                            r.get("dex_secondary_liquidity_usd"),
                            fee_bps, gas_gwei, eth_price,
                            exact_entry=_exact_entry,
                            fee_basis=fee_basis,
                            min_profit_usd=min_profit_usd)
                    except Exception as e:
                        two_leg = {
                            "decision_basis": "exact_two_leg_primary",
                            "state_status": "error",
                            "primary_net_usd": None,
                            "primary_size_usd": 0.0,
                            "recommendation": (
                                "EXACT TWO-LEG UNAVAILABLE — "
                                f"{type(e).__name__}: {e}; atomic "
                                "cannot would_fire"),
                        }
                    sim["exact_two_leg"] = two_leg
                    sim["primary_net_usd"] = two_leg.get("primary_net_usd")
                    sim["primary_size_usd"] = two_leg.get("primary_size_usd")
                    sim["decision_basis"] = "exact_two_leg_primary"
                    # Primary gate: exact two-leg net at optimal size
                    # AND atomic route eligible (same-block verified
                    # when disagreement >15 bps, thin/stale kept).
                    sim["fires_to_next_stage"] = bool(
                        sim["primary_net_usd"] is not None
                        and sim["primary_net_usd"] >= min_profit_usd
                        and _routes["atomic"]["eligible_to_fire"])
                    sim["meets_live_min_profit"] = bool(
                        sim["primary_net_usd"] is not None
                        and sim["primary_net_usd"] >= LIVE_MIN_PROFIT_USD
                        and _routes["atomic"]["eligible_to_fire"])
                else:
                    sim["exact_two_leg"] = None
                    sim["primary_net_usd"] = sim["net_usd"]
                    sim["primary_size_usd"] = size_usd
                    sim["decision_basis"] = (
                        "proxy_primary_cex_dex_exact_labelling_only")
                    if not _routes["cex-dex"]["eligible_to_fire"]:
                        sim["fires_to_next_stage"] = False
                        sim["meets_live_min_profit"] = False
                f_target.append(sim)
                append_ledger({
                    "schema_version": SCHEMA_VERSION,
                    "timestamp_utc": now.isoformat(),
                    "run_id": f"paper-{stamp}",
                    "pair": f"{r['asset']}/USD",
                    "route": route_name,
                    "fee_basis": fee_basis,
                    "spread_bps": spread,
                    "size_usd": size_usd,
                    "aave_fee_bps": fee_bps,
                    "aave_fee_source": fee_source,
                    "leg1_fee_bps": f_leg1,
                    "leg2_fee_bps": f_leg2,
                    "leg_fee_sources": f_sources,
                    "execution_pool_net_usd": (sim["execution_pool"]["net_usd"]
                                               if sim["execution_pool"] else None),
                    "gas_price_gwei": gas_gwei,
                    "gas_source": gas_source,
                    "net_usd": sim["net_usd"],
                    "net_bps": sim["net_bps"],
                    "breakeven_spread_bps": sim["breakeven_spread_bps"],
                    "optimal_size_usd": sim["optimal_size_usd"],
                    "optimal_net_usd": sim["optimal_net_usd"],
                    "exact_optimal_size_usd": sim["exact_optimal_size_usd"],
                    "exact_optimal_net_usd": sim["exact_optimal_net_usd"],
                    "exact_optimal_impact_bps":
                        sim["exact_optimal_impact_bps"],
                    "exact_state_status":
                        sim["exact_impact_sizing"].get("state_status"),
                    "excess_gap_bps": sim.get("excess_gap_bps"),
                    "dex_dex_spread_bps": r.get("dex_dex_spread_bps"),
                    "route_sanity_status":
                        sim["route_sanity"]["status"],
                    "route_eligible_to_fire":
                        sim["route_sanity"]["eligible_to_fire"],
                    "same_block_verified":
                        sim["route_sanity"]["same_block_verified"],
                    "decision_basis": sim["decision_basis"],
                    "primary_net_usd": sim["primary_net_usd"],
                    "primary_size_usd": sim["primary_size_usd"],
                    "proxy_net_usd": sim["proxy_net_usd"],
                    "exact_two_leg_net_usd": (
                        (sim.get("exact_two_leg") or {}).get(
                            "primary_net_usd")),
                    "exact_two_leg_impact_bps": (
                        (sim.get("exact_two_leg") or {}).get(
                            "exact_optimal_impact_bps")),
                    "exact_two_leg_buffer_bps": (
                        EXACT_TWO_LEG_BUFFER_BPS
                        if route_name == "atomic" else None),
                    "old_floor_net_usd": (
                        (sim.get("exact_two_leg") or {}).get(
                            "old_floor_net_usd")),
                    "profitable": sim["profitable"],
                    "min_profit_usd": min_profit_usd,
                    "fires_to_next_stage": sim["fires_to_next_stage"],
                    "meets_live_min_profit": sim["meets_live_min_profit"],
                    "above_threshold": sim["above_threshold"],
                    "paper_only": True,
                })

    # Risk note, in risk_assessment.py language, for the paper run itself.
    risk = risk_assessment.assess(
        "Paper-simulate a flash-loan round trip from observed spreads (no funds, no orders)",
        {"spend": 0.0, "pact": 0.0, "operational": 0.1, "trust": 0.0, "learning": 0.1})

    report = {
        "schema_version": SCHEMA_VERSION,
        "schema_note": ("v2 additive: excess_gap_bps, sanity_by_route, "
                        "exact_two_leg primary net, proxy/old-floor "
                        "diagnostics; v1 reports lack these — .get(). "
                        "Atomic fires on exact two-leg primary only."),
        "run_id": f"paper-{stamp}",
        "generated_at_utc": now.isoformat(),
        "module": "paper_arbitrage.py",
        "paper_only": True,
        "disclaimer": ("PAPER ONLY — no funds moved, no orders placed, no "
                       "wallet involved, nothing broadcast. Simulated "
                       "results are not profit."),
        "live_reads": {
            "aave_flashloan_premium_total_raw": fee_raw,
            "aave_fee_bps": fee_bps,
            "aave_fee_source": fee_source,
            "aave_fee_status": aave_fee_status,
            "aave_fee_rpc": fee_rpc,
            "aave_pool_base": AAVE_POOL_BASE,
            "aave_fee_note": ("On-chain FLASHLOAN_PREMIUM_TOTAL() = 5, "
                              "PercentageMath /10000 -> 0.05% = 5 bps. "
                              "Fallback, if used, is the conservative 9 bps. "
                              "CHAIN READ means the fee came from the chain "
                              "on the named RPC; FALLBACK means every RPC "
                              "failed and 9 bps was assumed."),
            "rpc_failover": rpc_failover_status(),
            "rpc_note": ("Public endpoint first, then configured failover "
                         "endpoints (env vars, keyed URLs from Taylor, "
                         "never written here). Unconfigured endpoints are "
                         "skipped, never guessed."),
            "gas_price_gwei": gas_gwei,
            "gas_source": gas_source,
            "gas_rpc": gas_rpc,
            "block_time_s": block_time_s,
            "latest_block": latest_block,
            "block_time_source": block_source,
            "block_rpc": block_rpc,
            "poll_window_600_blocks": poll_window_math(600, block_time_s),
            "poll_window_6000_blocks": poll_window_math(6000, block_time_s),
        },
        "assumptions": {
            "dex_pool_fee_bps": DEFAULT_DEX_POOL_FEE_BPS,
            "cex_taker_fee_bps": DEFAULT_CEX_TAKER_FEE_BPS,
            "slippage_bps": DEFAULT_SLIPPAGE_BPS,
            "gas_units": DEFAULT_GAS_UNITS,
            "note": ("Pool fee, taker fee, slippage and gas units are "
                     "explicit assumptions, not measurements. Change them "
                     "and the net changes — that is the point."),
        },
        "cost_model": {
            "split": "Dec 11, 2026 (Claude): atomic vs cex-dex, separate break-evens",
            "atomic": ("PRIMARY (Dec 12, 2026): exact two-leg sequential "
                       "SwapMath at pinned block, pool fees inside the "
                       "math, exact impact + 2 bps labelled buffer, "
                       "Aave + gas. Proxy simulate() net + old 10 bps "
                       "floor are diagnostics. No CEX taker. "
                       "Priority/revert cost not modelled."),
            "fee_band": ("excess_gap_bps = |gap| - fee_A - fee_B logged "
                         "per route/asset; only excess > 0 is signal "
                         "beyond the no-arb band. NVDAc other venue is "
                         "Uniswap NVDAc/WETH 0.3% = 30 bps (fee() = "
                         "3000 pips, block 69310947, Dec 12, 2026)."),
            "route_sanity": ("CEX-DEX keeps >15 bps rejection without "
                             "agreeing second DEX. Atomic disagreement "
                             "is signal: flagged for same-block exact "
                             "verification, never rejected for "
                             "disagreement alone; thin/stale kept."),
            "cex-dex": ("ONE DEX pool fee + CEX taker fee + slippage + gas. "
                        "No Aave premium. CEX inventory, transfer, custody "
                        "and stale-price risk NOT modelled."),
            "old_model_note": ("Before this split every simulation charged "
                               "Aave + one DEX fee + one CEX fee, which is "
                               "neither route. Historical nets are not "
                               "directly comparable to split-model nets."),
            "aero_fee_calm_bps": spread_monitor.AERO_FEE_CALM_BPS,
            "aero_fee_volatile_bps": spread_monitor.AERO_FEE_VOLATILE_BPS,
            "aero_fee_note": ("Aero Slipstream fees are dynamic (Smart "
                              "Fees). Do NOT use the flat 5 bps "
                              "dex_pool_fee_bps for Aero legs. Sampled: "
                              "3.9 bps calm, 8.3 bps volatile (REPORTED). "
                              "Per-leg fees in simulate() are IMPLEMENTED "
                              "Dec 11, 2026. Live per-pool fee reads are "
                              "WIRED Dec 11, 2026 (read_live_aero_fees): "
                              "each Aero leg is simulated BOTH at its live "
                              "fee() read at the run's block AND at the "
                              "volatile case (8.3 bps) as the stress case, "
                              "side by side — the live-fee route never "
                              "replaces the stress case as the default. A "
                              "failed live read keeps the volatile case "
                              "and is labelled FALLBACK, never a chain "
                              "read. The monitor records a per-pool fee "
                              "where it is fixed (Uniswap tiers) and "
                              "unknown for Aero."),
            "per_leg_fees": ("Implemented Dec 11, 2026: simulate() takes "
                             "leg1/leg2 fees; atomic pays leg1+leg2, "
                             "cex-dex pays leg1. ETH leg1 is the 0.3% pool "
                             "at 30 bps — the 0.05% execution-pool "
                             "alternative (5 bps) is reported alongside, "
                             "never instead of, the reference sim."),
        },
        "per_leg_fees": [
            {
                "asset": r["asset"],
                "leg1_fee_bps": leg1,
                "leg1_source": s1,
                "leg2_fee_bps": leg2,
                "leg2_source": s2,
                "execution_pool": ({"fee_bps": e[0], "note": e[1]}
                                   if (e := execution_pool_alternative(
                                       r["asset"], leg1)) else None),
            }
            for r, (leg1, leg2, s1, s2) in
            ((r, resolve_leg_fees(r)) for r in spread_report["assets"]
             if not r.get("watch_only") and not r.get("dex_dex_only")
             and r.get("dex_vs_cex_spread_bps") is not None)
        ],
        "sizing": {
            "grid_usd": SIZING_GRID_USD,
            "max_depth_fraction": MAX_DEPTH_FRACTION,
            "max_impact_fraction_of_spread": MAX_IMPACT_FRACTION_OF_SPREAD,
            "note": ("Proxy grid (diagnostic for atomic, primary "
                     "labelling for CEX-DEX): size <= 1% of observed "
                     "DEX liquidity, proxy impact <= 1/3 of spread. "
                     "Atomic primary sizing is exact two-leg: size "
                     "<= 1% of shallower venue, exact impact <= 1/3 "
                     "of same-block gap, partial fill never passes."),
            "exact_impact": {
                "note": ("Exact multi-tick state for BOTH pools at "
                         "the pinned block. Atomic primary = exact "
                         "two-leg sequential round trip per sim "
                         "(exact_two_leg), impact + 2 bps buffer, "
                         "old 10 bps floor diagnostic. One-leg "
                         "exact_impact_sizing is diagnostic; CEX-DEX "
                         "exact is labelling only (floor kept)."),
                "block": latest_block,
                "pools": {
                    asset: {
                        "status": e["status"],
                        "pool": e["pool"]["name"] if e["pool"] else None,
                        "pool_address": (e["pool"]["pool"]
                                         if e["pool"] else None),
                        "venue": e["venue"], "error": e["error"],
                        "fee_pips": (e["state"].fee_pips
                                     if e["state"] else None),
                        "tick": e["state"].tick if e["state"] else None,
                        "state_rpc_calls": (e["state"].rpc_calls
                                            if e["state"] else None),
                        "leg2_status": e.get("leg2_status"),
                        "leg2_pool": (e["leg2_pool"]["name"]
                                      if e.get("leg2_pool") else None),
                        "leg2_venue": e.get("leg2_venue"),
                        "leg2_error": e.get("leg2_error"),
                        "leg2_fee_pips": (e["leg2_state"].fee_pips
                                          if e.get("leg2_state")
                                          else None),
                        "two_leg_status": e.get("two_leg_status"),
                        "same_block_verified":
                            e.get("same_block_verified"),
                    } for asset, e in exact_states.items()
                },
            },
        },
        "size_usd": size_usd,
        "threshold_bps": threshold_bps,
        "min_profit_usd": min_profit_usd,
        "live_min_profit_usd": LIVE_MIN_PROFIT_USD,
        "min_profit_note": ("Paper-test threshold lowered $10 -> $2 Dec 11, 2026 "
                            "per Taylor, to see pipeline fire. Live contract "
                            "default remains $10. $2 is below a viable edge."),
        "spread_report_id": spread_report["run_id"],
        "live_aero_fees": live_aero,
        "simulations": simulations,
        "live_fee_simulations": live_fee_simulations,
        "rejected_opportunities": rejected,
        "observed_only": observed_only,
        "risk": risk,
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
        f"# Paper arbitrage run — {report['generated_at_utc']}",
        "",
        "> **PAPER ONLY — no funds moved, no orders placed, no wallet "
        "involved, nothing broadcast. Simulated results are not profit.**",
        "",
        f"Run: `{report['run_id']}` — size ${report['size_usd']:,.0f} per "
        f"simulation, threshold {report['threshold_bps']} bps, "
        f"paper min-profit ${report['min_profit_usd']} "
        f"(live contract default ${report['live_min_profit_usd']}).",
        "",
        "## Live reads",
        "",
        f"- Aave flash-loan fee: **{report['live_reads']['aave_fee_bps']} bps** "
        f"({report['live_reads']['aave_fee_source']}; raw "
        f"{report['live_reads']['aave_flashloan_premium_total_raw']}) — "
        "on-chain FLASHLOAN_PREMIUM_TOTAL() = 5, /10000 = 0.05%.",
        f"- Aave fee status: **{report['live_reads']['aave_fee_status']}** "
        f"via RPC `{report['live_reads']['aave_fee_rpc']}`."
        + (" **WARNING: the fee is the 9 bps fallback, NOT a chain read — "
           "every RPC failed. Break-evens in this run use 9 bps.**"
           if report['live_reads']['aave_fee_status'].startswith("FALLBACK") else ""),
        f"- RPC failover: " + ", ".join(
            f"{f['name']} ({f['host']}): "
            f"{'configured' if f['configured'] else 'not configured'}"
            for f in report['live_reads'].get('rpc_failover', [])),
        f"- Gas price: {report['live_reads']['gas_price_gwei']} gwei "
        f"({report['live_reads']['gas_source']}, via "
        f"`{report['live_reads'].get('gas_rpc', '?')}`).",
        f"- Base block time: {report['live_reads']['block_time_s']} s "
        f"(latest block {report['live_reads']['latest_block']}). "
        f"600 blocks = {report['live_reads']['poll_window_600_blocks']['window_minutes']} min; "
        f"6,000 blocks = {report['live_reads']['poll_window_6000_blocks']['window_minutes']} min.",
        "",
        "## Live Aero fees",
        "",
        "Each Aero pool's dynamic fee, read live from the pool's "
        "`fee()` at the run's block (100 pips = 1 bps). The volatile "
        "8.3 bps case is still simulated as the stress case — the "
        "live-fee sims below are reported alongside it, never instead "
        "of it. A failed read keeps the volatile case and is labelled "
        "FALLBACK, never a chain read.",
        "",
        "| Pool | Asset / leg | Fee (pips) | Fee (bps) | Block | Status |",
        "|---|---|---|---|---|---|",
    ]
    for _addr, _f in (report.get("live_aero_fees") or {}).get("fees", {}).items():
        lines.append(
            f"| {_f['pool_name']} (`{_f['pool_address']}`) | "
            f"{_f['asset']} / {_f['leg']} | "
            f"{_f['fee_pips'] if _f['fee_pips'] is not None else '—'} | "
            f"{_f['fee_bps'] if _f['fee_bps'] is not None else '—'} | "
            f"{_f['block']} | **{_f['status']}**"
            f"{' — ' + _f['error'] if _f.get('error') else ''} |"
        )
    if not (report.get("live_aero_fees") or {}).get("fees"):
        lines.append(
            f"| — | — | — | — | — | "
            f"no live Aero fee read: "
            f"{(report.get('live_aero_fees') or {}).get('rpc', 'unknown')} |"
        )
    lines += [
        "",
        "## Simulations",
        "",
        "Two routes per asset (cost-model split, Dec 11, 2026). Atomic: "
        "Aave + two DEX fees, no CEX taker. CEX-DEX: one DEX fee + CEX "
        "taker, no Aave. The $10,000 headline size is kept for "
        "comparability; see Sizing below for the depth-capped size. "
        "This table is the 8.3 bps volatile STRESS case for Aero legs "
        "(the default). The live-fee sims are in the next table.",
        "",
        "| Asset | Route | Spread | Gross | Aave fee | DEX fee | CEX fee | Slippage | Gas | Net (break-even) | Fires? | Verdict |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for s in report["simulations"]:
        lines.append(
            f"| {s['asset']} | {s.get('route', '—')} | {s['observed_spread_bps']} bps | "
            f"${s['gross_gain_usd']} | ${s['aave_fee_usd']} | "
            f"${s['dex_pool_fee_usd']} | ${s['cex_taker_fee_usd']} | "
            f"${s['slippage_usd']} | ${s['gas_usd']} | "
            f"**${s['net_usd']}** ({s['net_bps']} bps, BE {s['breakeven_spread_bps']} bps) | "
            f"{'FIRES' if s['fires_to_next_stage'] else 'no'} | {s['verdict']} |"
        )
    lines += [
        "",
        "## Live-fee simulations (alongside the stress case)",
        "",
        "Same spreads, same routes, same $10,000 size — but Aero legs "
        "at their LIVE `fee()` read at the run's block (see Live Aero "
        "fees above) instead of the 8.3 bps volatile case. Atomic pays "
        "leg1 + leg2; CEX-DEX pays leg1 only. The stress-case table "
        "above is still the default; this table never replaces it.",
        "",
        "| Asset | Route | Legs (bps) | Net (break-even) | Fires? | Optimal size / net |",
        "|---|---|---|---|---|---|",
    ]
    for s in report.get("live_fee_simulations") or []:
        lines.append(
            f"| {s['asset']} | {s.get('route', '—')} | "
            f"{s.get('leg1_fee_bps')}/{s.get('leg2_fee_bps')} | "
            f"**${s['net_usd']}** ({s['net_bps']} bps, BE {s['breakeven_spread_bps']} bps) | "
            f"{'FIRES' if s['fires_to_next_stage'] else 'no'} | "
            f"${s.get('optimal_size_usd', 0):,.0f} / ${s.get('optimal_net_usd')} |"
        )
    if not report.get("live_fee_simulations"):
        lines.append("No live-fee simulations — no spread was simulated this run.")
    plf = report.get("per_leg_fees") or []
    lines += [
        "",
        "## Per-leg fees (Dec 11, 2026)",
        "",
        "Atomic pays leg1 + leg2 (primary + second venue); CEX-DEX "
        "pays leg1 only. A 30 bps leg is charged at 30 bps — never "
        "silently at the flat 5 bps. This table is the 8.3 bps "
        "volatile STRESS case for Aero legs; the live-fee sims (Aero "
        "legs at their live `fee()` read) are in the table above. "
        "The execution-pool column is the ETH alternative "
        "only: what the same spread would net on the 0.05% pool "
        "(5 bps) instead of the 0.3% price-reference pool.",
        "",
        "| Asset | Leg1 fee | Leg2 fee | Exec-pool fee | Exec-pool net (atomic) |",
        "|---|---|---|---|---|",
    ]
    for s in report["simulations"]:
        ep = s.get("execution_pool")
        ep_fee = f"{ep['fee_bps']} bps" if ep else "—"
        ep_net = f"${ep['net_usd']} (BE {ep['breakeven_spread_bps']} bps)" if ep else "—"
        lines.append(
            f"| {s['asset']} [{s.get('route', '—')}] | "
            f"{s.get('leg1_fee_bps')} bps | {s.get('leg2_fee_bps')} bps | "
            f"{ep_fee} | {ep_net} |"
        )
    for p in plf:
        lines.append(
            f"- {p['asset']}: leg1 {p['leg1_fee_bps']} bps "
            f"({p['leg1_source']}); leg2 {p['leg2_fee_bps']} bps "
            f"({p['leg2_source']})"
            + (f"; execution pool {p['execution_pool']['fee_bps']} bps "
               f"({p['execution_pool']['note']})" if p.get("execution_pool") else "")
        )
    lines += [
        "",
        "## Sizing (paper-only)",
        "",
        "Grid $100–$10,000. Caps: size <= 1% of the observed DEX leg's "
        "liquidity, modelled impact <= 1/3 of gross spread. Impact is a "
        "coarse proxy (see sizing note in the report JSON); the Quoter "
        "is the real measurement.",
        "",
        "| Asset | Route | Liquidity | Optimal size | Net at optimal | Impact | Recommendation |",
        "|---|---|---|---|---|---|---|",
    ]
    for s in report["simulations"]:
        liq = s.get("dex_liquidity_usd")
        liq_str = f"${liq:,.0f}" if liq is not None else "—"
        lines.append(
            f"| {s['asset']} | {s.get('route', '—')} | {liq_str} | "
            f"${s.get('optimal_size_usd', 0):,.0f} | "
            f"${s.get('optimal_net_usd')} | "
            f"{s.get('optimal_impact_bps')} bps | "
            f"{s.get('size_recommendation', '')}"
            f"{' — ' + s['size_cap_reason'] if s.get('size_cap_reason') else ''} |"
        )
    lines += [
        "",
        "## Exact two-leg primary (atomic) + one-leg exact diagnostic",
        "",
        "Atomic primary (Dec 12, 2026): sequential exact two-leg "
        "round trip, both pools at the pinned block, exact impact + "
        "2 bps buffer; proxy net and old 10 bps floor are diagnostics "
        "in the JSON. Table below is the one-leg exact diagnostic; "
        "per-sim exact_two_leg carries the primary net/size, "
        "same-block gap and excess_gap_bps.",
        "",
        "| Asset | Fee basis | Route | Pool (state) | Direction | Exact optimal size | Net at exact optimal | Exact impact | Proxy optimal size | Recommendation |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for s in (report["simulations"]
              + (report.get("live_fee_simulations") or [])):
        ex = s.get("exact_impact_sizing") or {}
        lines.append(
            f"| {s['asset']} | {s.get('fee_basis', '—')} | "
            f"{s.get('route', '—')} | {ex.get('pool')} "
            f"({ex.get('state_status')}"
            f"{' — ' + str(ex.get('state_error')) if ex.get('state_error') else ''}) | "
            f"{ex.get('token_in', '—')}->{ex.get('token_out', '—')} | "
            f"${s.get('exact_optimal_size_usd', 0):,.0f} | "
            f"${s.get('exact_optimal_net_usd')} | "
            f"{s.get('exact_optimal_impact_bps')} bps | "
            f"${s.get('optimal_size_usd', 0):,.0f} | "
            f"{ex.get('recommendation', '')} |")
    rejected = report.get("rejected_opportunities") or []
    lines += [
        "",
        "## Rejected (sanity check)",
        "",
    ]
    if rejected:
        lines += [
            "| Asset | Spread | DEX | DEX 2 | CEX median | Liquidity | Reason |",
            "|---|---|---|---|---|---|---|",
        ]
        for r in rejected:
            lines.append(
                f"| {r['asset']} | {r['observed_spread_bps']} bps | "
                f"{r['dex_price_usd']} | {r['dex_price_2_usd']} | "
                f"{r['cex_median_usd']} | {r['dex_liquidity_usd']} | {r['reason']} |"
            )
    else:
        lines.append("None — no spreads were rejected by the sanity check.")
    observed = report.get("observed_only") or []
    lines += [
        "",
        "## Observed only (no simulation)",
        "",
        "Watch-only (NVDAc) and DEX-DEX-only (BTCETH) assets are "
        "observed, never simulated: no CEX leg, no flash loan, no trade.",
        "",
    ]
    if observed:
        lines += [
            "| Asset | DEX | 2nd DEX | Cross-venue spread | Venue fees live (primary / secondary) | Excess gap live | Liquidity | Note |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for o in observed:
            lines.append(
                f"| {o['asset']} | {o['dex_price_usd']} | "
                f"{o['dex_secondary_price_usd']} | "
                f"{o['dex_dex_spread_bps']} bps | "
                f"{(o.get('venue_fees') or {}).get('live', {}).get('leg1_bps')} / "
                f"{(o.get('venue_fees') or {}).get('live', {}).get('leg2_bps')} bps | "
                f"{(o.get('venue_fees') or {}).get('live', {}).get('dex_dex_excess_gap_bps')} bps | "
                f"{o['dex_liquidity_usd']} / {o['dex_secondary_liquidity_usd']} | "
                f"{o['reason']} |"
            )
    else:
        lines.append("None.")
    lines += [
        "",
        "## Assumptions (explicit, not measured)",
        "",
        f"- DEX pool fee {report['assumptions']['dex_pool_fee_bps']} bps, "
        f"CEX taker fee {report['assumptions']['cex_taker_fee_bps']} bps, "
        f"slippage {report['assumptions']['slippage_bps']} bps, "
        f"gas {report['assumptions']['gas_units']:,} units.",
        "",
        f"Risk: {report['risk']['verdict']} (composite "
        f"{report['risk']['composite']}). {report['risk']['reasoning']}",
        "",
        "> PAPER ONLY — no funds moved, no orders placed, no wallet "
        "involved, nothing broadcast. Simulated results are not profit.",
        "",
    ]
    return "\n".join(lines)


def ledger_summary():
    if not os.path.exists(LEDGER_PATH):
        return {"simulations": 0, "wins": 0, "losses": 0, "rejected": 0,
                "total_paper_pnl_usd": 0.0, "by_route": {}, "entries": []}
    entries = []
    with open(LEDGER_PATH) as f:
        for line in f:
            line = line.strip()
            if line:
                entries.append(json.loads(line))
    # Rejected opportunities are not wins or losses — they were never
    # simulated. (Before the Dec 11 route split they also carried
    # net_usd None, which crashed this sum; None is now treated as 0.)
    traded = [e for e in entries if not e.get("rejected")]
    rejected = [e for e in entries if e.get("rejected")]
    wins = [e for e in traded if e.get("profitable")]
    losses = [e for e in traded if not e.get("profitable")]
    total = round(sum((e.get("net_usd") or 0.0) for e in traded), 4)
    by_route = {}
    # Pre-split ledger entries have no "route" field (None); group them
    # as "legacy" so sorting never mixes None with str.
    for route in sorted({e.get("route") or "legacy" for e in traded}):
        rs = [e for e in traded if (e.get("route") or "legacy") == route]
        by_route[str(route)] = {
            "simulations": len(rs),
            "wins": sum(1 for e in rs if e.get("profitable")),
            "total_paper_pnl_usd": round(
                sum((e.get("net_usd") or 0.0) for e in rs), 4),
        }
    return {
        "simulations": len(traded),
        "wins": len(wins),
        "losses": len(losses),
        "rejected": len(rejected),
        "total_paper_pnl_usd": total,
        "by_route": by_route,
        "note": ("Totals sum across routes and fee bases (stress vs "
                 "live); the same observed spread is simulated once per "
                 "route per fee basis, so the total double-counts one "
                 "observation. It is not a tradable P&L."),
        "entries": entries,
    }


def main(argv):
    if len(argv) < 2:
        print("usage: paper_arbitrage.py simulate [--size USD] [--threshold BPS] [--min-profit USD] | ledger",
              file=sys.stderr)
        sys.exit(2)
    cmd = argv[1]
    if cmd == "ledger":
        s = ledger_summary()
        print(f"Paper ledger: {s['simulations']} simulations, "
              f"{s['wins']} wins, {s['losses']} losses, "
              f"{s['rejected']} rejected, "
              f"total paper P&L ${s['total_paper_pnl_usd']}")
        for route, b in sorted(s["by_route"].items()):
            print(f"  route {route}: {b['simulations']} sims, {b['wins']} wins, "
                  f"P&L ${b['total_paper_pnl_usd']}")
        print(f"  ({s.get('note', '')})")
        for e in s["entries"]:
            if e.get("rejected"):
                print(f"  {e['timestamp_utc'][:19]} {e['pair']:8} "
                      f"spread {e['spread_bps']:>7} bps REJECTED: "
                      f"{e.get('rejection_reason', '')}")
                continue
            print(f"  {e['timestamp_utc'][:19]} {e['pair']:8} "
                  f"[{e.get('route', '?'):7}] "
                  f"spread {e['spread_bps']:>7} bps size ${e['size_usd']:>8,.0f} "
                  f"net ${e['net_usd']:>8} ({'WIN' if e['profitable'] else 'loss'})")
    elif cmd == "simulate":
        size = DEFAULT_SIZE_USD
        threshold = DEFAULT_THRESHOLD_BPS
        min_profit = DEFAULT_MIN_PROFIT_USD
        if "--size" in argv:
            size = float(argv[argv.index("--size") + 1])
        if "--threshold" in argv:
            threshold = float(argv[argv.index("--threshold") + 1])
        if "--min-profit" in argv:
            min_profit = float(argv[argv.index("--min-profit") + 1])
        report, json_path, md_path = paper_run(size, threshold, min_profit)
        lr = report["live_reads"]
        print(f"Aave fee: {lr['aave_fee_bps']} bps [{lr['aave_fee_status']}] "
              f"via {lr['aave_fee_rpc']} | "
              f"gas: {lr['gas_price_gwei']} gwei | "
              f"block time: {lr['block_time_s']} s")
        for _addr, _f in (report.get("live_aero_fees") or {}).get("fees", {}).items():
            print(f"Live Aero fee {_f['pool_name']} ({_f['asset']}/{_f['leg']}): "
                  f"{_f['fee_pips']} pips = {_f['fee_bps']} bps at block "
                  f"{_f['block']} [{_f['status']}] via {_f['rpc']}"
                  f"{' — ' + _f['error'] if _f.get('error') else ''}")
        for s in report["simulations"]:
            ep = s.get("execution_pool")
            ep_str = (f" | exec-pool net ${ep['net_usd']} "
                      f"(BE {ep['breakeven_spread_bps']} bps)"
                      if ep else "")
            print(f"{s['asset']} [{s['route']}] STRESS: spread {s['observed_spread_bps']} bps | "
                  f"legs {s.get('leg1_fee_bps')}/{s.get('leg2_fee_bps')} bps | "
                  f"gross ${s['gross_gain_usd']} | costs ${s['total_cost_usd']} | "
                  f"net ${s['net_usd']} ({s['net_bps']} bps, BE {s['breakeven_spread_bps']} bps){ep_str} | "
                  f"optimal_size=${s['optimal_size_usd']:,.0f} net_at_optimal=${s['optimal_net_usd']} | "
                  f"exact_optimal=${s.get('exact_optimal_size_usd', 0):,.0f} "
                  f"exact_net=${s.get('exact_optimal_net_usd')} "
                  f"exact_impact={s.get('exact_optimal_impact_bps')}bps "
                  f"(diagnostic; atomic primary is exact two-leg) | "
                  f"fires_to_next_stage={s['fires_to_next_stage']} "
                  f"(min-profit ${s['min_profit_usd']}, live ${LIVE_MIN_PROFIT_USD}) | {s['verdict']}")
        for s in report.get("live_fee_simulations") or []:
            ep = s.get("execution_pool")
            ep_str = (f" | exec-pool net ${ep['net_usd']} "
                      f"(BE {ep['breakeven_spread_bps']} bps)"
                      if ep else "")
            print(f"{s['asset']} [{s['route']}] LIVE-FEE: spread {s['observed_spread_bps']} bps | "
                  f"legs {s.get('leg1_fee_bps')}/{s.get('leg2_fee_bps')} bps | "
                  f"net ${s['net_usd']} ({s['net_bps']} bps, BE {s['breakeven_spread_bps']} bps){ep_str} | "
                  f"optimal_size=${s['optimal_size_usd']:,.0f} net_at_optimal=${s['optimal_net_usd']} | "
                  f"exact_optimal=${s.get('exact_optimal_size_usd', 0):,.0f} "
                  f"exact_net=${s.get('exact_optimal_net_usd')} "
                  f"exact_impact={s.get('exact_optimal_impact_bps')}bps "
                  f"(diagnostic; atomic primary is exact two-leg) | "
                  f"fires_to_next_stage={s['fires_to_next_stage']} | {s['verdict']}")
        for r in report["rejected_opportunities"]:
            print(f"{r['asset']}: spread {r['observed_spread_bps']} bps REJECTED: {r['reason']}")
        for o in report["observed_only"]:
            print(f"{o['asset']}: observed only (DEX ${o['dex_price_usd']} | "
                  f"2nd DEX ${o['dex_secondary_price_usd']} | cross-venue "
                  f"{o['dex_dex_spread_bps']} bps) — no simulation")
        print(f"report: {json_path}")
        print(f"summary: {md_path}")
        print("PAPER ONLY — no funds moved, no orders placed, no wallet involved.")
    else:
        print(f"unknown command: {cmd}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main(sys.argv)
