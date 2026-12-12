#!/usr/bin/env python3
"""Unit tests for quoter_parity.check_multitick_parity (M1-full
integration, Dec 11, 2026). Synthetic pool state + injected quoter
function — no RPC, no network. Live parity itself is exercised by
`quoter_parity.py multitick` and `quoter_parity.py unit` (16/16).

Run: python3 test_quoter_parity_multitick.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import quoter_parity as qp
import swap_math_multitick as sm

POOL = qp.UNISWAP_POOLS[1]  # WETH/USDC 0.05%, token0 WETH, token1 USDC


def _state(liquidity=10 ** 21, ticks=None):
    return sm.SyntheticPoolState(sm.Q96, 0, liquidity, 10, 500, ticks or {})


def _honest_quoter(state):
    def quote(token_in, token_out, amount_in):
        sim = sm.simulate_exact_input(state, amount_in,
                                      token_in == POOL["token0"])
        return (sim["amount_out"], sim["sqrt_price_x96_after"],
                len(sim["initialized_ticks_crossed"]))
    return quote


def test_multitick_pass_exact_gate():
    state = _state(ticks={100: 10 ** 20, -100: -(10 ** 20)})
    r = qp.check_multitick_parity(
        POOL, "uniswap", "WETH", "USDC", 10 ** 20, 69250000,
        state=state, quoter_fn=_honest_quoter(state))
    assert r["passed"] is True and r["verdict"] == "PASS", r
    assert r["diff_wei"] == 0 and r["sqrt_after_matches_local"], r
    assert r["block"] == 69250000 and r["fee_pips"] == 500, r


def test_multitick_one_wei_diff_fails():
    state = _state()
    honest = _honest_quoter(state)

    def off_by_one(token_in, token_out, amount_in):
        out, sqrt_after, crossed = honest(token_in, token_out, amount_in)
        return out + 1, sqrt_after, crossed

    r = qp.check_multitick_parity(
        POOL, "uniswap", "USDC", "WETH", 10 ** 12, hex(69250000),
        state=state, quoter_fn=off_by_one)
    assert r["passed"] is False and r["verdict"] == "FAIL", r
    assert r["diff_wei"] == 1, r


def test_multitick_sqrt_mismatch_fails_even_at_zero_diff():
    state = _state()
    honest = _honest_quoter(state)

    def wrong_sqrt(token_in, token_out, amount_in):
        out, sqrt_after, crossed = honest(token_in, token_out, amount_in)
        return out, sqrt_after + 1, crossed

    r = qp.check_multitick_parity(
        POOL, "uniswap", "WETH", "USDC", 10 ** 18, 69250000,
        state=state, quoter_fn=wrong_sqrt)
    assert r["diff_wei"] == 0 and r["passed"] is False, r


def test_multitick_partial_fill_reported_not_hidden():
    # Liquidity vanishes just above spot; a large USDC->WETH buy
    # (price up) partial-fills. Same partial result from the
    # quoter passes parity, with the remainder reported.
    liquidity = 10 ** 18
    state = _state(liquidity=liquidity, ticks={20: -liquidity})
    r = qp.check_multitick_parity(
        POOL, "uniswap", "USDC", "WETH", 10 ** 22, 69250000,
        state=state, quoter_fn=_honest_quoter(state))
    assert r["partial_fill"] is True, r
    assert r["amount_remaining"] > 0, r
    assert r["passed"] is True and "partial fill" in r["verdict"], r


def test_multitick_requires_pinned_block_and_valid_direction():
    state = _state()
    for block, token_in, token_out in (
            ("latest", "WETH", "USDC"),
            (69250000, "WETH", "WETH"),
            (69250000, "cbBTC", "USDC")):
        try:
            qp.check_multitick_parity(
                POOL, "uniswap", token_in, token_out, 1000, block,
                state=state, quoter_fn=_honest_quoter(state))
        except ValueError:
            continue
        raise AssertionError(
            f"expected ValueError for block={block} {token_in}->{token_out}")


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
    print(f"quoter_parity multitick unit tests: {passed}/{len(tests)} passed")
    return 0 if passed == len(tests) else 1


if __name__ == "__main__":
    sys.exit(main())
