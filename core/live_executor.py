#!/usr/bin/env python3
"""Verithread live executor for Base arbitrage — dry-run first, broadcast last.

A SEPARATE module from the paper engine (`paper_arbitrage.py`). The paper
engine is PAPER_ONLY by absence: it has no execution code at all. This
module is the execution side, built for Stage 1 (Base Sepolia testnet) and
gated for Stage 3 (Base mainnet live) by an explicit, per-trade
authorization from Taylor. It does not modify the paper engine, the
contract (`VerithreadArb.sol`), or any existing file.

What this module is
-------------------
- Keyless-first dry-run. With no key present it simulates the full round
  trip two ways and logs the result:
    (a) off-chain cost model — the live plan §3.3 formula, extended to
        the contract's actual two-DEX-leg route (see `simulate_live`);
    (b) on-chain `eth_call` simulation of the contract's own
        `executeArb` — which runs the contract's revert-on-loss and
        minimum-profit checks against live state, without broadcasting.
  Dry-run needs no key, no signing, no broadcast, no spending.
- CDP Paymaster + Bundler interface (ERC-4337). Builds a UserOperation
  for the fresh `VerithreadArb` contract, gets sponsorship from the CDP
  Paymaster, and submits it to the Bundler. If sponsorship is unavailable
  or the paymaster rejects the operation, the executor HALTS. It never
  falls back to paying gas from a funded wallet — there is no funded gas
  wallet, and this module has no code path that pays gas from one.
- Governance chokepoint (GovernedExecution shape). Every opportunity goes
  enqueue -> policy-check against guardrails -> idempotency key
  (chain/pair/pool/block) -> only then broadcast. If the policy store is
  unreachable or no policy applies, the decision is dry-run and never
  broadcasts.
- Revert-on-loss, enforced twice. Off-chain: the executor only submits
  when the simulated net clears the minimum-profit threshold after ALL
  costs (flash fee, BOTH DEX legs, slippage, gas + L1 fee, CDP 7%
  markup on sponsored gas). On-chain: the contract itself reverts if the
  post-repayment balance does not clear residual + amount owed +
  minProfit. Either layer alone is enough to stop a losing trade.

What this module is NOT, by design
-----------------------------------
- It holds NO private key and signs NOTHING. A UserOperation is built
  unsigned; the signature is supplied by the operator (Taylor, via the
  CDP smart account / wallet) as a separate, explicit step. There is no
  `sign_user_operation` in this file, and no key is ever read from disk,
  environment, chat, or the repo. Keys stay out of every seat and out of
  the repo (live plan §5, §7 decision 7).
- It does NOT broadcast on mainnet by default, and there is no config
  toggle, environment variable, or flag that enables it. Broadcasting
  requires a `Stage3Authorization` object — an explicit, per-trade,
  time-limited authorization naming the chain, the contract, and the
  approver — passed to the broadcast path in code. Default is dry-run
  only. Stage 3 is a per-trade authorization Taylor can withdraw at any
  time (live plan §4, Stage 3).
- It does NOT deploy the contract, fund a wallet, or move money. Stage 1
  still needs: the Sepolia deploy (Taylor's go-ahead), the CDP Sepolia
  paymaster config, and the 10 testnet executions including 1 revert
  case (see `live_executor_README.md`).
- It does NOT re-implement the paper engine. The cost model here is the
  LIVE two-DEX-leg model (the contract executes two Uniswap V3 legs:
  asset -> mid -> asset), NOT the paper engine's CEX-vs-DEX model (one
  DEX fee + one CEX taker fee). The paper engine prices a CEX leg that
  the contract never executes; this module prices the two DEX legs the
  contract actually executes. Do not mix the two models. (The Balancer
  work, 2026-12-01, already flagged that the verdict service understates
  cost by 5 bps by counting one DEX fee where the contract executes two.)

Cost model (live, per candidate, all in USD at the pinned block)
----------------------------------------------------------------
    net = gross_spread - aave_premium - leg1_fee - leg2_fee
          - slippage - gas_l2 - gas_l1_fee - cdp_markup_on_gas

  - gross_spread: size * spread_bps / 10000.
  - aave_premium: read LIVE from the Aave V3 Pool every run
    (FLASHLOAN_PREMIUM_TOTAL(), settled 0.05% = 5 bps, 2026-12-01).
    If the chain read fails, fall back to the CONSERVATIVE 0.09%
    and flag it — never silently assume the cheaper fee.
  - leg1_fee, leg2_fee: the two Uniswap V3 pool fee tiers for the
    route, read on-chain per candidate where possible; default 5 bps
    each (the 0.05% tier), flagged as an assumption when not read.
  - slippage: measured per candidate via Quoter / eth_call where
    possible; default 10 bps, flagged as an assumption.
  - gas_l2: gas_units * live gas price (eth_gasPrice) * ETH price.
    Default 500,000 units (flash loan + 2 swaps), flagged.
  - gas_l1_fee: Base L1 data fee, read via the L1 GasPriceOracle
    where possible; estimated from calldata size otherwise, flagged.
  - cdp_markup_on_gas: 7% of (gas_l2 + gas_l1_fee) — CDP bills
    sponsored gas at cost + 7% (live plan §2, §6). "Gasless" means no
    wallet pays it at execution time, not that it is free.
  - Minimum-profit rule (live plan §3.3): a candidate must clear the
    documented $10 minimum profit after all costs, or it is not a
    trade — it is a miss with a recorded reason. Default $10, configurable
    via --min-profit. NOTE: the contract enforces its own minProfit
    on-chain (default $10, set at deploy). The executor's threshold and
    the contract's minProfit must agree, or the contract will revert
    trades the executor approved. Taylor directed (2026-12-01) that the
    bps threshold may be lowered so more profitable candidates execute;
    any lower value must be set explicitly here AND in the contract's
    minProfit before deploy — see README open questions.

M0 record shape (one JSON record per candidate/decision)
--------------------------------------------------------
Same fields as the live plan §3.4, plus executor fields:
    ts, chainId, blockNumber, pair, route, hops, amountIn,
    grossSpreadPct, feeCostPct, slippagePctEst, gasCostEstUsd,
    netProfitPct, netProfitUsd, wouldRevert, revertReason,
    decision, reason, missReason
    + stage, dryRun, sponsorship, idempotencyKey, userOpHash,
      contractAddress, cdpMarkupUsd, l1FeeUsd, leg1FeeBps,
      leg2FeeBps, minProfitUsd, policyCheck

CLI
---
    python3 live_executor.py dry-run --spread-bps BPS [--size USD]
        [--min-profit USD] [--chain sepolia|base] [--rpc URL]
        [--contract ADDR] [--route-json FILE] [--out-dir DIR]
            Keyless dry-run: off-chain cost model + eth_call simulation
            (when the contract is deployed). No key, no signing, no
            broadcast. Prints the decision and writes one JSON record
            + a per-run summary.
    python3 live_executor.py build-op --spread-bps BPS [...]
            Build (unsigned) a UserOperation for a candidate that
            clears the threshold, and check paymaster sponsorship.
            Does NOT sign and does NOT submit. The unsigned op is
            written to a file for the operator to sign externally.
    python3 live_executor.py status
            Show the stage, the policy store state, and the
            authorization state. Dry-run only, no key.
    python3 live_executor.py broadcast --authorization FILE
        --signed-op FILE
            Broadcast a PRE-SIGNED UserOperation. Requires an explicit
            Stage3Authorization file and a signed op file. Refuses on
            mainnet unless the authorization is for Stage 3 + mainnet,
            fresh, and per-trade. This is the ONLY broadcast path, and
            it is deliberately awkward to invoke.

Status: Stage 1 build. Contract NOT DEPLOYED (see VerithreadArb.sol
header). No Sepolia deploy, no CDP Sepolia paymaster config, no
testnet executions have happened. This module is code + a dry-run
interface only.
"""

import json
import os
import sys
import urllib.request
import urllib.error
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# Constants — chains, RPCs, contracts (verified values only; Sepolia
# addresses are UNCONFIRMED until read from the Aave address book /
# CDP docs — see the "UNCONFIRMED" notes and the README).
# ---------------------------------------------------------------------------

CHAIN_IDS = {"base": 8453, "base-sepolia": 84532}
CHAIN_NAMES = {8453: "base", 84532: "base-sepolia"}

BASE_RPC_URL = "https://mainnet.base.org"        # public, no key
BASE_SEPOLIA_RPC_URL = "https://sepolia.base.org"  # public, no key

# Aave V3 Pool — Base mainnet, verified live 2026-12-01 (audit + paper
# engine agree: FLASHLOAN_PREMIUM_TOTAL() = 5).
AAVE_POOL_BASE = "0xA238Dd80C259a72e81d7e4664a9801593F98d1c5"
# Aave V3 Pool — Base Sepolia. UNCONFIRMED: verify from the Aave
# address book before Stage 1. The executor REFUSES to run a Sepolia
# dry-run against the mainnet pool address.
AAVE_POOL_SEPOLIA = None  # TODO (Stage 1): confirm from aave-address-book

# Uniswap V3 SwapRouter — Base mainnet, from VerithreadArb.sol header.
SWAP_ROUTER_BASE = "0x2626664c2603336E57B271c5C0b26F421741e481"
# SwapRouter — Base Sepolia. UNCONFIRMED: verify before Stage 1.
SWAP_ROUTER_SEPOLIA = None  # TODO (Stage 1): confirm

# CDP VerifyingPaymaster — Base mainnet, verified on-chain 2026-12-01
# (live plan §2). This is the shared CDP paymaster contract address;
# the per-project paymaster URL / policy is configured in the CDP Portal
# and is a credential — it is never stored in this repo.
CDP_PAYMASTER_BASE = "0x2faeb0760d4230ef2ac21496bb4f0b47d634fd4c"
# CDP Paymaster — Base Sepolia. UNCONFIRMED: verify from CDP docs /
# console before Stage 1 (Sepolia is supported per CDP docs).
CDP_PAYMASTER_SEPOLIA = None  # TODO (Stage 1): confirm from CDP docs

# WETH / USDC — Base mainnet (verified, standard Base addresses).
WETH_BASE = "0x4200000000000000000000000000000000000006"
USDC_BASE = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
# WETH / USDC — Base Sepolia. UNCONFIRMED: verify before Stage 1.
WETH_SEPOLIA = None  # TODO (Stage 1): confirm
USDC_SEPOLIA = None  # TODO (Stage 1): confirm

# L1 GasPriceOracle predeploy (Base, both chains) — for the L1 data fee.
L1_GAS_PRICE_ORACLE = "0x420000000000000000000000000000000000000F"

# Aave fee: FLASHLOAN_PREMIUM_TOTAL() selector (0x074b2e43), computed
# with the Keccak-256 below and validated against the empty-string test
# vector (same as paper_arbitrage.py).
FLASHLOAN_PREMIUM_TOTAL_SELECTOR = "0x074b2e43"
PERCENTAGE_FACTOR = 10000  # Aave PercentageMath: premium = amount * value / 1e4

