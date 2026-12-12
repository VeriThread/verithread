#!/usr/bin/env python3
"""Unit tests for paper_arbitrage.py: live Aero fee path +
exact-impact sizing (M1-full integration, Dec 11, 2026).

Pure-function tests only — no RPC, no network, no files. The live
reads themselves are exercised by the live paper run; these tests
cover the logic around them:

- resolve_leg_fees() (stress case) is unchanged: Aero legs at 8.3 bps.
- resolve_leg_fees_live() overrides an Aero leg with its live read.
- A failed live read keeps the volatile case and says FALLBACK.
- A pool with no live read attempted keeps the volatile case.
- simulate() pays the live leg fees: atomic leg1+leg2, cex-dex leg1.
- aero_pool_addresses() finds the four pinned Aero pools.
- Exact-impact sizing (synthetic pool state): impact ex-fee and
  growing with size, direction follows spread sign, partial fills
  reported and never pass caps, primary-pool mapping per asset.
- Fee band / route sanity (Dec 12, 2026): excess gap known/unknown,
  NVDAc other-venue 30 bps tier, atomic disagreement flagged not
  rejected and ok when same-block verified, CEX-DEX rejection
  unchanged, thin-pool protection kept.
- Exact two-leg (synthetic): sequential leg1 output feeds leg2,
  both directions, impact + 2 bps buffer primary vs old-floor
  diagnostic, stress Aero fee override, partial fill never passes,
  unavailable state means atomic cannot fire.

Run: python3 test_paper_arbitrage.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import spread_monitor
import paper_arbitrage as pa
import swap_math_multitick as sm

AERO_ETH_POOL = "0x4a7af46bc8abc00048c6c7920a1488daf568366c"

ETH_REPORT = {
    "asset": "ETH",
    "dex_fee_bps": 30.0,
    "dex_id": "uniswap",
    "dex_secondary_price_usd": 1450.0,
    "dex_secondary_fee_bps": None,
    "dex_secondary_dex_id": "aero",
}


def _live_fees(fee_bps=None, status="chain", error=None):
    entry = {"pool_address": "0x4A7af46bC8aBc00048c6c7920a1488DAF568366c",
             "pool_name": "WETH/USDC Aero", "asset": "ETH", "leg": "leg2",
             "fee_pips": None if fee_bps is None else int(round(fee_bps * 100)),
             "fee_bps": fee_bps, "block": 69230000, "status": status,
             "rpc": "public (mainnet.base.org)", "error": error}
    return {"fees": {AERO_ETH_POOL: entry}, "block": 69230000,
            "rpc": "public (mainnet.base.org)"}


def test_stress_case_unchanged():
    leg1, leg2, src1, src2 = pa.resolve_leg_fees(ETH_REPORT)
    assert leg1 == 30.0, f"leg1 {leg1}"
    assert leg2 == 8.3, f"leg2 {leg2} (stress case must stay 8.3 bps)"
    assert "volatile" in src2, src2


def test_live_fee_overrides_aero_leg():
    leg1, leg2, src1, src2 = pa.resolve_leg_fees_live(
        ETH_REPORT, _live_fees(3.01))
    assert leg1 == 30.0, f"leg1 {leg1} (Uniswap leg unchanged)"
    assert leg2 == 3.01, f"leg2 {leg2} (live fee must override 8.3)"
    assert "LIVE" in src2 and "69230000" in src2, src2
    assert "FALLBACK" not in src2, src2


def test_live_read_failure_keeps_volatile_as_fallback():
    leg1, leg2, src1, src2 = pa.resolve_leg_fees_live(
        ETH_REPORT, _live_fees(None, status="fallback",
                               error="RemoteDisconnected: boom"))
    assert leg2 == 8.3, f"leg2 {leg2} (failed read keeps volatile case)"
    assert "FALLBACK" in src2 and "NOT a chain read" in src2, src2
    assert "RemoteDisconnected" in src2, src2


def test_no_live_read_attempted_keeps_volatile():
    leg1, leg2, src1, src2 = pa.resolve_leg_fees_live(
        ETH_REPORT, {"fees": {}, "block": 69230000, "rpc": "x"})
    assert leg2 == 8.3, f"leg2 {leg2}"
    assert "no live fee read" in src2, src2


def test_simulate_pays_live_leg_fees():
    # Exact arithmetic with gas priced at 0: spread 60 bps, size $10k.
    # Atomic: Aave 5 + legs 30 + 3.01 + slippage 10 = 48.01 bps = $48.01
    #   gross $60 -> net $11.99. CEX-DEX: legs 30 + taker 10 + slip 10
    #   = 50 bps = $50 -> net $10.00.
    leg1, leg2, src1, src2 = pa.resolve_leg_fees_live(
        ETH_REPORT, _live_fees(3.01))
    both = pa.simulate_both(60.0, 10000.0, 5.0, 0.0, 3000.0,
                            asset="ETH", leg1_fee_bps=leg1,
                            leg2_fee_bps=leg2,
                            leg_fee_sources=f"{src1}; {src2}")
    assert both["atomic"]["dex_fee_total_bps"] == 33.01, both["atomic"]
    assert both["atomic"]["net_usd"] == 11.99, both["atomic"]
    assert both["atomic"]["breakeven_spread_bps"] == 48.01, both["atomic"]
    assert both["cex-dex"]["dex_fee_total_bps"] == 30.0, both["cex-dex"]
    assert both["cex-dex"]["net_usd"] == 10.0, both["cex-dex"]
    assert both["cex-dex"]["breakeven_spread_bps"] == 50.0, both["cex-dex"]
    # The stress case (8.3 bps leg2) nets less on the atomic route:
    # legs 38.3 -> BE 53.3 bps -> net $6.70 at a 60 bps spread.
    stress = pa.simulate_both(60.0, 10000.0, 5.0, 0.0, 3000.0,
                              asset="ETH", leg1_fee_bps=30.0,
                              leg2_fee_bps=8.3)
    assert stress["atomic"]["net_usd"] == 6.7, stress["atomic"]
    assert stress["atomic"]["breakeven_spread_bps"] == 53.3, stress["atomic"]


def test_aero_pool_addresses():
    pools = pa.aero_pool_addresses()
    assert len(pools) == 4, f"expected 4 Aero pools, got {len(pools)}: {pools}"
    by_asset_leg = {(v["asset"], v["leg"]): k for k, v in pools.items()}
    assert by_asset_leg[("ETH", "leg2")] == AERO_ETH_POOL
    assert by_asset_leg[("BTC", "leg2")] == \
        "0x42609aa1e58c5dd7e5a012dc74118fff975f0eac"
    assert by_asset_leg[("NVDAc", "leg1")] == \
        "0xf668e21993f0acd7ab00bb1cfbaed0df28a3c8ec"
    assert by_asset_leg[("BTCETH", "leg2")] == \
        "0xbb5507daae822ba89c4da61bbfdf4b49a1666bac"
    for addr, info in pools.items():
        assert info["name"] != "unpinned Aero pool", info


def test_block_number_survives_timestamp_read_failure():
    # Regression (Dec 11, 2026 evening): eth_blockNumber succeeded but
    # eth_getBlockByNumber was truncated by the public endpoint, and
    # read_block_time_s() discarded the block number — which silently
    # disabled the live Aero fee reads for the whole run. The block
    # number must survive with the flagged fallback block time.
    original = pa._rpc_with_failover

    def fake_rpc(method, params):
        if method == "eth_blockNumber":
            return hex(69250567), "public (mainnet.base.org)"
        raise RuntimeError("IncompleteRead: truncated")

    pa._rpc_with_failover = fake_rpc
    try:
        block_time, latest, source, rpc = pa.read_block_time_s()
    finally:
        pa._rpc_with_failover = original
    assert latest == 69250567, f"latest {latest} must survive"
    assert block_time == pa.FALLBACK_BLOCK_TIME_S, block_time
    assert "fallback block time" in source, source
    assert "latest block is a chain read" in source, source
    assert rpc == "public (mainnet.base.org)", rpc


# --- Exact-impact sizing (M1-full integration, synthetic, no network) ---
ETH_POOL = {"name": "WETH/USDC 0.3% (synthetic)", "pool": "0x0",
            "token0": "WETH", "token1": "USDC", "fee": 3000}
ETH_PRICE = 1450.0


def _synthetic_eth_state(liquidity=10 ** 18, ticks=None, fee_pips=3000):
    # Spot raw price token1/token0 for $1450 WETH / USDC, decimals in.
    import math
    sqrt_p = int(sm.Q96 * math.sqrt(ETH_PRICE * 10 ** 6 / 10 ** 18))
    tick = sm.get_tick_at_sqrt_ratio(sqrt_p)
    return sm.SyntheticPoolState(sqrt_p, tick, liquidity, 10, fee_pips,
                                 ticks or {})


def _exact(state, spread=-60.0, liquidity_usd=71_000_000.0, **kw):
    return pa.exact_impact_sizing(
        spread, liquidity_usd, "atomic", 5.0, 0.0, ETH_PRICE,
        asset="ETH", pool=ETH_POOL, venue="uniswap", state=state,
        state_status="chain" if state else "error",
        state_error=None if state else "synthetic fetch failure",
        block=69250000, asset_price_usd=ETH_PRICE,
        leg1_fee_bps=30.0, leg2_fee_bps=8.3, **kw)


def test_exact_impact_excludes_fee_and_grows_with_size():
    ex = _exact(_synthetic_eth_state())
    impacts = [g["exact_impact_bps"] for g in ex["grid"]]
    assert all(i is not None and i >= 0 for i in impacts), impacts
    assert impacts == sorted(impacts), f"impact must grow with size: {impacts}"
    # $100 impact is far below the 30 bps pool fee — the fee is NOT
    # inside the impact figure (simulate() charges it separately).
    assert impacts[0] < 1.0, impacts
    assert impacts[-1] > impacts[0], impacts
    # Proxy impact is reported next to exact for comparison.
    assert all(g["proxy_impact_bps"] is not None for g in ex["grid"])


def test_exact_sizing_direction_follows_spread_sign():
    buy = _exact(_synthetic_eth_state(), spread=-60.0)
    assert (buy["token_in"], buy["token_out"]) == ("USDC", "WETH"), buy
    assert buy["zero_for_one"] is False  # USDC is token1 here
    sell = _exact(_synthetic_eth_state(), spread=60.0)
    assert (sell["token_in"], sell["token_out"]) == ("WETH", "USDC"), sell
    assert sell["zero_for_one"] is True
    for ex in (buy, sell):
        for g in ex["grid"]:
            if g["passes_caps"]:
                assert g["exact_impact_bps"] <= 60.0 / 3.0, g
                assert not g["partial_fill"], g


def test_exact_partial_fill_reported_and_never_passes():
    # Liquidity drops to zero just above spot; a large buy crosses
    # into the empty range and cannot fully fill.
    state0 = _synthetic_eth_state(liquidity=10 ** 16)
    upper = (state0.tick // 10 + 2) * 10
    state = _synthetic_eth_state(liquidity=10 ** 16,
                                 ticks={upper: -(10 ** 16)})
    ex = _exact(state, spread=-500.0)
    partial = [g for g in ex["grid"] if g["partial_fill"]]
    assert partial, f"expected a partial fill in grid: {ex['grid']}"
    for g in partial:
        assert g["amount_remaining_raw"] > 0, g
        assert g["amount_remaining_usd"] > 0, g
        assert not g["passes_caps"], g
        assert any("partial fill" in r for r in g["cap_reasons"]), g
    if ex["exact_optimal_size_usd"]:
        assert not ex["exact_optimal_partial_fill"], ex


def test_exact_unavailable_state_keeps_proxy_decision():
    # Dec 12, 2026 semantics: proxy is diagnostic for atomic; an
    # unavailable exact state does not change the proxy numbers, but
    # atomic cannot fire without same-block exact two-leg state.
    proxy_before = pa.optimal_size_usd(
        60.0, 71_000_000.0, "atomic", 5.0, 0.0, ETH_PRICE, asset="ETH",
        leg1_fee_bps=30.0, leg2_fee_bps=8.3)
    assert proxy_before["decision_basis"] == "proxy_diagnostic"
    ex = _exact(None)
    assert ex["exact_optimal_size_usd"] == 0.0, ex
    assert "UNAVAILABLE" in ex["recommendation"], ex
    assert "atomic primary is exact two-leg" in ex["decision_impact"], ex
    proxy_after = pa.optimal_size_usd(
        60.0, 71_000_000.0, "atomic", 5.0, 0.0, ETH_PRICE, asset="ETH",
        leg1_fee_bps=30.0, leg2_fee_bps=8.3)
    assert proxy_before == proxy_after
    two = pa.exact_two_leg_sizing(
        "ETH", 71_000_000.0, 6_400_000.0, 5.0, 0.0, ETH_PRICE,
        exact_entry=None, fee_basis="live")
    assert two["primary_net_usd"] is None, two
    assert "cannot would_fire" in two["recommendation"], two


def test_exact_pool_for_asset_mapping():
    pool, venue = pa.exact_pool_for_asset("ETH")
    assert venue == "uniswap" and pool["name"] == "WETH/USDC 0.3%", pool
    pool, venue = pa.exact_pool_for_asset("BTC")
    assert venue == "uniswap" and pool["name"] == "cbBTC/USDC 0.05%", pool
    assert pa.exact_pool_for_asset("NOPE") == (None, None)


# --- Fee band + route sanity (Dec 12, 2026) -------------------------------
def test_excess_gap_known_unknown_and_inside_band():
    # NVDAc shape: Aero 2.78 + Uniswap 30 bps band; +26.58 inside.
    band = spread_monitor.fee_band(26.58, 2.78, 30.0)
    assert band["band_bps"] == 32.78 and band["excess_gap_bps"] == -6.2
    assert band["signal"] == "inside_band"
    assert spread_monitor.excess_gap_bps(-50.0, 30.0, 3.01) == 16.99
    unknown = spread_monitor.fee_band(50.0, 30.0, None)
    assert unknown["excess_gap_bps"] is None
    assert unknown["excess_status"] == "unknown_fee"
    assert "not assumed" in unknown["note"]
    assert spread_monitor.excess_gap_bps(None, 30.0, 3.0) is None
    # simulate() logs excess per route: atomic leg1+leg2, cex leg1+taker.
    both = pa.simulate_both(60.0, 10000.0, 5.0, 0.0, 3000.0,
                            leg1_fee_bps=30.0, leg2_fee_bps=3.01)
    assert both["atomic"]["excess_gap_bps"] == 26.99, both["atomic"]
    assert both["cex-dex"]["excess_gap_bps"] == 20.0, both["cex-dex"]
    assert "CEX taker" in both["cex-dex"]["fee_band"]["fee_b_label"]


def test_nvdac_other_venue_fee_tier_pinned():
    addr = "0x8e740d5fa742b763cd82159894b9919ed57e4f70"
    assert spread_monitor.UNISWAP_POOL_FEE_BPS[addr] == 30.0
    fee, src = spread_monitor._pair_fee_bps(
        {"pairAddress": "0x8e740D5Fa742B763cD82159894b9919eD57E4f70",
         "dexId": "uniswap"})
    assert fee == 30.0 and "fixed tier" in src
    # Venue fees for NVDAc observation: Aero live + Uniswap 30.
    report = {"asset": "NVDAc", "watch_only": True,
              "dex_dex_spread_bps": 26.58, "dex_fee_bps": None,
              "dex_secondary_fee_bps": 30.0, "dex_id": "aero",
              "dex_secondary_dex_id": "uniswap"}
    live = {"fees": {"0xf668e21993f0acd7ab00bb1cfbaed0df28a3c8ec": {
        "status": "chain", "fee_pips": 278, "fee_bps": 2.78,
        "block": 69224715}}}
    vf = pa.venue_fees(report, live)
    assert vf["live"]["leg1_bps"] == 2.78
    assert vf["live"]["leg2_bps"] == 30.0
    assert vf["live"]["dex_dex_excess_gap_bps"] == -6.2
    assert vf["stress"]["leg1_bps"] == 8.3  # modelled, labelled
    assert "modelled" in vf["stress"]["leg1_source"]
    # No live read: live Aero fee unknown, never assumed.
    vf2 = pa.venue_fees(report, {"fees": {}})
    assert vf2["live"]["leg1_bps"] is None
    assert vf2["live"]["dex_dex_excess_gap_bps"] is None


def _route_asset(**over):
    asset = {"asset": "ETH", "watch_only": False, "dex_dex_only": False,
             "dex_price_usd": 100.30, "dex_secondary_price_usd": 100.0,
             "dex_price_2_usd": 100.0, "dex_dex_spread_bps": -29.91,
             "dex_vs_cex_spread_bps": 40.0, "cex_median_usd": 99.90,
             "cex_max_min_spread_bps": 2.0, "fetch_span_s": 1.0,
             "dex_liquidity_usd": 71_000_000.0,
             "dex_secondary_liquidity_usd": 6_400_000.0,
             "dex_fee_bps": 30.0, "dex_secondary_fee_bps": None,
             "sanity_status": "rejected",
             "sanity_reason": "DEX quotes disagree"}
    asset.update(over)
    return asset


def test_atomic_disagreement_not_rejected_cex_unchanged():
    routes = pa.route_sanity(_route_asset(), leg1_fee_bps=30.0,
                             leg2_fee_bps=3.01)
    # CEX-DEX: legacy rejection unchanged (>15, second DEX disagrees).
    assert routes["cex-dex"]["status"] == "rejected", routes
    assert routes["cex-dex"]["eligible_to_fire"] is False
    # Atomic: disagreement is signal — flagged, not rejected.
    assert routes["atomic"]["status"] == "flagged", routes
    assert routes["atomic"]["requires_same_block_verification"] is True
    assert routes["atomic"]["eligible_to_fire"] is False
    assert routes["atomic"]["excess_gap_bps"] == -3.1
    # Same-block verified: atomic ok and eligible; CEX still rejected.
    entry = {"two_leg_status": "chain", "same_block_verified": True}
    routes2 = pa.route_sanity(_route_asset(), exact_entry=entry,
                              leg1_fee_bps=30.0, leg2_fee_bps=3.01)
    assert routes2["atomic"]["status"] == "ok", routes2
    assert routes2["atomic"]["eligible_to_fire"] is True
    assert routes2["cex-dex"]["status"] == "rejected"
    # Thin secondary pool: atomic protection kept even when verified.
    thin = pa.route_sanity(
        _route_asset(dex_secondary_liquidity_usd=142_000.0),
        exact_entry=entry, leg1_fee_bps=30.0, leg2_fee_bps=3.01)
    assert thin["atomic"]["status"] == "rejected", thin
    assert "thin pool" in thin["atomic"]["reason"]
    # Observation-only never eligible.
    obs = pa.route_sanity(_route_asset(asset="NVDAc", watch_only=True))
    assert obs["atomic"]["status"] == "observation_only"
    assert not obs["atomic"]["eligible_to_fire"]
    assert not obs["cex-dex"]["eligible_to_fire"]


# --- Exact two-leg (synthetic, no network) --------------------------------
POOL_A = {"name": "WETH/USDC Uni synth", "pool": "0xa",
          "token0": "WETH", "token1": "USDC", "fee": 3000}
POOL_B = {"name": "WETH/USDC Aero synth", "pool": "0xb",
          "token0": "WETH", "token1": "USDC", "fee": None}


def _two_leg_entry(price_a=1450.0, price_b=1470.0, liq=10 ** 18,
                   ticks_b=None):
    import math
    def _state(price, fee, ticks=None):
        sqrt_p = int(sm.Q96 * math.sqrt(price * 10 ** 6 / 10 ** 18))
        return sm.SyntheticPoolState(
            sqrt_p, sm.get_tick_at_sqrt_ratio(sqrt_p), liq, 10, fee,
            ticks or {})
    return {"block": 69250000, "pool": POOL_A, "venue": "uniswap",
            "state": _state(price_a, 3000), "status": "chain",
            "leg2_pool": POOL_B, "leg2_venue": "aero",
            "leg2_state": _state(price_b, 301, ticks_b),
            "leg2_status": "chain", "two_leg_status": "chain",
            "same_block_verified": True}


def test_exact_two_leg_sequential_both_directions():
    entry = _two_leg_entry()
    trip = pa.exact_two_leg_round_trip(
        entry["state"], POOL_A, entry["leg2_state"], POOL_B,
        10000.0, 5.0, 0.0, ETH_PRICE, direction="a_to_b")
    assert abs(trip["same_block_gap_bps"] - 137.93) < 0.1, trip
    assert trip["excess_gap_bps"] > 100, trip
    # Sequential: leg2 input is exactly leg1 output.
    assert trip["legs"][1]["amount_in_raw"] == \
        trip["legs"][0]["amount_out_raw"]
    assert trip["legs"][0]["fee_bps"] == 30.0
    assert trip["legs"][1]["fee_bps"] == 3.01  # Aero live at block
    assert trip["net_usd"] > 80, trip
    assert trip["buffer_bps"] == 2.0
    # Old 10 bps floor diagnostic nets exactly 8 bps of size less
    # (impact < 10 here, so floor binds at 10 vs buffer 2).
    assert trip["old_floor_slippage_bps"] == 10.0
    assert abs((trip["net_usd"] - trip["old_floor_net_usd"]) - 8.0) < 0.01
    rev = pa.exact_two_leg_round_trip(
        entry["state"], POOL_A, entry["leg2_state"], POOL_B,
        10000.0, 5.0, 0.0, ETH_PRICE, direction="b_to_a")
    assert rev["net_usd"] < 0, rev
    sizing = pa.exact_two_leg_sizing(
        "ETH", 71_000_000.0, 6_400_000.0, 5.0, 0.0, ETH_PRICE,
        exact_entry=entry, fee_basis="live")
    assert sizing["decision_basis"] == "exact_two_leg_primary"
    assert sizing["primary_net_usd"] == trip["net_usd"], sizing
    assert sizing["exact_optimal_direction"] == "a_to_b"
    assert sizing["grid"][-1]["both_directions_net_usd"]["b_to_a"] < 0
    # Stress basis models Aero leg at 8.3 bps, nets less, labelled.
    stress = pa.exact_two_leg_sizing(
        "ETH", 71_000_000.0, 6_400_000.0, 5.0, 0.0, ETH_PRICE,
        exact_entry=entry, fee_basis="stress")
    assert stress["fee_leg2_bps"] == 8.3
    assert stress["primary_net_usd"] < sizing["primary_net_usd"]
    assert "modelled" in stress["fee_note"]
    # Inside-band pools: no excess, primary net negative, no fire.
    flat = pa.exact_two_leg_sizing(
        "ETH", 71_000_000.0, 6_400_000.0, 5.0, 0.0, ETH_PRICE,
        exact_entry=_two_leg_entry(1450.0, 1451.0), fee_basis="live")
    assert flat["excess_gap_bps"] < 0, flat
    assert flat["primary_net_usd"] is None or \
        flat["primary_net_usd"] < 2.0, flat


def test_exact_two_leg_partial_fill_never_passes():
    entry0 = _two_leg_entry(liq=10 ** 16)
    upper = (entry0["leg2_state"].tick // 10 + 2) * 10
    entry = _two_leg_entry(liq=10 ** 16, ticks_b={upper: -(10 ** 16)})
    sizing = pa.exact_two_leg_sizing(
        "ETH", 71_000_000.0, 6_400_000.0, 5.0, 0.0, ETH_PRICE,
        exact_entry=entry, fee_basis="live")
    partial = [g for g in sizing["grid"] if g["partial_fill"]]
    assert partial, sizing["grid"]
    for g in partial:
        assert not g["passes_caps"], g
    if sizing["primary_size_usd"]:
        best = [g for g in sizing["grid"]
                if g["size_usd"] == sizing["primary_size_usd"]][0]
        assert not best["partial_fill"], best


def main():
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    passed = 0
    for t in tests:
        try:
            t()
            print(f"PASS {t.__name__}")
            passed += 1
        except AssertionError as e:
            print(f"FAIL {t.__name__}: {e}")
    print(f"paper_arbitrage live-fee unit tests: {passed}/{len(tests)} passed")
    return 0 if passed == len(tests) else 1


if __name__ == "__main__":
    sys.exit(main())
