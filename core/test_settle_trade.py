#!/usr/bin/env python3
"""Tests for settle_trade.py (the Stage 3 settlement step).

Stdlib only. No RPC, no broadcast, no signing, no key. All state lives
in a temp dir; the real ledger / accumulator are never touched.
Receipts here are SYNTHETIC fixtures in the ERC-4337 v0.7
eth_getUserOperationReceipt shape — they are not real bundler output,
and the profit figure reused from the Sepolia VNet rehearsal (P1,
tx 0xbc7fc007…, profit 802422559811 wei) is only a realistic number
for the arithmetic, not a UserOp receipt (P1 was a direct call).

Run:  python3 test_settle_trade.py
Exit:  0 when every check passes, 1 otherwise.
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import settle_trade as st

PASSED = 0
FAILED = 0

CONTRACT = "0x68b4D34917c382C2cBA89D6aA382A861dF69d13B"
KEY = "base-sepolia/ETH-USDC/pool/66892986"
ETH_PRICE = 3557.0
# P1 rehearsal numbers: profit 802,422,559,811 wei; gas 382,081 @ 0.006 gwei.
P1_PROFIT_WEI = 802422559811
P1_GAS_WEI = 382081 * 6000000


def check(name, cond, detail=""):
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print(f"  PASS — {name}")
    else:
        FAILED += 1
        print(f"  FAIL — {name} {detail}")


def profit_log(profit_wei):
    """One ArbitrageExecuted log: amount, premium, feeBps, profit."""
    words = [80000000000000, 400000000000, 5, profit_wei]
    data = "0x" + "".join(f"{w:064x}" for w in words)
    return {"address": CONTRACT,
            "topics": [st.arbitrage_executed_topic(),
                       "0x" + "0" * 24 + "833589fcd6edb6e08f4c7c32d4f71b54bda02913",
                       "0x" + "0" * 24 + "8ec700ff4b660e469a5aed8d5f6cfaac1bef39f6"],
            "data": data}


def success_receipt():
    return {"userOpHash": "0xabc", "success": True,
            "actualGasCost": hex(P1_GAS_WEI),
            "actualGasUsed": hex(382081),
            "receipt": {"gasUsed": hex(382081),
                        "effectiveGasPrice": hex(6000000),
                        "logs": [profit_log(P1_PROFIT_WEI)]}}


def revert_receipt():
    return {"userOpHash": "0xdef", "success": False,
            "actualGasCost": hex(554428 * 6000000),
            "actualGasUsed": hex(554428),
            "receipt": {"gasUsed": hex(554428),
                        "effectiveGasPrice": hex(6000000), "logs": []}}


def tmp_paths():
    d = tempfile.mkdtemp()
    return (os.path.join(d, "daily_loss.jsonl"),
            os.path.join(d, "ledger.jsonl"))


def read_jsonl(path):
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return [json.loads(l) for l in f if l.strip()]


def main():
    # 1. Successful settlement: profit parsed, gas + 7% CDP billed,
    #    net written to the accumulator and the ledger.
    dl, lg = tmp_paths()
    s, err = st.settle_from_receipt(success_receipt(), KEY, CONTRACT,
                                    ETH_PRICE, daily_loss_path=dl,
                                    ledger_path=lg)
    check("success settles without error", err is None, str(err))
    exp_profit = P1_PROFIT_WEI / 1e18 * ETH_PRICE
    exp_gas = P1_GAS_WEI / 1e18 * ETH_PRICE
    check("profit_usd matches P1 arithmetic",
          s and abs(s["profit_usd"] - round(exp_profit, 6)) < 1e-9,
          str(s))
    check("cdp billed is gas * 1.07",
          s and abs(s["cdp_billed_usd"] - round(exp_gas * 1.07, 6)) < 1e-9,
          str(s))
    check("net is profit minus CDP-billed gas",
          s and abs(s["net_usd"] - round(exp_profit - exp_gas * 1.07, 6)) < 1e-9,
          str(s))
    acc = read_jsonl(dl)
    check("accumulator gains exactly one entry", len(acc) == 1, str(acc))
    check("accumulator net matches settlement",
          acc and abs(acc[0]["net_usd"] - s["net_usd"]) < 1e-6, str(acc))
    check("accumulator carries the idempotency key",
          acc and acc[0]["idempotency_key"] == KEY, str(acc))
    led = read_jsonl(lg)
    check("ledger gains one settlement entry",
          len(led) == 1 and led[0].get("settlement") is True, str(led))

    # 2. Double settlement of the same key is refused, nothing appended.
    s2, err2 = st.settle_from_receipt(success_receipt(), KEY, CONTRACT,
                                      ETH_PRICE, daily_loss_path=dl,
                                      ledger_path=lg)
    check("double settle refused", s2 is None and "already settled" in (err2 or ""),
          str(err2))
    check("accumulator still one entry after double-settle attempt",
          len(read_jsonl(dl)) == 1)

    # 3. Reverted UserOp: profit 0, gas still recorded as a loss.
    dl, lg = tmp_paths()
    s, err = st.settle_from_receipt(revert_receipt(), KEY, CONTRACT,
                                    ETH_PRICE, daily_loss_path=dl,
                                    ledger_path=lg)
    check("revert settles without error", err is None, str(err))
    exp_gas_r = 554428 * 6000000 / 1e18 * ETH_PRICE
    check("revert net is negative CDP-billed gas",
          s and s["profit_usd"] == 0
          and abs(s["net_usd"] - round(-exp_gas_r * 1.07, 6)) < 1e-9,
          str(s))
    acc = read_jsonl(dl)
    check("revert loss lands in the accumulator",
          len(acc) == 1 and acc[0]["net_usd"] < 0, str(acc))

    # 4. Success with no ArbitrageExecuted log: fail closed, nothing written.
    dl, lg = tmp_paths()
    bad = success_receipt()
    bad["receipt"]["logs"] = []
    s, err = st.settle_from_receipt(bad, KEY, CONTRACT, ETH_PRICE,
                                    daily_loss_path=dl, ledger_path=lg)
    check("success without profit log refused",
          s is None and err is not None and "no ArbitrageExecuted" in err,
          str(err))
    check("nothing written on accounting mismatch",
          read_jsonl(dl) == [] and read_jsonl(lg) == [])

    # 5. Gas fallback: no actualGasCost -> gasUsed * effectiveGasPrice.
    dl, lg = tmp_paths()
    r = success_receipt()
    del r["actualGasCost"]
    del r["actualGasUsed"]
    s, err = st.settle_from_receipt(r, KEY, CONTRACT, ETH_PRICE,
                                    daily_loss_path=dl, ledger_path=lg)
    check("gas fallback settles", err is None, str(err))
    check("gas fallback cost matches",
          s and s["gas_cost_wei"] == P1_GAS_WEI, str(s))

    # 6. Dry run: computes but writes nothing.
    dl, lg = tmp_paths()
    s, err = st.settle_from_receipt(success_receipt(), KEY, CONTRACT,
                                    ETH_PRICE, daily_loss_path=dl,
                                    ledger_path=lg, dry_run=True)
    check("dry run computes", err is None and s is not None, str(err))
    check("dry run writes nothing",
          read_jsonl(dl) == [] and read_jsonl(lg) == [])

    # 7. Polling: receipt absent twice, then present.
    calls = {"n": 0}
    orig = st.le.get_user_operation_receipt

    def flaky(url, h):
        calls["n"] += 1
        return None if calls["n"] < 3 else success_receipt()
    st.le.get_user_operation_receipt = flaky
    try:
        receipt, err = st.poll_receipt("https://bundler.example", "0xabc",
                                       timeout_secs=30, poll_secs=0)
    finally:
        st.le.get_user_operation_receipt = orig
    check("poll waits for the receipt",
          err is None and receipt is not None and calls["n"] == 3,
          f"calls={calls['n']} err={err}")

    # 8. Polling timeout: never appears -> error, nothing to settle.
    st.le.get_user_operation_receipt = lambda url, h: None
    try:
        receipt, err = st.poll_receipt("https://bundler.example", "0xabc",
                                       timeout_secs=0, poll_secs=0)
    finally:
        st.le.get_user_operation_receipt = orig
    check("poll timeout reports unsettled",
          receipt is None and err is not None and "not settled yet" in err,
          str(err))

    # 9. A log from another contract is ignored (not our profit).
    dl, lg = tmp_paths()
    r = success_receipt()
    r["receipt"]["logs"] = [dict(profit_log(P1_PROFIT_WEI),
                                 address="0x0000000000000000000000000000000000000001")]
    s, err = st.settle_from_receipt(r, KEY, CONTRACT, ETH_PRICE,
                                    daily_loss_path=dl, ledger_path=lg)
    check("foreign-contract log does not count as profit",
          s is None and err is not None, str(err))

    print(f"\n{PASSED} passed, {FAILED} failed")
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
