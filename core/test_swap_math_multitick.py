#!/usr/bin/env python3
"""Unit tests for swap_math_multitick.py — synthetic fixtures only.

No network, no RPC, no files. Live parity against QuoterV2 /
Metaquoter is exercised separately (see
~/workspace/verithread-arb-stage1/swap-math-multitick-2026-12-11.md).

Coverage:
- TickMath boundary values (min/max/0 sqrt ratios, roundtrip).
- In-tick equivalence with quoter_parity.local_quote (the calibrated
  single-tick math), both directions, fee pips 500 / 3000 / 384
  (384 = a dynamic Aero-style fee, not a fixed tier).
- One initialized-tick crossing and multiple crossings, both
  directions, with liquidityNet sign checks.
- Zero-liquidity gap traversal, both directions.
- Fee accounting: consumed = amountIn steps + fees; higher fee ->
  less out.
- Price-limit partial fill and liquidity-exhaustion partial fill.
- Zero input, invalid fee, invalid price limit.

Run: python3 test_swap_math_multitick.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import swap_math_multitick as sm
import quoter_parity as qp

L = 10 ** 21          # active liquidity in fixtures
SPACING = 10
SQRT0 = sm.Q96        # price 1.0, tick 0


def _state(fee_pips=500, ticks=None, liquidity=L):
    return sm.SyntheticPoolState(SQRT0, 0, liquidity, SPACING,
                                 fee_pips, ticks or {})


def test_tick_math_boundaries():
    assert sm.get_sqrt_ratio_at_tick(0) == sm.Q96
    assert sm.get_sqrt_ratio_at_tick(sm.MIN_TICK) == sm.MIN_SQRT_RATIO
    assert sm.get_sqrt_ratio_at_tick(sm.MAX_TICK) == sm.MAX_SQRT_RATIO
    for t in (-887272, -100000, -12345, -1, 0, 1, 100, 12345, 100000, 887271):
        s = sm.get_sqrt_ratio_at_tick(t)
        assert sm.get_tick_at_sqrt_ratio(s) == t, (t, s)
        # sqrt ratio strictly increasing in tick
        assert sm.get_sqrt_ratio_at_tick(t) < sm.get_sqrt_ratio_at_tick(t + 1)


def test_in_tick_equivalence_with_single_tick():
    # No initialized ticks anywhere near: multi-tick engine must
    # reproduce the calibrated single-tick math exactly, both
    # directions, at fixed tiers and a dynamic-style fee.
    for fee in (500, 3000, 384):
        for zero_for_one in (True, False):
            for amount in (10 ** 12, 10 ** 15, 10 ** 17):
                r = sm.simulate_exact_input(_state(fee), amount, zero_for_one)
                sqrt_next, out = qp.local_quote(SQRT0, L, amount, fee,
                                                zero_for_one)
                assert r["amount_out"] == out, (fee, zero_for_one, amount, r, out)
                assert r["sqrt_price_x96_after"] == sqrt_next, (fee, zero_for_one)
                assert r["initialized_ticks_crossed"] == []
                assert not r["partial_fill"] and r["amount_remaining"] == 0
                assert r["amount_in_consumed"] == amount


def test_one_crossing_up():
    # Liquidity halves above tick 100. Input sized to cross 100 but
    # stop well before any further boundary.
    ticks = {100: -L // 2, 1000: -L // 2}
    r = sm.simulate_exact_input(_state(500, ticks), 8 * 10 ** 18, False)
    assert r["initialized_ticks_crossed"] == [100], r
    assert r["liquidity_after"] == L - L // 2, r
    assert not r["partial_fill"] and r["amount_remaining"] == 0
    assert r["tick_after"] >= 100
    # Crossing into thinner liquidity must yield LESS out than the
    # single-tick extrapolation at constant liquidity.
    _, out_single = qp.local_quote(SQRT0, L, 8 * 10 ** 18, 500, False)
    assert r["amount_out"] < out_single, (r["amount_out"], out_single)


def test_one_crossing_down():
    # Mirror image: crossing tick -100 downward removes liquidity
    # (liquidityNet at a lower bound is positive; core negates it
    # for zeroForOne).
    ticks = {-100: L // 2, -1000: L // 2}
    r = sm.simulate_exact_input(_state(500, ticks), 8 * 10 ** 18, True)
    assert r["initialized_ticks_crossed"] == [-100], r
    assert r["liquidity_after"] == L - L // 2, r
    assert not r["partial_fill"] and r["amount_remaining"] == 0
    assert r["tick_after"] < -100
    _, out_single = qp.local_quote(SQRT0, L, 8 * 10 ** 18, 500, True)
    assert r["amount_out"] < out_single, (r["amount_out"], out_single)


def test_multiple_crossings_and_zero_liquidity_gap_up():
    # L: 1e21 -> 5e20 at 100 -> 0 at 200 (gap 200..300) -> 8e20 at 300.
    ticks = {100: -5 * 10 ** 20, 200: -5 * 10 ** 20,
             300: 8 * 10 ** 20, 2000: -8 * 10 ** 20}
    r = sm.simulate_exact_input(_state(500, ticks), 3 * 10 ** 19, False)
    assert r["initialized_ticks_crossed"] == [100, 200, 300], r
    assert r["liquidity_after"] == 8 * 10 ** 20, r
    assert not r["partial_fill"] and r["amount_remaining"] == 0
    assert r["amount_out"] > 0


def test_multiple_crossings_and_zero_liquidity_gap_down():
    ticks = {-100: 5 * 10 ** 20, -200: 5 * 10 ** 20,
             -300: -8 * 10 ** 20, -2000: 8 * 10 ** 20}
    r = sm.simulate_exact_input(_state(500, ticks), 3 * 10 ** 19, True)
    assert r["initialized_ticks_crossed"] == [-100, -200, -300], r
    assert r["liquidity_after"] == 8 * 10 ** 20, r
    assert not r["partial_fill"] and r["amount_remaining"] == 0
    assert r["amount_out"] > 0


def test_zero_liquidity_from_start():
    # No active liquidity until tick 100: price traverses the empty
    # range for free, then swaps against the liquidity above.
    ticks = {100: L, 1000: -L}
    r = sm.simulate_exact_input(_state(500, ticks, liquidity=0),
                                10 ** 18, False)
    assert r["initialized_ticks_crossed"] == [100], r
    assert r["liquidity_after"] == L, r
    assert r["amount_out"] > 0 and not r["partial_fill"]


def test_fee_tiers_and_accounting():
    ticks = {100: -L // 2, 1000: -L // 2}
    outs = {}
    for fee in (384, 500, 3000):
        r = sm.simulate_exact_input(_state(fee, ticks), 8 * 10 ** 18, False)
        outs[fee] = r["amount_out"]
        # Every wei of input is either swap input or fee.
        assert r["amount_in_consumed"] == 8 * 10 ** 18
        assert 0 < r["fee_total"] < 8 * 10 ** 18
        # Fee is roughly fee_pips of input (within step rounding).
        expected = 8 * 10 ** 18 * fee // 10 ** 6
        assert abs(r["fee_total"] - expected) <= 8 * 10 ** 18 // 10 ** 4, r
    assert outs[384] > outs[500] > outs[3000], outs


def test_price_limit_partial_fill():
    limit = sm.get_sqrt_ratio_at_tick(50)
    r = sm.simulate_exact_input(_state(500), 10 ** 20, False,
                                sqrt_price_limit_x96=limit)
    assert r["partial_fill"] and r["amount_remaining"] > 0, r
    assert r["sqrt_price_x96_after"] == limit, r
    assert r["amount_in_consumed"] + r["amount_remaining"] == 10 ** 20


def test_liquidity_exhaustion_partial_fill():
    # All liquidity ends at tick 200; a huge input traverses the
    # empty range to the max price limit and partially fills.
    ticks = {200: -L}
    r = sm.simulate_exact_input(_state(500, ticks), 10 ** 24, False)
    assert r["partial_fill"] and r["amount_remaining"] > 0, r
    assert r["initialized_ticks_crossed"] == [200], r
    assert r["liquidity_after"] == 0, r
    assert r["sqrt_price_x96_after"] == sm.MAX_SQRT_RATIO - 1, r
    assert r["amount_out"] > 0


def test_zero_input_and_validation():
    r = sm.simulate_exact_input(_state(500), 0, False)
    assert r["amount_out"] == 0 and r["steps"] == 0 and not r["partial_fill"]
    for bad in (lambda: sm.simulate_exact_input(_state(10 ** 6), 100, False),
                lambda: sm.simulate_exact_input(_state(500), -1, False),
                lambda: sm.simulate_exact_input(
                    _state(500), 100, False,
                    sqrt_price_limit_x96=SQRT0),          # limit not above
                lambda: sm.simulate_exact_input(
                    _state(500), 100, True,
                    sqrt_price_limit_x96=SQRT0 * 2)):     # limit not below
        try:
            bad()
        except ValueError:
            pass
        else:
            raise AssertionError("expected ValueError")


def test_bitmap_word_boundaries():
    # Initialized ticks several bitmap words away (spacing 10 ->
    # one word spans 2560 ticks), both directions, negative ticks.
    ticks = {3000: -L // 2, 6000: -L // 2}
    r = sm.simulate_exact_input(_state(500, ticks), 2 * 10 ** 20, False)
    assert r["initialized_ticks_crossed"][:1] == [3000], r
    ticks_down = {-3000: L // 2, -6000: L // 2}
    r = sm.simulate_exact_input(_state(500, ticks_down), 2 * 10 ** 20, True)
    assert r["initialized_ticks_crossed"][:1] == [-3000], r


def test_exact_boundary_start():
    # Starting exactly on an initialized tick: swapping down crosses
    # it immediately (liquidityNet applied, negated); swapping up
    # must not re-cross it.
    sqrt100 = sm.get_sqrt_ratio_at_tick(100)
    down = sm.SyntheticPoolState(sqrt100, 100, L, SPACING, 500,
                                 {100: L // 2, -1000: L // 2})
    r = sm.simulate_exact_input(down, 10 ** 18, True)
    assert r["initialized_ticks_crossed"] == [100], r
    assert r["liquidity_after"] == L - L // 2, r
    up = sm.SyntheticPoolState(sqrt100, 100, L, SPACING, 500,
                               {100: -L // 2, 1000: -L // 2})
    r = sm.simulate_exact_input(up, 10 ** 18, False)
    assert r["initialized_ticks_crossed"] == [], r
    assert r["liquidity_after"] == L, r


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
    print(f"swap_math_multitick unit tests: {passed}/{len(tests)} passed")
    return 0 if passed == len(tests) else 1


if __name__ == "__main__":
    sys.exit(main())
