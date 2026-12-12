#!/usr/bin/env python3
"""Live multi-tick parity matrix — paper only, read-only.

Compares swap_math_multitick.simulate_exact_input against
QuoterV2 (Uniswap) / Dromos Metaquoter (Aero) at one pinned block,
at sizes that actually cross initialized ticks. Gate: exact 0 wei
amountOut diff AND identical sqrtPriceX96After. Anything else is
reported with its diff in wei/bps — the gate is not weakened.

Writes a JSON record under ~/workspace/verithread-arb-stage1/.
Token USD prices for sizing are derived from pool slot0 at the
same pinned block (no external feed, no spread_monitor run).

NOTE (Dec 11, 2026 evening): this standalone runner is the
original M1-full evidence runner. The canonical integrated path
is now `quoter_parity.py multitick`
(quoter_parity.run_multitick_matrix / check_multitick_parity,
same coverage and gate, reports under
~/workspace/verithread-core/quoter-parity/reports/). Kept for
reproducing the original matrix record; do not extend both.
"""
import json
import os
import sys
from datetime import datetime, timezone
from fractions import Fraction

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import quoter_parity as qp
import swap_math_multitick as sm

OUT_DIR = os.path.expanduser("~/workspace/verithread-arb-stage1")

# (pool dict, venue, USD sizes)
MATRIX = [
    (qp.UNISWAP_POOLS[1], "uniswap", [10000, 100000, 500000]),   # WETH/USDC 0.05%
    (qp.UNISWAP_POOLS[0], "uniswap", [10000, 100000, 500000]),   # WETH/USDC 0.3%
    (qp.UNISWAP_POOLS[2], "uniswap", [10000, 50000, 100000]),    # cbBTC/USDC
    (qp.UNISWAP_POOLS[3], "uniswap", [10000, 50000, 100000]),    # cbBTC/WETH
    (qp.AERO_POOLS[0], "aero", [10000, 50000, 100000]),          # WETH/USDC Aero
    (qp.AERO_POOLS[1], "aero", [10000, 50000, 100000]),          # cbBTC/USDC Aero
]


def human_price_token1_per_token0(pool, sqrt_price_x96):
    dec0 = qp.TOKENS[pool["token0"]]["decimals"]
    dec1 = qp.TOKENS[pool["token1"]]["decimals"]
    return Fraction(sqrt_price_x96, sm.Q96) ** 2 * 10 ** (dec0 - dec1)


