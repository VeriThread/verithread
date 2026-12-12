#!/usr/bin/env python3
"""Verithread shadow mode for Base arbitrage — observe, simulate, record.

Shadow mode is the multi-cycle log the Dec 11, 2026 status review
called for: every cycle records, per asset, the feeds and their
timestamps, the spreads, the sanity verdict, the fees (chain read vs
fallback, labelled), both routes (atomic / cex-dex) on both fee bases
(8.3 bps Aero stress case and the live-fee route), the depth-capped
proxy sizing and the exact-impact sizing alongside it, and the
decision that WOULD have been taken — would_fire, rejected, no_trade,
observation_only, or no_data — with reasons. Rejections and losses
are recorded exactly like would-be wins; a log that only kept the
good cycles would prove nothing.

What this module is NOT, by design:
- SHADOW_ONLY = True, hard. There is no execution path in this file:
  no keys, no transaction construction, nothing sent anywhere.
  Every record carries execution.enabled = False. Flipping the flag
  changes nothing — live execution requires a separate, explicitly
  authorized module and Taylor's go-ahead per gate (paper -> testnet
  -> mainnet, section 8 decisions + capital).
- The observer is POLLING. The public WebSocket endpoint answers
  HTTP 405, so feeds are fetched sequentially over HTTP and the
  fetch span is recorded per asset. Nothing here claims event-speed
  observation; that needs a keyed WSS endpoint from Taylor (names
  only in this file: Chainstack / Alchemy / dRPC), entered by him
  through secure entry or a browser login he performs. No keyed URL
  is written here or in any record — RPCs are named by host only.

From the paper engine:
- $2 paper gate (DEFAULT_MIN_PROFIT_USD) decides would_fire.
- 8.3 bps Aero volatile stress case is the default fee basis; the
  live-fee route is reported alongside, never instead.
- Route-specific sanity (Dec 12, 2026): CEX-DEX keeps the legacy
  >15 bps rejection; atomic cross-venue disagreement is signal,
  flagged for same-block exact verification, never rejected for
  disagreement alone. Thin/stale protections kept; a route that is
  rejected or pending verification never would_fires.
- Exact two-leg sequential SwapMath at the pinned block is the
  PRIMARY atomic decision basis (exact impact + 2 bps buffer);
  proxy net, one-leg exact and the old 10 bps floor are
  diagnostics. CEX-DEX exact is labelling only.
- excess_gap_bps = |gap| - fee_A - fee_B logged per route/asset,
  including NVDAc/BTCETH venue fees (NVDAc other venue Uniswap
  0.3% = 30 bps).
- NVDAc (watch-only) and BTCETH (DEX-DEX only) are observation-only:
  recorded every cycle, never simulated.

New in shadow mode, reporting only:
- A dynamic threshold alongside the $2 gate: required net =
  max($10 live minimum, priority reserve + revert reserve). The
  reserves are explicit ASSUMPTIONS (see dynamic_threshold), not
  measurements, and would_fire_dynamic never overrides would_fire.

CLI:
    python3 shadow_mode.py cycle [--size USD] [--log PATH]
    python3 shadow_mode.py summary [--log PATH]
    python3 shadow_mode.py wss-status
    python3 shadow_mode.py selftest
"""
import json
import os
import statistics
import sys
from collections import Counter
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paper_arbitrage as pa
import spread_monitor

# Hard shadow-only switch. Flipping this does NOT enable execution:
# there is no execution code in this module to enable.
SHADOW_ONLY = True

# Schema v2 (Dec 12, 2026, fee-band + exact two-leg batch): additive
# fields (spreads.excess gaps, sanity.by_route, fees.venue_fees,
# per-sim fee_band/excess/route_sanity/exact_two_leg/primary net).
# v1 records lack them; read_shadow_log/summarize handle both via
# .get(). Atomic would_fire basis: exact two-leg primary only.
SCHEMA_VERSION = 2
SHADOW_DIR = os.path.expanduser("~/workspace/verithread-core/shadow-mode")
LOG_PATH = os.path.join(SHADOW_DIR, "shadow-log.jsonl")
REPORT_DIR = os.path.join(SHADOW_DIR, "reports")

PAPER_GATE_USD = pa.DEFAULT_MIN_PROFIT_USD      # $2 paper gate, unchanged
LIVE_MIN_PROFIT_USD = pa.LIVE_MIN_PROFIT_USD    # $10 live contract default
AERO_STRESS_BPS = spread_monitor.AERO_FEE_VOLATILE_BPS  # 8.3 bps, unchanged

# Dynamic-threshold reserve defaults. ASSUMPTIONS, not measurements —
# placeholders to calibrate from shadow-log and Sepolia data:
# - priority reserve $7.50: at the $10k size cap that is 7.5 bps of
#   edge assumed spent winning inclusion against competing flow.
#   Base gas itself is ~0.006 gwei; the auction, not base gas, is
#   the binding cost (status review, Dec 11, 2026).
# - revert reserve $5.00: expected burn per attempt, e.g. a 25%
#   revert probability times a $20 failed-attempt cost. Neither
#   input has been measured yet; both are stated so they can be
#   argued with and replaced by data.
DEFAULT_PRIORITY_RESERVE_USD = 7.5
DEFAULT_REVERT_RESERVE_USD = 5.0

# Keyed WSS providers, in the established failover order. NAMES AND
# HOSTS ONLY: a keyed endpoint URL is a secret and is never written
# in this file, in a record, in chat, or in memory. When Taylor
# provides access, each endpoint value arrives through secure entry
# or a protected local environment outside the repo, under exactly
# these variable names. Daytona is deliberately absent: it is a
# dev/sandbox host (a possible shadow runner or relay host), not a
# Base RPC provider, and is never a chain-data endpoint.
WSS_PROVIDERS = [
    {"provider": "chainstack", "role": "primary",
     "env_var": "VERITHREAD_WSS_CHAINSTACK",
     "host": "base-mainnet.core.chainstack.com"},
    {"provider": "alchemy", "role": "secondary",
     "env_var": "VERITHREAD_WSS_ALCHEMY",
     "host": "base-mainnet.g.alchemy.com"},
    {"provider": "drpc", "role": "failover",
     "env_var": "VERITHREAD_WSS_DRPC",
     "host": "lb.drpc.live"},
]


def wss_env_status():
    """Configured / not-configured per WSS provider, by NAME only.

    Reports the provider, role, environment variable name and host,
    and whether a value is present in the environment. The value
    itself is never returned, logged, or included in any record —
    presence is the only fact this function will state.
    """
    return [{
        "provider": p["provider"],
        "role": p["role"],
        "env_var": p["env_var"],
        "host": p["host"],
        "configured": bool(os.environ.get(p["env_var"])),
    } for p in WSS_PROVIDERS]


EXECUTION_DISABLED = {
    "enabled": False,
    "mode": "shadow",
    "note": ("shadow only — decision recorded, nothing executed; "
             "this module has no execution path"),
}

