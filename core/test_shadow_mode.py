#!/usr/bin/env python3
"""Unit tests for shadow_mode.py (Dec 11, 2026).

Pure-function tests only — no RPC, no network. Synthetic spread
reports and live-read dicts exercise:

- record schema completeness (every required section/field, v2),
- route-specific rejection logging (CEX-DEX rejected unchanged;
  atomic disagreement flagged for same-block verification, ok and
  eligible when verified; ineligible routes never would_fire),
- observation-only assets never simulated (NVDAc / BTCETH shape)
  with both venue fees + excess gap logged,
- exact two-leg primary atomic gate vs proxy diagnostic,
- v1+v2 shadow log summary backward compatibility,
- dynamic-threshold math, exactly,
- would-fire logic ($2 gate, flagged sanity, dynamic alongside),
- aggregation over a synthetic JSONL log,
- execution-disabled guarantee (record flag + source scan).

Run: python3 test_shadow_mode.py
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paper_arbitrage as pa
import shadow_mode as sm
import swap_math_multitick as swap_sm

ETH_PRICE = 1450.0
AERO_ETH_POOL = "0x4a7af46bc8abc00048c6c7920a1488daf568366c"


def _live_reads(**overrides):
    reads = {
        "aave_fee_bps": 5.0, "aave_fee_raw": 5, "aave_source": "chain",
        "aave_rpc": "public (mainnet.base.org)",
        "gas_gwei": 0.006, "gas_source": "chain",
        "gas_rpc": "public (mainnet.base.org)",
        "block_number": 69280000, "block_source": "chain",
        "block_rpc": "public (mainnet.base.org)",
        "block_time_s": 0.2, "eth_price_usd": ETH_PRICE,
        "live_aero_fees": {"fees": {AERO_ETH_POOL: {
            "pool_address": "0x4A7af46bC8aBc00048c6c7920a1488DAF568366c",
            "pool_name": "WETH/USDC Aero", "asset": "ETH", "leg": "leg2",
            "fee_pips": 301, "fee_bps": 3.01, "block": 69280000,
            "status": "chain", "rpc": "public (mainnet.base.org)",
            "error": None}}, "block": 69280000,
            "rpc": "public (mainnet.base.org)"},
        "size_usd": 10000.0,
    }
    reads.update(overrides)
    return reads


def _eth_asset(**overrides):
    asset = {
        "asset": "ETH", "watch_only": False, "dex_dex_only": False,
        "dex_vs_cex_spread_bps": 13.06, "dex_dex_spread_bps": -2.0,
        "cex_max_min_spread_bps": 4.0, "sanity_status": "ok",
        "sanity_reason": "", "fetch_span_s": 1.94,
        "dex_price_usd": 1451.9, "dex_secondary_price_usd": 1451.6,
        "cex_median_usd": ETH_PRICE, "dex_liquidity_usd": 71_000_000.0,
        "dex_secondary_liquidity_usd": 6_400_000.0,
        "dex_fee_bps": 30.0, "dex_secondary_fee_bps": None,
        "dex_secondary_dex_id": "aero",
        "feeds": {
            "coinbase": {"price": ETH_PRICE, "status": "ok", "kind": "cex",
                         "fetched_at_utc": "2026-12-12T04:00:00+00:00"},
            "dexscreener_base_uniswap": {
                "price": 1451.9, "status": "ok", "kind": "dex",
                "fetched_at_utc": "2026-12-12T04:00:01+00:00"},
        },
    }
    asset.update(overrides)
    return asset


def _records(assets, live_reads=None, sims_by_asset=None):
    live_reads = live_reads or _live_reads()
    if sims_by_asset is None:
        sims_by_asset = {
            a["asset"]: sm.build_simulations_for_asset(a, live_reads)
            for a in assets}
    return sm.build_shadow_records(
        {"run_id": "spread-test", "assets": assets}, live_reads,
        simulations_by_asset=sims_by_asset,
        shadow_run_id="shadow-test",
        cycle_started_at_utc="2026-12-12T04:00:00+00:00")


def test_schema_completeness():
    (record,) = _records([_eth_asset()])
    for key in ("schema_version", "shadow_run_id",
                "cycle_started_at_utc", "asset", "observation_only",
                "feed_timestamps", "fetch_span_s", "staleness", "block",
                "spreads", "sanity", "fees", "simulations", "decision"):
        assert key in record, f"missing {key}"
    assert record["schema_version"] == sm.SCHEMA_VERSION
    assert record["shadow_run_id"] == "shadow-test"
    assert record["observation_only"] is False
    feed = record["feed_timestamps"]["coinbase"]
    assert feed == {"fetched_at_utc": "2026-12-12T04:00:00+00:00",
                    "status": "ok", "price": ETH_PRICE, "kind": "cex"}, feed
    assert record["staleness"]["observer"] == "polling"
    assert record["staleness"]["websocket"] is False
    assert record["staleness"]["approx_heads_missed_during_fetch"] == 9.7
    assert record["block"] == {"number": 69280000, "source": "chain",
                               "source_kind": "chain",
                               "rpc": "public (mainnet.base.org)"}
    assert record["schema_version"] == 2
    assert record["spreads"]["dex_vs_cex_bps"] == 13.06
    assert record["spreads"]["dex_dex_cross_bps"] == -2.0
    assert record["spreads"]["cex_dispersion_bps"] == 4.0
    # Excess: |−2| − 30 (Uni leg1) − 3.01 (Aero live leg2) = −31.01.
    assert record["spreads"]["dex_dex_excess_gap_bps"] == -31.01, \
        record["spreads"]
    assert record["sanity"]["status"] == "ok"
    assert record["sanity"]["reason"] == ""
    assert record["sanity"]["by_route"]["atomic"]["status"] == "ok"
    assert record["sanity"]["by_route"]["cex-dex"]["status"] == "ok"
    assert record["fees"]["venue_fees"]["live"]["leg2_bps"] == 3.01
    fees = record["fees"]
    assert fees["aave_bps"] == 5.0 and fees["aave_source"] == "chain"
    assert fees["gas_gwei"] == 0.006 and fees["gas_source"] == "chain"
    assert fees["aero_stress_bps"] == 8.3
    assert fees["leg_fees"]["stress"]["leg1_bps"] == 30.0
    assert fees["leg_fees"]["stress"]["leg2_bps"] == 8.3  # stress unchanged
    assert fees["leg_fees"]["live"]["leg2_bps"] == 3.01  # live alongside
    assert fees["live_aero_fees"][0]["fee_bps"] == 3.01
    assert fees["live_aero_fees"][0]["status"] == "chain"
    # Both routes x both fee bases, full sim schema each.
    assert [(s["route"], s["fee_basis"]) for s in record["simulations"]] == [
        ("atomic", "stress"), ("cex-dex", "stress"),
        ("atomic", "live"), ("cex-dex", "live")]
    for sim in record["simulations"]:
        for key in ("size_usd", "sizes_considered_usd", "gross_usd",
                    "costs_usd", "costs_bps", "net_usd", "net_bps",
                    "breakeven_bps", "fires_2usd_gate", "optimal_proxy",
                    "exact", "execution_pool_alternative",
                    "dynamic_threshold", "would_fire_dynamic"):
            assert key in sim, f"sim missing {key}"
        assert sim["sizes_considered_usd"] == pa.SIZING_GRID_USD
        assert sim["size_usd"] == 10000.0
        assert sim["exact"]["state_status"] == "unavailable — no block read"
        assert "excess_gap_bps" in sim and "route_sanity" in sim
        if sim["route"] == "atomic":
            assert sim["decision_basis"] == "exact_two_leg_primary"
            # No exact state in this fixture: primary unavailable,
            # atomic cannot fire on proxy net alone.
            assert sim["primary_net_usd"] is None, sim
            assert sim["fires_2usd_gate"] is False
        assert sim["execution_pool_alternative"]["fee_bps"] == 5.0
    # JSON-serializable end to end (it lands in a JSONL log).
    json.dumps(record)
    # 13.06 bps at these fees loses on every route/basis.
    assert record["decision"]["decision"] == "no_trade", record["decision"]
    assert record["decision"]["would_fire"] is False


def test_rejection_is_logged_not_simulated():
    # Dec 12, 2026 route semantics: CEX-DEX rejection unchanged;
    # atomic disagreement is flagged for same-block verification
    # (no exact entry here), so no route is eligible and the asset
    # decision is rejected — diagnostic sims are built and logged,
    # but nothing fires.
    asset = _eth_asset(
        dex_vs_cex_spread_bps=40.0, dex_dex_spread_bps=-20.16,
        dex_price_usd=1455.8, dex_secondary_price_usd=1452.87,
        sanity_status="rejected",
        sanity_reason="DEX quotes disagree by 20.16 bps (> 5 bps)")
    live = _live_reads()
    sims = sm.build_simulations_for_asset(asset, live)
    assert sims, "diagnostic sims logged even when routes ineligible"
    for sim in sims:
        assert sim["route_sanity"]["eligible_to_fire"] is False, sim
    (record,) = _records([asset], live)
    assert record["decision"]["decision"] == "rejected", record["decision"]
    assert record["decision"]["would_fire"] is False
    assert record["decision"]["fires_2usd_gate"] is False
    assert record["sanity"]["status"] == "rejected"  # CEX-DEX legacy
    assert record["sanity"]["by_route"]["cex-dex"]["status"] == "rejected"
    assert record["sanity"]["by_route"]["atomic"]["status"] == "flagged"
    assert record["sanity"]["by_route"]["atomic"][
        "requires_same_block_verification"] is True
    # Even a caller that wrongly supplies a firing sim cannot make a
    # rejected spread would_fire (legacy sim, no route sanity).
    fake = [{"route": "atomic", "fee_basis": "live", "size_usd": 10000.0,
             "net_usd": 500.0, "net_bps": 500.0,
             "breakeven_spread_bps": 20.0}]
    (record2,) = _records([asset], live, {"ETH": fake})
    assert record2["decision"]["decision"] == "rejected"
    assert record2["decision"]["would_fire"] is False
    assert record2["decision"]["would_fire_dynamic"] is False

def test_observation_only_never_simulated():
    nvdac = _eth_asset(asset="NVDAc", watch_only=True,
                       dex_vs_cex_spread_bps=None, dex_dex_spread_bps=17.0,
                       sanity_status="ok",
                       sanity_reason="observation only")
    btceth = _eth_asset(asset="BTCETH", dex_dex_only=True,
                        dex_vs_cex_spread_bps=None,
                        dex_dex_spread_bps=-1.24, sanity_status="ok",
                        sanity_reason="observation only")
    live = _live_reads()
    assert sm.build_simulations_for_asset(nvdac, live) == []
    assert sm.build_simulations_for_asset(btceth, live) == []
    fake = [{"route": "atomic", "fee_basis": "live", "size_usd": 10000.0,
             "net_usd": 500.0, "net_bps": 500.0,
             "breakeven_spread_bps": 20.0}]
    records = _records([nvdac, btceth], live,
                       {"NVDAc": fake, "BTCETH": fake})
    for record in records:
        assert record["observation_only"] is True
        assert record["simulations"] == [], record["asset"]
        assert record["decision"]["decision"] == "observation_only"
        assert record["decision"]["would_fire"] is False
        # Venue fees logged for fee-band accounting, labelled
        # observation-only; still never simulated.
        assert "observation only" in \
            record["fees"]["leg_fees"]["live"]["leg2_source"]
        assert "dex_dex_excess_gap_bps" in record["spreads"]
        assert record["sanity"]["by_route"]["atomic"]["status"] == \
            "observation_only"


def test_no_data_decision():
    asset = _eth_asset(dex_vs_cex_spread_bps=None,
                       sanity_status="rejected",
                       sanity_reason="missing DEX or CEX price")
    (record,) = _records([asset])
    assert record["decision"]["decision"] == "no_data"
    assert record["simulations"] == []
    # Spread present, sanity ok, but no ETH price -> no sims -> no_data,
    # never a claimed no_trade.
    live = _live_reads(eth_price_usd=None)
    (record2,) = _records([_eth_asset()], live)
    assert record2["decision"]["decision"] == "no_data", record2["decision"]


def test_dynamic_threshold_math_exact():
    dyn = sm.dynamic_threshold(10000.0, 48.85, net_usd=12.5)
    assert dyn["base_min_profit_usd"] == 10.0
    assert dyn["priority_reserve_usd"] == 7.5
    assert dyn["revert_reserve_usd"] == 5.0
    assert dyn["reserves_usd"] == 12.5
    assert dyn["required_net_usd"] == 12.5        # max(10, 7.5 + 5)
    assert dyn["required_gross_spread_bps"] == 61.35  # 48.85 + 12.5 bps
    assert dyn["would_fire_dynamic"] is True
    assert dyn["shortfall_usd"] == 0.0
    below = sm.dynamic_threshold(10000.0, 48.85, net_usd=12.49)
    assert below["would_fire_dynamic"] is False
    assert below["shortfall_usd"] == 0.01
    # Small reserves: the $10 live base binds instead.
    small = sm.dynamic_threshold(10000.0, 20.0, net_usd=10.0,
                                 priority_reserve_usd=1.0,
                                 revert_reserve_usd=1.0)
    assert small["required_net_usd"] == 10.0
    assert small["required_gross_spread_bps"] == 30.0
    assert small["would_fire_dynamic"] is True
    # Required gross scales with size: $12.50 on $1,000 is 125 bps.
    tiny = sm.dynamic_threshold(1000.0, 20.0)
    assert tiny["required_gross_spread_bps"] == 145.0
    assert tiny["would_fire_dynamic"] is None  # no net supplied
    for bad in (lambda: sm.dynamic_threshold(0.0, 20.0),
                lambda: sm.dynamic_threshold(10000.0, None),
                lambda: sm.dynamic_threshold(10000.0, 20.0,
                                             priority_reserve_usd=-1.0)):
        try:
            bad()
        except ValueError:
            pass
        else:
            raise AssertionError("dynamic_threshold accepted bad input")


def _fake_sim(net, route="atomic", basis="live", breakeven=20.0):
    return {"route": route, "fee_basis": basis, "size_usd": 10000.0,
            "net_usd": net, "net_bps": net / 10000.0 * 10000.0,
            "breakeven_spread_bps": breakeven,
            "gross_gain_usd": net + 20.0, "total_cost_usd": 20.0}


def test_would_fire_logic():
    live = _live_reads()
    # Net $5: fires the $2 paper gate, not the dynamic threshold.
    (record,) = _records([_eth_asset()], live, {"ETH": [_fake_sim(5.0)]})
    d = record["decision"]
    assert d["decision"] == "would_fire" and d["would_fire"] is True
    assert d["fires_2usd_gate"] is True
    assert d["would_fire_dynamic"] is False
    assert record["simulations"][0]["fires_2usd_gate"] is True
    assert record["simulations"][0]["meets_live_min_profit"] is False
    # Net $20: both gates.
    (record,) = _records([_eth_asset()], live, {"ETH": [_fake_sim(20.0)]})
    assert record["decision"]["would_fire_dynamic"] is True
    assert record["simulations"][0]["meets_live_min_profit"] is True
    # Net $1.99: neither; simulated, so no_trade.
    (record,) = _records([_eth_asset()], live, {"ETH": [_fake_sim(1.99)]})
    assert record["decision"]["decision"] == "no_trade"
    assert record["decision"]["would_fire"] is False
    # Exactly $2 fires (paper gate is >=, unchanged).
    (record,) = _records([_eth_asset()], live, {"ETH": [_fake_sim(2.0)]})
    assert record["decision"]["decision"] == "would_fire"
    # Flagged (not rejected) sanity still would_fire, flag named —
    # same behaviour as paper_run.
    flagged = _eth_asset(sanity_status="flagged",
                         sanity_reason="fetch window 6.0s > 5s")
    (record,) = _records([flagged], live, {"ETH": [_fake_sim(5.0)]})
    assert record["decision"]["decision"] == "would_fire"
    assert any("route sanity" in r
               for r in record["decision"]["reasons"])


def test_fallback_labels_are_honest():
    live = _live_reads(
        aave_fee_bps=9.0, aave_fee_raw=None,
        aave_source="fallback (RuntimeError: public: RemoteDisconnected)",
        aave_rpc="none — all endpoints failed",
        gas_gwei=0.01, gas_source="fallback (RuntimeError)",
        block_number=None, block_source="fallback (RuntimeError)",
        block_rpc="none — all endpoints failed",
        live_aero_fees={"fees": {}, "block": None, "rpc": "no block read"})
    (record,) = _records([_eth_asset()], live)
    assert record["fees"]["aave_source"] == "fallback"
    assert record["fees"]["aave_bps"] == 9.0
    assert "fallback" in record["fees"]["aave_source_detail"]
    assert record["fees"]["gas_source"] == "fallback"
    assert record["block"]["number"] is None
    assert record["block"]["source_kind"] == "fallback"
    # No live Aero read attempted: live basis keeps the 8.3 stress
    # value and says so, never dressed as a chain read.
    assert record["fees"]["leg_fees"]["live"]["leg2_bps"] == 8.3
    assert "no live fee read attempted" in \
        record["fees"]["leg_fees"]["live"]["leg2_source"]


def test_aggregation_on_synthetic_log():
    live = _live_reads()
    cycle1 = _records([_eth_asset()], live, {"ETH": [_fake_sim(-30.0)]})
    rejected = _eth_asset(sanity_status="rejected",
                          dex_price_usd=1455.8,
                          dex_secondary_price_usd=1452.87,
                          dex_dex_spread_bps=-20.16,
                          dex_vs_cex_spread_bps=40.0,
                          sanity_reason="DEX quotes disagree by 20.16 bps")
    cycle2 = sm.build_shadow_records(
        {"run_id": "spread-test2", "assets": [_eth_asset(), rejected]},
        live,
        simulations_by_asset={"ETH": [_fake_sim(20.0),
                                      _fake_sim(3.0, route="cex-dex",
                                                basis="stress")]},
        shadow_run_id="shadow-test2",
        cycle_started_at_utc="2026-12-12T04:01:00+00:00")
    # cycle2 has two ETH-shaped assets; rename the second to BTC.
    cycle2[1]["asset"] = "BTC"
    with tempfile.TemporaryDirectory() as tmp:
        log = os.path.join(tmp, "shadow-log.jsonl")
        sm.append_records(cycle1 + cycle2, log)
        with open(log, "a") as f:
            f.write("not json\n")
        summary = sm.summarize_shadow_log(log)
    assert summary["records"] == 3, summary
    assert summary["malformed_lines"] == 1
    assert summary["cycles"] == 2
    assert summary["assets"] == {"ETH": 2, "BTC": 1}
    assert summary["decisions"] == {"no_trade": 1, "would_fire": 1,
                                    "rejected": 1}, summary["decisions"]
    assert summary["rejection_reasons"] == {
        "DEX quotes disagree by 20.16 bps": 1}
    best = summary["best_net_by_route_basis"]
    assert best["atomic/live"]["net_usd"] == 20.0
    assert best["cex-dex/stress"]["net_usd"] == 3.0
    assert summary["abs_dex_vs_cex_spread_bps"]["n"] == 3
    assert summary["abs_dex_vs_cex_spread_bps"]["p50"] == 13.06
    assert summary["live_aero_fee_bps"]["min"] == 3.01
    assert summary["live_aero_fee_bps"]["max"] == 3.01
    assert summary["fetch_span_s"]["p50"] == 1.94
    assert summary["aave_source"] == {"chain": 3}
    wf = summary["would_fire"]
    assert wf["records"] == 1 and wf["cycles"] == 1
    assert wf["fraction_of_cycles"] == 0.5
    assert wf["fraction_of_tradable_records"] == round(1 / 3, 4)
    assert summary["would_fire_dynamic"]["records"] == 1
    assert summary["execution"]["enabled"] is False
    md = sm.summary_markdown(summary)
    assert "Shadow mode summary" in md and "atomic/live" in md
    # Missing log summarizes as empty, not an error.
    empty = sm.summarize_shadow_log("/nonexistent/shadow-log.jsonl")
    assert empty["records"] == 0 and empty["cycles"] == 0


def test_execution_disabled_guarantee():
    (record,) = _records([_eth_asset()])
    execution = record["decision"]["execution"]
    assert execution["enabled"] is False
    assert execution["mode"] == "shadow"
    assert "no execution path" in execution["note"]
    assert sm.SHADOW_ONLY is True
    # Source scan of shadow_mode.py only. Tokens are assembled at
    # runtime so this test file does not itself contain them.
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "shadow_mode.py")
    with open(path) as f:
        source = f.read().lower()
    forbidden = ["private" + "_key", "sign" + "_transaction",
                 "send" + "_raw", "eth_" + "sendrawtransaction",
                 "place" + "_order", "send" + "_transaction",
                 "wall" + "et", "mnem" + "onic", "seed" + "_phrase",
                 "broad" + "cast", "sign" + "ing"]
    for token in forbidden:
        assert token not in source, f"forbidden token in shadow_mode.py: {token}"


def test_wss_env_status_never_emits_values():
    names = [p["env_var"] for p in sm.WSS_PROVIDERS]
    assert names == ["VERITHREAD_WSS_CHAINSTACK",
                     "VERITHREAD_WSS_ALCHEMY",
                     "VERITHREAD_WSS_DRPC"], names
    assert [p["role"] for p in sm.WSS_PROVIDERS] == [
        "primary", "secondary", "failover"]
    # Daytona is a sandbox host, never a chain-data provider here.
    assert all("daytona" not in p["provider"]
               and "daytona" not in p["host"] for p in sm.WSS_PROVIDERS)
    saved = {n: os.environ.get(n) for n in names}
    fake = "FAKE-VALUE-MUST-NEVER-APPEAR"
    try:
        for n in names:
            os.environ.pop(n, None)
        status = sm.wss_env_status()
        assert [s["configured"] for s in status] == [False, False, False]
        os.environ["VERITHREAD_WSS_CHAINSTACK"] = fake
        status = sm.wss_env_status()
        assert [s["configured"] for s in status] == [True, False, False]
        blob = json.dumps(status)
        assert fake not in blob
        assert "FAKE-VALUE" not in blob
        for entry in status:
            assert set(entry) == {"provider", "role", "env_var",
                                  "host", "configured"}, entry
    finally:
        for n, value in saved.items():
            if value is None:
                os.environ.pop(n, None)
            else:
                os.environ[n] = value


def _two_leg_exact_entry(price_a=1450.0, price_b=1470.0):
    import math
    pool_a = {"name": "WETH/USDC 0.3%", "pool": "0xa",
              "token0": "WETH", "token1": "USDC", "fee": 3000}
    pool_b = {"name": "WETH/USDC Aero", "pool": "0xb",
              "token0": "WETH", "token1": "USDC", "fee": None}
    def _state(price, fee):
        sqrt_p = int(swap_sm.Q96 * math.sqrt(price * 10 ** 6 / 10 ** 18))
        return swap_sm.SyntheticPoolState(
            sqrt_p, swap_sm.get_tick_at_sqrt_ratio(sqrt_p),
            10 ** 18, 10, fee, {})
    return {"block": 69280000, "pool": pool_a, "venue": "uniswap",
            "state": _state(price_a, 3000), "status": "chain",
            "leg2_pool": pool_b, "leg2_venue": "aero",
            "leg2_state": _state(price_b, 301), "leg2_status": "chain",
            "two_leg_status": "chain", "same_block_verified": True}


def test_atomic_verified_disagreement_can_fire_cex_rejected():
    # Cross-venue disagreement 20.16 bps, CEX-DEX rejected, but
    # same-block exact two-leg state verifies atomic and the exact
    # primary net clears the $2 gate: would_fire on atomic only.
    asset = _eth_asset(
        dex_vs_cex_spread_bps=40.0, dex_dex_spread_bps=-20.16,
        dex_price_usd=1452.9, dex_secondary_price_usd=1450.0,
        sanity_status="rejected",
        sanity_reason="DEX quotes disagree by 20.16 bps (> 5 bps)")
    live = _live_reads()
    sims = sm.build_simulations_for_asset(
        asset, live, exact_entry=_two_leg_exact_entry())
    atomic = [x for x in sims if x["route"] == "atomic"]
    cex = [x for x in sims if x["route"] == "cex-dex"]
    assert atomic and all(
        x["route_sanity"]["status"] == "ok" for x in atomic), atomic
    assert all(x["primary_net_usd"] is not None
               and x["primary_net_usd"] >= 2.0 for x in atomic), atomic
    assert cex and all(
        x["route_sanity"]["status"] == "rejected" for x in cex), cex
    (record,) = _records([asset], live, {"ETH": sims})
    assert record["decision"]["decision"] == "would_fire", \
        record["decision"]
    assert record["sanity"]["by_route"]["atomic"][
        "same_block_verified"] is True
    norm_atomic = [x for x in record["simulations"]
                   if x["route"] == "atomic"][0]
    assert norm_atomic["exact_two_leg"]["buffer_bps"] == 2.0
    assert norm_atomic["exact_two_leg"]["old_floor_net_usd"] < \
        norm_atomic["primary_net_usd"]
    assert norm_atomic["proxy_net_usd"] is not None  # diagnostic kept
    # Without exact state the same asset cannot fire (proxy alone).
    sims2 = sm.build_simulations_for_asset(asset, live)
    (record2,) = _records([asset], live, {"ETH": sims2})
    assert record2["decision"]["decision"] == "rejected", \
        record2["decision"]
    assert record2["decision"]["would_fire"] is False


def test_nvdac_btceth_venue_fees_and_excess_logged():
    nvdac = _eth_asset(
        asset="NVDAc", watch_only=True, dex_vs_cex_spread_bps=None,
        dex_dex_spread_bps=26.58, dex_fee_bps=None,
        dex_secondary_fee_bps=30.0, dex_secondary_dex_id="uniswap",
        sanity_status="ok", sanity_reason="observation only")
    live = _live_reads(live_aero_fees={"fees": {
        "0xf668e21993f0acd7ab00bb1cfbaed0df28a3c8ec": {
            "pool_address": "0xF668e21993f0ACd7ab00BB1cFbAeD0df28A3C8EC",
            "pool_name": "NVDAc/USDC Aero", "asset": "NVDAc",
            "leg": "leg1", "fee_pips": 278, "fee_bps": 2.78,
            "block": 69280000, "status": "chain",
            "rpc": "public (mainnet.base.org)", "error": None}},
        "block": 69280000, "rpc": "public (mainnet.base.org)"})
    (record,) = _records([nvdac], live)
    assert record["decision"]["decision"] == "observation_only"
    assert record["simulations"] == []
    vf = record["fees"]["venue_fees"]["live"]
    assert vf["leg1_bps"] == 2.78 and vf["leg2_bps"] == 30.0, vf
    assert record["spreads"]["dex_dex_excess_gap_bps"] == -6.2
    btceth = _eth_asset(asset="BTCETH", dex_dex_only=True,
                        dex_vs_cex_spread_bps=None,
                        dex_dex_spread_bps=-1.24, dex_fee_bps=5.0,
                        sanity_status="ok",
                        sanity_reason="observation only")
    (record2,) = _records([btceth], live)
    assert record2["decision"]["decision"] == "observation_only"
    assert record2["simulations"] == []
    # Aero leg2 live fee not in this fixture: excess unknown, honest.
    assert record2["spreads"]["dex_dex_excess_gap_bps"] is None
    assert record2["fees"]["venue_fees"]["stress"][
        "dex_dex_excess_gap_bps"] == -12.06


def test_v1_v2_log_summary_backward_compatible():
    (v2,) = _records([_eth_asset()])
    v1 = {"schema_version": 1, "shadow_run_id": "shadow-v1",
          "cycle_started_at_utc": "2026-12-11T00:00:00+00:00",
          "asset": "ETH", "observation_only": False,
          "spreads": {"dex_vs_cex_bps": 5.0, "dex_dex_cross_bps": 1.0},
          "sanity": {"status": "ok", "reason": ""},
          "fees": {"aave_source": "chain", "live_aero_fees": []},
          "fetch_span_s": 1.0, "block": {"number": 1},
          "simulations": [], "decision": {"decision": "no_trade",
                                          "would_fire": False,
                                          "would_fire_dynamic": False}}
    with tempfile.TemporaryDirectory() as tmp:
        log = os.path.join(tmp, "shadow-log.jsonl")
        sm.append_records([v1, v2], log)
        summary = sm.summarize_shadow_log(log)
    assert summary["records"] == 2, summary
    assert summary["schema_versions"] == {1: 1, 2: 1}, summary
    assert summary["dex_dex_excess_gap_bps"]["n"] == 1  # v2 only
    assert summary["route_sanity_status"], summary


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
    print(f"shadow_mode unit tests: {passed}/{len(tests)} passed")
    return 0 if passed == len(tests) else 1


if __name__ == "__main__":
    sys.exit(main())