def main():
    block = qp._block_number()
    print(f"pinned block {block}", flush=True)
    # USD prices from slot0 at the pinned block.
    sqrt_eth, _, _ = qp.pool_slot0_liquidity(qp.UNISWAP_POOLS[1]["pool"], hex(block))
    eth_usd = float(human_price_token1_per_token0(qp.UNISWAP_POOLS[1], sqrt_eth))
    sqrt_btc, _, _ = qp.pool_slot0_liquidity(qp.UNISWAP_POOLS[2]["pool"], hex(block))
    # cbBTC/USDC: token0=USDC, token1=cbBTC -> cbBTC per USDC; invert.
    btc_usd = float(1 / human_price_token1_per_token0(qp.UNISWAP_POOLS[2], sqrt_btc))
    print(f"ETH ${eth_usd:,.2f} BTC ${btc_usd:,.2f} (slot0-derived)", flush=True)
    prices = {"USDC": 1.0, "WETH": eth_usd, "cbBTC": btc_usd}

    results, errors = [], []
    for pool, venue, sizes in MATRIX:
        try:
            state = sm.LivePoolState(pool["pool"], block)
        except Exception as e:
            errors.append(f"{pool['name']} state: {type(e).__name__}: {e}")
            print(f"ERROR {pool['name']} state: {e}", flush=True)
            continue
        print(f"{pool['name']}: tick {state.tick} spacing {state.tick_spacing} "
              f"fee {state.fee_pips} pips liquidity {state.liquidity}", flush=True)
        for usd in sizes:
            for token_in, token_out in ((pool["token0"], pool["token1"]),
                                        (pool["token1"], pool["token0"])):
                dec = qp.TOKENS[token_in]["decimals"]
                amount = int(usd / prices[token_in] * 10 ** dec)
                zero_for_one = token_in == pool["token0"]
                try:
                    r = sm.simulate_exact_input(state, amount, zero_for_one)
                    if venue == "uniswap":
                        out_q, sqrt_after, crossed_q, _gas = qp.quoter_quote(
                            qp.TOKENS[token_in]["address"],
                            qp.TOKENS[token_out]["address"],
                            amount, pool["fee"], hex(block))
                    else:
                        out_q, sqrt_after, crossed_q = qp.aero_metaquoter_quote(
                            pool["pool"], qp.TOKENS[token_in]["address"],
                            amount, hex(block))
                except Exception as e:
                    errors.append(f"{pool['name']} {token_in}->{token_out} "
                                  f"${usd}: {type(e).__name__}: {e}")
                    print(f"  ERROR ${usd} {token_in}->{token_out}: {e}", flush=True)
                    continue
                diff = out_q - r["amount_out"]
                rec = {
                    "pool": pool["name"], "venue": venue,
                    "pool_address": pool["pool"],
                    "token_in": token_in, "token_out": token_out,
                    "notional_usd": usd, "amount_in": amount,
                    "fee_pips": state.fee_pips,
                    "tick_before": state.tick, "tick_after": r["tick_after"],
                    "local_amount_out": r["amount_out"],
                    "quoter_amount_out": out_q,
                    "diff_wei": diff,
                    "diff_bps": (abs(diff) / out_q * 10000) if out_q else None,
                    "sqrt_match": sqrt_after == r["sqrt_price_x96_after"],
                    "local_initialized_crossed": len(r["initialized_ticks_crossed"]),
                    "quoter_ticks_crossed": crossed_q,
                    "steps": r["steps"], "partial_fill": r["partial_fill"],
                    "amount_remaining": r["amount_remaining"],
                    "passed": diff == 0 and sqrt_after == r["sqrt_price_x96_after"],
                }
                results.append(rec)
                print(f"  ${usd:,} {token_in}->{token_out}: diff {diff} wei, "
                      f"sqrt_match {rec['sqrt_match']}, crossed "
                      f"{rec['local_initialized_crossed']} (quoter "
                      f"{crossed_q}), partial {r['partial_fill']}: "
                      f"{'PASS' if rec['passed'] else 'FAIL'}", flush=True)
        print(f"  rpc calls for pool state: {state.rpc_calls}", flush=True)

    passed = [r for r in results if r["passed"]]
    failed = [r for r in results if not r["passed"]]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    report = {
        "run_id": f"multitick-parity-{stamp}",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "paper_only": True, "block": block,
        "eth_usd_slot0": eth_usd, "btc_usd_slot0": btc_usd,
        "gate": "exact 0 wei amountOut diff AND identical sqrtPriceX96After",
        "summary": {"checks": len(results), "passed": len(passed),
                    "failed": len(failed), "errors": len(errors),
                    "max_abs_diff_wei": max((abs(r["diff_wei"]) for r in results),
                                            default=None),
                    "max_local_crossed": max((r["local_initialized_crossed"]
                                              for r in results), default=None)},
        "results": results, "errors": errors,
    }
    os.makedirs(OUT_DIR, exist_ok=True)
    path = os.path.join(OUT_DIR, f"multitick-matrix-{stamp}.json")
    with open(path, "w") as f:
        json.dump(report, f, indent=2)
    print(f"SUMMARY block {block}: {len(passed)}/{len(results)} passed "
          f"(0 wei + sqrt exact), {len(failed)} failed, {len(errors)} errors")
    print(f"report: {path}")
    return 0 if not failed and not errors else 1


if __name__ == "__main__":
    sys.exit(main())