STALENESS_NOTE = (
    "polling observer, not websocket: feeds fetched sequentially "
    "over HTTP (public WSS blocked, HTTP 405); fetch_span_s is the "
    "span between first and last feed fetch for this asset, and "
    "quotes inside that span may not be simultaneous"
)


def _source_kind(source):
    """'chain' for a chain read, 'fallback' for anything else."""
    return "chain" if str(source or "").startswith("chain") else "fallback"


def dynamic_threshold(size_usd, breakeven_bps, net_usd=None,
                      base_min_profit_usd=LIVE_MIN_PROFIT_USD,
                      priority_reserve_usd=DEFAULT_PRIORITY_RESERVE_USD,
                      revert_reserve_usd=DEFAULT_REVERT_RESERVE_USD):
    """Dynamic minimum-profit threshold, shadow reporting only.

    required_net_usd = max(base_min_profit_usd,
                           priority_reserve_usd + revert_reserve_usd)
    required_gross_spread_bps = breakeven_bps
                                + required_net_usd / size_usd * 10000

    The base is the $10 live contract minimum. The reserves are
    parameters with documented default ASSUMPTIONS (see the
    constants above): the priority reserve stands in for the
    inclusion auction and the revert reserve for expected failed-
    attempt burn, neither of which the paper cost model charges.
    This threshold is reported ALONGSIDE the $2 paper gate; it does
    not change would_fire, sizing, or any existing decision.
    """
    if size_usd is None or size_usd <= 0:
        raise ValueError(f"size_usd must be positive, got {size_usd!r}")
    if breakeven_bps is None:
        raise ValueError("breakeven_bps is required")
    for name, value in (("base_min_profit_usd", base_min_profit_usd),
                        ("priority_reserve_usd", priority_reserve_usd),
                        ("revert_reserve_usd", revert_reserve_usd)):
        if value is None or value < 0:
            raise ValueError(f"{name} must be >= 0, got {value!r}")
    reserves_usd = priority_reserve_usd + revert_reserve_usd
    required_net_usd = max(base_min_profit_usd, reserves_usd)
    required_gross_bps = breakeven_bps + required_net_usd / size_usd * 10000.0
    return {
        "base_min_profit_usd": base_min_profit_usd,
        "priority_reserve_usd": priority_reserve_usd,
        "revert_reserve_usd": revert_reserve_usd,
        "reserves_usd": round(reserves_usd, 4),
        "required_net_usd": round(required_net_usd, 4),
        "required_gross_spread_bps": round(required_gross_bps, 2),
        "net_usd": net_usd,
        "shortfall_usd": (round(required_net_usd - net_usd, 4)
                          if net_usd is not None else None),
        "would_fire_dynamic": (net_usd >= required_net_usd
                               if net_usd is not None else None),
        "assumptions": (
            "ASSUMPTIONS, not measurements: priority reserve stands "
            "in for the inclusion auction, revert reserve for "
            "expected failed-attempt burn; calibrate from shadow "
            "and Sepolia data before trusting either number"),
    }


# ---------------------------------------------------------------------------
# Simulation construction (pure given live_reads; mirrors paper_run)
# ---------------------------------------------------------------------------
def build_simulations_for_asset(asset_report, live_reads, exact_entry=None,
                                size_usd=pa.DEFAULT_SIZE_USD,
                                min_profit_usd=PAPER_GATE_USD):
    """Both routes x both fee bases for one tradable asset.

    Mirrors paper_arbitrage.paper_run() exactly: stress basis first
    (8.3 bps Aero volatile case, the default), live-fee basis
    alongside; execution-pool alternative where one exists; proxy
    optimal sizing and exact-impact sizing alongside each other.
    Pure: every live value arrives in live_reads / exact_entry.
    Returns [] when the asset must not be simulated (observation-
    only, no spread, sanity rejected, or no ETH price to price gas).
    """
    if asset_report.get("watch_only") or asset_report.get("dex_dex_only"):
        return []
    spread = asset_report.get("dex_vs_cex_spread_bps")
    if spread is None:
        return []
    # Route-specific: build diagnostic sims even when CEX-DEX is
    # rejected (atomic may be same-block verified); eligibility to
    # fire is per-route in _normalize_sim/_decide, never assumed.
    eth_price = live_reads.get("eth_price_usd")
    if not eth_price:
        return []
    fee_bps = live_reads["aave_fee_bps"]
    gas_gwei = live_reads["gas_gwei"]
    live_aero = live_reads.get("live_aero_fees") or {"fees": {}}
    latest_block = live_reads.get("block_number")

    leg1, leg2, leg1_src, leg2_src = pa.resolve_leg_fees(asset_report)
    live_leg1, live_leg2, live_leg1_src, live_leg2_src = \
        pa.resolve_leg_fees_live(asset_report, live_aero)
    exec_alt = pa.execution_pool_alternative(asset_report["asset"], leg1)
    bases = [
        ("stress", leg1, leg2, leg1_src, leg2_src),
        ("live", live_leg1, live_leg2, live_leg1_src, live_leg2_src),
    ]
    sims = []
    for fee_basis, f_leg1, f_leg2, f_leg1_src, f_leg2_src in bases:
        leg_sources = f"leg1: {f_leg1_src}; leg2: {f_leg2_src}"
        both = pa.simulate_both(
            abs(spread), size_usd, fee_bps, gas_gwei, eth_price,
            asset=asset_report["asset"], min_profit_usd=min_profit_usd,
            leg1_fee_bps=f_leg1, leg2_fee_bps=f_leg2,
            leg_fee_sources=leg_sources)
        for route_name in ("atomic", "cex-dex"):
            sim = dict(both[route_name])
            sim["fee_basis"] = fee_basis
            sim["observed_spread_bps"] = spread
            sim["sizes_considered_usd"] = list(pa.SIZING_GRID_USD)
            if exec_alt is not None:
                exec_fee, exec_note = exec_alt
                exec_sim = pa.simulate(
                    abs(spread), size_usd, fee_bps, gas_gwei, eth_price,
                    asset=asset_report["asset"],
                    min_profit_usd=min_profit_usd, route=route_name,
                    leg1_fee_bps=exec_fee, leg2_fee_bps=f_leg2,
                    leg_fee_sources=(f"leg1 (execution pool): {exec_note}; "
                                     f"leg2: {f_leg2_src}"))
                sim["execution_pool"] = {
                    "fee_bps": exec_fee,
                    "net_usd": exec_sim["net_usd"],
                    "net_bps": exec_sim["net_bps"],
                    "breakeven_spread_bps": exec_sim["breakeven_spread_bps"],
                    "note": exec_note,
                }
            else:
                sim["execution_pool"] = None
            sizing = pa.optimal_size_usd(
                abs(spread), asset_report.get("dex_liquidity_usd"),
                route_name, fee_bps, gas_gwei, eth_price,
                asset=asset_report["asset"], min_profit_usd=min_profit_usd,
                leg1_fee_bps=f_leg1, leg2_fee_bps=f_leg2,
                leg_fee_sources=leg_sources)
            sim["optimal_size_usd"] = sizing["optimal_size_usd"]
            sim["optimal_net_usd"] = sizing["optimal_net_usd"]
            sim["optimal_impact_bps"] = sizing["optimal_impact_bps"]
            sim["size_recommendation"] = sizing["recommendation"]
            sim["size_cap_reason"] = sizing["size_cap_reason"]
            entry = exact_entry or {}
            try:
                exact = pa.exact_impact_sizing(
                    spread, asset_report.get("dex_liquidity_usd"),
                    route_name, fee_bps, gas_gwei, eth_price,
                    asset=asset_report["asset"],
                    pool=entry.get("pool"), venue=entry.get("venue"),
                    state=entry.get("state"),
                    state_status=entry.get(
                        "status", "unavailable — no block read"),
                    state_error=entry.get("error"), block=latest_block,
                    asset_price_usd=(asset_report.get("dex_price_usd")
                                     or asset_report.get("cex_median_usd")),
                    min_profit_usd=min_profit_usd,
                    leg1_fee_bps=f_leg1, leg2_fee_bps=f_leg2,
                    leg_fee_sources=leg_sources)
            except Exception as e:
                exact = {
                    "state_status": "error",
                    "state_error": f"{type(e).__name__}: {e}",
                    "pool": None, "venue": None, "block": latest_block,
                    "exact_optimal_size_usd": 0.0,
                    "exact_optimal_net_usd": None,
                    "exact_optimal_impact_bps": None,
                    "recommendation": ("EXACT-IMPACT UNAVAILABLE — "
                                       f"{type(e).__name__}: {e}; proxy "
                                       "sizing/decision unchanged"),
                }
            sim["exact_impact_sizing"] = exact
            # Route sanity + exact two-leg primary (Dec 12, 2026).
            routes = pa.route_sanity(
                asset_report, exact_entry=exact_entry,
                leg1_fee_bps=f_leg1, leg2_fee_bps=f_leg2)
            sim["sanity_by_route"] = routes
            sim["route_sanity"] = routes[route_name]
            sim["venue_fees"] = pa.venue_fees(asset_report, live_aero)
            sim["proxy_net_usd"] = sim["net_usd"]
            if route_name == "atomic":
                try:
                    two_leg = pa.exact_two_leg_sizing(
                        asset_report["asset"],
                        asset_report.get("dex_liquidity_usd"),
                        asset_report.get("dex_secondary_liquidity_usd"),
                        fee_bps, gas_gwei, eth_price,
                        exact_entry=exact_entry, fee_basis=fee_basis,
                        min_profit_usd=min_profit_usd)
                except Exception as e:
                    two_leg = {"decision_basis": "exact_two_leg_primary",
                               "state_status": "error",
                               "primary_net_usd": None,
                               "primary_size_usd": 0.0,
                               "recommendation": (
                                   "EXACT TWO-LEG UNAVAILABLE — "
                                   f"{type(e).__name__}: {e}; atomic "
                                   "cannot would_fire")}
                sim["exact_two_leg"] = two_leg
                sim["primary_net_usd"] = two_leg.get("primary_net_usd")
                sim["primary_size_usd"] = two_leg.get("primary_size_usd")
                sim["decision_basis"] = "exact_two_leg_primary"
            else:
                sim["exact_two_leg"] = None
                sim["primary_net_usd"] = sim["net_usd"]
                sim["primary_size_usd"] = size_usd
                sim["decision_basis"] = (
                    "proxy_primary_cex_dex_exact_labelling_only")
            sims.append(sim)
    return sims