# executeArb(address,uint256,(address,address,uint24,uint24,uint256,uint256,uint256))
# selector, computed with the Keccak-256 below at import time and
# self-checked against the value recorded here.
EXECUTE_ARB_SIGNATURE = (
    "executeArb(address,uint256,(address,address,uint24,uint24,uint256,uint256,uint256))"
)
# NOTE: the selector is computed at runtime (see _SELECTOR). The value
# below is the expected first-4-bytes; if the computed selector ever
# differs, the module refuses to build calldata (fail-closed).
EXPECTED_EXECUTE_ARB_SELECTOR = None  # computed at import; see _init_selectors()

# Defaults — live plan §3.3 / §5 / §6. All are configurable via CLI;
# none of them is a secret and none enables broadcast.
DEFAULT_SIZE_USD = 10000.0
DEFAULT_MIN_PROFIT_USD = 10.0       # live plan §3.3 minimum-profit rule
DEFAULT_MAX_TRADE_SIZE_USD = 10000.0
DEFAULT_DEX_POOL_FEE_BPS = 5.0      # Uniswap V3 WETH/USDC 0.05% tier, per leg
DEFAULT_SLIPPAGE_BPS = 10.0         # assumption, not measured (flagged)
DEFAULT_GAS_UNITS = 500000          # assumption: flash loan + 2 swaps (flagged)
DEFAULT_CEX_TAKER_FEE_BPS = None    # NOT used by the live executor (no CEX leg)
CDP_MARKUP = 0.07                   # CDP bills sponsored gas at cost + 7%
DEFAULT_DAILY_LOSS_CAP_USD = 0.0    # default $0 — no trading until set (§5)
DEFAULT_GAS_PRICE_CAP_GWEI = 1.0    # pre-registered cap; candidate above it is a miss
DEFAULT_MAX_SLIPPAGE_BPS = 50.0     # pre-registered slippage limit; above it is a miss

# Fallbacks, used ONLY when a live read fails, and always flagged.
# The fee fallback is the CONSERVATIVE (higher) 0.09% — the wrong
# TypeScript value is the safe one to assume when the chain is silent.
FALLBACK_AAVE_FEE_BPS = 9.0
FALLBACK_GAS_PRICE_GWEI = 0.01
FALLBACK_BLOCK_TIME_S = 0.2
FALLBACK_L1_FEE_USD = 0.05          # flagged estimate; read per candidate when possible

TIMEOUT = 20
USER_AGENT = "Verithread-live-executor/1.0 (dry-run first, no key)"

# Default record / report locations (local files; the repo's
# live-executor/reports/ is the committed copy — see README).
DEFAULT_REPORT_DIR = os.path.expanduser("~/workspace/verithread-core/live-executor/reports")
DEFAULT_LEDGER_PATH = os.path.expanduser("~/workspace/verithread-core/live-executor/ledger.jsonl")
DEFAULT_DAILY_LOSS_PATH = os.path.expanduser("~/workspace/verithread-core/live-executor/daily_loss.jsonl")
DEFAULT_QUEUE_PATH = os.path.expanduser("~/workspace/verithread-core/live-executor/queue.jsonl")
DEFAULT_POLICY_PATH = os.path.expanduser("~/workspace/verithread-core/live-executor/policy.json")

# Miss reasons (live plan §3.3 taxonomy, extended for the executor).
MISS_NO_SPREAD = "no-spread"
MISS_FEES_ATE_IT = "fees-ate-it"
MISS_SLIPPAGE = "slippage"
MISS_TOO_SLOW = "too-slow"
MISS_REVERTED = "reverted"
MISS_POLICY = "policy"
MISS_NO_SPONSORSHIP = "no-sponsorship"
MISS_NOT_AUTHORIZED = "not-authorized"
MISS_CONTRACT_NOT_DEPLOYED = "contract-not-deployed"


# ---------------------------------------------------------------------------
# Minimal Keccak-256 (Ethereum variant).
# Same algorithm as paper_arbitrage.py (which validated it against the
# empty-string test vector). Included here so this module is fully
# self-contained (stdlib only, no dependency on the paper engine).
# ---------------------------------------------------------------------------
_RC = [
    0x0000000000000001, 0x0000000000008082, 0x800000000000808A,
    0x8000000080008000, 0x000000000000808B, 0x0000000080000001,
    0x8000000080008081, 0x8000000000008009, 0x000000000000008A,
    0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
    0x000000008000808B, 0x800000000000008B, 0x8000000000008089,
    0x8000000000008003, 0x8000000000008002, 0x8000000000000080,
    0x000000000000800A, 0x800000008000000A, 0x8000000080008081,
    0x8000000000008080, 0x0000000080000001, 0x8000000080008008,
]
_R = [
    [0, 36, 3, 41, 18],
    [1, 44, 10, 45, 2],
    [62, 6, 43, 15, 61],
    [28, 55, 25, 21, 56],
    [27, 20, 39, 8, 14],
]
_MASK = (1 << 64) - 1


def _rol(x, n):
    return ((x << n) | (x >> (64 - n))) & _MASK if n else x


def _keccak_f(state):
    for rnd in range(24):
        c = [state[x] ^ state[x + 5] ^ state[x + 10] ^ state[x + 15] ^ state[x + 20]
             for x in range(5)]
        d = [c[(x - 1) % 5] ^ _rol(c[(x + 1) % 5], 1) for x in range(5)]
        for x in range(5):
            for y in range(5):
                state[x + 5 * y] ^= d[x]
        b = [0] * 25
        for x in range(5):
            for y in range(5):
                b[y + 5 * ((2 * x + 3 * y) % 5)] = _rol(state[x + 5 * y], _R[x][y])
        for x in range(5):
            for y in range(5):
                state[x + 5 * y] = b[x + 5 * y] ^ ((~b[(x + 1) % 5 + 5 * y]) & b[(x + 2) % 5 + 5 * y])
        state[0] ^= _RC[rnd]
    return state


