#!/usr/bin/env python3
"""Verithread full multi-tick V3 SwapMath — paper only, read-only.

M1-full (Dec 11, 2026): exact-input swap simulation that crosses
initialized ticks, replicating Uniswap V3 core semantics step for
step:

- TickMath.getSqrtRatioAtTick (the same magic-constant algorithm,
  so target sqrt prices at tick boundaries are bit-identical to
  what the pool/Quoter use, not merely mathematically close).
- SqrtPriceMath amount deltas and next-sqrt-price, with core
  rounding: amountIn rounded up, amountOut rounded down, sqrtNext
  rounded up for token0-in / down for token1-in.
- SwapMath.computeSwapStep fee handling: amountRemainingLessFee
  floored; when the step does not reach its target, the fee is the
  whole remainder (amountRemaining - amountIn); when it does reach
  the target, fee = ceil(amountIn * feePips / (1e6 - feePips)).
- The pool swap loop: next initialized tick within one bitmap word
  (TickBitmap semantics), liquidityNet applied on crossing with the
  core sign convention (negated when swapping token0 -> token1,
  i.e. price moving down), tick set to tickNext - 1 after a
  downward crossing and to tickNext after an upward crossing,
  sqrt price limits, and partial fills when the limit is reached
  or liquidity is exhausted (amount_remaining > 0 is reported,
  never hidden).

This module changes NO trading decision by itself. Wired in
Dec 11, 2026 evening (M1-full integration): quoter_parity.py
`multitick` mode asserts it exactly (0 wei + identical
sqrtPriceX96After) for covered pools/sizes, and
paper_arbitrage.py reports exact-impact sizing ALONGSIDE the
proxy sizing. The 8.3 bps Aero stress model and the $2 paper
gate are untouched; promoting exact impact to the sizing
decision basis is a separate gate decision.

Pool state comes from a provider object:
- LivePoolState: slot0() / liquidity() / tickSpacing() / fee() /
  tickBitmap(int16) / ticks(int24) read via eth_call at one pinned
  block on the public RPC (mainnet.base.org, host only, no key),
  with retries and per-pool caching of bitmap words and tick info.
  Works for Uniswap V3 pools and Aero MetaDEX03 CLPools (fee() is
  read live at the pinned block, which is how the dynamic Aero fee
  enters; the fee is treated as fixed for the duration of one swap,
  matching how the single-tick parity calibrated on Dec 11, 2026).
- SyntheticPoolState: in-memory ticks/liquidity for unit tests.

Exact-output swaps are NOT implemented (see report); amount_in must
be >= 0 and is exact-input only.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

PAPER_ONLY = True

Q96 = 2 ** 96
MIN_TICK = -887272
MAX_TICK = 887272
MIN_SQRT_RATIO = 4295128739
MAX_SQRT_RATIO = 1461446703485210103287273052203988822378723970342
FEE_DENOMINATOR = 10 ** 6


# ---------------------------------------------------------------------------
# TickMath
# ---------------------------------------------------------------------------
# Magic constants from Uniswap V3 TickMath.getSqrtRatioAtTick: each is
# floor(2^128 / 1.0001^(bit/2)) for the corresponding tick bit, i.e.
# the Q128 reciprocal sqrt price. Replicated exactly so boundary
# sqrt prices match the pool bit for bit.
_TICK_MAGIC = [
    (0x2, 0xFFF97272373D413259A46990580E213A),
    (0x4, 0xFFF2E50F5F656932EF12357CF3C7FDCC),
    (0x8, 0xFFE5CACA7E10E4E61C3624EAA0941CD0),
    (0x10, 0xFFCB9843D60F6159C9DB58835C926644),
    (0x20, 0xFF973B41FA98C081472E6896DFB254C0),
    (0x40, 0xFF2EA16466C96A3843EC78B326B52861),
    (0x80, 0xFE5DEE046A99A2A811C461F1969C3053),
    (0x100, 0xFCBE86C7900A88AEDCFFC83B479AA3A4),
    (0x200, 0xF987A7253AC413176F2B074CF7815E54),
    (0x400, 0xF3392B0822B70005940C7A398E4B70F3),
    (0x800, 0xE7159475A2C29B7443B29C7FA6E889D9),
    (0x1000, 0xD097F3BDFD2022B8845AD8F792AA5825),
    (0x2000, 0xA9F746462D870FDF8A65DC1F90E061E5),
    (0x4000, 0x70D869A156D2A1B890BB3DF62BAF32F7),
    (0x8000, 0x31BE135F97D08FD981231505542FCFA6),
    (0x10000, 0x9AA508B5B7A84E1C677DE54F3E99BC9),
    (0x20000, 0x5D6AF8DEDB81196699C329225EE604),
    (0x40000, 0x2216E584F5FA1EA926041BEDFE98),
    (0x80000, 0x48A170391F7DC42444E8FA2),
]


def get_sqrt_ratio_at_tick(tick):
    """TickMath.getSqrtRatioAtTick: sqrt(1.0001^tick) as Q64.96,
    with core's exact rounding (ratio inverted for tick > 0, then
    >> 32 rounded up)."""
    if tick < MIN_TICK or tick > MAX_TICK:
        raise ValueError(f"tick {tick} out of range [{MIN_TICK}, {MAX_TICK}]")
    abs_tick = abs(tick)
    if abs_tick & 0x1:
        ratio = 0xFFFCB933BD6FAD37AA2D162D1A594001
    else:
        ratio = 0x100000000000000000000000000000000
    for bit, magic in _TICK_MAGIC:
        if abs_tick & bit:
            ratio = (ratio * magic) >> 128
    if tick > 0:
        ratio = (2 ** 256 - 1) // ratio
    # ratio is Q128; convert to Q96 rounding up, as core does.
    return (ratio >> 32) + (1 if ratio % (2 ** 32) else 0)


def get_tick_at_sqrt_ratio(sqrt_price_x96):
    """Greatest tick whose sqrt ratio is <= sqrt_price_x96
    (TickMath.getTickAtSqrtRatio semantics), by binary search over
    the exact get_sqrt_ratio_at_tick above."""
    if sqrt_price_x96 < MIN_SQRT_RATIO or sqrt_price_x96 >= MAX_SQRT_RATIO:
        raise ValueError(f"sqrt price {sqrt_price_x96} out of range")
    lo, hi = MIN_TICK, MAX_TICK
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if get_sqrt_ratio_at_tick(mid) <= sqrt_price_x96:
            lo = mid
        else:
            hi = mid - 1
    return lo


# ---------------------------------------------------------------------------
# SqrtPriceMath (core rounding, exact integer arithmetic)
# ---------------------------------------------------------------------------
def _div_rounding_up(a, b):
    return -(-a // b)


def _mul_div_rounding_up(a, b, denominator):
    return _div_rounding_up(a * b, denominator)


def get_amount0_delta(sqrt_a, sqrt_b, liquidity, round_up):
    """Token0 amount between two sqrt prices (a < b enforced)."""
    if sqrt_a > sqrt_b:
        sqrt_a, sqrt_b = sqrt_b, sqrt_a
    if sqrt_a == 0:
        raise ValueError("sqrt price 0")
    numerator1 = liquidity << 96
    numerator2 = sqrt_b - sqrt_a
    if round_up:
        return _div_rounding_up(
            _mul_div_rounding_up(numerator1, numerator2, sqrt_b), sqrt_a)
    return (numerator1 * numerator2 // sqrt_b) // sqrt_a


def get_amount1_delta(sqrt_a, sqrt_b, liquidity, round_up):
    """Token1 amount between two sqrt prices (a < b enforced)."""
    if sqrt_a > sqrt_b:
        sqrt_a, sqrt_b = sqrt_b, sqrt_a
    if round_up:
        return _mul_div_rounding_up(liquidity, sqrt_b - sqrt_a, Q96)
    return liquidity * (sqrt_b - sqrt_a) // Q96


def get_next_sqrt_price_from_amount0_rounding_up(sqrt_p, liquidity, amount):
    if amount == 0:
        return sqrt_p
    numerator1 = liquidity << 96
    product = amount * sqrt_p
    if product // amount == sqrt_p:  # no overflow in core's check
        denominator = numerator1 + product
        if denominator >= numerator1:
            return _mul_div_rounding_up(numerator1, sqrt_p, denominator)
    return _div_rounding_up(numerator1, numerator1 // sqrt_p + amount)


def get_next_sqrt_price_from_amount1_rounding_down(sqrt_p, liquidity, amount):
    if liquidity == 0:
        # Core would divide by zero; the swap loop never calls this
        # with zero liquidity and a non-target step because
        # computeSwapStep reaches the target for free. Guard anyway.
        raise ValueError("zero liquidity")
    quotient = (amount << 96) // liquidity
    return sqrt_p + quotient


def get_next_sqrt_price_from_input(sqrt_p, liquidity, amount_in, zero_for_one):
    if zero_for_one:
        return get_next_sqrt_price_from_amount0_rounding_up(
            sqrt_p, liquidity, amount_in)
    return get_next_sqrt_price_from_amount1_rounding_down(
        sqrt_p, liquidity, amount_in)


# ---------------------------------------------------------------------------
# SwapMath.computeSwapStep (exact-input only)
# ---------------------------------------------------------------------------
def compute_swap_step(sqrt_current, sqrt_target, liquidity,
                      amount_remaining, fee_pips):
    """One swap step toward sqrt_target. Exact-input only
    (amount_remaining >= 0). Returns (sqrt_next, amount_in,
    amount_out, fee_amount), all core rounding."""
    if amount_remaining < 0:
        raise ValueError("exact-output not implemented")
    if fee_pips < 0 or fee_pips >= FEE_DENOMINATOR:
        raise ValueError(f"fee_pips {fee_pips} out of range")
    zero_for_one = sqrt_current >= sqrt_target
    amount_remaining_less_fee = (
        amount_remaining * (FEE_DENOMINATOR - fee_pips)) // FEE_DENOMINATOR
    if zero_for_one:
        amount_in_to_target = get_amount0_delta(
            sqrt_target, sqrt_current, liquidity, True)
    else:
        amount_in_to_target = get_amount1_delta(
            sqrt_current, sqrt_target, liquidity, True)
    if amount_remaining_less_fee >= amount_in_to_target:
        sqrt_next = sqrt_target
    else:
        sqrt_next = get_next_sqrt_price_from_input(
            sqrt_current, liquidity, amount_remaining_less_fee, zero_for_one)
    reached_target = sqrt_next == sqrt_target
    if zero_for_one:
        amount_in = get_amount0_delta(sqrt_next, sqrt_current, liquidity, True)
        amount_out = get_amount1_delta(sqrt_next, sqrt_current, liquidity, False)
    else:
        amount_in = get_amount1_delta(sqrt_current, sqrt_next, liquidity, True)
        amount_out = get_amount0_delta(sqrt_current, sqrt_next, liquidity, False)
    if not reached_target:
        # The whole remainder is consumed: part as amountIn, the rest
        # as fee (this is where sub-wei fee rounding lands).
        fee_amount = amount_remaining - amount_in
    else:
        fee_amount = _mul_div_rounding_up(
            amount_in, fee_pips, FEE_DENOMINATOR - fee_pips)
    return sqrt_next, amount_in, amount_out, fee_amount


# ---------------------------------------------------------------------------
# TickBitmap.nextInitializedTickWithinOneWord
# ---------------------------------------------------------------------------
def _most_significant_bit(x):
    return x.bit_length() - 1


def _least_significant_bit(x):
    return (x & -x).bit_length() - 1


def next_initialized_tick_within_one_word(tick, tick_spacing, lte,
                                          get_bitmap_word):
    """Returns (next_tick, initialized). lte=True searches downward
    (zeroForOne), lte=False upward — TickBitmap semantics exactly,
    including the compressed-tick floor division for negative ticks.
    get_bitmap_word(word_pos) -> uint256."""
    compressed = tick // tick_spacing  # Python // floors, as core adjusts to
    if lte:
        word_pos = compressed >> 8
        bit_pos = compressed % 256
        mask = (1 << (bit_pos + 1)) - 1  # bits at or below bit_pos
        masked = get_bitmap_word(word_pos) & mask
        initialized = masked != 0
        if initialized:
            next_tick = (compressed - (bit_pos - _most_significant_bit(masked))) * tick_spacing
        else:
            next_tick = (compressed - bit_pos) * tick_spacing
    else:
        compressed += 1
        word_pos = compressed >> 8
        bit_pos = compressed % 256
        mask = ~((1 << bit_pos) - 1)  # bits at or above bit_pos
        masked = get_bitmap_word(word_pos) & mask
        initialized = masked != 0
        if initialized:
            next_tick = (compressed + (_least_significant_bit(masked) - bit_pos)) * tick_spacing
        else:
            next_tick = (compressed + (255 - bit_pos)) * tick_spacing
    return next_tick, initialized


# ---------------------------------------------------------------------------
# Pool state providers
# ---------------------------------------------------------------------------
class SyntheticPoolState:
    """In-memory pool for unit tests. ticks: {tick: liquidity_net}
    for initialized ticks (multiples of tick_spacing)."""

    def __init__(self, sqrt_price_x96, tick, liquidity, tick_spacing,
                 fee_pips, ticks=None):
        self.sqrt_price_x96 = sqrt_price_x96
        self.tick = tick
        self.liquidity = liquidity
        self.tick_spacing = tick_spacing
        self.fee_pips = fee_pips
        self._ticks = dict(ticks or {})
        self._bitmap = {}
        for t in self._ticks:
            if t % tick_spacing != 0:
                raise ValueError(f"initialized tick {t} not multiple of spacing")
            compressed = t // tick_spacing
            word_pos, bit_pos = compressed >> 8, compressed % 256
            self._bitmap[word_pos] = self._bitmap.get(word_pos, 0) | (1 << bit_pos)

    def get_bitmap_word(self, word_pos):
        return self._bitmap.get(word_pos, 0)

    def get_liquidity_net(self, tick):
        return self._ticks.get(tick, 0)


class LivePoolState:
    """Pool state read at one pinned block via eth_call on the
    public RPC. Bitmap words and tick info are fetched on demand
    and cached, so a matrix over sizes/directions at one block
    re-reads nothing. fee() is read live at the pinned block —
    for Aero pools that is the dynamic fee at that block."""

    def __init__(self, pool_address, block):
        # Imported here so synthetic/unit use needs no RPC modules.
        import quoter_parity as qp
        self._qp = qp
        self.pool_address = pool_address
        self.block = block  # int; calls use hex(block)
        self._bitmap_cache = {}
        self._tick_cache = {}
        self.rpc_calls = 0
        block_hex = hex(block)
        self.sqrt_price_x96, self.tick, self.liquidity = \
            qp.pool_slot0_liquidity(pool_address, block_hex)
        self.rpc_calls += 2  # slot0, liquidity
        self.tick_spacing = self._call_int("tickSpacing()")
        self.fee_pips = qp.pool_fee(pool_address, block_hex)
        self.rpc_calls += 1  # fee

    def _call(self, data):
        self.rpc_calls += 1
        return self._qp._eth_call(self.pool_address, data, hex(self.block))

    def _call_int(self, sig):
        return int(self._call(self._qp._selector(sig)), 16)

    @staticmethod
    def _encode_signed(value):
        return (value % (2 ** 256)).to_bytes(32, "big").hex()

    def get_bitmap_word(self, word_pos):
        if word_pos not in self._bitmap_cache:
            data = self._qp._selector("tickBitmap(int16)")[2:] + \
                self._encode_signed(word_pos)
            self._bitmap_cache[word_pos] = int(self._call("0x" + data), 16)
        return self._bitmap_cache[word_pos]

    def get_liquidity_net(self, tick):
        if tick not in self._tick_cache:
            data = self._qp._selector("ticks(int24)")[2:] + \
                self._encode_signed(tick)
            raw = self._call("0x" + data)[2:]
            words = [int(raw[i * 64:(i + 1) * 64], 16)
                     for i in range(len(raw) // 64)]
            # ticks() returns (liquidityGross, liquidityNet,
            # feeGrowthOutside0X128, feeGrowthOutside1X128,
            # tickCumulativeOutside, secondsPerLiquidityOutsideX128,
            # secondsOutside, initialized). liquidityNet is int128
            # in word 1, sign-extended.
            net = words[1]
            if net >= 2 ** 255:
                net -= 2 ** 256
            self._tick_cache[tick] = net
        return self._tick_cache[tick]


# ---------------------------------------------------------------------------
# The pool swap loop (exact-input)
# ---------------------------------------------------------------------------
def simulate_exact_input(state, amount_in, zero_for_one,
                         sqrt_price_limit_x96=0, max_steps=100000):
    """Simulate an exact-input swap against a pool state provider.

    Returns a dict: amount_out, amount_in_consumed,
    amount_remaining (> 0 means partial fill at the price limit or
    exhausted liquidity), fee_total, sqrt_price_x96_after,
    tick_after, liquidity_after, initialized_ticks_crossed (list,
    in order), steps, partial_fill."""
    if not PAPER_ONLY:
        raise RuntimeError("PAPER_ONLY is False.")
    if amount_in < 0:
        raise ValueError("amount_in must be >= 0 (exact-input only)")
    if sqrt_price_limit_x96 == 0:
        sqrt_price_limit_x96 = (MIN_SQRT_RATIO + 1 if zero_for_one
                                else MAX_SQRT_RATIO - 1)
    sqrt_price = state.sqrt_price_x96
    if zero_for_one and not (MIN_SQRT_RATIO < sqrt_price_limit_x96 < sqrt_price):
        raise ValueError("price limit must be below current price for zeroForOne")
    if not zero_for_one and not (sqrt_price < sqrt_price_limit_x96 < MAX_SQRT_RATIO):
        raise ValueError("price limit must be above current price for oneForZero")

    amount_remaining = amount_in
    amount_out_total = 0
    fee_total = 0
    liquidity = state.liquidity
    tick = state.tick
    crossed = []
    steps = 0
    while amount_remaining > 0 and sqrt_price != sqrt_price_limit_x96:
        steps += 1
        if steps > max_steps:
            raise RuntimeError(f"exceeded {max_steps} steps — refusing to loop")
        sqrt_start = sqrt_price
        tick_next, initialized = next_initialized_tick_within_one_word(
            tick, state.tick_spacing, zero_for_one, state.get_bitmap_word)
        tick_next = max(MIN_TICK, min(MAX_TICK, tick_next))
        sqrt_next_tick = get_sqrt_ratio_at_tick(tick_next)
        if zero_for_one:
            sqrt_target = max(sqrt_next_tick, sqrt_price_limit_x96)
        else:
            sqrt_target = min(sqrt_next_tick, sqrt_price_limit_x96)
        sqrt_price, step_in, step_out, step_fee = compute_swap_step(
            sqrt_price, sqrt_target, liquidity, amount_remaining,
            state.fee_pips)
        amount_remaining -= step_in + step_fee
        amount_out_total += step_out
        fee_total += step_fee
        if sqrt_price == sqrt_next_tick:
            if initialized:
                liquidity_net = state.get_liquidity_net(tick_next)
                if zero_for_one:
                    liquidity_net = -liquidity_net
                liquidity += liquidity_net
                if liquidity < 0:
                    raise RuntimeError(
                        f"liquidity went negative ({liquidity}) crossing "
                        f"tick {tick_next} — inconsistent pool state")
                crossed.append(tick_next)
            tick = tick_next - 1 if zero_for_one else tick_next
        elif sqrt_price != sqrt_start:
            tick = get_tick_at_sqrt_ratio(sqrt_price)
    return {
        "amount_in": amount_in,
        "amount_in_consumed": amount_in - amount_remaining,
        "amount_remaining": amount_remaining,
        "amount_out": amount_out_total,
        "fee_total": fee_total,
        "sqrt_price_x96_after": sqrt_price,
        "tick_after": tick,
        "liquidity_after": liquidity,
        "initialized_ticks_crossed": crossed,
        "steps": steps,
        "partial_fill": amount_remaining > 0,
        "zero_for_one": zero_for_one,
        "fee_pips": state.fee_pips,
    }