def _normalize_sim(sim, dynamic_params=None):
    """One simulation in shadow-record schema.

    Accepts a paper_arbitrage.simulate() dict (as enriched by
    build_simulations_for_asset) and fills the gate / dynamic
    fields here, in one place, so the $2 gate and the dynamic
    threshold are computed identically for live and synthetic sims.
    """
    net = sim.get("net_usd")
    size = sim.get("size_usd")
    breakeven = sim.get("breakeven_spread_bps", sim.get("breakeven_bps"))
    exact = sim.get("exact_impact_sizing") or {}
    two_leg = sim.get("exact_two_leg") or {}
    # Primary net: exact two-leg for atomic built sims; legacy /
    # synthetic sims without a decision basis keep net_usd.
    if sim.get("decision_basis") == "exact_two_leg_primary":
        primary_net = sim.get("primary_net_usd",
                              two_leg.get("primary_net_usd"))
    else:
        primary_net = sim.get("primary_net_usd", net)
    route_sanity = sim.get("route_sanity") or {}
    eligible = route_sanity.get("eligible_to_fire", True)
    dyn = None
    if size and breakeven is not None:
        dyn = dynamic_threshold(size, breakeven, net_usd=primary_net,
                                **(dynamic_params or {}))
    return {
        "route": sim.get("route"),
        "fee_basis": sim.get("fee_basis"),
        "size_usd": size,
        "sizes_considered_usd": sim.get("sizes_considered_usd",
                                        list(pa.SIZING_GRID_USD)),
        "spread_bps_observed": sim.get("observed_spread_bps",
                                       sim.get("spread_bps_observed")),
        "gross_usd": sim.get("gross_gain_usd", sim.get("gross_usd")),
        "costs_usd": {
            "aave": sim.get("aave_fee_usd"),
            "dex_pool": sim.get("dex_pool_fee_usd"),
            "cex_taker": sim.get("cex_taker_fee_usd"),
            "slippage": sim.get("slippage_usd"),
            "gas": sim.get("gas_usd"),
            "total": sim.get("total_cost_usd"),
        },
        "costs_bps": {
            "aave_applied": sim.get("aave_fee_applied_bps"),
            "leg1": sim.get("leg1_fee_bps"),
            "leg2": sim.get("leg2_fee_bps"),
            "dex_total": sim.get("dex_fee_total_bps"),
            "cex_taker_applied": sim.get("cex_taker_fee_applied_bps"),
            "slippage": sim.get("slippage_bps"),
        },
        "net_usd": net,
        "net_bps": sim.get("net_bps"),
        "primary_net_usd": primary_net,
        "primary_size_usd": sim.get("primary_size_usd", size),
        "proxy_net_usd": sim.get("proxy_net_usd", net),
        "decision_basis": sim.get("decision_basis",
                                  "legacy_net_usd"),
        "fee_band": sim.get("fee_band"),
        "excess_gap_bps": sim.get("excess_gap_bps"),
        "route_sanity": route_sanity or None,
        "eligible_to_fire": bool(eligible),
        "breakeven_bps": breakeven,
        "fires_2usd_gate": bool(eligible and primary_net is not None
                                and primary_net >= PAPER_GATE_USD),
        "min_profit_usd": PAPER_GATE_USD,
        "meets_live_min_profit": bool(
            eligible and primary_net is not None
            and primary_net >= LIVE_MIN_PROFIT_USD),
        "dynamic_threshold": dyn,
        "would_fire_dynamic": bool(dyn and dyn["would_fire_dynamic"]),
        "optimal_proxy": {
            "size_usd": sim.get("optimal_size_usd"),
            "net_usd": sim.get("optimal_net_usd"),
            "impact_bps": sim.get("optimal_impact_bps"),
            "recommendation": sim.get("size_recommendation"),
            "size_cap_reason": sim.get("size_cap_reason"),
        },
        "exact": {
            "optimal_size_usd": exact.get("exact_optimal_size_usd"),
            "optimal_net_usd": exact.get("exact_optimal_net_usd"),
            "optimal_impact_bps": exact.get("exact_optimal_impact_bps"),
            "state_status": exact.get("state_status"),
            "state_error": exact.get("state_error"),
            "pool": exact.get("pool"),
            "venue": exact.get("venue"),
            "block": exact.get("block"),
            "recommendation": exact.get("recommendation"),
        },
        "exact_two_leg": ({
            "primary_net_usd": two_leg.get("primary_net_usd"),
            "primary_size_usd": two_leg.get("primary_size_usd"),
            "optimal_impact_bps": two_leg.get(
                "exact_optimal_impact_bps"),
            "direction": two_leg.get("exact_optimal_direction"),
            "same_block_gap_bps": two_leg.get("same_block_gap_bps"),
            "excess_gap_bps": two_leg.get("excess_gap_bps"),
            "buffer_bps": two_leg.get("buffer_bps"),
            "old_floor_net_usd": two_leg.get("old_floor_net_usd"),
            "state_status": two_leg.get("state_status"),
            "same_block_verified": two_leg.get("same_block_verified"),
            "block": two_leg.get("block"),
            "fee_leg1_bps": two_leg.get("fee_leg1_bps"),
            "fee_leg2_bps": two_leg.get("fee_leg2_bps"),
            "fee_note": two_leg.get("fee_note"),
            "recommendation": two_leg.get("recommendation"),
            "grid": two_leg.get("grid"),
        } if two_leg else None),
        "execution_pool_alternative": sim.get("execution_pool"),
        "unmodelled": sim.get("unmodelled"),
    }


