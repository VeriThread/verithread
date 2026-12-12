#!/usr/bin/env python3
"""Unit tests for historical_replay.py — synthetic fixtures only.

No network. Coverage: Swap log decoding (signed amounts, tick,
sender/recipient), price reconstruction for every token-order /
decimal combination in the pinned pools, band-adjusted excess gap,
capturable/capture-lag logic, episode counting, uncovered-interval
(cache resume) logic, and the two-leg simulation + cost stack on a
synthetic dislocation (buy cheap / sell expensive must profit
before costs; identical pools must lose the fees).

Run: python3 test_historical_replay.py
"""
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import historical_replay as hr
import swap_math_multitick as sm


def _sqrt_for_price(pool_id, price):
    p = hr.POOLS[pool_id]
    dec0 = hr.TOKENS[p["token0"]][1]
    dec1 = hr.TOKENS[p["token1"]][1]
    t1_per_t0 = price if p["base"] == p["token0"] else 1.0 / price
    ratio = t1_per_t0 / 10 ** (dec0 - dec1)
    return int(math.sqrt(ratio) * sm.Q96)


def _word(v):
    return (v % 2 ** 256).to_bytes(32, "big").hex()


def test_price_reconstruction_all_pools():
    cases = {
        "uni_weth_usdc_30": 3000.0, "uni_weth_usdc_05": 3000.0,
        "aero_weth_usdc": 3000.0, "uni_cbbtc_usdc": 100000.0,
        "aero_cbbtc_usdc": 100000.0, "uni_cbbtc_weth": 33.33,
        "aero_cbbtc_weth": 33.33, "aero_nvdac_usdc": 180.0,
        "uni_nvdac_weth": 0.06,
    }
    for pool_id, price in cases.items():
        got = hr.price_base_in_quote(pool_id,
                                     _sqrt_for_price(pool_id, price))
        assert abs(got / price - 1) < 1e-9, (pool_id, price, got)


def test_decode_swap_log():
    pool_id = "uni_weth_usdc_05"
    sqrt_p = _sqrt_for_price(pool_id, 3000.0)
    data = "0x" + "".join([
        _word(-10 ** 18),        # amount0: pool sends 1 WETH out
        _word(3000 * 10 ** 6),   # amount1: pool receives 3000 USDC
        _word(sqrt_p),
        _word(123456789),        # liquidity
        _word(-200000),          # tick (negative)
    ])
    log = {
        "address": hr.POOLS[pool_id]["address"],
        "blockNumber": hex(69000000),
        "transactionHash": "0x" + "ab" * 32,
        "transactionIndex": hex(3), "logIndex": hex(7),
        "topics": [hr.SWAP_TOPIC,
                   "0x" + "0" * 24 + "11" * 20,
                   "0x" + "0" * 24 + "22" * 20],
        "data": data,
    }
    s = hr.decode_swap_log(log)
    assert s["pool"] == pool_id and s["block"] == 69000000
    assert s["amount0"] == -10 ** 18
    assert s["amount1"] == 3000 * 10 ** 6
    assert s["sqrt_price_x96"] == sqrt_p
    assert s["liquidity"] == 123456789
    assert s["tick"] == -200000
    assert s["sender"] == "0x" + "11" * 20
    assert s["recipient"] == "0x" + "22" * 20
    assert abs(s["price"] - 3000.0) < 1e-6


def test_excess_gap_band():
    # 0.3% pool 25 bps from a 3 bps Aero pool: inside the band.
    gap = hr.gap_bps(3000.0 * math.exp(25 / 10000), 3000.0)
    assert abs(gap - 25) < 1e-9
    assert hr.excess_bps(gap, 30.0, 3.01) < 0
    # Same gap vs 5 bps exec pool: excess positive.
    assert hr.excess_bps(gap, 5.0, 3.01) > 16
    # Sign symmetry.
    assert hr.excess_bps(-gap, 5.0, 3.01) == \
        hr.excess_bps(gap, 5.0, 3.01)


def test_capturable_and_capture_lag():
    assert hr.capturable(0.5) is True
    assert hr.capturable(0.0) is False
    assert hr.capturable(-3.0) is False
    assert hr.capturable(None) is False
    blocks = [100, 105, 106, 120]
    assert hr.first_capture_block(blocks, 104) == 105      # lag 1
    assert hr.first_capture_block(blocks, 103) == 105      # lag 2
    assert hr.first_capture_block(blocks, 102) == 105      # lag 3
    assert hr.first_capture_block(blocks, 101) is None     # lag 4
    assert hr.first_capture_block(blocks, 105) == 106      # strictly after
    assert hr.first_capture_block([], 100) is None


def test_state_at_block():
    blocks = [10, 12, 12, 20]
    snaps = [{"price": 1}, {"price": 2}, {"price": 3}, {"price": 4}]
    seed = {"price": 0}
    assert hr.state_at_block(blocks, snaps, seed, 9) is seed
    assert hr.state_at_block(blocks, snaps, seed, 10)["price"] == 1
    assert hr.state_at_block(blocks, snaps, seed, 12)["price"] == 3
    assert hr.state_at_block(blocks, snaps, seed, 19)["price"] == 3
    assert hr.state_at_block(blocks, snaps, seed, 99)["price"] == 4


