#!/usr/bin/env python3
"""Unit tests for robinhood scan math. Paper only."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scan


def test_gap_excess():
    assert abs(scan.gap_bps(101, 100) - 99.503) < 0.01
    assert scan.excess_bps(50, 1, 5) == 44
    assert scan.excess_bps(-50, 1, 5) == 44


def test_price_direction():
    # WETH token0 (18dp), USDG token1 (6dp), price 3000 USDG/WETH
    pool = {"token0": "WETH", "token1": "USDG", "base": "WETH",
            "quote": "USDG"}
    # ratio t1_raw/t0_raw = 3000 * 1e6/1e18 = 3e-9; sqrt = sqrt(ratio)*Q96
    import math
    sqrt_p = int(math.sqrt(3e-9) * scan.sm.Q96)
    assert abs(scan.price_base_in_quote(pool, sqrt_p) - 3000) < 1
    # inverted: USDG token0, WETH token1, base WETH quote USDG
    pool2 = {"token0": "USDG", "token1": "WETH", "base": "WETH",
             "quote": "USDG"}
    sqrt_p2 = int(math.sqrt(1 / 3e-9) * scan.sm.Q96)
    assert abs(scan.price_base_in_quote(pool2, sqrt_p2) - 3000) < 1


def test_net_stack():
    n = scan.net_stack(100.0, 10000, 3000)
    assert abs(n["buffer_usd"] - 2.0) < 1e-9
    assert abs(n["net_aave5_usd"] - (n["net_morpho0_usd"] - 5.0)) < 1e-9
    assert n["gas_usd"] < 0.05  # 500k * 0.02 gwei * $3000 = $0.03


def test_episodes():
    assert scan.count_episodes([1, 2, -1, 3, -2, 4]) == 3
    assert scan.count_episodes([-1, -2]) == 0


def test_state_at_block():
    snaps = [{"price": 1}, {"price": 2}]
    assert scan.state_at_block([10, 20], snaps, {"price": 0}, 15)["price"] == 1
    assert scan.state_at_block([10, 20], snaps, {"price": 0}, 5)["price"] == 0
    assert scan.state_at_block([10, 20], snaps, {"price": 0}, 99)["price"] == 2


def test_swap_topic():
    assert scan.SWAP_TOPIC == \
        "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
    print("all passed")