# ---------------------------------------------------------------------------
# Pure record builder
# ---------------------------------------------------------------------------
def _leg_fees_section(asset_report, live_reads, provided):
    """Leg fees on both bases, with sources. Observation-only assets
    are never simulated; their VENUE fees are still logged (both
    venues, stress + live, with excess gap) for fee-band accounting,
    labelled observation-only so they imply no tradable leg."""
    if asset_report.get("watch_only") or asset_report.get("dex_dex_only"):
        live_aero = live_reads.get("live_aero_fees") or {"fees": {}}
        vf = pa.venue_fees(asset_report, live_aero)
        for basis in vf.values():
            basis["leg1_source"] += " (observation only — not simulated)"
            basis["leg2_source"] += " (observation only — not simulated)"
        return vf
    if provided:
        return provided
    leg1, leg2, src1, src2 = pa.resolve_leg_fees(asset_report)
    live_aero = live_reads.get("live_aero_fees") or {"fees": {}}
    l1, l2, lsrc1, lsrc2 = pa.resolve_leg_fees_live(asset_report, live_aero)
    return {
        "stress": {"leg1_bps": leg1, "leg2_bps": leg2,
                   "leg1_source": src1, "leg2_source": src2},
        "live": {"leg1_bps": l1, "leg2_bps": l2,
                 "leg1_source": lsrc1, "leg2_source": lsrc2},
    }


def _live_aero_for_asset(asset, live_reads):
    fees = ((live_reads.get("live_aero_fees") or {}).get("fees") or {})
    out = []
    for entry in fees.values():
        if entry.get("asset") != asset:
            continue
        out.append({
            "pool_name": entry.get("pool_name"),
            "pool_address": entry.get("pool_address"),
            "leg": entry.get("leg"),
            "fee_pips": entry.get("fee_pips"),
            "fee_bps": entry.get("fee_bps"),
            "status": entry.get("status"),
            "block": entry.get("block"),
            "error": entry.get("error"),
        })
    return sorted(out, key=lambda e: (e["leg"] or "", e["pool_name"] or ""))


def _decide(asset_report, sims):
    """Decision for one asset-cycle, route-specific (Dec 12, 2026).

    would_fire: any ELIGIBLE route/fee-basis sim whose PRIMARY net
    (exact two-leg for atomic, proxy net for CEX-DEX) meets the $2
    gate. A route rejected by its sanity gate, or atomic pending
    same-block verification, never fires — but CEX-DEX rejection no
    longer rejects a same-block-verified atomic route, and atomic
    disagreement alone is never a rejection. Legacy synthetic sims
    without route sanity keep the old asset-level gate."""
    observation_only = bool(asset_report.get("watch_only")
                            or asset_report.get("dex_dex_only"))
    spread = asset_report.get("dex_vs_cex_spread_bps")
    sanity_status = asset_report.get("sanity_status")
    reasons = []
    routes = {}
    for sim in sims:
        rs = sim.get("route_sanity")
        if rs and sim.get("route"):
            routes[sim["route"]] = rs
    if not routes and asset_report.get("sanity_by_route"):
        routes = asset_report["sanity_by_route"]
    if not routes and not observation_only:
        # Legacy/synthetic sims without route sanity: derive verdicts
        # from the asset report so eligibility is still route-aware.
        try:
            routes = pa.route_sanity(asset_report)
        except Exception:
            routes = {}
    legacy_rejected = sanity_status == "rejected" and not routes
    eligible_sims = [
        sim for sim in sims
        if sim.get("eligible_to_fire", True)
        and routes.get(sim.get("route"), {}).get(
            "eligible_to_fire", True)
        and not legacy_rejected]
    fires_gate = any(sim["fires_2usd_gate"] for sim in eligible_sims)
    fires_dynamic = any(sim["would_fire_dynamic"]
                        for sim in eligible_sims)
    route_txt = "; ".join(
        f"{route}: {rs.get('status')} (excess "
        f"{rs.get('excess_gap_bps')} bps)"
        for route, rs in sorted(routes.items()))
    if observation_only:
        kind = ("watch-only" if asset_report.get("watch_only")
                else "DEX-DEX only")
        decision = "observation_only"
        reasons.append(f"{kind}: recorded every cycle, never simulated")
        if asset_report.get("dex_dex_spread_bps") is not None:
            reasons.append(
                f"cross-venue spread "
                f"{asset_report['dex_dex_spread_bps']} bps observed")
        if route_txt:
            reasons.append("route sanity: " + route_txt)
        fires_gate = fires_dynamic = False
    elif spread is None:
        decision = "no_data"
        reasons.append("no DEX-vs-CEX spread could be computed "
                       "(feed missing); nothing simulated")
        fires_gate = fires_dynamic = False
    elif not sims:
        if legacy_rejected or (routes and not any(
                rs.get("eligible_to_fire") for rs in routes.values())):
            decision = "rejected"
            reasons.append(
                "no route eligible to fire: "
                + (route_txt or asset_report.get("sanity_reason")
                   or "sanity rejected"))
        else:
            decision = "no_data"
            reasons.append("spread observed but no simulations were "
                           "built (e.g. no ETH price to price gas); "
                           "no decision claimed")
        fires_gate = fires_dynamic = False
    elif fires_gate:
        decision = "would_fire"
        firing = [sim for sim in eligible_sims
                  if sim["fires_2usd_gate"]]
        best = max(firing, key=lambda sim: (
            sim.get("primary_net_usd") is not None,
            sim.get("primary_net_usd") or 0.0))
        reasons.append(
            f"{best['route']}/{best['fee_basis']} primary net "
            f"${best.get('primary_net_usd')} ({best.get('decision_basis')}) "
            f">= ${PAPER_GATE_USD} paper gate at "
            f"${(best.get('primary_size_usd') or best['size_usd']):,.0f}")
        if route_txt:
            reasons.append("route sanity: " + route_txt)
        if sanity_status == "flagged":
            reasons.append(f"sanity flagged (not rejected): "
                           f"{asset_report.get('sanity_reason')}")
        reasons.append("would_fire is a shadow record only; "
                       "execution is disabled")
    elif legacy_rejected or not eligible_sims:
        decision = "rejected"
        reasons.append(
            "no route eligible to fire: "
            + (route_txt
               or f"sanity check rejected: "
                  f"{asset_report.get('sanity_reason') or 'no reason recorded'}"))
        for route, rs in sorted(routes.items()):
            reasons.append(f"{route}: {rs.get('reason')}")
        reasons.append("ineligible routes are recorded, never would_fire")
        fires_gate = fires_dynamic = False
    else:
        decision = "no_trade"
        nets = [sim["primary_net_usd"] for sim in eligible_sims
                if sim.get("primary_net_usd") is not None]
        if nets:
            reasons.append(f"best primary net ${max(nets)} < "
                           f"${PAPER_GATE_USD} paper gate on every "
                           "eligible route/fee basis")
        else:
            reasons.append("eligible simulations carry no primary "
                           "net (exact two-leg unavailable); "
                           "nothing fires")
        if route_txt:
            reasons.append("route sanity: " + route_txt)
    if decision in ("would_fire", "no_trade"):
        reasons.append(
            "dynamic threshold "
            + ("also met on at least one eligible route/fee basis"
               if fires_dynamic else
               "not met on any eligible route/fee basis")
            + " (reporting only; reserves are assumptions)")
    return {
        "decision": decision,
        "would_fire": decision == "would_fire",
        "would_fire_dynamic": bool(fires_dynamic
                                   and decision in ("would_fire",
                                                    "no_trade")),
        "fires_2usd_gate": bool(fires_gate
                                and decision == "would_fire"),
        "reasons": reasons,
        "execution": dict(EXECUTION_DISABLED),
    }

