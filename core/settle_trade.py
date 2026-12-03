#!/usr/bin/env python3
"""Settlement step for VerithreadArb broadcasts (Stage 3 prerequisite).

Fills the gap named in the Stage 1 design review and the Sepolia VNet
rehearsal report (2026-12-03 §8): ``live_executor.record_realized_outcome()``
exists, but nothing ever calls it. A broadcast trade's realized net is
only known after the fact, from the bundler receipt — so without this
step the daily-loss accumulator never learns what a live trade actually
made or lost, and the daily loss cap (Stage 1 gate (d)) would be blind
to real outcomes.

What this does (read-only until the final append):
  1. Polls the bundler with ``live_executor.get_user_operation_receipt``
     (``eth_getUserOperationReceipt``) until the receipt appears or the
     timeout expires. Never broadcasts, never signs, never holds a key.
  2. Parses the receipt:
       - ``success`` — whether the UserOperation executed;
       - gas actually charged — ``actualGasCost`` when the bundler
         reports it, else ``receipt.gasUsed * receipt.effectiveGasPrice``;
       - profit — the ``profit`` field of the ``ArbitrageExecuted`` event
         emitted by the VerithreadArb contract (4th data word; the event
         is ``ArbitrageExecuted(address,uint256,uint256,uint256,uint256,
         address)`` with asset and owner indexed). Only logs from the
         contract address are read.
  3. Converts to USD with an operator-supplied ETH price (``--eth-price``,
     the same price the decision was evaluated at — this script fetches
     no price, so no hidden oracle can move the number).
  4. Computes the realized net the way Taylor actually pays for it:
     gas through the CDP paymaster is billed at cost + 7% a month, so
     ``net_usd = profit_usd - gas_cost_usd * 1.07``. Both the raw gas
     cost and the CDP-billed cost are recorded. A reverted UserOp has
     profit 0 and still burns gas — that is the "revert saves the
     principal, not the gas" case, recorded as a negative net.
  5. Guards against double settlement: if the idempotency key is
     already in the daily-loss accumulator, it refuses to append again
     (settling twice would double-count a loss and could wrongly trip
     the daily loss cap). The check-then-append is not atomic across
     processes — run one settlement at a time for a given key.
  6. Appends one entry to the daily-loss accumulator via
     ``record_realized_outcome()`` and one settlement entry to the
     ledger (joinable on ``idempotencyKey``), then prints the result
     as JSON.

Fail-closed rules: receipt not found within the timeout -> exit 2,
nothing written. Receipt says success but carries no
``ArbitrageExecuted`` log from the contract -> exit 3, nothing written
(an accounting mismatch, not a zero-profit trade — guessing would
record a phantom loss). Any corrupt accumulator line -> the
accumulator reader already fails closed; this script surfaces it and
writes nothing.

Usage:
  python3 settle_trade.py settle --user-op-hash 0x... \\
      --idempotency-key base/ETH-USDC/pool/12345678 \\
      --bundler-url https://... --contract 0x... --eth-price 3557
  python3 settle_trade.py settle --receipt-json receipt.json \\
      --idempotency-key ... --contract 0x... --eth-price 3557 [--dry-run]

  --receipt-json settles from a saved bundler receipt instead of
  polling (useful when the operator saved the bundler's output).
  --dry-run prints the computed settlement without writing anything.
  --timeout-secs (default 120) and --poll-secs (default 5) bound the
  poll. --asset-decimals (default 18, WETH) scales the profit.

Stdlib only. No RPC write, no signing, no key. All state lives in the
paths passed in; defaults are the executor's ledger / accumulator.
"""

import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import live_executor as le

CDP_MARKUP = 1.07  # CDP paymaster bills gas at cost + 7% per month.
ARBITRAGE_EXECUTED_SIG = (
    "ArbitrageExecuted(address,uint256,uint256,uint256,uint256,address)")
DEFAULT_TIMEOUT_SECS = 120
DEFAULT_POLL_SECS = 5


def arbitrage_executed_topic():
    """Topic0 of ArbitrageExecuted, via the executor's own keccak."""
    return "0x" + le.keccak256(
        ARBITRAGE_EXECUTED_SIG.encode()).hex()


