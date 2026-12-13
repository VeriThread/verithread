#!/usr/bin/env python3
"""Unit tests for replay.py pure helpers. Run: python3 test_replay.py"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from replay import lif, decode_aave_config, aave_net_bonus_frac, eth_price_from_slot0, score_bars, stats, parse_callback_deltas

def approx(a, b, tol=1e-6): assert abs(a - b) < tol, (a, b)

# LIF table from mechanism notes (primary formula)
approx(lif(0.385), 1.15)                 # capped
approx(lif(0.625), 1.1268, 1e-4)
approx(lif(0.77), 1.0741, 1e-4)
approx(lif(0.86), 1.0438, 1e-4)
approx(lif(0.915), 1.0262, 1e-4)
approx(lif(0.945), 1.0168, 1e-4)

# Aave WETH config word read live at block 66,791,576
cfg = decode_aave_config(int("100000000000000000000103e800001e848000015f9005dc8512290420d01fa4", 16))
assert cfg["ltv_bps"] == 8100 and cfg["liquidation_threshold_bps"] == 8400
assert cfg["liquidation_bonus_bps"] == 10500 and cfg["decimals"] == 18
assert cfg["liquidation_protocol_fee_bps"] == 1000, cfg

# Net bonus: 5% bonus, 10% protocol fee share -> 4.5% (matches the
# USDbC->USDC event ratio 6.333605/6.060867 = 1.0450)
approx(aave_net_bonus_frac(10500, 1000), 0.045)
approx(6.333605 / 6.060867, 1.045, 1e-3)

# ETH price from pinned pool slot0 at window start (~$1,394)
approx(eth_price_from_slot0(int("2727d2027b6aeb73e35d6", 16)), 1394.40, 0.5)

# Bars: advance needs >=20 eps, >=10% net>=$2, median positive >=$2
eps = [{"net_pre_bid_usd": 5.0, "net_bid80_usd": 1.0, "net_bid90_usd": 0.5, "net_bid95_usd": 0.0}] * 3 \
    + [{"net_pre_bid_usd": -1.0, "net_bid80_usd": -2.0, "net_bid90_usd": -2.0, "net_bid95_usd": -2.0}] * 27
b = score_bars(eps)
assert b["pre_bid_upper_bound"]["net_ge_2_pct"] == 10.0
assert b["pre_bid_upper_bound"]["advance"] is True
assert b["pre_bid_upper_bound"]["median_net_usd"] == -1.0
assert b["bid_90pct_bonus"]["kill"] is True  # 0% >= $2
assert score_bars(eps[:5])["pre_bid_upper_bound"]["kill"] is True  # <10 episodes

assert stats([1, 2, 3])["median"] == 2
print("all tests passed")

# Callback revert data from live WETH/USDC fee500 sim at block 66,791,576:
# sell 1 WETH -> delta0=+1e18, delta1=-USDC out
d = parse_callback_deltas("0xfa461e330000000000000000000000000000000000000000000000000de0b6b3a7640000ffffffffffffffffffffffffffffffffffffffffffffffffffffffffacecc5a100000000000000000000000000000000000000000000000000000000000000600000000000000000000000000000000000000000000000000000000000000000")
assert d[0] == 10**18 and -2_000_000_000 < d[1] < -1_000_000_000, d
print("callback delta parse ok", d)