def build_shadow_records(spread_report, live_reads,
                         simulations_by_asset=None,
                         leg_fees_by_asset=None,
                         shadow_run_id=None,
                         cycle_started_at_utc=None,
                         dynamic_params=None):
    """One shadow record per asset per cycle. Pure: no network, no
    files, no clock unless the caller omits the id/timestamp.

    spread_report: spread_monitor-shaped dict with "assets".
    live_reads: aave_fee_bps/source/rpc, gas_gwei/source/rpc,
        block_number/source/rpc, block_time_s, eth_price_usd,
        live_aero_fees (read_live_aero_fees shape), size_usd.
    simulations_by_asset: {asset: [simulate() dicts]} as built by
        build_simulations_for_asset(); missing assets get [].
    """
    simulations_by_asset = simulations_by_asset or {}
    leg_fees_by_asset = leg_fees_by_asset or {}
    if cycle_started_at_utc is None:
        cycle_started_at_utc = datetime.now(timezone.utc).isoformat()
    if shadow_run_id is None:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        shadow_run_id = f"shadow-{stamp}"
    records = []
    for asset_report in spread_report.get("assets", []):
        asset = asset_report["asset"]
        observation_only = bool(asset_report.get("watch_only")
                                or asset_report.get("dex_dex_only"))
        raw_sims = simulations_by_asset.get(asset) or []
        if observation_only:
            raw_sims = []  # never simulated, even if a caller errs
        sims = [_normalize_sim(s, dynamic_params) for s in raw_sims]
        fetch_span = asset_report.get("fetch_span_s")
        block_time = live_reads.get("block_time_s")
        heads_missed = (round(fetch_span / block_time, 1)
                        if fetch_span is not None and block_time else None)
        feeds = {}
        for name, feed in (asset_report.get("feeds") or {}).items():
            feeds[name] = {
                "fetched_at_utc": feed.get("fetched_at_utc"),
                "status": feed.get("status"),
                "price": feed.get("price"),
                "kind": feed.get("kind"),
            }
        _live_aero = live_reads.get("live_aero_fees") or {"fees": {}}
        _venue_fees = pa.venue_fees(asset_report, _live_aero)
        _routes = {}
        for _sim in sims:
            if _sim.get("route_sanity") and _sim.get("route"):
                _routes[_sim["route"]] = _sim["route_sanity"]
        if len(_routes) < 2:
            _derived = pa.route_sanity(asset_report)
            for _route, _rs in _derived.items():
                _routes.setdefault(_route, _rs)
        record = {
            "schema_version": SCHEMA_VERSION,
            "shadow_run_id": shadow_run_id,
            "cycle_started_at_utc": cycle_started_at_utc,
            "spread_report_id": spread_report.get("run_id"),
            "asset": asset,
            "observation_only": observation_only,
            "watch_only": bool(asset_report.get("watch_only")),
            "dex_dex_only": bool(asset_report.get("dex_dex_only")),
            "paper_only": True,
            "shadow_only": True,
            "mode": "shadow",
            "size_usd": live_reads.get("size_usd", pa.DEFAULT_SIZE_USD),
            "feed_timestamps": feeds,
            "fetch_span_s": fetch_span,
            "staleness": {
                "observer": "polling",
                "websocket": False,
                "fetch_span_s": fetch_span,
                "block_time_s": block_time,
                "approx_heads_missed_during_fetch": heads_missed,
                "note": STALENESS_NOTE,
            },
            "block": {
                "number": live_reads.get("block_number"),
                "source": live_reads.get("block_source"),
                "source_kind": _source_kind(live_reads.get("block_source")),
                "rpc": live_reads.get("block_rpc"),
            },
            "prices": {
                "dex_usd": asset_report.get("dex_price_usd"),
                "dex_secondary_usd": asset_report.get(
                    "dex_secondary_price_usd"),
                "cex_median_usd": asset_report.get("cex_median_usd"),
                "dex_liquidity_usd": asset_report.get("dex_liquidity_usd"),
                "dex_secondary_liquidity_usd": asset_report.get(
                    "dex_secondary_liquidity_usd"),
                "eth_price_usd": live_reads.get("eth_price_usd"),
            },
            "spreads": {
                "dex_vs_cex_bps": asset_report.get("dex_vs_cex_spread_bps"),
                "dex_dex_cross_bps": asset_report.get("dex_dex_spread_bps"),
                "cex_dispersion_bps": asset_report.get(
                    "cex_max_min_spread_bps"),
                # Fee-band excess (live venue fees; unknown labelled
                # None when a fee is unknown — see fees.venue_fees).
                "dex_dex_excess_gap_bps": _venue_fees["live"][
                    "dex_dex_excess_gap_bps"],
                "dex_dex_excess_gap_stress_bps": _venue_fees["stress"][
                    "dex_dex_excess_gap_bps"],
                "dex_dex_fee_band_live": _venue_fees["live"][
                    "dex_dex_fee_band"],
            },
            "sanity": {
                # Legacy status/reason = CEX-DEX verdict (v1 compat).
                "status": asset_report.get("sanity_status"),
                "reason": asset_report.get("sanity_reason"),
                "by_route": _routes,
            },
            "fees": {
                "aave_bps": live_reads.get("aave_fee_bps"),
                "aave_source": _source_kind(live_reads.get("aave_source")),
                "aave_source_detail": live_reads.get("aave_source"),
                "aave_rpc": live_reads.get("aave_rpc"),
                "gas_gwei": live_reads.get("gas_gwei"),
                "gas_source": _source_kind(live_reads.get("gas_source")),
                "gas_source_detail": live_reads.get("gas_source"),
                "gas_rpc": live_reads.get("gas_rpc"),
                "aero_stress_bps": AERO_STRESS_BPS,
                "leg_fees": _leg_fees_section(
                    asset_report, live_reads, leg_fees_by_asset.get(asset)),
                "venue_fees": _venue_fees,
                "live_aero_fees": _live_aero_for_asset(asset, live_reads),
            },
            "simulations": sims,
            "decision": _decide(asset_report, sims),
        }
        records.append(record)
    return records