def test_episodes_and_uncovered():
    assert hr.count_episodes([]) == 0
    assert hr.count_episodes([-1, 2, 3, -1, 0, 5, -2]) == 2
    assert hr.count_episodes([1, 2, 3]) == 1
    manifest = {"chunks": [{"from": 10, "to": 19},
                           {"from": 30, "to": 39}]}
    assert hr.uncovered_intervals(manifest, 5, 45) == [
        (5, 9), (20, 29), (40, 45)]
    assert hr.uncovered_intervals(manifest, 10, 39) == [(20, 29)]
    assert hr.uncovered_intervals({"chunks": []}, 1, 3) == [(1, 3)]


def _snap(pool_id, price, liquidity):
    sqrt_p = _sqrt_for_price(pool_id, price)
    return {"sqrt_price_x96": sqrt_p,
            "tick": sm.get_tick_at_sqrt_ratio(sqrt_p),
            "liquidity": liquidity, "price": price, "block": 1}


def test_two_leg_dislocation_profits_identical_loses():
    # Deep synthetic liquidity so impact is small vs a 100 bps gap.
    liq = 10 ** 24
    cheap = _snap("uni_weth_usdc_05", 3000.0, liq)
    rich = _snap("aero_weth_usdc", 3000.0 * math.exp(100 / 10000),
                 liq)
    sim = hr.simulate_two_leg("uni_weth_usdc_05", "aero_weth_usdc",
                              cheap, rich, 10000, eth_price=3000.0)
    # Gross ~ (100 - 5 - 3.01) bps of $10k = ~$92, minus tiny impact.
    assert 80 < sim["gross_profit_usd"] < 95, sim
    assert not sim["leg1_partial"] and not sim["leg2_partial"]
    net = hr.net_scenarios(sim["gross_profit_usd"], 10000, 3000.0)
    assert net["aave_usd"] == 5.0 and net["buffer_usd"] == 2.0
    assert net["net_pre_usd"] > 80
    assert abs(net["net_phi_0.5_usd"]
               - net["net_pre_usd"] * 0.5) < 1e-9
    assert abs(net["net_flat_12.50_usd"]
               - (net["net_pre_usd"] - 12.50)) < 1e-9
    # Identical prices: gross must be negative (both fees paid).
    same = hr.simulate_two_leg("uni_weth_usdc_05", "aero_weth_usdc",
                               cheap, _snap("aero_weth_usdc", 3000.0,
                                            liq),
                               10000, eth_price=3000.0)
    assert same["gross_profit_usd"] < 0, same
    # Reverse direction of the dislocation also profits.
    rev = hr.simulate_two_leg("aero_weth_usdc", "uni_weth_usdc_05",
                              _snap("aero_weth_usdc", 3000.0, liq),
                              _snap("uni_weth_usdc_05",
                                    3000.0 * math.exp(100 / 10000),
                                    liq),
                              10000, eth_price=3000.0)
    assert rev["gross_profit_usd"] > 80, rev


def test_two_leg_cbbtc_token_order():
    # cbBTC pools have base=token1; direction flags must still work.
    liq = 10 ** 22
    cheap = _snap("uni_cbbtc_usdc", 100000.0, liq)
    rich = _snap("aero_cbbtc_usdc",
                 100000.0 * math.exp(100 / 10000), liq)
    sim = hr.simulate_two_leg("uni_cbbtc_usdc", "aero_cbbtc_usdc",
                              cheap, rich, 10000, eth_price=3000.0)
    assert sim["gross_profit_usd"] > 50, sim


def test_best_size_picks_grid_max():
    liq = 10 ** 24
    cheap = _snap("uni_weth_usdc_05", 3000.0, liq)
    rich = _snap("aero_weth_usdc", 3000.0 * math.exp(100 / 10000),
                 liq)
    best = hr.best_size("uni_weth_usdc_05", "aero_weth_usdc",
                        cheap, rich, eth_price=3000.0)
    assert best["size_usd"] == 10000  # deep liquidity: bigger wins
    assert best["net_pre_usd"] > 80


def test_pool_addresses_wellformed():
    for pid, p in hr.POOLS.items():
        assert len(p["address"]) == 42, (pid, p["address"])
        int(p["address"], 16)
    # Character-for-character vs quoter_parity pinned pools.
    assert hr.POOLS["aero_cbbtc_usdc"]["address"] == \
        "0x42609aa1e58c5dd7e5a012dc74118fff975f0eac"
    assert hr.POOLS["aero_nvdac_usdc"]["address"] == \
        "0xf668e21993f0acd7ab00bb1cfbaed0df28a3c8ec"


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_")]
    for t in tests:
        t()
        print(f"PASS {t.__name__}")
    print(f"{len(tests)}/{len(tests)} passed")