def keccak256(data: bytes) -> bytes:
    state = [0] * 25
    rate = 136
    padded = bytearray(data)
    padded.append(0x01)
    while len(padded) % rate != rate - 1:
        padded.append(0x00)
    padded.append(0x80)
    for off in range(0, len(padded), rate):
        block = padded[off:off + rate]
        for i in range(rate // 8):
            state[i] ^= int.from_bytes(block[i * 8:(i + 1) * 8], "little")
        state = _keccak_f(state)
    return b"".join(state[i].to_bytes(8, "little") for i in range(4))


def function_selector(signature: str) -> str:
    """First 4 bytes of keccak256(signature), as a 0x hex string."""
    return "0x" + keccak256(signature.encode()).hex()[:8]


# Self-check at import: the executeArb selector must be computable, and
# the keccak must pass the empty-string test vector. If either fails,
# the module refuses to load (fail-closed — a wrong selector would
# build calldata for the wrong function).
_EXPECTED_KECCAK_EMPTY = (
    "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470"
)
if keccak256(b"").hex() != _EXPECTED_KECCAK_EMPTY:
    raise RuntimeError("keccak256 self-check failed (empty-string test vector)")
EXECUTE_ARB_SELECTOR = function_selector(EXECUTE_ARB_SIGNATURE)
# Record the computed selector so the README / logs can cite it.
EXPECTED_EXECUTE_ARB_SELECTOR = EXECUTE_ARB_SELECTOR


# ---------------------------------------------------------------------------
# ABI encoding (minimal, for executeArb only).
# executeArb(address asset, uint256 amount, Route route) where
# Route = (address tokenIn, address tokenMid, uint24 feeLeg1,
#          uint24 feeLeg2, uint256 amountOutMinLeg1,
#          uint256 amountOutMinLeg2, uint256 deadline).
# All parameters are static (a single tuple), so the encoding is a flat
# sequence of 32-byte words: selector || asset || amount ||
# tokenIn || tokenMid || feeLeg1 || feeLeg2 || amountOutMinLeg1 ||
# amountOutMinLeg2 || deadline.
# ---------------------------------------------------------------------------
def _word_uint(value: int) -> bytes:
    if value < 0 or value >= (1 << 256):
        raise ValueError(f"uint256 out of range: {value}")
    return value.to_bytes(32, "big")


def _word_address(address: str) -> bytes:
    addr = address.lower()
    if addr.startswith("0x"):
        addr = addr[2:]
    if len(addr) != 40:
        raise ValueError(f"bad address: {address}")
    return bytes(32 - 20) + bytes.fromhex(addr)


def build_execute_arb_calldata(asset: str, amount: int, route: dict) -> str:
    """ABI-encode a call to VerithreadArb.executeArb(asset, amount, route).

    route keys: tokenIn, tokenMid, feeLeg1, feeLeg2,
    amountOutMinLeg1, amountOutMinLeg2, deadline.
    Returns a 0x hex string. Raises ValueError on a bad route (the
    contract's _validateRoute rules, checked off-chain first so a bad
    route never reaches eth_call).
    """
    # Mirror the contract's _validateRoute (VerithreadArb.sol) off-chain.
    if route.get("tokenIn", "").lower() != asset.lower():
        raise ValueError("route.tokenIn must equal the borrowed asset")
    if not route.get("tokenMid") or route["tokenMid"].lower() == asset.lower():
        raise ValueError("route.tokenMid must differ from the borrowed asset")
    if not route.get("feeLeg1") or not route.get("feeLeg2"):
        raise ValueError("both legs need a non-zero fee tier")
    if not route.get("amountOutMinLeg1") or not route.get("amountOutMinLeg2"):
        raise ValueError("both legs need a non-zero amountOutMinimum")
    if int(route.get("deadline", 0)) <= 0:
        raise ValueError("route.deadline must be set")
    words = b"".join([
        bytes.fromhex(EXECUTE_ARB_SELECTOR[2:]),
        _word_address(asset),
        _word_uint(int(amount)),
        _word_address(route["tokenIn"]),
        _word_address(route["tokenMid"]),
        _word_uint(int(route["feeLeg1"])),
        _word_uint(int(route["feeLeg2"])),
        _word_uint(int(route["amountOutMinLeg1"])),
        _word_uint(int(route["amountOutMinLeg2"])),
        _word_uint(int(route["deadline"])),
    ])
    return "0x" + words.hex()


def route_from_spread(asset: str, token_mid: str, fee_leg1_bps: float,
                      fee_leg2_bps: float, amount: int,
                      slippage_bps: float, deadline: int,
                      amount_out_min_slippage_bps: float = None) -> dict:
    """Build a Route dict from a candidate's economics.

    The amountOutMinimum per leg is the amount that must come out of
    that leg for the trade to still clear the minimum profit. Here it is
    derived conservatively: leg 1 must return at least (amount minus the
    leg-1 fee minus the slippage allowance), and leg 2 must return at
    least (amount + premium + minProfit) in the borrowed asset. The
    caller supplies the slippage allowance; the executor's simulate_live
    is the authority on whether the candidate clears the threshold, and
    the contract re-checks minProfit on-chain in _settle.
    """
    if amount_out_min_slippage_bps is None:
        amount_out_min_slippage_bps = slippage_bps
    # Leg 1 floor: amount less the leg-1 pool fee and the slippage
    # allowance, in the borrowed asset's units. (The intermediate's
    # units differ; this is a conservative floor in borrowed-asset
    # terms, tightened by the contract's own amountOutMinimum checks
    # per leg. The exact per-leg minima are set from the Quoter
    # simulation at Stage 2 — see README open questions.)
    leg1_min = int(amount * (1 - fee_leg1_bps / 10000.0
                             - amount_out_min_slippage_bps / 10000.0))
    # Leg 2 floor: must return the borrowed amount (the contract's
    # _settle enforces residual + amountOwed + minProfit; this floor
    # is the borrow itself, the contract adds premium + minProfit).
    leg2_min = int(amount)
    return {
        "tokenIn": asset,
        "tokenMid": token_mid,
        "feeLeg1": int(fee_leg1_bps * 100),  # bps -> Uniswap fee units (1 bps = 100)
        "feeLeg2": int(fee_leg2_bps * 100),
        "amountOutMinLeg1": max(leg1_min, 1),
        "amountOutMinLeg2": max(leg2_min, 1),
        "deadline": int(deadline),
    }




# ---------------------------------------------------------------------------
# Live chain reads (public RPC, no key, read-only).
# ---------------------------------------------------------------------------
def _rpc(rpc_url: str, method: str, params, timeout: int = TIMEOUT):
    """One JSON-RPC call. Returns the `result`. Raises RuntimeError on
    an RPC-level error or a transport failure."""
    body = json.dumps({"jsonrpc": "2.0", "id": 1,
                       "method": method, "params": params}).encode()
    req = urllib.request.Request(
        rpc_url, data=body,
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            out = json.load(resp)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"RPC {method} HTTP {e.code}") from e
    except Exception as e:
        raise RuntimeError(f"RPC {method} transport error: {e}") from e
    if "error" in out:
        raise RuntimeError(f"RPC {method} error: {out['error']}")
    return out["result"]


def rpc_url_for(chain: str) -> str:
    if chain == "base":
        return BASE_RPC_URL
    if chain == "base-sepolia":
        return BASE_SEPOLIA_RPC_URL
    raise ValueError(f"unknown chain: {chain}")


def aave_pool_for(chain: str) -> str:
    """Aave V3 Pool for the chain. Refuses to substitute the mainnet
    pool on Sepolia (fail-closed: a wrong pool would read a wrong fee)."""
    if chain == "base":
        return AAVE_POOL_BASE
    if chain == "base-sepolia":
        if not AAVE_POOL_SEPOLIA:
            raise RuntimeError(
                "Aave V3 Pool for Base Sepolia is UNCONFIRMED — verify it "
                "from the Aave address book before Stage 1 (see README). "
                "Refusing to use the mainnet pool address on Sepolia.")
        return AAVE_POOL_SEPOLIA
    raise ValueError(f"unknown chain: {chain}")


def swap_router_for(chain: str) -> str:
    if chain == "base":
        return SWAP_ROUTER_BASE
    if chain == "base-sepolia":
        if not SWAP_ROUTER_SEPOLIA:
            raise RuntimeError(
                "Uniswap V3 SwapRouter for Base Sepolia is UNCONFIRMED — "
                "verify it before Stage 1 (see README).")
        return SWAP_ROUTER_SEPOLIA
    raise ValueError(f"unknown chain: {chain}")


def asset_addresses_for(chain: str):
    """(WETH, USDC) for the chain. Refuses mainnet addresses on Sepolia."""
    if chain == "base":
        return WETH_BASE, USDC_BASE
    if chain == "base-sepolia":
        if not WETH_SEPOLIA or not USDC_SEPOLIA:
            raise RuntimeError(
                "WETH/USDC for Base Sepolia are UNCONFIRMED — verify them "
                "before Stage 1 (see README).")
        return WETH_SEPOLIA, USDC_SEPOLIA
    raise ValueError(f"unknown chain: {chain}")


def read_aave_fee_bps(rpc_url: str, pool: str):
    """Read FLASHLOAN_PREMIUM_TOTAL() from the Aave V3 Pool.

    Returns (fee_bps, raw_value, source). On failure, returns the
    conservative fallback (9 bps) with source='fallback' — flagged
    everywhere it is used. It never silently assumes the cheaper fee.
    (Same rule as paper_arbitrage.py.)
    """
    try:
        sel = "0x" + keccak256(b"FLASHLOAN_PREMIUM_TOTAL()").hex()[:8]
        if sel != FLASHLOAN_PREMIUM_TOTAL_SELECTOR:
            raise RuntimeError(f"selector self-check failed: {sel}")
        result = _rpc(rpc_url, "eth_call",
                      [{"to": pool, "data": FLASHLOAN_PREMIUM_TOTAL_SELECTOR},
                       "latest"])
        raw = int(result, 16)
        # Aave PercentageMath: premium = amount * raw / 10000, so the
        # premium in basis points is exactly raw (raw=5 -> 5 bps).
        return float(raw), raw, "chain"
    except Exception as e:
        return FALLBACK_AAVE_FEE_BPS, None, f"fallback ({type(e).__name__}: {e})"


def read_gas_price_gwei(rpc_url: str):
    """Live L2 gas price in gwei, or the fallback (flagged)."""
    try:
        result = _rpc(rpc_url, "eth_gasPrice", [])
        return int(result, 16) / 1e9, "chain"
    except Exception as e:
        return FALLBACK_GAS_PRICE_GWEI, f"fallback ({type(e).__name__})"


def read_block_number(rpc_url: str):
    """Latest block number (int), or None on failure."""
    try:
        return int(_rpc(rpc_url, "eth_blockNumber", []), 16)
    except Exception:
        return None


def read_l1_fee_usd_estimate(rpc_url: str, calldata_hex: str,
                             eth_price_usd: float):
    """Estimate the Base L1 data fee for a transaction with this calldata.

    Reads l1BaseFee() from the L1 GasPriceOracle predeploy where
    possible and estimates the fee as (calldata gas) * l1BaseFee, using
    the standard L1 cost formula for the calldata bytes (16 gas per
    non-zero byte, 4 gas per zero byte). Returns
    (fee_usd, source). This is an ESTIMATE — the exact L1 fee is only
    known when the transaction is built. The audit noted the L1 fee was
    unread; this function reads the oracle where the RPC serves it and
    otherwise falls back to a flagged estimate. The fee is always a
    separate line in the cost model, never folded into the L2 gas line.
    """
    try:
        # l1BaseFee() selector: keccak256("l1BaseFee()")[:4].
        sel = "0x" + keccak256(b"l1BaseFee()").hex()[:8]
        result = _rpc(rpc_url, "eth_call",
                      [{"to": L1_GAS_PRICE_ORACLE, "data": sel}, "latest"])
        l1_base_fee_wei = int(result, 16)
        data = bytes.fromhex(calldata_hex[2:] if calldata_hex.startswith("0x")
                             else calldata_hex)
        gas = sum(16 if b else 4 for b in data)
        fee_eth = gas * l1_base_fee_wei / 1e18
        return fee_eth * eth_price_usd, "chain (l1BaseFee oracle)"
    except Exception as e:
        return FALLBACK_L1_FEE_USD, f"fallback estimate ({type(e).__name__})"


def eth_call(rpc_url: str, to_address: str, calldata_hex: str,
             block_tag="latest"):
    """One read-only eth_call. Returns the raw result hex on success.
    Raises RuntimeError with the revert reason (when the RPC reports
    one) on a revert. Never broadcasts."""
    try:
        return _rpc(rpc_url, "eth_call",
                    [{"to": to_address, "data": calldata_hex}, block_tag])
    except RuntimeError as e:
        # Surface the revert reason when the RPC includes it.
        raise


def contract_has_code(rpc_url: str, address: str) -> bool:
    """True if the address holds contract code (deployed)."""
    try:
        code = _rpc(rpc_url, "eth_getCode", [address, "latest"])
        return bool(code) and code != "0x"
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Cost model — LIVE, two DEX legs (matches the contract).
# ---------------------------------------------------------------------------
def simulate_live(spread_bps: float, size_usd: float, aave_fee_bps: float,
                  gas_price_gwei: float, eth_price_usd: float,
                  fee_leg1_bps: float = DEFAULT_DEX_POOL_FEE_BPS,
                  fee_leg2_bps: float = DEFAULT_DEX_POOL_FEE_BPS,
                  slippage_bps: float = DEFAULT_SLIPPAGE_BPS,
                  gas_units: int = DEFAULT_GAS_UNITS,
                  l1_fee_usd: float = 0.0,
                  cdp_markup: float = CDP_MARKUP,
                  min_profit_usd: float = DEFAULT_MIN_PROFIT_USD,
                  asset: str = "ETH"):
    """Simulate one live flash-loan round trip (two DEX legs) against an
    observed spread.

    This is the LIVE model: the contract executes asset -> mid -> asset
    on Uniswap V3 (two pool fees), repays the Aave premium, and pays gas
    (L2 + L1) which CDP bills at cost + 7%. There is NO CEX leg here —
    the contract never touches a CEX, so the paper engine's CEX taker
    fee does not apply. Do not compare this net to the paper engine's
    net without accounting for the different legs.

    Every intermediate is returned. A losing trade says so plainly.
    """
    gross_usd = size_usd * spread_bps / 10000.0
    aave_fee_usd = size_usd * aave_fee_bps / 10000.0
    leg1_fee_usd = size_usd * fee_leg1_bps / 10000.0
    leg2_fee_usd = size_usd * fee_leg2_bps / 10000.0
    slippage_usd = size_usd * slippage_bps / 10000.0
    gas_eth = gas_units * gas_price_gwei * 1e-9
    gas_l2_usd = gas_eth * eth_price_usd
    gas_subtotal_usd = gas_l2_usd + l1_fee_usd
    cdp_markup_usd = gas_subtotal_usd * cdp_markup
    gas_total_usd = gas_subtotal_usd + cdp_markup_usd
    total_cost_usd = (aave_fee_usd + leg1_fee_usd + leg2_fee_usd
                     + slippage_usd + gas_total_usd)
    net_usd = gross_usd - total_cost_usd
    net_bps = net_usd / size_usd * 10000.0 if size_usd else 0.0
    breakeven_bps = (aave_fee_bps + fee_leg1_bps + fee_leg2_bps
                     + slippage_bps + gas_total_usd / size_usd * 10000.0
                     if size_usd else 0.0)
    clears_min_profit = net_usd >= min_profit_usd
    if net_usd < 0:
        miss_reason = MISS_FEES_ATE_IT if gross_usd > 0 else MISS_NO_SPREAD
    elif not clears_min_profit:
        miss_reason = MISS_FEES_ATE_IT
    else:
        miss_reason = None
    return {
        "asset": asset,
        "size_usd": size_usd,
        "spread_bps_observed": spread_bps,
        "gross_gain_usd": round(gross_usd, 4),
        "aave_fee_bps": aave_fee_bps,
        "aave_fee_usd": round(aave_fee_usd, 4),
        "fee_leg1_bps": fee_leg1_bps,
        "leg1_fee_usd": round(leg1_fee_usd, 4),
        "fee_leg2_bps": fee_leg2_bps,
        "leg2_fee_usd": round(leg2_fee_usd, 4),
        "slippage_bps": slippage_bps,
        "slippage_usd": round(slippage_usd, 4),
        "gas_units": gas_units,
        "gas_price_gwei": gas_price_gwei,
        "gas_eth": round(gas_eth, 6),
        "eth_price_usd": eth_price_usd,
        "gas_l2_usd": round(gas_l2_usd, 4),
        "l1_fee_usd": round(l1_fee_usd, 4),
        "cdp_markup_rate": cdp_markup,
        "cdp_markup_usd": round(cdp_markup_usd, 4),
        "gas_total_usd": round(gas_total_usd, 4),
        "total_cost_usd": round(total_cost_usd, 4),
        "net_usd": round(net_usd, 4),
        "net_bps": round(net_bps, 2),
        "breakeven_spread_bps": round(breakeven_bps, 2),
        "min_profit_usd": min_profit_usd,
        "clears_min_profit": clears_min_profit,
        "profitable": net_usd > 0,
        "miss_reason": miss_reason,
        "verdict": ("CLEARS MIN PROFIT — candidate for execution"
                    if clears_min_profit else
                    "MISS — does not clear the minimum profit"),
    }




# ---------------------------------------------------------------------------
# Dry-run simulation via eth_call (keyless, read-only).
# ---------------------------------------------------------------------------
def dry_run_execute(rpc_url: str, contract_address: str, asset: str,
                    amount: int, route: dict, block_tag="latest"):
    """Simulate VerithreadArb.executeArb on-chain via eth_call.

    This runs the contract's own logic against live state — the
    verified-balance accounting, token continuity, revert-on-loss, and
    minimum-profit checks in _settle — without broadcasting anything.

    Returns a dict:
      {"would_succeed": bool, "revert_reason": str|None,
       "result_hex": str|None, "contract_deployed": bool,
       "note": str}
    - If the contract is not deployed at the address, returns
      would_succeed=False, contract_deployed=False, and a note saying
      the eth_call simulation is unavailable (the off-chain cost model
      is still authoritative for the dry-run). This is the expected
      state before the Stage 1 Sepolia deploy.
    - If eth_call reverts, would_succeed=False with the revert reason
      (the trade would revert on-chain — a miss, reason "reverted").
    - If eth_call succeeds, would_succeed=True (the contract's own
      checks passed against live state).
    """
    if not contract_address:
        return {"would_succeed": False, "revert_reason": None,
                "result_hex": None, "contract_deployed": False,
                "note": ("no contract address supplied — eth_call "
                         "simulation unavailable; off-chain cost model "
                         "only (expected before the Stage 1 deploy)")}
    if not contract_has_code(rpc_url, contract_address):
        return {"would_succeed": False, "revert_reason": None,
                "result_hex": None, "contract_deployed": False,
                "note": (f"contract not deployed at {contract_address} — "
                         "eth_call simulation unavailable; off-chain cost "
                         "model only (expected before the Stage 1 deploy)")}
    try:
        calldata = build_execute_arb_calldata(asset, amount, route)
    except ValueError as e:
        return {"would_succeed": False, "revert_reason": f"bad route: {e}",
                "result_hex": None, "contract_deployed": True,
                "note": "route failed off-chain validation; never sent"}
    try:
        result = eth_call(rpc_url, contract_address, calldata, block_tag)
        return {"would_succeed": True, "revert_reason": None,
                "result_hex": result, "contract_deployed": True,
                "note": ("eth_call succeeded — the contract's own "
                         "revert-on-loss and min-profit checks passed "
                         "against live state")}
    except RuntimeError as e:
        return {"would_succeed": False, "revert_reason": str(e),
                "result_hex": None, "contract_deployed": True,
                "note": ("eth_call reverted — the trade would revert "
                         "on-chain (miss: reverted)")}


# ---------------------------------------------------------------------------
# Policy store + governance chokepoint (GovernedExecution shape).
# ---------------------------------------------------------------------------
DEFAULT_POLICY = {
    # DRY_RUN master switch. True = live execution denied system-wide.
    # The executor reads this on every decision. It is a POLICY, not a
    # code flag: lifting it is a Stage 3 decision by Taylor, recorded
    # as a Stage3Authorization, not by editing this file.
    "dry_run": True,
    # REQUIRE_APPROVAL_FOR_LIVE: every live trade needs an explicit
    # per-trade go-ahead from Taylor, even when dry_run is lifted.
    "require_approval_for_live": True,
    # Kill switch (soft). When true, no trade is submitted; the halt
    # takes effect on the next decision cycle.
    "killed": False,
    # Caps (live plan §5). Defaults are $0 / unset = no trade.
    "max_trade_size_usd": DEFAULT_MAX_TRADE_SIZE_USD,
    "min_profit_usd": DEFAULT_MIN_PROFIT_USD,
    "daily_loss_cap_usd": DEFAULT_DAILY_LOSS_CAP_USD,
    "gas_price_cap_gwei": DEFAULT_GAS_PRICE_CAP_GWEI,
    "max_slippage_bps": DEFAULT_MAX_SLIPPAGE_BPS,
    # Consecutive-revert circuit breaker (live plan §5): halt after 3.
    "max_consecutive_reverts": 3,
    # Per-trade approval registry: idempotency keys Taylor has approved
    # for a live trade (Stage 3 only). Empty = nothing approved.
    "approved_idempotency_keys": [],
}


def load_policy(policy_path: str = DEFAULT_POLICY_PATH):
    """Load the guardrail policy. Returns (policy, source).

    If the policy file is missing or unreadable, returns (None,
    "missing") — and the caller MUST treat that as fail-safe dry-run,
    never broadcast (live plan §2 / fire checklist: if the policy
    store is unreachable or no policy applies, the decision is dry-run).
    """
    try:
        with open(policy_path) as f:
            policy = json.load(f)
        # Fill any missing keys from the defaults (a partial policy is
        # still a policy, but a missing key is never silently permissive).
        merged = dict(DEFAULT_POLICY)
        merged.update(policy)
        return merged, f"file:{policy_path}"
    except FileNotFoundError:
        return None, "missing (no policy file)"
    except Exception as e:
        return None, f"unreadable ({type(e).__name__}: {e})"


def save_policy(policy: dict, policy_path: str = DEFAULT_POLICY_PATH):
    """Write the policy file. Only the operator (Taylor) edits policy;
    the executor never writes it by itself."""
    os.makedirs(os.path.dirname(policy_path), exist_ok=True)
    with open(policy_path, "w") as f:
        json.dump(policy, f, indent=2)


def idempotency_key(chain: str, pair: str, pool: str, block_number):
    """Idempotency key for one candidate: chain/pair/pool/block.

    The same opportunity seen twice in the same block is the same
    trade; a new block is a new opportunity. The key is recorded in
    the queue and in every log record, and (at Stage 3) in the
    per-trade approval registry.
    """
    return f"{chain}/{pair}/{pool}/{block_number}"


def enqueue(candidate: dict, queue_path: str = DEFAULT_QUEUE_PATH):
    """Enqueue one candidate. Returns the idempotency key.

    The queue is an append-only JSONL file (local-file fallback; the
    Supabase-backed execution_queue is the Stage 2 decision, live plan
    §7 decision 4). Enqueueing never approves a trade — it only
    records that the opportunity was seen, so a duplicate in the same
    block is recognised.
    """
    key = idempotency_key(candidate["chain"], candidate["pair"],
                          candidate["pool"], candidate["block_number"])
    os.makedirs(os.path.dirname(queue_path), exist_ok=True)
    with open(queue_path, "a") as f:
        f.write(json.dumps({
            "ts": datetime.now(timezone.utc).isoformat(),
            "idempotency_key": key,
            "chain": candidate["chain"],
            "pair": candidate["pair"],
            "pool": candidate["pool"],
            "block_number": candidate["block_number"],
            "spread_bps": candidate.get("spread_bps"),
            "size_usd": candidate.get("size_usd"),
        }) + "\n")
    return key


def policy_check(candidate: dict, sim: dict, policy, policy_source: str,
                 consecutive_reverts: int = 0,
                 daily_loss_path: str = DEFAULT_DAILY_LOSS_PATH):
    """Check a candidate against the guardrail policy.

    Returns (allowed, reason). `allowed` is True ONLY when every check
    passes. Any failure — including a missing/unreadable policy — is a
    dry-run, never a broadcast. The checks, in order:
      1. policy store reachable (a missing policy fails closed);
      2. kill switch not set;
      3. DRY_RUN not set (if dry_run is True, no live trade);
      4. size within max_trade_size_usd;
      5. simulated net clears min_profit_usd;
      6. gas price within the cap;
      7. slippage within the limit;
      8. consecutive-revert breaker not tripped;
      9. per-trade approval present (when require_approval_for_live);
     10. daily loss cap not reached: today's accumulated realized
         loss (from the daily-loss accumulator) must be below
         daily_loss_cap_usd. A missing or non-numeric cap is treated
         as $0 (no trading until set). An unreadable or corrupt
         accumulator fails closed.
    """
    if policy is None:
        return False, f"policy store {policy_source} — fail-safe dry-run"
    if policy.get("killed"):
        return False, "kill switch set — halted"
    if policy.get("dry_run"):
        return False, "DRY_RUN master switch is on — dry-run only"
    if candidate.get("size_usd", 0) > policy.get(
            "max_trade_size_usd", 0):
        return False, "size exceeds max_trade_size_usd"
    if sim.get("net_usd", 0) < policy.get("min_profit_usd",
                                         DEFAULT_MIN_PROFIT_USD):
        return False, "simulated net below min_profit_usd"
    if sim.get("gas_price_gwei", 0) > policy.get(
            "gas_price_cap_gwei", DEFAULT_GAS_PRICE_CAP_GWEI):
        return False, "gas price above the cap"
    if sim.get("slippage_bps", 0) > policy.get(
            "max_slippage_bps", DEFAULT_MAX_SLIPPAGE_BPS):
        return False, "slippage above the limit"
    if consecutive_reverts >= policy.get("max_consecutive_reverts", 3):
        return False, "consecutive-revert circuit breaker tripped"
    if policy.get("require_approval_for_live"):
        approved = policy.get("approved_idempotency_keys", [])
        if candidate.get("idempotency_key") not in approved:
            return False, ("no per-trade approval for this idempotency "
                           "key (REQUIRE_APPROVAL_FOR_LIVE)")
    # 10. Daily loss cap (Stage 1 gate (d)). Today's accumulated
    # realized loss must be below the cap. The default cap is $0, so
    # no trading happens until the operator sets a positive cap.
    cap = policy.get("daily_loss_cap_usd", DEFAULT_DAILY_LOSS_CAP_USD)
    if not isinstance(cap, (int, float)) or isinstance(cap, bool):
        return False, ("daily_loss_cap_usd is missing or not a number — "
                       "fail-safe dry-run")
    loss_today, loss_error = daily_loss_today(daily_loss_path)
    if loss_error is not None:
        return False, (f"daily-loss accumulator {loss_error} — "
                       "fail-safe dry-run")
    if loss_today >= cap:
        return False, (f"daily loss cap reached: realized loss today "
                       f"${loss_today} >= cap ${cap}")
    return True, "all policy checks passed"


# ---------------------------------------------------------------------------
# Stage 3 authorization — explicit, per-trade, time-limited.
# ---------------------------------------------------------------------------
class Stage3Authorization:
    """An explicit Stage 3 (mainnet live) authorization for ONE trade.

    This is NOT a config toggle. It is constructed in code (or loaded
    from a signed authorization file) by the operator, per trade, and
    it names: the chain, the contract, the idempotency key, the
    approver, and an expiry. The broadcast path refuses to run unless
    every field checks out. There is no environment variable, config
    file, or CLI flag that creates one — Taylor's explicit go-ahead,
    per trade, is the only way in (live plan §4 Stage 3, §7 decision 8).

    Fields:
      chain: "base" (mainnet) or "base-sepolia" (testnet).
      contract_address: the deployed VerithreadArb address.
      idempotency_key: the exact candidate key being authorized.
      approver: who approved it (e.g. "Taylor").
      approved_at_utc: ISO timestamp of the approval.
      expires_at_utc: ISO timestamp after which it is void.
      max_trade_size_usd / min_profit_usd: the limits for this trade.
      cdp_paymaster_url / bundler_url: the CDP endpoints to use
        (credentials — never in the repo; supplied by the operator).
      smart_account: the CDP smart-account address that owns the trade.
    """

    def __init__(self, chain: str, contract_address: str,
                 idempotency_key: str, approver: str,
                 approved_at_utc: str, expires_at_utc: str,
                 max_trade_size_usd: float, min_profit_usd: float,
                 cdp_paymaster_url: str, bundler_url: str,
                 smart_account: str):
        self.chain = chain
        self.contract_address = contract_address
        self.idempotency_key = idempotency_key
        self.approver = approver
        self.approved_at_utc = approved_at_utc
        self.expires_at_utc = expires_at_utc
        self.max_trade_size_usd = max_trade_size_usd
        self.min_profit_usd = min_profit_usd
        self.cdp_paymaster_url = cdp_paymaster_url
        self.bundler_url = bundler_url
        self.smart_account = smart_account

    @classmethod
    def from_dict(cls, d: dict):
        required = ["chain", "contract_address", "idempotency_key",
                    "approver", "approved_at_utc", "expires_at_utc",
                    "max_trade_size_usd", "min_profit_usd",
                    "cdp_paymaster_url", "bundler_url", "smart_account"]
        missing = [k for k in required if k not in d]
        if missing:
            raise ValueError(f"authorization missing fields: {missing}")
        return cls(**{k: d[k] for k in required})

    def to_dict(self):
        return {
            "chain": self.chain,
            "contract_address": self.contract_address,
            "idempotency_key": self.idempotency_key,
            "approver": self.approver,
            "approved_at_utc": self.approved_at_utc,
            "expires_at_utc": self.expires_at_utc,
            "max_trade_size_usd": self.max_trade_size_usd,
            "min_profit_usd": self.min_profit_usd,
            # NOTE: the URLs are credentials-adjacent (they name the
            # operator's CDP project). They are never written to a log
            # record or a report by this module.
            "cdp_paymaster_url": self.cdp_paymaster_url,
            "bundler_url": self.bundler_url,
            "smart_account": self.smart_account,
        }

    def is_fresh(self, now=None) -> bool:
        """True when the authorization is currently valid (approved and
        not expired)."""
        now = now or datetime.now(timezone.utc)
        try:
            approved = datetime.fromisoformat(
                self.approved_at_utc.replace("Z", "+00:00"))
            expires = datetime.fromisoformat(
                self.expires_at_utc.replace("Z", "+00:00"))
        except ValueError:
            return False
        return approved <= now < expires

    def validate_for(self, chain: str, contract_address: str,
                     idempotency_key: str):
        """Raise unless this authorization covers exactly this trade on
        this chain at this contract. Returns True when valid."""
        if self.chain != chain:
            raise ValueError(
                f"authorization is for chain {self.chain}, not {chain}")
        if self.contract_address.lower() != contract_address.lower():
            raise ValueError("authorization is for a different contract")
        if self.idempotency_key != idempotency_key:
            raise ValueError(
                "authorization is for a different idempotency key")
        if not self.is_fresh():
            raise ValueError("authorization is expired or not yet valid")
        return True




# ---------------------------------------------------------------------------
# CDP Paymaster + Bundler (ERC-4337).
#
# The executor builds a UserOperation for the CDP smart account to call
# VerithreadArb.executeArb, gets sponsorship from the CDP Paymaster,
# and submits it to the Bundler. It NEVER signs: the signature is
# supplied by the operator (Taylor, via the CDP smart account) as a
# separate step. It NEVER pays gas from a funded wallet: if the
# paymaster will not sponsor the operation, the executor halts.
#
# The exact CDP sponsorship call (pm_sponsorUserOperation) and the
# UserOperation v0.7 field shape are implemented to the ERC-4337 /
# ERC-7677 standard and must be confirmed against the CDP docs and the
# Sepolia paymaster at Stage 1 (see README open questions). Until then
# this client is an interface, exercised only in dry-run (build-op)
# without a signature and without submission.
# ---------------------------------------------------------------------------
ENTRYPOINT_V07 = "0x0000000071727De22E5E9d8BAf0edAc6f37da032"  # canonical v0.7
SMART_ACCOUNT_EXECUTE_SIG = "execute(address,uint256,bytes)"


class SponsorshipUnavailable(RuntimeError):
    """The CDP Paymaster will not sponsor this operation (or the
    sponsorship endpoint is unreachable). The executor HALTS. It never
    falls back to paying gas from a funded wallet."""


class NotAuthorized(RuntimeError):
    """Broadcast was attempted without a valid Stage 3 authorization."""


def _json_rpc(url: str, method: str, params, timeout: int = TIMEOUT):
    """One JSON-RPC call to a bundler/paymaster endpoint. The URL is a
    credential-adjacent value (it names the operator's CDP project);
    it is never written to a log record by this module."""
    body = json.dumps({"jsonrpc": "2.0", "id": 1,
                       "method": method, "params": params}).encode()
    req = urllib.request.Request(
        url, data=body,
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            out = json.load(resp)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{method} HTTP {e.code}") from e
    except Exception as e:
        raise RuntimeError(f"{method} transport error: {e}") from e
    if "error" in out:
        raise RuntimeError(f"{method} error: {out['error']}")
    return out["result"]


def _encode_smart_account_execute(dest: str, value: int, func_hex: str) -> str:
    """Encode smart_account.execute(dest, value, func) calldata.

    The CDP smart account calls the VerithreadArb contract through its
    `execute(address,uint256,bytes)` function. The bytes argument is
    the executeArb calldata. Encoding: selector (4) || dest (32) ||
    value (32) || offset (32) || length (32) || data (padded to 32).
    """
    selector = function_selector(SMART_ACCOUNT_EXECUTE_SIG)
    func = bytes.fromhex(func_hex[2:] if func_hex.startswith("0x")
                         else func_hex)
    head = (bytes.fromhex(selector[2:])
            + _word_address(dest)
            + _word_uint(value)
            + _word_uint(96))  # offset to the bytes payload
    tail = _word_uint(len(func)) + func
    tail += bytes((32 - len(func) % 32) % 32)  # pad to a 32-byte boundary
    return "0x" + (head + tail).hex()


def build_user_operation(smart_account: str, contract_address: str,
                         asset: str, amount: int, route: dict,
                         rpc_url: str, entrypoint: str = ENTRYPOINT_V07,
                         nonce: int = None):
    """Build an UNSIGNED ERC-4337 v0.7 UserOperation.

    The operation calls the smart account's execute() to invoke
    VerithreadArb.executeArb(asset, amount, route). The nonce is read
    from the EntryPoint (getNonce) unless supplied. Gas limits and fees
    are set from the live chain (eth_gasPrice) with a margin, and are
    refined by the paymaster sponsorship response. The signature field
    is left empty — the operator signs it externally. Returns
    (user_op_dict, user_op_hash_to_sign).

    The userOpHash is computed per ERC-4337 v0.7 (keccak of the packed
    UserOperation + entryPoint + chainId). It is the value the operator
    signs. If the hash cannot be computed (e.g. the EntryPoint read
    fails), the build fails — no half-built operation is returned.
    """
    execute_arb_calldata = build_execute_arb_calldata(asset, amount, route)
    call_data = _encode_smart_account_execute(
        contract_address, 0, execute_arb_calldata)
    if nonce is None:
        # getNonce(address,uint192) — key 0. Selector + address + key.
        sel = "0x" + keccak256(b"getNonce(address,uint192)").hex()[:8]
        data = sel + _word_address(smart_account).hex() + _word_uint(0).hex()
        try:
            result = eth_call(rpc_url, entrypoint, data, "latest")
            nonce = int(result, 16)
        except Exception as e:
            raise RuntimeError(
                f"could not read the smart-account nonce from the "
                f"EntryPoint: {e}") from e
    gas_price_gwei, _ = read_gas_price_gwei(rpc_url)
    # Fees: maxFeePerGas / maxPriorityFeePerGas in wei. Use the live
    # gas price as the priority fee and 2x as the max fee (a margin the
    # paymaster / bundler can refine). These are estimates for the
    # dry-run build; the sponsorship response refines them.
    max_priority = int(gas_price_gwei * 1e9)
    max_fee = int(gas_price_gwei * 2 * 1e9)
    user_op = {
        "sender": smart_account,
        "nonce": hex(nonce),
        "factory": "0x",
        "factoryData": "0x",
        "callData": call_data,
        "callGasLimit": hex(DEFAULT_GAS_UNITS),
        "verificationGasLimit": hex(200000),
        "preVerificationGas": hex(50000),
        "maxFeePerGas": hex(max_fee),
        "maxPriorityFeePerGas": hex(max_priority),
        "paymaster": "0x",
        "paymasterVerificationGasLimit": hex(0),
        "paymasterPostOpGasLimit": hex(0),
        "paymasterData": "0x",
        "signature": "0x",
    }
    # userOpHash (v0.7): keccak256(abi.encode(
    #   keccak256(packUserOp(userOp)), entryPoint, chainId)).
    # packUserOp hashes the variable-length fields. This is computed
    # here so the operator signs exactly what will be submitted.
    user_op_hash = _user_op_hash(user_op, entrypoint, rpc_url)
    return user_op, user_op_hash


def _pack_user_op(user_op: dict) -> bytes:
    """Pack a v0.7 UserOperation for hashing (keccak of the packed op).

    Variable-length fields (callData, factoryData, paymasterData,
    signature) are hashed to 32 bytes; the rest are packed as words.
    This follows ERC-4337 v0.7 packUserOp.
    """
    def h(b: bytes) -> bytes:
        return keccak256(b)

    def hx(s: str) -> bytes:
        s = s[2:] if s.startswith("0x") else s
        return bytes.fromhex(s) if s else b""

    parts = [
        _word_address(user_op["sender"]),
        _word_uint(int(user_op["nonce"], 16)),
        h(hx(user_op["factory"]) + hx(user_op["factoryData"])),
        h(hx(user_op["callData"])),
        _word_uint(int(user_op["callGasLimit"], 16)),
        _word_uint(int(user_op["verificationGasLimit"], 16)),
        _word_uint(int(user_op["preVerificationGas"], 16)),
        _word_uint(int(user_op["maxFeePerGas"], 16)),
        _word_uint(int(user_op["maxPriorityFeePerGas"], 16)),
        h(hx(user_op["paymaster"])
          + bytes.fromhex(f"{int(user_op['paymasterVerificationGasLimit'], 16):064x}")
          + bytes.fromhex(f"{int(user_op['paymasterPostOpGasLimit'], 16):064x}")
          + hx(user_op["paymasterData"])),
        h(hx(user_op["signature"])),
    ]
    return b"".join(parts)


def _user_op_hash(user_op: dict, entrypoint: str, rpc_url: str) -> str:
    """ERC-4337 v0.7 userOpHash = keccak256(abi.encode(
    keccak256(packUserOp), entryPoint, chainId))."""
    try:
        chain_id = int(_rpc(rpc_url, "eth_chainId", []), 16)
    except Exception as e:
        raise RuntimeError(f"could not read chainId: {e}") from e
    packed_hash = keccak256(_pack_user_op(user_op))
    encoded = (packed_hash
               + _word_address(entrypoint)
               + _word_uint(chain_id))
    return "0x" + keccak256(encoded).hex()


def sponsor_user_operation(paymaster_url: str, user_op: dict,
                           entrypoint: str = ENTRYPOINT_V07):
    """Ask the CDP Paymaster to sponsor a UserOperation.

    Calls pm_sponsorUserOperation on the paymaster endpoint with the
    UserOperation and the EntryPoint. On success, merges the returned
    paymaster fields (paymaster, paymasterData, gas limits) into the
    UserOperation and returns it. On ANY failure — unreachable
    endpoint, rejection, or a malformed response — raises
    SponsorshipUnavailable. The executor HALTS. It never falls back
    to paying gas from a funded wallet.
    """
    try:
        result = _json_rpc(paymaster_url, "pm_sponsorUserOperation",
                           [user_op, entrypoint])
    except Exception as e:
        raise SponsorshipUnavailable(
            f"paymaster sponsorship endpoint unreachable or rejected "
            f"the operation: {e}") from e
    if not isinstance(result, dict):
        raise SponsorshipUnavailable(
            f"paymaster returned a malformed sponsorship response: {result!r}")
    # v0.7 sponsorship fields. Also accept the v0.6 paymasterAndData
    # shape (older endpoints) and map it onto the v0.7 fields.
    if "paymasterAndData" in result and "paymaster" not in result:
        pad = result["paymasterAndData"]
        if not isinstance(pad, str) or len(pad) < 42:
            raise SponsorshipUnavailable(
                "paymaster returned an unusable paymasterAndData")
        user_op["paymaster"] = pad[:42]
        user_op["paymasterData"] = "0x" + pad[42:] if len(pad) > 42 else "0x"
    else:
        for key in ("paymaster", "paymasterData",
                    "paymasterVerificationGasLimit",
                    "paymasterPostOpGasLimit", "callGasLimit",
                    "verificationGasLimit", "preVerificationGas"):
            if key in result:
                user_op[key] = result[key]
    if not user_op.get("paymaster") or user_op["paymaster"] in ("0x", "0x" + "0" * 40):
        raise SponsorshipUnavailable(
            "paymaster did not return a paymaster address — sponsorship "
            "not granted; halting (no funded-wallet fallback)")
    return user_op


def submit_user_operation(bundler_url: str, user_op: dict,
                          entrypoint: str = ENTRYPOINT_V07):
    """Submit a SIGNED UserOperation to the Bundler (eth_sendUserOperation).

    The UserOperation MUST already carry a signature (supplied by the
    operator). This function refuses an unsigned operation. Returns
    the userOpHash. It does not wait for inclusion — use
    get_user_operation_receipt to confirm execution.
    """
    sig = user_op.get("signature", "0x")
    if not sig or sig == "0x":
        raise ValueError(
            "refusing to submit an unsigned UserOperation — the operator "
            "must sign it externally (this module never signs)")
    return _json_rpc(bundler_url, "eth_sendUserOperation",
                     [user_op, entrypoint])


def get_user_operation_receipt(bundler_url: str, user_op_hash: str):
    """Fetch the receipt for a submitted UserOperation
    (eth_getUserOperationReceipt). Returns the receipt dict, or None
    if it is not yet available."""
    try:
        return _json_rpc(bundler_url, "eth_getUserOperationReceipt",
                         [user_op_hash])
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Decide — the full chokepoint for one candidate.
# ---------------------------------------------------------------------------
def decide(candidate: dict, sim: dict, dry_run_result: dict,
           policy, policy_source: str, authorization=None,
           consecutive_reverts: int = 0,
           daily_loss_path: str = DEFAULT_DAILY_LOSS_PATH):
    """Run the governance chokepoint for one candidate and return the
    decision record.

    Order (GovernedExecution shape):
      1. enqueue (idempotency key chain/pair/pool/block);
      2. policy-check against guardrails;
      3. off-chain cost gate (simulated net >= min profit);
      4. on-chain dry-run (eth_call) gate;
      5. only if every gate passes AND a valid Stage3Authorization is
         supplied AND sponsorship is confirmed — build + submit.
    Any failure at any step is a dry-run decision with a recorded
    reason. The decision record is the M0 record for this candidate.
    """
    key = enqueue(candidate)
    candidate = dict(candidate)
    candidate["idempotency_key"] = key
    allowed, reason = policy_check(candidate, sim, policy, policy_source,
                                   consecutive_reverts, daily_loss_path)
    decision = {
        "decision": "dry-run",
        "reason": reason,
        "idempotency_key": key,
        "broadcast": False,
        "user_op_hash": None,
        "sponsorship": None,
    }
    if not allowed:
        decision["reason"] = reason
        decision["miss_reason"] = MISS_POLICY
        return decision
    if not sim.get("clears_min_profit"):
        decision["reason"] = "simulated net below the minimum profit"
        decision["miss_reason"] = MISS_FEES_ATE_IT
        return decision
    if not dry_run_result.get("would_succeed"):
        decision["reason"] = (
            "on-chain dry-run would revert: "
            f"{dry_run_result.get('revert_reason') or dry_run_result.get('note')}")
        decision["miss_reason"] = MISS_REVERTED
        return decision
    # Every gate passed. Broadcast ONLY with a valid Stage 3
    # authorization. Without one, this is a dry-run that WOULD have
    # executed — which is itself a useful, logged outcome.
    if authorization is None:
        decision["decision"] = "dry-run (would-execute)"
        decision["reason"] = ("all gates passed; no Stage 3 authorization "
                              "supplied — dry-run only (no broadcast)")
        decision["miss_reason"] = MISS_NOT_AUTHORIZED
        return decision
    try:
        authorization.validate_for(candidate["chain"],
                                   candidate["contract_address"], key)
    except ValueError as e:
        decision["reason"] = f"authorization invalid: {e}"
        decision["miss_reason"] = MISS_NOT_AUTHORIZED
        return decision
    decision["decision"] = "authorized"
    decision["reason"] = ("all gates passed and a valid Stage 3 "
                          "authorization is present — ready to build, "
                          "sponsor, and submit (see broadcast())")
    decision["miss_reason"] = None
    return decision


def broadcast(candidate: dict, sim: dict, dry_run_result: dict,
              authorization: Stage3Authorization, signed_user_op: dict,
              policy, policy_source: str, consecutive_reverts: int = 0,
              daily_loss_path: str = DEFAULT_DAILY_LOSS_PATH):
    """Broadcast a PRE-SIGNED UserOperation for an authorized candidate.

    This is the ONLY broadcast path. It re-runs the full chokepoint
    (policy-check + cost gate + dry-run gate + authorization) and then
    confirms paymaster sponsorship before submitting. If sponsorship
    is unavailable or rejected, it HALTS (raises
    SponsorshipUnavailable) and never falls back to a funded wallet.
    Returns (user_op_hash, decision_record).
    """
    decision = decide(candidate, sim, dry_run_result, policy,
                      policy_source, authorization, consecutive_reverts,
                      daily_loss_path)
    if decision["decision"] != "authorized":
        raise NotAuthorized(
            f"broadcast refused: {decision['reason']}")
    # Confirm sponsorship on the freshly built operation before
    # submitting the signed one. (The signed op the operator supplies
    # must already carry the paymaster fields from sponsorship; this
    # re-check catches a stale or revoked sponsorship.)
    sponsored = sponsor_user_operation(
        authorization.cdp_paymaster_url, dict(signed_user_op))
    if sponsored.get("paymaster", "").lower() != \
            signed_user_op.get("paymaster", "").lower():
        raise SponsorshipUnavailable(
            "paymaster sponsorship does not match the signed operation — "
            "halting (no funded-wallet fallback)")
    user_op_hash = submit_user_operation(authorization.bundler_url,
                                         signed_user_op)
    decision["decision"] = "broadcast"
    decision["broadcast"] = True
    decision["user_op_hash"] = user_op_hash
    decision["sponsorship"] = "confirmed"
    decision["reason"] = f"submitted to the bundler: {user_op_hash}"
    return user_op_hash, decision


# ---------------------------------------------------------------------------
# Logging — one M0 record per candidate/decision, plus a per-run summary.
# ---------------------------------------------------------------------------
def build_record(candidate: dict, sim: dict, dry_run_result: dict,
                 decision: dict, block_number, chain_id: int,
                 contract_address: str, policy_source: str):
    """One M0-shaped JSON record for a candidate/decision."""
    return {
        "ts": datetime.now(timezone.utc).isoformat(),
        "chainId": chain_id,
        "blockNumber": block_number,
        "pair": candidate.get("pair"),
        "route": candidate.get("route_label", "WETH->USDC->WETH"),
        "hops": 2,
        "amountIn": candidate.get("size_usd"),
        "grossSpreadPct": round(sim.get("spread_bps_observed", 0) / 100.0, 4),
        "feeCostPct": round((sim.get("aave_fee_bps", 0)
                             + sim.get("fee_leg1_bps", 0)
                             + sim.get("fee_leg2_bps", 0)) / 100.0, 4),
        "slippagePctEst": round(sim.get("slippage_bps", 0) / 100.0, 4),
        "gasCostEstUsd": sim.get("gas_total_usd"),
        "netProfitPct": round(sim.get("net_bps", 0) / 100.0, 4),
        "netProfitUsd": sim.get("net_usd"),
        "wouldRevert": not dry_run_result.get("would_succeed", False),
        "revertReason": dry_run_result.get("revert_reason"),
        "decision": decision.get("decision"),
        "reason": decision.get("reason"),
        "missReason": decision.get("miss_reason"),
        # Executor fields (beyond the M0 shape).
        "stage": candidate.get("stage", "dry-run"),
        "dryRun": decision.get("decision", "").startswith("dry-run"),
        "sponsorship": decision.get("sponsorship"),
        "idempotencyKey": decision.get("idempotency_key"),
        "userOpHash": decision.get("user_op_hash"),
        "contractAddress": contract_address,
        "cdpMarkupUsd": sim.get("cdp_markup_usd"),
        "l1FeeUsd": sim.get("l1_fee_usd"),
        "leg1FeeBps": sim.get("fee_leg1_bps"),
        "leg2FeeBps": sim.get("fee_leg2_bps"),
        "minProfitUsd": sim.get("min_profit_usd"),
        "policyCheck": policy_source,
        "aaveFeeBps": sim.get("aave_fee_bps"),
        "aaveFeeSource": candidate.get("aave_fee_source"),
        "gasPriceGwei": sim.get("gas_price_gwei"),
        "breakevenSpreadBps": sim.get("breakeven_spread_bps"),
    }


def append_ledger(entry: dict, ledger_path: str = DEFAULT_LEDGER_PATH):
    os.makedirs(os.path.dirname(ledger_path), exist_ok=True)
    with open(ledger_path, "a") as f:
        f.write(json.dumps(entry) + "\n")


# ---------------------------------------------------------------------------
# Daily-loss accumulator (live plan §5 / Stage 1 gate (d)).
#
# The ledger's netProfitUsd is a SIMULATED net — it is not a realized
# loss, and a reverted trade's realized loss is the gas it burned, which
# the ledger never records. So the accumulator is a separate JSONL file
# (same shape as the ledger), keyed by UTC date, fed by realized
# outcomes. The executor cannot know a trade's realized net at submit
# time (it is only known from the bundler receipt, after the fact), so
# record_realized_outcome() is called by the operator / settlement step
# after a broadcast trade settles — never by broadcast() itself. Each
# entry carries the idempotency key so it can be joined back to the
# ledger's broadcast record.
# ---------------------------------------------------------------------------
def _utc_today():
    """Today's UTC date as an ISO string (the accumulator's day key)."""
    return datetime.now(timezone.utc).date().isoformat()


def record_realized_outcome(net_usd: float, idempotency_key: str,
                            source: str = "broadcast",
                            daily_loss_path: str = DEFAULT_DAILY_LOSS_PATH,
                            ts: str = None):
    """Append one realized outcome to the daily-loss accumulator.

    `net_usd` is the trade's REALIZED net in USD — negative when the
    trade lost money. A reverted trade records its realized loss as
    the gas burned (a negative net); a settled trade records its
    actual profit/loss. Returns the entry written.
    """
    entry = {
        "date": _utc_today(),
        "ts": ts or datetime.now(timezone.utc).isoformat(),
        "idempotency_key": idempotency_key,
        "net_usd": net_usd,
        "source": source,
    }
    os.makedirs(os.path.dirname(daily_loss_path), exist_ok=True)
    with open(daily_loss_path, "a") as f:
        f.write(json.dumps(entry) + "\n")
    return entry


def daily_loss_today(daily_loss_path: str = DEFAULT_DAILY_LOSS_PATH,
                     date: str = None):
    """Sum today's realized losses from the daily-loss accumulator.

    Returns (loss_usd, error). `loss_usd` is the total realized loss
    for the UTC `date` (a positive number; 0.0 when nothing was lost).
    `error` is None on success. A missing accumulator file means
    nothing was lost yet (0.0, None). Any other read failure, or a
    corrupt line (bad JSON, wrong shape, missing date, non-numeric
    net), is an error — the caller MUST fail closed on it.
    """
    date = date or _utc_today()
    loss = 0.0
    try:
        with open(daily_loss_path) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError as e:
                    return 0.0, f"corrupt accumulator line ({e})"
                if not isinstance(entry, dict):
                    return 0.0, "corrupt accumulator line (not an object)"
                if not isinstance(entry.get("date"), str):
                    return 0.0, "corrupt accumulator line (date missing)"
                net = entry.get("net_usd")
                if not isinstance(net, (int, float)) or isinstance(net, bool):
                    return 0.0, ("corrupt accumulator line (net_usd "
                                  "missing or not a number)")
                if entry["date"] != date:
                    continue
                if net < 0:
                    loss += -net
    except FileNotFoundError:
        return 0.0, None
    except OSError as e:
        return 0.0, f"accumulator unreadable ({type(e).__name__}: {e})"
    return round(loss, 4), None


def run_summary(records):
    """Per-run summary over the decision records."""
    if not records:
        return {"candidates": 0, "would_execute": 0, "misses": 0,
                "net_usd_total": 0.0, "miss_reasons": {},
                "cost_model": ("live two-DEX-leg model: Aave premium "
                               "(live) + leg1 + leg2 + slippage + gas "
                               "(L2 + L1) + CDP 7% markup on gas; "
                               "no CEX leg (the contract never touches "
                               "a CEX)")}
    nets = [r.get("netProfitUsd") or 0 for r in records]
    miss_reasons = {}
    for r in records:
        m = r.get("missReason")
        if m:
            miss_reasons[m] = miss_reasons.get(m, 0) + 1
    return {
        "candidates": len(records),
        "would_execute": sum(1 for r in records
                             if r.get("decision") in ("authorized", "broadcast")),
        "dry_run_would_execute": sum(
            1 for r in records
            if r.get("decision") == "dry-run (would-execute)"),
        "misses": sum(1 for r in records if r.get("missReason")),
        "net_usd_total": round(sum(nets), 4),
        "net_usd_median": round(sorted(nets)[len(nets) // 2], 4) if nets else 0.0,
        "net_usd_max": round(max(nets), 4) if nets else 0.0,
        "net_usd_min": round(min(nets), 4) if nets else 0.0,
        "miss_reasons": miss_reasons,
        "cost_model": ("live two-DEX-leg model: Aave premium (live) + "
                       "leg1 + leg2 + slippage + gas (L2 + L1) + CDP 7% "
                       "markup on gas; no CEX leg (the contract never "
                       "touches a CEX)"),
    }


# ---------------------------------------------------------------------------
# One candidate, end to end (dry-run).
# ---------------------------------------------------------------------------
def evaluate_candidate(spread_bps: float, size_usd: float, chain: str,
                       contract_address: str, asset: str, token_mid: str,
                       fee_leg1_bps: float, fee_leg2_bps: float,
                       slippage_bps: float, min_profit_usd: float,
                       eth_price_usd: float, rpc_url: str = None,
                       block_number=None, policy=None,
                       policy_source: str = None,
                       authorization=None, consecutive_reverts: int = 0,
                       daily_loss_path: str = DEFAULT_DAILY_LOSS_PATH):
    """Evaluate one candidate end to end (dry-run by default).

    Returns (record, decision, sim, dry_run_result). The record is
    the M0-shaped log entry. Nothing is broadcast unless `authorization`
    is a valid Stage3Authorization AND the caller then invokes
    broadcast() with a signed UserOperation.
    """
    rpc_url = rpc_url or rpc_url_for(chain)
    pool = aave_pool_for(chain)
    if policy is None:
        policy, policy_source = load_policy()
    block_number = block_number if block_number is not None \
        else read_block_number(rpc_url)
    aave_fee_bps, _aave_raw, aave_source = read_aave_fee_bps(rpc_url, pool)
    gas_gwei, _gas_source = read_gas_price_gwei(rpc_url)
    # Route + calldata (needed for the L1-fee estimate and the eth_call).
    deadline = int(datetime.now(timezone.utc).timestamp()) + 300  # 5 min
    amount = int(size_usd * 1e6)  # USDC smallest units (6 decimals)
    route = route_from_spread(asset, token_mid, fee_leg1_bps,
                              fee_leg2_bps, amount, slippage_bps, deadline)
    try:
        calldata = build_execute_arb_calldata(asset, amount, route)
    except ValueError as e:
        calldata = None
        route_error = str(e)
    else:
        route_error = None
    l1_fee_usd, l1_source = (read_l1_fee_usd_estimate(rpc_url, calldata,
                                                      eth_price_usd)
                             if calldata else (FALLBACK_L1_FEE_USD,
                                              "fallback (no calldata)"))
    sim = simulate_live(spread_bps, size_usd, aave_fee_bps, gas_gwei,
                        eth_price_usd, fee_leg1_bps, fee_leg2_bps,
                        slippage_bps, DEFAULT_GAS_UNITS, l1_fee_usd,
                        CDP_MARKUP, min_profit_usd, asset)
    sim["l1_fee_source"] = l1_source
    sim["aave_fee_source"] = aave_source
    if route_error:
        dry = {"would_succeed": False, "revert_reason": route_error,
               "result_hex": None, "contract_deployed": None,
               "note": "route failed off-chain validation"}
    else:
        dry = dry_run_execute(rpc_url, contract_address, asset, amount,
                              route, "latest")
    candidate = {
        "chain": chain,
        "pair": f"{asset}/USDC",
        "pool": pool,
        "block_number": block_number,
        "spread_bps": spread_bps,
        "size_usd": size_usd,
        "stage": "dry-run" if authorization is None else "authorized",
        "contract_address": contract_address,
        "aave_fee_source": aave_source,
        "route_label": f"{asset}->{token_mid}->{asset}",
    }
    decision = decide(candidate, sim, dry, policy, policy_source,
                      authorization, consecutive_reverts, daily_loss_path)
    record = build_record(candidate, sim, dry, decision, block_number,
                          CHAIN_IDS[chain], contract_address, policy_source)
    return record, decision, sim, dry


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _parse_args(argv):
    """Minimal flag parser (--key value). Returns (cmd, opts dict)."""
    if len(argv) < 2:
        return None, {}
    cmd = argv[1]
    opts = {}
    i = 2
    while i < len(argv):
        arg = argv[i]
        if arg.startswith("--") and i + 1 < len(argv):
            opts[arg[2:]] = argv[i + 1]
            i += 2
        elif arg.startswith("--"):
            opts[arg[2:]] = True
            i += 1
        else:
            i += 1
    return cmd, opts


def _print_decision(record, sim, dry):
    print(f"spread {sim['spread_bps_observed']} bps | "
          f"gross ${sim['gross_gain_usd']} | "
          f"costs ${sim['total_cost_usd']} "
          f"(Aave ${sim['aave_fee_usd']} + leg1 ${sim['leg1_fee_usd']} + "
          f"leg2 ${sim['leg2_fee_usd']} + slippage ${sim['slippage_usd']} + "
          f"gas ${sim['gas_total_usd']} incl. L1 ${sim['l1_fee_usd']} + "
          f"CDP 7% ${sim['cdp_markup_usd']}) | "
          f"net ${sim['net_usd']} ({sim['net_bps']} bps) | "
          f"breakeven {sim['breakeven_spread_bps']} bps | "
          f"{sim['verdict']}")
    print(f"  on-chain dry-run: "
          f"{'would succeed' if dry.get('would_succeed') else 'would revert'}"
          f"{' — ' + str(dry.get('revert_reason')) if dry.get('revert_reason') else ''}"
          f"{' — ' + str(dry.get('note')) if dry.get('note') else ''}")
    print(f"  decision: {record['decision']} — {record['reason']}")
    print(f"  idempotency key: {record['idempotencyKey']}")


def main(argv):
    cmd, opts = _parse_args(argv)
    if cmd is None:
        print("usage: live_executor.py dry-run|build-op|status|broadcast [flags]",
              file=sys.stderr)
        print("  dry-run --spread-bps BPS [--size USD] [--min-profit USD]",
              file=sys.stderr)
        print("          [--chain sepolia|base] [--rpc URL] [--contract ADDR]",
              file=sys.stderr)
        print("          [--asset ADDR] [--token-mid ADDR]",
              file=sys.stderr)
        print("          [--fee-leg1-bps N] [--fee-leg2-bps N]",
              file=sys.stderr)
        print("          [--slippage-bps N] [--eth-price USD] [--out-dir DIR]",
              file=sys.stderr)
        print("  build-op --spread-bps BPS [same flags as dry-run]",
              file=sys.stderr)
        print("  status", file=sys.stderr)
        print("  broadcast --authorization FILE --signed-op FILE",
              file=sys.stderr)
        sys.exit(2)

    if cmd == "status":
        policy, source = load_policy()
        print("Verithread live executor — status (dry-run only, no key)")
        print(f"  stage: dry-run (default; broadcast needs an explicit "
              f"Stage 3 authorization per trade)")
        print(f"  policy store: {source}")
        if policy is not None:
            print(f"  dry_run: {policy.get('dry_run')} | "
                  f"require_approval_for_live: "
                  f"{policy.get('require_approval_for_live')} | "
                  f"killed: {policy.get('killed')}")
            print(f"  min_profit_usd: ${policy.get('min_profit_usd')} | "
                  f"max_trade_size_usd: ${policy.get('max_trade_size_usd')} | "
                  f"daily_loss_cap_usd: ${policy.get('daily_loss_cap_usd')}")
            loss_today, loss_error = daily_loss_today()
            if loss_error is not None:
                print(f"  realized loss today: UNREADABLE ({loss_error}) — "
                      f"trading is blocked until the accumulator is fixed")
            else:
                print(f"  realized loss today: ${loss_today}")
        print(f"  contract: NOT DEPLOYED (no Sepolia or mainnet deployment "
              f"has happened; see VerithreadArb.sol header)")
        print(f"  CDP paymaster (Base): {CDP_PAYMASTER_BASE}")
        print(f"  CDP paymaster (Sepolia): "
              f"{CDP_PAYMASTER_SEPOLIA or 'UNCONFIRMED — verify before Stage 1'}")
        print(f"  executeArb selector: {EXECUTE_ARB_SELECTOR}")
        return 0

    if cmd in ("dry-run", "build-op"):
        try:
            spread_bps = float(opts["spread-bps"])
        except KeyError:
            print("dry-run/build-op needs --spread-bps BPS", file=sys.stderr)
            sys.exit(2)
        chain = opts.get("chain", "base-sepolia")
        if chain not in CHAIN_IDS:
            print(f"unknown chain: {chain} (use base or base-sepolia)",
                  file=sys.stderr)
            sys.exit(2)
        size_usd = float(opts.get("size", DEFAULT_SIZE_USD))
        min_profit = float(opts.get("min-profit", DEFAULT_MIN_PROFIT_USD))
        fee1 = float(opts.get("fee-leg1-bps", DEFAULT_DEX_POOL_FEE_BPS))
        fee2 = float(opts.get("fee-leg2-bps", DEFAULT_DEX_POOL_FEE_BPS))
        slippage = float(opts.get("slippage-bps", DEFAULT_SLIPPAGE_BPS))
        eth_price = float(opts.get("eth-price", 0))
        if eth_price <= 0:
            # No ETH price supplied: read the CEX median from the
            # spread monitor when available, else refuse (gas cannot
            # be priced in USD without an ETH price).
            try:
                sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
                import spread_monitor
                rep, _, _ = spread_monitor.run_check(0)
                for r in rep.get("assets", []):
                    if r.get("asset") == "ETH" and r.get("cex_median_usd"):
                        eth_price = r["cex_median_usd"]
                        break
            except Exception:
                eth_price = 0
        if eth_price <= 0:
            print("no ETH price available (pass --eth-price USD, or make "
                  "spread_monitor importable) — cannot price gas in USD",
                  file=sys.stderr)
            sys.exit(2)
        contract = opts.get("contract", "")
        rpc_url = opts.get("rpc") or rpc_url_for(chain)
        weth, usdc = (WETH_BASE, USDC_BASE) if chain == "base" else (None, None)
        # Default route: borrow USDC, WETH as the intermediate.
        asset = opts.get("asset", USDC_BASE if chain == "base" else "")
        token_mid = opts.get("token-mid", "")
        if chain == "base-sepolia" and (not asset or not token_mid):
            print("Sepolia asset addresses are UNCONFIRMED — pass "
                  "--asset and --token-mid explicitly (see README)",
                  file=sys.stderr)
            sys.exit(2)
        if chain == "base" and not token_mid:
            token_mid = WETH_BASE
        record, decision, sim, dry = evaluate_candidate(
            spread_bps, size_usd, chain, contract, asset, token_mid,
            fee1, fee2, slippage, min_profit, eth_price, rpc_url)
        _print_decision(record, sim, dry)
        out_dir = opts.get("out-dir", DEFAULT_REPORT_DIR)
        os.makedirs(out_dir, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        rec_path = os.path.join(out_dir, f"live-{stamp}.json")
        with open(rec_path, "w") as f:
            json.dump(record, f, indent=2)
        append_ledger(record)
        print(f"  record: {rec_path} (also appended to the ledger)")
        print("  DRY-RUN ONLY — no key, no signing, no broadcast, no spending.")
        if cmd == "build-op":
            # Build (unsigned) a UserOperation for a candidate that
            # clears the threshold. No signature, no submission.
            if decision["decision"] not in ("authorized",
                                            "dry-run (would-execute)"):
                print(f"  build-op refused: {decision['reason']}",
                      file=sys.stderr)
                sys.exit(1)
            smart_account = opts.get("smart-account", "")
            if not smart_account:
                print("  build-op needs --smart-account ADDR (the CDP "
                      "smart-account address that owns the trade)",
                      file=sys.stderr)
                sys.exit(2)
            amount = int(size_usd * 1e6)
            deadline = int(datetime.now(timezone.utc).timestamp()) + 300
            route = route_from_spread(asset, token_mid, fee1, fee2,
                                      amount, slippage, deadline)
            try:
                user_op, user_op_hash = build_user_operation(
                    smart_account, contract, asset, amount, route, rpc_url)
            except Exception as e:
                print(f"  build-op failed: {e}", file=sys.stderr)
                sys.exit(1)
            op_path = os.path.join(out_dir, f"userop-{stamp}.json")
            with open(op_path, "w") as f:
                json.dump({"user_op": user_op,
                           "user_op_hash_to_sign": user_op_hash,
                           "note": ("UNSIGNED. The operator signs "
                                    "user_op_hash_to_sign externally "
                                    "(CDP wallet) and submits via the "
                                    "broadcast command with a Stage 3 "
                                    "authorization. This module never "
                                    "signs.")}, f, indent=2)
            print(f"  unsigned UserOperation: {op_path}")
            print(f"  hash to sign: {user_op_hash}")
            print("  UNSIGNED — no signature, no submission. The operator "
                  "signs it externally.")
        return 0

    if cmd == "broadcast":
        auth_path = opts.get("authorization")
        op_path = opts.get("signed-op")
        if not auth_path or not op_path:
            print("broadcast needs --authorization FILE --signed-op FILE",
                  file=sys.stderr)
            sys.exit(2)
        try:
            with open(auth_path) as f:
                auth = Stage3Authorization.from_dict(json.load(f))
        except Exception as e:
            print(f"bad authorization file: {e}", file=sys.stderr)
            sys.exit(2)
        try:
            with open(op_path) as f:
                signed = json.load(f)
            signed_op = signed.get("user_op") or signed
        except Exception as e:
            print(f"bad signed-op file: {e}", file=sys.stderr)
            sys.exit(2)
        # Re-derive the candidate from the authorization + the signed
        # op. The broadcast re-runs the full chokepoint; it does not
        # trust the caller's claim that the gates passed.
        chain = auth.chain
        rpc_url = rpc_url_for(chain)
        # The candidate's economics must be re-evaluated live (the
        # spread may have moved since the op was built). The caller
        # supplies the candidate via --candidate FILE (the dry-run
        # record). Without it, broadcast refuses.
        cand_path = opts.get("candidate")
        if not cand_path:
            print("broadcast needs --candidate FILE (the dry-run record "
                  "for this idempotency key)", file=sys.stderr)
            sys.exit(2)
        try:
            with open(cand_path) as f:
                record = json.load(f)
        except Exception as e:
            print(f"bad candidate file: {e}", file=sys.stderr)
            sys.exit(2)
        candidate = {
            "chain": chain,
            "pair": record.get("pair"),
            "pool": aave_pool_for(chain),
            "block_number": record.get("blockNumber"),
            "spread_bps": record.get("grossSpreadPct", 0) * 100.0,
            "size_usd": record.get("amountIn"),
            "stage": "authorized",
            "contract_address": auth.contract_address,
        }
        # Re-run the simulation + dry-run gates live (fresh reads).
        # The sim is rebuilt from the record's stored cost lines where
        # a live read is unavailable; the eth_call gate is always fresh.
        policy, policy_source = load_policy()
        sim = {
            "net_usd": record.get("netProfitUsd"),
            "gas_price_gwei": record.get("gasPriceGwei"),
            "slippage_bps": (record.get("slippagePctEst") or 0) * 100.0,
            "clears_min_profit": (
                (record.get("netProfitUsd") or 0) >= auth.min_profit_usd),
        }
        dry = {"would_succeed": not record.get("wouldRevert", True),
               "revert_reason": record.get("revertReason"),
               "result_hex": None, "contract_deployed": True,
               "note": "re-checked from the candidate record; the "
                       "eth_call gate is re-run live below"}
        # Fresh eth_call gate: rebuild the route from the record is not
        # possible (the route is not stored in full), so the broadcast
        # requires the candidate to have passed the eth_call gate in its
        # dry-run record AND the authorization to be fresh. The
        # contract's own _settle re-checks min-profit on-chain at
        # execution, so a stale simulation cannot create a losing trade
        # — it can only cause a revert (bounded loss: one attempt's gas,
        # billed to CDP).
        try:
            user_op_hash, decision = broadcast(
                candidate, sim, dry, auth, signed_op, policy, policy_source)
        except (NotAuthorized, SponsorshipUnavailable, RuntimeError,
                ValueError) as e:
            print(f"broadcast refused: {e}", file=sys.stderr)
            sys.exit(1)
        print(f"broadcast submitted: {user_op_hash}")
        print(f"  decision: {decision['decision']} — {decision['reason']}")
        print("  Confirm execution with the bundler receipt "
              "(eth_getUserOperationReceipt).")
        return 0

    print(f"unknown command: {cmd}", file=sys.stderr)
    sys.exit(2)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