# ---------------------------------------------------------------------------
# Aggregation over the shadow log
# ---------------------------------------------------------------------------
def _percentile(sorted_values, q):
    """Linear-interpolation percentile, q in [0, 100]."""
    if not sorted_values:
        return None
    if len(sorted_values) == 1:
        return sorted_values[0]
    rank = (q / 100.0) * (len(sorted_values) - 1)
    low = int(rank)
    high = min(low + 1, len(sorted_values) - 1)
    frac = rank - low
    return sorted_values[low] * (1 - frac) + sorted_values[high] * frac


def _dist_stats(values):
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return {"n": 0, "min": None, "p50": None, "p90": None,
                "max": None, "mean": None}
    return {
        "n": len(vals),
        "min": round(vals[0], 4),
        "p50": round(_percentile(vals, 50), 4),
        "p90": round(_percentile(vals, 90), 4),
        "max": round(vals[-1], 4),
        "mean": round(statistics.fmean(vals), 4),
    }


def read_shadow_log(path=LOG_PATH):
    """(records, malformed_line_count). A missing log reads as empty;
    a malformed line is counted, never silently dropped or fatal."""
    records, malformed = [], 0
    if not os.path.exists(path):
        return records, malformed
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                malformed += 1
    return records, malformed


def summarize_shadow_log(path=LOG_PATH):
    """Aggregate the shadow log: decisions, rejections, best nets,
    spread and staleness distributions, live Aero fee range, and
    would-fire frequency per record and per cycle."""
    records, malformed = read_shadow_log(path)
    cycles = sorted({r.get("shadow_run_id") for r in records
                     if r.get("shadow_run_id")})
    decisions = Counter((r.get("decision") or {}).get("decision")
                        for r in records)
    rejection_reasons = Counter(
        (r.get("sanity") or {}).get("reason") or "no reason recorded"
        for r in records
        if (r.get("decision") or {}).get("decision") == "rejected")
    best_net = {}
    for r in records:
        for sim in r.get("simulations") or []:
            if sim.get("net_usd") is None:
                continue
            key = f"{sim.get('route')}/{sim.get('fee_basis')}"
            if key not in best_net or sim["net_usd"] > best_net[key]["net_usd"]:
                best_net[key] = {
                    "net_usd": sim["net_usd"],
                    "net_bps": sim.get("net_bps"),
                    "asset": r.get("asset"),
                    "shadow_run_id": r.get("shadow_run_id"),
                    "size_usd": sim.get("size_usd"),
                    "breakeven_bps": sim.get("breakeven_bps"),
                }
    aero_fees = []
    aero_by_pool = {}
    for r in records:
        for entry in ((r.get("fees") or {}).get("live_aero_fees") or []):
            if entry.get("status") == "chain" and entry.get("fee_bps") is not None:
                aero_fees.append(entry["fee_bps"])
                aero_by_pool.setdefault(entry.get("pool_name"),
                                        []).append(entry["fee_bps"])
    would_fire_records = [r for r in records
                          if (r.get("decision") or {}).get("would_fire")]
    dynamic_records = [r for r in records
                       if (r.get("decision") or {}).get("would_fire_dynamic")]
    tradable = [r for r in records if not r.get("observation_only")]
    timestamps = sorted(r["cycle_started_at_utc"] for r in records
                        if r.get("cycle_started_at_utc"))
    blocks = [((r.get("block") or {}).get("number")) for r in records]
    blocks = [b for b in blocks if b is not None]
    return {
        "log_path": path,
        "schema_versions": dict(Counter(
            r.get("schema_version", 1) for r in records)),
        "records": len(records),
        "malformed_lines": malformed,
        "cycles": len(cycles),
        "first_cycle_at_utc": timestamps[0] if timestamps else None,
        "last_cycle_at_utc": timestamps[-1] if timestamps else None,
        "block_range": ([min(blocks), max(blocks)] if blocks else None),
        "assets": dict(Counter(r.get("asset") for r in records)),
        "decisions": dict(decisions),
        "rejection_reasons": dict(rejection_reasons),
        "best_net_by_route_basis": best_net,
        "abs_dex_vs_cex_spread_bps": _dist_stats(
            [abs((r.get("spreads") or {})["dex_vs_cex_bps"])
             for r in records
             if (r.get("spreads") or {}).get("dex_vs_cex_bps") is not None]),
        "abs_dex_dex_cross_bps": _dist_stats(
            [abs((r.get("spreads") or {})["dex_dex_cross_bps"])
             for r in records
             if (r.get("spreads") or {}).get("dex_dex_cross_bps") is not None]),
        "dex_dex_excess_gap_bps": _dist_stats(
            [(r.get("spreads") or {}).get("dex_dex_excess_gap_bps")
             for r in records]),
        "route_sanity_status": dict(Counter(
            f"{route}:{rs.get('status')}"
            for r in records
            for route, rs in ((r.get("sanity") or {}).get(
                "by_route") or {}).items())),
        "live_aero_fee_bps": _dist_stats(aero_fees),
        "live_aero_fee_bps_by_pool": {
            pool: _dist_stats(vals) for pool, vals in aero_by_pool.items()},
        "fetch_span_s": _dist_stats([r.get("fetch_span_s") for r in records]),
        "aave_source": dict(Counter(
            (r.get("fees") or {}).get("aave_source") for r in records)),
        "would_fire": {
            "records": len(would_fire_records),
            "fraction_of_records": (round(len(would_fire_records)
                                          / len(records), 4)
                                    if records else None),
            "fraction_of_tradable_records": (
                round(len(would_fire_records) / len(tradable), 4)
                if tradable else None),
            "cycles": len({r.get("shadow_run_id")
                           for r in would_fire_records}),
            "fraction_of_cycles": (
                round(len({r.get("shadow_run_id")
                           for r in would_fire_records}) / len(cycles), 4)
                if cycles else None),
        },
        "would_fire_dynamic": {
            "records": len(dynamic_records),
            "cycles": len({r.get("shadow_run_id")
                           for r in dynamic_records}),
            "note": ("dynamic threshold is reporting only; reserves "
                     "are assumptions, not measurements"),
        },
        "execution": dict(EXECUTION_DISABLED),
    }


