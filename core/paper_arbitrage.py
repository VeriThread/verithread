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
def _rpc(method, params):
    body = json.dumps({"jsonrpc": "2.0", "id": 1,
                       "method": method, "params": params}).encode()
    req = urllib.request.Request(BASE_RPC_URL, data=body,
                                 headers={"Content-Type": "application/json",
                                          "User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        out = json.load(resp)
    if "error" in out:
        raise RuntimeError(f"RPC {method} error: {out['error']}")
    return out["result"]


def read_aave_fee_bps():
    """Read FLASHLOAN_PREMIUM_TOTAL() from the Aave V3 Pool on Base.

    Returns (fee_bps, raw_value, source). On failure, returns the
    conservative fallback (9 bps) with source='fallback' — flagged
    everywhere it is used.
    """
    try:
        # Self-check: the selector must match the computed one.
        sel = "0x" + keccak256(b"FLASHLOAN_PREMIUM_TOTAL()").hex()[:8]
        if sel != FLASHLOAN_PREMIUM_TOTAL_SELECTOR:
            raise RuntimeError(f"selector self-check failed: {sel}")
        result = _rpc("eth_call", [{"to": AAVE_POOL_BASE,
                                    "data": FLASHLOAN_PREMIUM_TOTAL_SELECTOR},
                                   "latest"])
        raw = int(result, 16)
        # Aave PercentageMath: premium = amount * raw / 10000, so the
        # premium in basis points is exactly raw (raw=5 -> 5 bps = 0.05%).
        fee_bps = float(raw)
        return fee_bps, raw, "chain"
    except Exception as e:
        return FALLBACK_AAVE_FEE_BPS, None, f"fallback ({type(e).__name__}: {e})"


def read_gas_price_gwei():
    """Live L2 gas price in gwei, or the fallback (flagged)."""
    try:
        result = _rpc("eth_gasPrice", [])
        return int(result, 16) / 1e9, "chain"
    except Exception as e:
        return FALLBACK_GAS_PRICE_GWEI, f"fallback ({type(e).__name__})"


def read_block_time_s():
    """Measure Base block time from live block timestamps.

    Returns (seconds_per_block, latest_block, source). Falls back to
    the Denim 0.2s constant, flagged, if the read fails.
    """
    try:
        latest_hex = _rpc("eth_blockNumber", [])
        latest = int(latest_hex, 16)
        span = 10
        t_now = int(_rpc("eth_getBlockByNumber", [hex(latest), False])["timestamp"], 16)
        t_then = int(_rpc("eth_getBlockByNumber", [hex(latest - span), False])["timestamp"], 16)
        return (t_now - t_then) / span, latest, "chain"
    except Exception as e:
        return FALLBACK_BLOCK_TIME_S, None, f"fallback ({type(e).__name__})"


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
# Simulation
# ---------------------------------------------------------------------------
def simulate(spread_bps, size_usd, aave_fee_bps, gas_price_gwei,
             eth_price_usd, dex_pool_fee_bps=DEFAULT_DEX_POOL_FEE_BPS,
             cex_taker_fee_bps=DEFAULT_CEX_TAKER_FEE_BPS,
             slippage_bps=DEFAULT_SLIPPAGE_BPS,
             gas_units=DEFAULT_GAS_UNITS, asset="ETH",
             min_profit_usd=DEFAULT_MIN_PROFIT_USD):
    """Simulate one flash-loan round trip against an observed spread.

    Direction: buy where it is cheap, sell where it is dear. The spread
    is signed (DEX vs CEX median); either direction pays one DEX swap
    fee and one CEX taker fee. The CEX leg is PRICED, never executed —
    there is no CEX account here.

    Every intermediate is returned. A losing trade says so plainly.
    """
    gross_usd = size_usd * spread_bps / 10000.0
    aave_fee_usd = size_usd * aave_fee_bps / 10000.0
    dex_fee_usd = size_usd * dex_pool_fee_bps / 10000.0
    cex_fee_usd = size_usd * cex_taker_fee_bps / 10000.0
    slippage_usd = size_usd * slippage_bps / 10000.0
    gas_eth = gas_units * gas_price_gwei * 1e-9
    gas_usd = gas_eth * eth_price_usd
    total_cost_usd = aave_fee_usd + dex_fee_usd + cex_fee_usd + slippage_usd + gas_usd
    net_usd = gross_usd - total_cost_usd
    net_bps = net_usd / size_usd * 10000.0 if size_usd else 0.0
    # Break-even spread: the spread at which net is exactly zero.
    breakeven_bps = (aave_fee_bps + dex_pool_fee_bps + cex_taker_fee_bps
                     + slippage_bps + gas_usd / size_usd * 10000.0)
    return {
        "asset": asset,
        "size_usd": size_usd,
        "spread_bps_observed": spread_bps,
        "gross_gain_usd": round(gross_usd, 4),
        "aave_fee_bps": aave_fee_bps,
        "aave_fee_usd": round(aave_fee_usd, 4),
        "dex_pool_fee_bps": dex_pool_fee_bps,
        "dex_pool_fee_usd": round(dex_fee_usd, 4),
        "cex_taker_fee_bps": cex_taker_fee_bps,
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
        "profitable": net_usd > 0,
        "min_profit_usd": min_profit_usd,
        "fires_to_next_stage": net_usd >= min_profit_usd,
        "meets_live_min_profit": net_usd >= LIVE_MIN_PROFIT_USD,
        "verdict": ("PAPER PROFIT (simulated only)" if net_usd > 0
                    else "PAPER LOSS — fees and gas ate the spread"),
    }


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

    # Live reads, each with a flagged fallback.
    fee_bps, fee_raw, fee_source = read_aave_fee_bps()
    gas_gwei, gas_source = read_gas_price_gwei()
    block_time_s, latest_block, block_source = read_block_time_s()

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
    rejected = []
    for r in spread_report["assets"]:
        spread = r["dex_vs_cex_spread_bps"]
        if spread is None:
            continue
        # Sanity check, Dec 11, 2026: a rejected spread is recorded,
        # but never simulated and never fires to the next stage.
        if r.get("sanity_status") == "rejected":
            rej = {
                "asset": r["asset"],
                "observed_spread_bps": spread,
                "dex_price_usd": r["dex_price_usd"],
                "dex_price_2_usd": r.get("dex_price_2_usd"),
                "cex_median_usd": r["cex_median_usd"],
                "dex_liquidity_usd": r["dex_liquidity_usd"],
                "cex_max_min_spread_bps": r["cex_max_min_spread_bps"],
                "fetch_span_s": r.get("fetch_span_s"),
                "reason": r.get("sanity_reason"),
                "run_id": f"paper-{stamp}",
                "generated_at_utc": now.isoformat(),
                "fires_to_next_stage": False,
                "paper_only": True,
            }
            rejected.append(rej)
            append_ledger({
                "timestamp_utc": now.isoformat(),
                "run_id": f"paper-{stamp}",
                "pair": f"{r['asset']}/USD",
                "spread_bps": spread,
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
        # Simulate the largest-magnitude direction; the sign tells which
        # side is cheap. Costs are symmetric in this model.
        sim = simulate(abs(spread), size_usd, fee_bps, gas_gwei, eth_price,
                       asset=r["asset"], min_profit_usd=min_profit_usd)
        sim["spread_sign"] = "DEX cheaper than CEX" if spread < 0 else "DEX dearer than CEX"
        sim["observed_spread_bps"] = spread
        sim["above_threshold"] = abs(spread) >= threshold_bps
        sim["sanity_status"] = r.get("sanity_status", "ok")
        sim["sanity_reason"] = r.get("sanity_reason", "")
        simulations.append(sim)
        append_ledger({
            "timestamp_utc": now.isoformat(),
            "run_id": f"paper-{stamp}",
            "pair": f"{r['asset']}/USD",
            "spread_bps": spread,
            "size_usd": size_usd,
            "aave_fee_bps": fee_bps,
            "aave_fee_source": fee_source,
            "gas_price_gwei": gas_gwei,
            "gas_source": gas_source,
            "net_usd": sim["net_usd"],
            "net_bps": sim["net_bps"],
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
            "aave_pool_base": AAVE_POOL_BASE,
            "aave_fee_note": ("On-chain FLASHLOAN_PREMIUM_TOTAL() = 5, "
                              "PercentageMath /10000 -> 0.05% = 5 bps. "
                              "Fallback, if used, is the conservative 9 bps."),
            "gas_price_gwei": gas_gwei,
            "gas_source": gas_source,
            "block_time_s": block_time_s,
            "latest_block": latest_block,
            "block_time_source": block_source,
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
        "size_usd": size_usd,
        "threshold_bps": threshold_bps,
        "min_profit_usd": min_profit_usd,
        "live_min_profit_usd": LIVE_MIN_PROFIT_USD,
        "min_profit_note": ("Paper-test threshold lowered $10 -> $2 Dec 11, 2026 "
                            "per Taylor, to see pipeline fire. Live contract "
                            "default remains $10. $2 is below a viable edge."),
        "spread_report_id": spread_report["run_id"],
        "simulations": simulations,
        "rejected_opportunities": rejected,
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
        f"- Gas price: {report['live_reads']['gas_price_gwei']} gwei "
        f"({report['live_reads']['gas_source']}).",
        f"- Base block time: {report['live_reads']['block_time_s']} s "
        f"(latest block {report['live_reads']['latest_block']}). "
        f"600 blocks = {report['live_reads']['poll_window_600_blocks']['window_minutes']} min; "
        f"6,000 blocks = {report['live_reads']['poll_window_6000_blocks']['window_minutes']} min.",
        "",
        "## Simulations",
        "",
        "| Asset | Spread | Gross | Aave fee | DEX fee | CEX fee | Slippage | Gas | Net | Fires? | Verdict |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for s in report["simulations"]:
        lines.append(
            f"| {s['asset']} | {s['observed_spread_bps']} bps | "
            f"${s['gross_gain_usd']} | ${s['aave_fee_usd']} | "
            f"${s['dex_pool_fee_usd']} | ${s['cex_taker_fee_usd']} | "
            f"${s['slippage_usd']} | ${s['gas_usd']} | "
            f"**${s['net_usd']}** ({s['net_bps']} bps) | "
            f"{'FIRES' if s['fires_to_next_stage'] else 'no'} | {s['verdict']} |"
        )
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
        return {"simulations": 0, "wins": 0, "losses": 0,
                "total_paper_pnl_usd": 0.0, "entries": []}
    entries = []
    with open(LEDGER_PATH) as f:
        for line in f:
            line = line.strip()
            if line:
                entries.append(json.loads(line))
    wins = [e for e in entries if e.get("profitable")]
    losses = [e for e in entries if not e.get("profitable")]
    total = round(sum(e.get("net_usd", 0.0) for e in entries), 4)
    return {
        "simulations": len(entries),
        "wins": len(wins),
        "losses": len(losses),
        "total_paper_pnl_usd": total,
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
              f"total paper P&L ${s['total_paper_pnl_usd']}")
        for e in s["entries"]:
            print(f"  {e['timestamp_utc'][:19]} {e['pair']:8} "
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
        print(f"Aave fee: {lr['aave_fee_bps']} bps ({lr['aave_fee_source']}) | "
              f"gas: {lr['gas_price_gwei']} gwei | "
              f"block time: {lr['block_time_s']} s")
        for s in report["simulations"]:
            print(f"{s['asset']}: spread {s['observed_spread_bps']} bps | "
                  f"gross ${s['gross_gain_usd']} | costs ${s['total_cost_usd']} | "
                  f"net ${s['net_usd']} ({s['net_bps']} bps) | "
                  f"fires_to_next_stage={s['fires_to_next_stage']} "
                  f"(min-profit ${s['min_profit_usd']}, live ${LIVE_MIN_PROFIT_USD}) | {s['verdict']}")
        print(f"report: {json_path}")
        print(f"summary: {md_path}")
        print("PAPER ONLY — no funds moved, no orders placed, no wallet involved.")
    else:
        print(f"unknown command: {cmd}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main(sys.argv)