def _int_hex(value):
    """Parse an int from a hex string or a plain int; None on failure."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str):
        try:
            return int(value, 16) if value.startswith(("0x", "0X")) \
                else int(value)
        except ValueError:
            return None
    return None


def parse_receipt(receipt, contract_address):
    """Extract (success, gas_cost_wei, profit_wei) from a UserOp receipt.

    Returns (result_dict, error_str). result_dict is None on error.
    ``receipt`` is the eth_getUserOperationReceipt object: top-level
    ``success`` (bool), ``actualGasCost`` / ``actualGasUsed`` (v0.7),
    and a nested ``receipt`` with ``gasUsed``, ``effectiveGasPrice``
    and ``logs``. Profit comes only from an ArbitrageExecuted log
    emitted by ``contract_address``.
    """
    if not isinstance(receipt, dict):
        return None, "receipt is not an object"
    success = receipt.get("success")
    if not isinstance(success, bool):
        return None, "receipt has no boolean 'success' field"
    # Gas actually charged (wei).
    gas_cost_wei = _int_hex(receipt.get("actualGasCost"))
    if gas_cost_wei is None:
        inner = receipt.get("receipt") or {}
        gas_used = _int_hex(inner.get("gasUsed"))
        gas_price = _int_hex(inner.get("effectiveGasPrice"))
        if gas_used is None or gas_price is None:
            return None, ("receipt has neither actualGasCost nor "
                          "gasUsed*effectiveGasPrice")
        gas_cost_wei = gas_used * gas_price
    # Profit from the contract's ArbitrageExecuted log.
    inner = receipt.get("receipt") or {}
    logs = inner.get("logs") or receipt.get("logs") or []
    topic0 = arbitrage_executed_topic()
    contract = contract_address.lower()
    profit_wei = None
    for log in logs:
        if not isinstance(log, dict):
            continue
        if (log.get("address") or "").lower() != contract:
            continue
        topics = log.get("topics") or []
        if not topics or (topics[0] or "").lower() != topic0:
            continue
        data = log.get("data") or ""
        if not isinstance(data, str) or not data.startswith("0x"):
            return None, "ArbitrageExecuted log has malformed data"
        body = data[2:]
        if len(body) < 256:  # 4 words x 64 hex chars
            return None, "ArbitrageExecuted log data too short"
        # Data words: amount, premium, feeBps, profit.
        profit_wei = int(body[192:256], 16)
        break
    if success and profit_wei is None:
        return None, ("receipt reports success but no ArbitrageExecuted "
                      "log from the contract — accounting mismatch, "
                      "refusing to guess a profit")
    if not success:
        profit_wei = 0
    return {"success": success, "gas_cost_wei": gas_cost_wei,
            "profit_wei": profit_wei}, None


def has_realized_outcome(idempotency_key, daily_loss_path):
    """True if the key is already in the accumulator (double-settle guard)."""
    try:
        with open(daily_loss_path) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    return None, "corrupt accumulator line"
                if isinstance(entry, dict) and \
                        entry.get("idempotency_key") == idempotency_key:
                    return True, None
    except FileNotFoundError:
        return False, None
    except OSError as e:
        return None, f"accumulator unreadable ({type(e).__name__}: {e})"
    return False, None


def settle_from_receipt(receipt, idempotency_key, contract_address,
                        eth_price_usd, asset_decimals=18,
                        daily_loss_path=le.DEFAULT_DAILY_LOSS_PATH,
                        ledger_path=le.DEFAULT_LEDGER_PATH,
                        dry_run=False):
    """Settle one broadcast from an already-fetched receipt.

    Returns (settlement_dict, error_str). On error nothing is written.
    """
    parsed, err = parse_receipt(receipt, contract_address)
    if err:
        return None, err
    already, err = has_realized_outcome(idempotency_key, daily_loss_path)
    if err:
        return None, err
    if already:
        return None, (f"idempotency key {idempotency_key} already settled "
                      "— refusing to record it twice")
    scale = 10 ** asset_decimals
    profit_usd = parsed["profit_wei"] / scale * eth_price_usd
    gas_cost_usd = parsed["gas_cost_wei"] / 1e18 * eth_price_usd
    cdp_billed_usd = gas_cost_usd * CDP_MARKUP
    net_usd = profit_usd - cdp_billed_usd
    settlement = {
        "idempotency_key": idempotency_key,
        "success": parsed["success"],
        "profit_wei": parsed["profit_wei"],
        "profit_usd": round(profit_usd, 6),
        "gas_cost_wei": parsed["gas_cost_wei"],
        "gas_cost_usd": round(gas_cost_usd, 6),
        "cdp_billed_usd": round(cdp_billed_usd, 6),
        "net_usd": round(net_usd, 6),
        "eth_price_usd": eth_price_usd,
        "contract_address": contract_address,
        "dry_run": dry_run,
    }
    if dry_run:
        return settlement, None
    le.record_realized_outcome(net_usd, idempotency_key,
                               source="settlement",
                               daily_loss_path=daily_loss_path)
    ledger_entry = dict(settlement)
    ledger_entry["idempotencyKey"] = idempotency_key
    ledger_entry["settlement"] = True
    ledger_entry["ts"] = le.datetime.now(le.timezone.utc).isoformat()
    le.append_ledger(ledger_entry, ledger_path=ledger_path)
    return settlement, None


def poll_receipt(bundler_url, user_op_hash, timeout_secs, poll_secs):
    """Poll eth_getUserOperationReceipt until it appears or times out."""
    deadline = time.time() + timeout_secs
    while True:
        receipt = le.get_user_operation_receipt(bundler_url, user_op_hash)
        if receipt is not None:
            return receipt, None
        if time.time() >= deadline:
            return None, (f"no UserOperation receipt for {user_op_hash} "
                          f"after {timeout_secs}s — trade not settled yet, "
                          "nothing written; retry later")
        time.sleep(min(poll_secs, max(0, deadline - time.time())))


def _parse_args(argv):
    if len(argv) < 2:
        return None, {}
    cmd = argv[1]
    opts = {}
    i = 2
    while i < len(argv):
        if argv[i].startswith("--") and i + 1 < len(argv):
            opts[argv[i][2:]] = argv[i + 1]
            i += 2
        elif argv[i].startswith("--"):
            opts[argv[i][2:]] = True
            i += 1
        else:
            i += 1
    return cmd, opts


def main(argv):
    cmd, opts = _parse_args(argv)
    if cmd != "settle":
        print("usage: settle_trade.py settle --user-op-hash 0x... | "
              "--receipt-json FILE", file=sys.stderr)
        print("         --idempotency-key KEY --contract 0x... "
              "--eth-price USD", file=sys.stderr)
        print("         [--bundler-url URL] [--timeout-secs N] "
              "[--poll-secs N]", file=sys.stderr)
        print("         [--asset-decimals N] [--daily-loss-path PATH] "
              "[--ledger-path PATH] [--dry-run]", file=sys.stderr)
        return 2
    missing = [k for k in ("idempotency-key", "contract", "eth-price")
               if k not in opts]
    if missing:
        print(f"missing required flags: {', '.join(missing)}",
              file=sys.stderr)
        return 2
    try:
        eth_price = float(opts["eth-price"])
        asset_decimals = int(opts.get("asset-decimals", 18))
        timeout_secs = int(opts.get("timeout-secs",
                                    DEFAULT_TIMEOUT_SECS))
        poll_secs = int(opts.get("poll-secs", DEFAULT_POLL_SECS))
    except ValueError as e:
        print(f"bad numeric flag: {e}", file=sys.stderr)
        return 2
    if eth_price <= 0 or asset_decimals < 0:
        print("eth-price must be positive; asset-decimals non-negative",
              file=sys.stderr)
        return 2
    daily_loss_path = opts.get("daily-loss-path",
                               le.DEFAULT_DAILY_LOSS_PATH)
    ledger_path = opts.get("ledger-path", le.DEFAULT_LEDGER_PATH)
    dry_run = bool(opts.get("dry-run"))
    if "receipt-json" in opts:
        try:
            with open(opts["receipt-json"]) as f:
                receipt = json.load(f)
        except (OSError, json.JSONDecodeError) as e:
            print(f"cannot read receipt file: {e}", file=sys.stderr)
            return 2
    else:
        if "user-op-hash" not in opts or "bundler-url" not in opts:
            print("need --user-op-hash and --bundler-url, or "
                  "--receipt-json", file=sys.stderr)
            return 2
        receipt, err = poll_receipt(opts["bundler-url"],
                                    opts["user-op-hash"],
                                    timeout_secs, poll_secs)
        if err:
            print(err, file=sys.stderr)
            return 2
    settlement, err = settle_from_receipt(
        receipt, opts["idempotency-key"], opts["contract"], eth_price,
        asset_decimals=asset_decimals,
        daily_loss_path=daily_loss_path, ledger_path=ledger_path,
        dry_run=dry_run)
    if err:
        print(f"settlement refused: {err}", file=sys.stderr)
        return 3
    print(json.dumps(settlement, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