def summary_markdown(summary):
    lines = [
        "# Shadow mode summary",
        "",
        f"- Log: `{summary['log_path']}`",
        f"- Schema versions: {summary.get('schema_versions')}",
        f"- DEX-DEX excess gap bps (live fees): "
        f"{summary.get('dex_dex_excess_gap_bps')}",
        f"- Route sanity: {summary.get('route_sanity_status')}",
        f"- Records: {summary['records']} "
        f"(malformed lines: {summary['malformed_lines']}), "
        f"cycles: {summary['cycles']}",
        f"- Window: {summary['first_cycle_at_utc']} .. "
        f"{summary['last_cycle_at_utc']}, blocks {summary['block_range']}",
        f"- Assets: {summary['assets']}",
        f"- Decisions: {summary['decisions']}",
        f"- Rejection reasons: {summary['rejection_reasons']}",
        f"- Aave fee source (per record): {summary['aave_source']}",
        f"- |DEX-vs-CEX spread| bps: {summary['abs_dex_vs_cex_spread_bps']}",
        f"- |DEX-DEX cross| bps: {summary['abs_dex_dex_cross_bps']}",
        f"- Live Aero fee bps (chain reads): {summary['live_aero_fee_bps']}",
        f"- Fetch span s (polling staleness): {summary['fetch_span_s']}",
        f"- Would-fire ($2 paper gate): {summary['would_fire']}",
        f"- Would-fire dynamic (assumption reserves): "
        f"{summary['would_fire_dynamic']}",
        "",
        "Best simulated net by route/fee basis (shadow records only, "
        "not profit):",
        "",
    ]
    if summary["best_net_by_route_basis"]:
        for key, best in sorted(summary["best_net_by_route_basis"].items()):
            lines.append(
                f"- {key}: ${best['net_usd']} ({best['asset']}, "
                f"{best['shadow_run_id']}, size ${best['size_usd']}, "
                f"breakeven {best['breakeven_bps']} bps)")
    else:
        lines.append("- none recorded yet")
    lines += ["", "Execution disabled: shadow only, nothing executed.", ""]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# One live shadow cycle (polling observer; appends to the log)
# ---------------------------------------------------------------------------
def append_records(records, log_path=LOG_PATH):
    os.makedirs(os.path.dirname(os.path.abspath(log_path)), exist_ok=True)
    with open(log_path, "a") as f:
        for record in records:
            f.write(json.dumps(record) + "\n")
    return log_path


def cycle_markdown(summary, records):
    lines = [
        f"# Shadow cycle {summary['shadow_run_id']}",
        "",
        f"- Started: {summary['cycle_started_at_utc']}",
        f"- Block: {summary['block_number']} "
        f"(source: {summary['block_source']}, rpc: {summary['block_rpc']})",
        f"- Aave fee: {summary['aave_fee_bps']} bps — "
        f"{summary['aave_fee_status']} (rpc: {summary['aave_rpc']})",
        f"- Gas: {summary['gas_gwei']} gwei ({summary['gas_source']})",
        f"- Observer: polling, not websocket (public WSS blocked, "
        "HTTP 405); fetch spans recorded per asset",
        f"- Log: `{summary['log_path']}`",
        "",
        "| Asset | Spread bps | Sanity | Decision | Best net |",
        "|---|---|---|---|---|",
    ]
    for r in records:
        nets = [s["net_usd"] for s in r["simulations"]
                if s["net_usd"] is not None]
        best = f"${max(nets)}" if nets else "—"
        spread = r["spreads"]["dex_vs_cex_bps"]
        if spread is None:
            spread = r["spreads"]["dex_dex_cross_bps"]
        lines.append(
            f"| {r['asset']} | {spread} | {r['sanity']['status']} | "
            f"{r['decision']['decision']} | {best} |")
    lines += ["", "Reasons:", ""]
    for r in records:
        for reason in r["decision"]["reasons"]:
            lines.append(f"- {r['asset']}: {reason}")
    lines += [
        "",
        "Shadow only: decisions recorded, nothing executed. Simulated "
        "nets are not profit. Atomic primary is exact two-leg "
        "(impact + 2 bps buffer); proxy/old-floor diagnostic. "
        "Route-specific sanity + excess_gap_bps logged; dynamic "
        "threshold reporting only, reserves are assumptions.",
        "",
    ]
    return "\n".join(lines)


def run_shadow_cycle(size_usd=pa.DEFAULT_SIZE_USD, log_path=LOG_PATH,
                     report_dir=REPORT_DIR,
                     threshold_bps=spread_monitor.DEFAULT_THRESHOLD_BPS):
    """One polling shadow cycle from live reads.

    Reuses the paper engine's live reads (Aave fee, gas, block,
    live Aero fees, exact pool states) and the spread monitor's
    per-asset feed checks. Appends one record per asset to the
    JSONL log and writes a cycle report (JSON + MD). A failed read
    is labelled chain vs fallback in every record; a missing ETH
    price records no_data instead of crashing the cycle. Returns a
    summary dict. Nothing is executed, ever.
    """
    if not SHADOW_ONLY:
        raise RuntimeError("SHADOW_ONLY is False — this module cannot "
                           "run live.")
    started = datetime.now(timezone.utc)
    stamp = started.strftime("%Y%m%dT%H%M%SZ")
    shadow_run_id = f"shadow-{stamp}"
    suffix = 2
    while os.path.exists(os.path.join(report_dir, f"{shadow_run_id}.json")):
        shadow_run_id = f"shadow-{stamp}-{suffix}"
        suffix += 1

    fee_bps, fee_raw, fee_source, fee_rpc = pa.read_aave_fee_bps()
    gas_gwei, gas_source, gas_rpc = pa.read_gas_price_gwei()
    block_time_s, latest_block, block_source, block_rpc = \
        pa.read_block_time_s()
    if latest_block is not None:
        live_aero = pa.read_live_aero_fees(latest_block)
        exact_states = pa.fetch_exact_pool_states(latest_block)
    else:
        live_aero = {"fees": {}, "block": None,
                     "rpc": "no block read — live Aero fees not attempted"}
        exact_states = {}

    assets = [spread_monitor.check_asset(cfg, threshold_bps)
              for cfg in spread_monitor.WATCHLIST]
    spread_report = {"run_id": f"spread-{stamp}", "assets": assets}
    eth_price = None
    for r in assets:
        if r["asset"] == "ETH" and r.get("cex_median_usd"):
            eth_price = r["cex_median_usd"]
    if eth_price is None:
        for r in assets:
            if r["asset"] == "ETH" and r.get("dex_price_usd"):
                eth_price = r["dex_price_usd"]

    live_reads = {
        "aave_fee_bps": fee_bps,
        "aave_fee_raw": fee_raw,
        "aave_source": fee_source,
        "aave_rpc": fee_rpc,
        "gas_gwei": gas_gwei,
        "gas_source": gas_source,
        "gas_rpc": gas_rpc,
        "block_number": latest_block,
        "block_source": block_source,
        "block_rpc": block_rpc,
        "block_time_s": block_time_s,
        "eth_price_usd": eth_price,
        "live_aero_fees": live_aero,
        "size_usd": size_usd,
    }
    simulations_by_asset = {
        r["asset"]: build_simulations_for_asset(
            r, live_reads, exact_entry=exact_states.get(r["asset"]),
            size_usd=size_usd)
        for r in assets
    }
    records = build_shadow_records(
        spread_report, live_reads,
        simulations_by_asset=simulations_by_asset,
        shadow_run_id=shadow_run_id,
        cycle_started_at_utc=started.isoformat())
    append_records(records, log_path)

    best_net = None
    for r in records:
        for sim in r["simulations"]:
            _primary = sim.get("primary_net_usd", sim["net_usd"])
            if _primary is None:
                continue
            if best_net is None or _primary > best_net["net_usd"]:
                best_net = {"asset": r["asset"], "route": sim["route"],
                            "fee_basis": sim["fee_basis"],
                            "net_usd": _primary,
                            "proxy_net_usd": sim.get("proxy_net_usd"),
                            "net_bps": sim["net_bps"],
                            "breakeven_bps": sim["breakeven_bps"],
                            "size_usd": sim["size_usd"]}
    summary = {
        "shadow_run_id": shadow_run_id,
        "cycle_started_at_utc": started.isoformat(),
        "block_number": latest_block,
        "block_source": block_source,
        "block_rpc": block_rpc,
        "block_time_s": block_time_s,
        "aave_fee_bps": fee_bps,
        "aave_fee_source": _source_kind(fee_source),
        "aave_fee_source_detail": fee_source,
        "aave_fee_status": ("CHAIN READ" if fee_source == "chain"
                            else "FALLBACK — 9 bps, NOT a chain read"),
        "aave_rpc": fee_rpc,
        "gas_gwei": gas_gwei,
        "gas_source": _source_kind(gas_source),
        "gas_rpc": gas_rpc,
        "eth_price_usd": eth_price,
        "size_usd": size_usd,
        "observer": "polling (not websocket; public WSS blocked HTTP 405)",
        "wss_providers": wss_env_status(),
        "decisions": {r["asset"]: r["decision"]["decision"]
                      for r in records},
        "best_net": best_net,
        "records_appended": len(records),
        "log_path": log_path,
        "execution": dict(EXECUTION_DISABLED),
    }
    os.makedirs(report_dir, exist_ok=True)
    json_path = os.path.join(report_dir, f"{shadow_run_id}.json")
    md_path = os.path.join(report_dir, f"{shadow_run_id}.md")
    with open(json_path, "w") as f:
        json.dump({"summary": summary, "records": records}, f, indent=2)
    with open(md_path, "w") as f:
        f.write(cycle_markdown(summary, records))
    summary["report_json"] = json_path
    summary["report_md"] = md_path
    return summary


def selftest():
    """Offline smoke check: dynamic math + a synthetic record."""
    dyn = dynamic_threshold(10000.0, 48.85, net_usd=12.5)
    assert dyn["required_net_usd"] == 12.5, dyn
    assert dyn["required_gross_spread_bps"] == 61.35, dyn
    assert dyn["would_fire_dynamic"] is True, dyn
    asset = {
        "asset": "ETH", "watch_only": False, "dex_dex_only": False,
        "dex_vs_cex_spread_bps": 5.0, "dex_dex_spread_bps": 1.0,
        "cex_max_min_spread_bps": 2.0, "sanity_status": "ok",
        "sanity_reason": "", "fetch_span_s": 1.5,
        "dex_price_usd": 1450.0, "cex_median_usd": 1449.0,
        "dex_liquidity_usd": 71_000_000.0,
        "dex_fee_bps": 30.0, "dex_secondary_price_usd": 1450.0,
        "dex_secondary_fee_bps": None, "dex_secondary_dex_id": "aero",
        "feeds": {},
    }
    live_reads = {"aave_fee_bps": 5.0, "aave_source": "chain",
                  "aave_rpc": "public (mainnet.base.org)",
                  "gas_gwei": 0.006, "gas_source": "chain",
                  "gas_rpc": "public (mainnet.base.org)",
                  "block_number": 1, "block_source": "chain",
                  "block_rpc": "public (mainnet.base.org)",
                  "block_time_s": 0.2, "eth_price_usd": 1450.0,
                  "live_aero_fees": {"fees": {}}, "size_usd": 10000.0}
    sims = build_simulations_for_asset(asset, live_reads)
    records = build_shadow_records(
        {"run_id": "spread-selftest", "assets": [asset]}, live_reads,
        simulations_by_asset={"ETH": sims},
        shadow_run_id="shadow-selftest",
        cycle_started_at_utc="2026-12-11T00:00:00+00:00")
    assert records[0]["decision"]["execution"]["enabled"] is False
    assert records[0]["decision"]["decision"] == "no_trade", records[0]
    print("shadow_mode selftest: PASS "
          f"({len(sims)} simulations, decision "
          f"{records[0]['decision']['decision']}, execution disabled)")
    return 0


def main(argv):
    args = list(argv[1:])
    if not args or args[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    cmd, rest = args[0], args[1:]

    def _opt(name, default=None):
        if name in rest:
            i = rest.index(name)
            if i + 1 < len(rest):
                return rest[i + 1]
        return default

    if cmd == "cycle":
        summary = run_shadow_cycle(
            size_usd=float(_opt("--size", pa.DEFAULT_SIZE_USD)),
            log_path=_opt("--log", LOG_PATH),
            report_dir=_opt("--report-dir", REPORT_DIR))
        print(json.dumps(summary, indent=2))
        return 0
    if cmd == "summary":
        summary = summarize_shadow_log(_opt("--log", LOG_PATH))
        print(json.dumps(summary, indent=2))
        print()
        print(summary_markdown(summary))
        return 0
    if cmd == "wss-status":
        # Names, hosts and configured yes/no only — never values.
        print(json.dumps(wss_env_status(), indent=2))
        return 0
    if cmd == "selftest":
        return selftest()
    print(f"unknown command: {cmd!r} "
          "(expected cycle|summary|wss-status|selftest)",
          file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
