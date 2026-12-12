#!/usr/bin/env python3
"""Verithread CEX-DEX spread monitor — observation only, $0 infrastructure.

Original Python, stdlib only. Adapts the Dec 9 TheWarden reading's
top candidate (CEX-DEX spread monitoring via free public feeds) to
Verithread: watch the price gap between centralized exchanges and Base
DEXs, using ONLY public endpoints that need no API key.

Feeds verified live 2026-12-01 (this sandbox, no keys):
  CEX — Coinbase Exchange public ticker (api.exchange.coinbase.com)
        Kraken public Ticker (api.kraken.com/0/public/Ticker)
        Binance US public ticker (api.binance.us)
        CoinGecko simple price (api.coingecko.com) — reference only
  DEX — DexScreener public token pairs (api.dexscreener.com), filtered
        to chainId == 'base', top pair by USD liquidity.
        BTC leg is cbBTC (0xcbb7...), not WBTC, since Dec 11, 2026:
        WBTC/USDC was a ~$32k thin pool, the wrong asset. cbBTC/USDC is
        primary; WETH/cbBTC is tracked as the BTCETH cross leg.
        Since Dec 11, 2026 (Aero watchlist): every CEX-DEX asset also
        carries a second DEX quote from Aero Slipstream ("aero"), so
        the 15 bps / 5 bps sanity check is a real two-venue check.
        Only dexId "aero" or "uniswap" pools are used — legacy
        "aerodrome" pools are dropped (migration in progress) and
        PancakeSwap V3 is held. NVDAc is watch-only (no CEX leg, no
        simulation); BTCETH is a DEX-DEX cross leg, observation only.
  NOT used: Binance global (api.binance.com) — HTTP 451 geo-block here.

Rules, kept honest:
- One dead feed never kills a run: each feed is fetched in isolation
  and its status (ok / failed, with the error) is recorded.
- A spread is an OBSERVATION, never a profit claim. No fees, slippage,
  gas, or execution risk are modelled, so nothing here is tradeable.
- No spending, no keys, no orders, no wallet, no signing.
- Verdict language follows risk_assessment.py (proceed / require human
  review / block). Observing is low-risk and proceeds; acting on a
  spread (trading it) is out of scope and would be a block here — this
  module never recommends a trade.

CLI:
    python3 spread_monitor.py check [--threshold BPS]   one run, writes a report
    python3 spread_monitor.py watchlist                print pairs + thresholds
"""
import json
import os
import statistics
import sys
import time
import urllib.request
import urllib.error
from datetime import datetime, timezone

REPORT_DIR = os.path.expanduser("~/workspace/verithread-core/spread-monitor/reports")
# Schema v2 (Dec 12, 2026, fee-band + route-sanity batch): additive
# fields only (dex_id/pair addresses top-level, dex_dex_fee_band,
# dex_dex_excess_gap_bps, sanity_by_route). v1 readers using .get()
# keep working; sanity_status/reason remain the CEX-DEX verdict for
# backward compatibility, atomic gets its own verdict alongside.
SCHEMA_VERSION = 2
DEFAULT_THRESHOLD_BPS = 50.0
TIMEOUT = 15
# Sanity-check thresholds, Dec 11, 2026, per Claude / feed debug.
# Starting values to tune on fork/Sepolia data. Paper only.
SANITY_SPREAD_BPS = 15.0          # reject >15 bps without 2nd DEX confirm
SANITY_DEX_AGREE_BPS = 5.0        # 2nd DEX quote must agree within 5 bps
SANITY_FETCH_SPAN_S = 5.0         # flag fetch window >5 s
SANITY_CEX_DISPERSION_BPS = 15.0  # flag CEX feeds disagreeing >15 bps
SANITY_MIN_LIQUIDITY_USD = 1_000_000.0  # reject thin pools <$1M at >15 bps
USER_AGENT = "Verithread-spread-monitor/1.0 (observation only, no key)"

# Venues: only these DexScreener dexIds are used. Legacy "aerodrome"
# pools are dropped (migration to Aero in progress, liquidity moving,
# $95k-$1.7M pools, low volume). PancakeSwap V3 is held — real venue
# ($19.6M WETH/USDC 24h vol) but a third router/callback; revisit
# after Aero + Uniswap parity works. AERO/USDC is never added
# (governance token, no CEX reference in this monitor).
ALLOWED_DEX_IDS = ("aero", "uniswap")

# Aero Slipstream fees are dynamic (Smart Fees: static base +
# algorithmic dynamic fee, growing when price moves from the pool's
# TWAP). Sampled: 3.9 bps calm vs 8.3 bps volatile (Sept 11-Oct 6,
# 2026, REPORTED). Never hardcode 5 bps for Aero — model the
# volatile case (8.3 bps) as the stress case.
# LIVE per-pool fee reads now exist (Dec 11, 2026, pool fee() via
# cast, public RPC): WETH/USDC 3.01 bps @69224715, 3.43 @69225211,
# 3.01 @69225466/69225561; cbBTC/USDC 1.29 @69224715, 1.98 @69225211;
# cbBTC/WETH 4.41 @69224715/69225211; NVDAc/USDC 2.78 @69224715,
# 3.38 @69225211. All calm tonight, below the 8.3 bps volatile model
# — the model stays the stress case; the calm readings do NOT become
# the default. Parity reads the live fee per quote at the pinned
# block (quoter_parity.py, Dromos Metaquoter).
AERO_FEE_CALM_BPS = 3.9
AERO_FEE_VOLATILE_BPS = 8.3

# Fixed fee tiers (bps) for pinned Uniswap V3 pools, from the verified
# Aero note (DexScreener, Dec 11, 2026 21:58 UTC). Uniswap tiers are
# fixed by the pool, so recording them per pair address is factual,
# not an assumption. Aero pools are NOT in this table — their fee is
# dynamic (see above) and is recorded as unknown.
UNISWAP_POOL_FEE_BPS = {
    "0x6c561b446416e1a00e8e93e221854d6ea4171372": 30.0,  # WETH/USDC 0.3%
    "0xd0b53d9277642d899df5c87a3966a349a798f224": 5.0,   # WETH/USDC 0.05%
    "0xfbb6eed8e7aa03b138556eedaf5d271a5e1e43ef": 5.0,   # cbBTC/USDC 0.05%
    "0x7aea2e8a3843516afa07293a10ac8e49906dabd1": 5.0,   # cbBTC/WETH 0.05%
    # NVDAc/WETH Uniswap V3 0.3% — the NVDAc "other venue" (secondary
    # to Aero NVDAc/USDC). Verified live read-only Dec 12, 2026 at
    # block 69310947 via public RPC: fee() = 3000 pips = 30 bps,
    # tickSpacing() = 60, token0 = WETH, token1 = NVDAc. So an
    # NVDAc cross-venue gap must clear ~30 bps + the Aero dynamic
    # fee before any excess exists; the +26.58 bps print discussed
    # Dec 11 was inside that band. Watch-only regardless.
    "0x8e740d5fa742b763cd82159894b9919ed57e4f70": 30.0,  # NVDAc/WETH 0.3%
}

# Watchlist: each asset has CEX feeds (name, url, price extractor),
# one primary DEX leg and (usually) a second DEX leg ("dex_secondary")
# from the other venue, so the sanity check compares two venues.
# A pinned "pair_address" selects that exact pool; a pinned pool that
# disappears is a failure, never a silent swap to another pool —
# pools/pairs can change (Taylor, Dec 11, 2026), and a silent swap
# would corrupt the spread. All pair addresses below are from the
# verified Aero note, DexScreener, Dec 11, 2026 21:58 UTC.
WATCHLIST = [
    {
        "asset": "ETH",
        "quote": "USD",
        "threshold_bps": DEFAULT_THRESHOLD_BPS,
        "cex": [
            {"feed": "coinbase", "url": "https://api.exchange.coinbase.com/products/ETH-USD/ticker",
             "extract": lambda d: float(d["price"])},
            {"feed": "kraken", "url": "https://api.kraken.com/0/public/Ticker?pair=ETHUSD",
             "extract": lambda d: float(d["result"]["XETHZUSD"]["c"][0])},
            {"feed": "binance_us", "url": "https://api.binance.us/api/v3/ticker/price?symbol=ETHUSDT",
             "extract": lambda d: float(d["price"])},
            {"feed": "coingecko", "url": "https://api.coingecko.com/api/v3/simple/price?ids=ethereum&vs_currencies=usd",
             "extract": lambda d: float(d["ethereum"]["usd"])},
        ],
        "dex": {
            "feed": "dexscreener_base_uniswap",
            "dex_id": "uniswap",
            "pair_address": "0x6c561B446416E1A00E8E93E221854d6eA4171372",
            "token": "0x4200000000000000000000000000000000000006",  # WETH on Base
            "quote_symbol": "USDC",
            "note": "WETH/USDC Uniswap V3 0.3%, $71.4M — primary, deepest pool on Base",
        },
        "dex_secondary": {
            "feed": "dexscreener_base_aero",
            "dex_id": "aero",
            "pair_address": "0x4A7af46bC8aBc00048c6c7920a1488DAF568366c",
            "token": "0x4200000000000000000000000000000000000006",  # WETH on Base
            "quote_symbol": "USDC",
            "note": "WETH/USDC Aero Slipstream, $8.37M — second DEX quote; dynamic fee, model volatile case 8.3 bps",
        },
    },
    {
        "asset": "BTC",
        "quote": "USD",
        "threshold_bps": DEFAULT_THRESHOLD_BPS,
        "cex": [
            {"feed": "coinbase", "url": "https://api.exchange.coinbase.com/products/BTC-USD/ticker",
             "extract": lambda d: float(d["price"])},
            {"feed": "kraken", "url": "https://api.kraken.com/0/public/Ticker?pair=XBTUSD",
             "extract": lambda d: float(d["result"]["XXBTZUSD"]["c"][0])},
            {"feed": "binance_us", "url": "https://api.binance.us/api/v3/ticker/price?symbol=BTCUSDT",
             "extract": lambda d: float(d["price"])},
            {"feed": "coingecko", "url": "https://api.coingecko.com/api/v3/simple/price?ids=bitcoin&vs_currencies=usd",
             "extract": lambda d: float(d["bitcoin"]["usd"])},
        ],
        "dex": {
            "feed": "dexscreener_base_uniswap",
            "dex_id": "uniswap",
            "pair_address": "0xfBB6Eed8e7aa03B138556eeDaF5D271A5E1e43ef",
            # cbBTC on Base (Coinbase Wrapped BTC), Dec 11, 2026. WBTC/USDC
            # was a ~$32k thin pool — the wrong asset for a $10k trade.
            # CEX feeds still quote BTC/USD; cbBTC is pegged 1:1 to BTC,
            # so the CEX reference is unchanged.
            "token": "0xcbb7c0000ab88b473b1f5afd9ef808440eed33bf",  # cbBTC on Base
            "quote_symbol": "USDC",
            "note": "cbBTC/USDC Uniswap V3 0.05%, $4.29M — primary BTC leg (correct asset)",
        },
        "dex_secondary": {
            "feed": "dexscreener_base_aero",
            "dex_id": "aero",
            "pair_address": "0x42609aA1E58C5dD7E5a012DC74118fFf975F0Eac",
            "token": "0xcbb7c0000ab88b473b1f5afd9ef808440eed33bf",  # cbBTC on Base
            "quote_symbol": "USDC",
            "note": "cbBTC/USDC Aero Slipstream, $4.64M — second DEX quote; dynamic fee, model volatile case 8.3 bps",
        },
    },
    {
        # Tokenized stock, largest on Base. WATCH-ONLY: no CEX crypto
        # ticker exists for NVDAc — the reference would be Nasdaq / a
        # Tokenized Stocks API nav_price, with market-hours handling
        # and B20 pause/multiplier checks. Until a reference price and
        # a pause check exist: log the DEX price and the Aero-vs-Uniswap
        # disagreement only. Do NOT trade, do NOT flash-loan NVDAc.
        "asset": "NVDAc",
        "quote": "USD",
        "threshold_bps": DEFAULT_THRESHOLD_BPS,
        "cex": [],
        "watch_only": True,
        "dex": {
            "feed": "dexscreener_base_aero",
            "dex_id": "aero",
            "pair_address": "0xF668e21993f0ACd7ab00BB1cFbAeD0df28A3C8EC",
            "token": "0xb20000000000000000000078ee7ce2fE4908108C",  # NVDAc (B20)
            "quote_symbol": "USDC",
            "note": "NVDAc/USDC Aero Slipstream, $4.13M — watch-only, market hours + B20 risk",
        },
        "dex_secondary": {
            "feed": "dexscreener_base_uniswap",
            "dex_id": "uniswap",
            "pair_address": "0x8e740D5Fa742B763cD82159894b9919eD57E4f70",
            "token": "0xb20000000000000000000078ee7ce2fE4908108C",  # NVDAc (B20)
            "quote_symbol": "WETH",
            "note": "NVDAc/WETH Uniswap V3, $142k — thin, confirmation only",
        },
    },
    {
        # DEX-DEX cross leg, observation only for now. No CEX leg — the
        # spread is recorded as the cross-venue DEX-DEX difference, not
        # forced into the CEX-DEX shape, and paper_arbitrage.py skips
        # it for simulation. Do NOT use the $6.22M / $156M Aero
        # cbBTC/WETH pool until its volume is reconciled (DexScreener
        # $156.5M 24h vs ODEI $8.2M for the matching tick-10 pool).
        "asset": "BTCETH",
        "quote": "WETH",
        "threshold_bps": DEFAULT_THRESHOLD_BPS,
        "cex": [],
        "dex_dex_only": True,
        "dex": {
            "feed": "dexscreener_base_uniswap",
            "dex_id": "uniswap",
            "pair_address": "0x7AeA2E8A3843516afa07293a10Ac8E49906dabD1",
            "token": "0xcbb7c0000ab88b473b1f5afd9ef808440eed33bf",  # cbBTC on Base
            "quote_symbol": "WETH",
            "note": "cbBTC/WETH Uniswap V3 0.05%, $20.0M — DEX-DEX leg, deepest cbBTC pool",
        },
        "dex_secondary": {
            "feed": "dexscreener_base_aero",
            "dex_id": "aero",
            "pair_address": "0xbB5507DaaE822ba89C4dA61BbfDf4b49a1666BAc",
            "token": "0xcbb7c0000ab88b473b1f5afd9ef808440eed33bf",  # cbBTC on Base
            "quote_symbol": "WETH",
            "note": "cbBTC/WETH Aero Slipstream tick-10, $2.76M — use this pool, NOT the $6.22M/$156M pool until reconciled",
        },
    },
]


def fetch_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return json.load(resp)


def fetch_cex(spec):
    """Fetch one CEX feed.

    Returns (price or None, status string, fetched_at_utc, fetched_at_mono).
    Timestamps are recorded so a spread can be checked for staleness /
    asynchrony — the Dec 11 4:14 PM -34 bps print had no timestamps.
    """
    fetched_at_utc = datetime.now(timezone.utc).isoformat()
    fetched_at_mono = time.monotonic()
    try:
        data = fetch_json(spec["url"])
        price = spec["extract"](data)
        if not price or price <= 0:
            return None, "failed: non-positive price in response", fetched_at_utc, fetched_at_mono
        return price, "ok", fetched_at_utc, fetched_at_mono
    except urllib.error.HTTPError as e:
        return None, f"failed: HTTP {e.code}", fetched_at_utc, fetched_at_mono
    except Exception as e:
        return None, f"failed: {type(e).__name__}: {e}"[:200], fetched_at_utc, fetched_at_mono


def _base_pairs(data, quote_symbol, dex_id=None):
    """Base pairs for a token/quote, filtered to allowed venues.

    DexScreener dexId values: "aero" and "uniswap" are kept; legacy
    "aerodrome" pools are dropped (migration in progress) and
    "pancakeswap" is held. An optional dex_id narrows further to one
    venue. Returns pairs sorted by USD liquidity, descending.
    """
    pairs = [p for p in (data.get("pairs") or [])
             if p.get("chainId") == "base"
             and p.get("quoteToken", {}).get("symbol") == quote_symbol
             and p.get("dexId") in ALLOWED_DEX_IDS]
    if dex_id is not None:
        pairs = [p for p in pairs if p.get("dexId") == dex_id]
    pairs.sort(key=lambda p: (p.get("liquidity") or {}).get("usd", 0),
               reverse=True)
    return pairs


def _pair_fee_bps(pair):
    """Per-pool fee in bps where it is fixed and known, else None.

    DexScreener returns no fee field, so fees come from the pinned
    pair's known tier (Uniswap V3 pools: fixed by the pool) or are
    left unknown for Aero Slipstream, whose Smart Fee is dynamic
    (static base + algorithmic dynamic fee; sampled 3.9 bps calm vs
    8.3 bps volatile, REPORTED). Never hardcode 5 bps for Aero.
    Returns (fee_bps or None, fee_source string).
    """
    addr = (pair.get("pairAddress") or "").lower()
    if addr in UNISWAP_POOL_FEE_BPS:
        return UNISWAP_POOL_FEE_BPS[addr], "uniswap fixed tier (pinned pair)"
    if (pair.get("dexId") or "").lower() == "aero":
        return None, ("aero dynamic Smart Fee — unknown live; model "
                      f"volatile case {AERO_FEE_VOLATILE_BPS} bps (REPORTED)")
    return None, "unknown — DexScreener returns no fee"


def fetch_dex(spec):
    """Fetch a DexScreener Base pair for a token, as a dict.

    spec may pin "dex_id" (e.g. "aero") and/or "pair_address" (exact
    pool). A pinned pair that is not found is a failure, not a silent
    fallback to another pool — pools migrate, and silently swapping
    pools would corrupt the spread. Without a pin, the top pair by
    USD liquidity among the allowed venues is returned.
    Returns a dict: price, liquidity_usd, dex_id, pair_address,
    status, price_2, dex_id_2 (second-best pair under the same
    filter, or None), fee_bps, fee_source, fetched_at_utc,
    fetched_at_mono. DexScreener returns no quote timestamp, so its
    freshness is unknown — timestamps here are fetch times, not quote
    times. Failures return Nones, never raise.
    """
    url = f"https://api.dexscreener.com/latest/dex/tokens/{spec['token']}"
    fetched_at_utc = datetime.now(timezone.utc).isoformat()
    fetched_at_mono = time.monotonic()
    empty = {"price": None, "liquidity_usd": None, "dex_id": None,
             "pair_address": None, "status": "", "price_2": None,
             "dex_id_2": None, "fee_bps": None, "fee_source": "",
             "fetched_at_utc": fetched_at_utc,
             "fetched_at_mono": fetched_at_mono}
    try:
        data = fetch_json(url)
        pairs = _base_pairs(data, spec["quote_symbol"], spec.get("dex_id"))
        pinned = spec.get("pair_address")
        if pinned:
            pinned = pinned.lower()
            match = [p for p in pairs
                     if (p.get("pairAddress") or "").lower() == pinned]
            if not match:
                empty["status"] = (f"failed: pinned pair {spec['pair_address']} "
                                   "not found (pool may have migrated — re-verify)")
                return empty
            pairs = match
        if not pairs:
            empty["status"] = "failed: no Base pair for quote in allowed venues"
            return empty
        top = pairs[0]
        fee_bps, fee_source = _pair_fee_bps(top)
        out = dict(empty)
        out.update({"price": float(top["priceUsd"]),
                    "liquidity_usd": (top.get("liquidity") or {}).get("usd"),
                    "dex_id": top.get("dexId"),
                    "pair_address": top.get("pairAddress"),
                    "status": "ok", "fee_bps": fee_bps,
                    "fee_source": fee_source})
        if len(pairs) > 1:
            try:
                out["price_2"] = float(pairs[1]["priceUsd"])
                out["dex_id_2"] = pairs[1].get("dexId")
            except (KeyError, TypeError, ValueError):
                pass
        return out
    except urllib.error.HTTPError as e:
        empty["status"] = f"failed: HTTP {e.code}"
        return empty
    except Exception as e:
        empty["status"] = f"failed: {type(e).__name__}: {e}"[:200]
        return empty


def spread_bps(price_a, price_b):
    """Signed spread of A vs B in basis points, vs B as the reference."""
    if not price_b:
        return None
    return round((price_a - price_b) / price_b * 10000, 2)


def validate_spread(dex_price, dex_price_2, cex_median, cex_dispersion_bps,
                    fetch_span_s, liquidity_usd):
    """Sanity-check an observed DEX-vs-CEX spread. Paper only.

    Returns (status, reason). status in {"ok", "flagged", "rejected"}.
    A rejected spread is still recorded, but must not fire to the next
    stage. Thresholds are starting values to tune on fork/Sepolia data.
    """
    if dex_price is None or cex_median is None:
        return "rejected", "missing DEX or CEX price"
    spread = spread_bps(dex_price, cex_median)
    if spread is None:
        return "rejected", "spread could not be computed"
    if liquidity_usd is not None and liquidity_usd < SANITY_MIN_LIQUIDITY_USD and abs(spread) > SANITY_SPREAD_BPS:
        return "rejected", f"thin pool liquidity ${liquidity_usd:,.0f} < $1M, spread {spread} bps not credible at $10k"
    if abs(spread) > SANITY_SPREAD_BPS:
        if dex_price_2 is None:
            return "rejected", f"spread {spread} bps > 15 bps with no second DEX quote to confirm"
        dex_agree = spread_bps(dex_price, dex_price_2)
        if dex_agree is not None and abs(dex_agree) > SANITY_DEX_AGREE_BPS:
            return "rejected", f"DEX quotes disagree by {dex_agree} bps (> 5 bps)"
    if fetch_span_s is not None and fetch_span_s > SANITY_FETCH_SPAN_S:
        return "flagged", f"fetch window {fetch_span_s:.1f}s > 5s, quotes may not be simultaneous"
    if cex_dispersion_bps is not None and cex_dispersion_bps > SANITY_CEX_DISPERSION_BPS:
        return "flagged", f"CEX feeds disagree by {cex_dispersion_bps} bps (> 15 bps)"
    return "ok", ""


# ---------------------------------------------------------------------------
# Fee band + route-specific sanity (Dec 12, 2026, per Claude/Gemini)
#
# Fee-band blindness fix: a pool with fee f legitimately sits up to
# ~f bps from fair value, so a cross-venue gap is only signal beyond
# BOTH venues' fees: excess_gap_bps = |gap| - fee_A - fee_B. Only
# excess > 0 can pay for anything else. Unknown fee => excess is
# None and labelled unknown, never silently assumed.
#
# Route-specific sanity: the >15 bps / second-DEX-agreement gate is
# right for CEX-DEX (a DEX price far from CEX with no agreeing second
# DEX is probably a stale/thin print) and WRONG for atomic DEX-DEX,
# where cross-venue disagreement IS the signal. Atomic disagreement
# is therefore never rejected for disagreement alone; it is flagged
# as requiring same-block exact quotes / pinned-block pool state
# (paper_arbitrage exact two-leg) before it may would_fire. Thin-pool
# and stale-fetch protections are kept on both routes; CEX dispersion
# applies only to the CEX-DEX route.
# ---------------------------------------------------------------------------
def fee_band(gap_bps, fee_a_bps, fee_b_bps,
             fee_a_label="venue A fee", fee_b_label="venue B fee"):
    """Band-adjusted excess gap. Pure; honest about unknowns."""
    if gap_bps is None:
        return {"gap_bps": None, "abs_gap_bps": None,
                "fee_a_bps": fee_a_bps, "fee_b_bps": fee_b_bps,
                "fee_a_label": fee_a_label, "fee_b_label": fee_b_label,
                "band_bps": None, "excess_gap_bps": None,
                "excess_status": "unknown_gap",
                "signal": "unknown",
                "note": "no gap observed — excess unknown"}
    if fee_a_bps is None or fee_b_bps is None:
        missing = [lbl for lbl, f in ((fee_a_label, fee_a_bps),
                                      (fee_b_label, fee_b_bps)) if f is None]
        return {"gap_bps": gap_bps, "abs_gap_bps": round(abs(gap_bps), 2),
                "fee_a_bps": fee_a_bps, "fee_b_bps": fee_b_bps,
                "fee_a_label": fee_a_label, "fee_b_label": fee_b_label,
                "band_bps": None, "excess_gap_bps": None,
                "excess_status": "unknown_fee",
                "signal": "unknown",
                "note": ("excess unknown — fee unknown for "
                         + ", ".join(missing)
                         + "; not assumed")}
    band = round(float(fee_a_bps) + float(fee_b_bps), 4)
    excess = round(abs(gap_bps) - band, 4)
    return {"gap_bps": gap_bps, "abs_gap_bps": round(abs(gap_bps), 2),
            "fee_a_bps": float(fee_a_bps), "fee_b_bps": float(fee_b_bps),
            "fee_a_label": fee_a_label, "fee_b_label": fee_b_label,
            "band_bps": band, "excess_gap_bps": excess,
            "excess_status": "known",
            "signal": ("excess_positive" if excess > 0 else "inside_band"),
            "note": ("excess = |gap| - fee_A - fee_B; only excess > 0 "
                     "is signal beyond the no-arb fee band")}


def excess_gap_bps(gap_bps, fee_a_bps, fee_b_bps):
    """|gap| - fee_A - fee_B, or None when gap/either fee unknown."""
    return fee_band(gap_bps, fee_a_bps, fee_b_bps)["excess_gap_bps"]


def validate_spread_route(route, dex_price, dex_price_2, cex_median,
                          cex_dispersion_bps, fetch_span_s, liquidity_usd,
                          secondary_liquidity_usd=None,
                          same_block_verified=False,
                          dex_dex_gap_bps=None,
                          fee_a_bps=None, fee_b_bps=None):
    """Route-specific sanity. Returns (status, reason, details).

    status in {"ok", "flagged", "rejected"}. "cex-dex" is exactly the
    legacy validate_spread() semantics. "atomic" never rejects for
    cross-venue disagreement alone (see header); it requires
    same_block_verified (exact quotes / pinned-block state for BOTH
    pools at one block) before a >15 bps disagreement may proceed,
    and keeps thin-pool / stale protections.
    """
    if route == "cex-dex":
        status, reason = validate_spread(
            dex_price, dex_price_2, cex_median, cex_dispersion_bps,
            fetch_span_s, liquidity_usd)
        gap = (spread_bps(dex_price, cex_median)
               if dex_price is not None and cex_median else None)
        return status, reason, {
            "route": route, "same_block_verified": False,
            "requires_same_block_verification": False,
            "fee_band": fee_band(gap, fee_a_bps, fee_b_bps,
                                 "primary DEX fee", "CEX taker fee")}
    if route != "atomic":
        raise ValueError(f"unknown route: {route!r}")
    gap = dex_dex_gap_bps
    if gap is None and dex_price is not None and dex_price_2 is not None:
        gap = spread_bps(dex_price_2, dex_price)
    band = fee_band(gap, fee_a_bps, fee_b_bps,
                    "leg1 (primary venue) fee",
                    "leg2 (second venue) fee")
    details = {"route": route,
               "same_block_verified": bool(same_block_verified),
               "requires_same_block_verification": False,
               "dex_dex_gap_bps": gap, "fee_band": band,
               "excess_gap_bps": band["excess_gap_bps"]}
    if dex_price is None or dex_price_2 is None or gap is None:
        return ("rejected",
                "atomic: missing second-venue DEX price — no "
                "cross-venue gap to verify", details)
    liqs = [x for x in (liquidity_usd, secondary_liquidity_usd)
            if x is not None]
    if liqs and min(liqs) < SANITY_MIN_LIQUIDITY_USD \
            and abs(gap) > SANITY_SPREAD_BPS:
        return ("rejected",
                f"atomic: thin pool liquidity ${min(liqs):,.0f} < $1M "
                f"(shallower venue), cross-venue gap {gap} bps not "
                "credible at $10k", details)
    excess_txt = (f"excess {band['excess_gap_bps']} bps beyond "
                  f"{band['band_bps']} bps fee band"
                  if band["excess_gap_bps"] is not None
                  else "excess unknown (a venue fee is unknown)")
    if abs(gap) > SANITY_SPREAD_BPS and not same_block_verified:
        details["requires_same_block_verification"] = True
        return ("flagged",
                f"atomic: cross-venue disagreement {gap} bps "
                f"(> {SANITY_SPREAD_BPS:.0f} bps) is the signal, not "
                "a rejection — requires same-block exact quotes / "
                "pinned-block state for both pools before would_fire; "
                + excess_txt, details)
    if fetch_span_s is not None and fetch_span_s > SANITY_FETCH_SPAN_S \
            and not same_block_verified:
        return ("flagged",
                f"atomic: fetch window {fetch_span_s:.1f}s > 5s, "
                "quotes may not be simultaneous; " + excess_txt,
                details)
    if same_block_verified:
        return ("ok",
                f"atomic: cross-venue gap {gap} bps verified with "
                "same-block exact quotes / pinned-block state; "
                + excess_txt, details)
    return "ok", f"atomic: cross-venue gap {gap} bps; " + excess_txt, details


def check_asset(asset, threshold_bps=None):
    threshold = threshold_bps if threshold_bps is not None else asset["threshold_bps"]
    feeds = {}
    cex_prices = []
    fetch_monos = []
    for spec in asset.get("cex") or []:
        price, status, fetched_at_utc, fetched_at_mono = fetch_cex(spec)
        feeds[spec["feed"]] = {"price": price, "status": status,
                               "kind": "cex", "url": spec["url"],
                               "fetched_at_utc": fetched_at_utc}
        fetch_monos.append(fetched_at_mono)
        if price is not None:
            cex_prices.append(price)
    primary = fetch_dex(asset["dex"])
    fetch_monos.append(primary["fetched_at_mono"])
    feeds[asset["dex"]["feed"]] = {
        "price": primary["price"], "status": primary["status"], "kind": "dex",
        "dex_id": primary["dex_id"], "pair_address": primary["pair_address"],
        "liquidity_usd": primary["liquidity_usd"], "note": asset["dex"]["note"],
        "url": f"https://api.dexscreener.com/latest/dex/tokens/{asset['dex']['token']}",
        "fetched_at_utc": primary["fetched_at_utc"],
        "dex_price_2_usd": primary["price_2"], "dex_id_2": primary["dex_id_2"],
        "fee_bps": primary["fee_bps"], "fee_source": primary["fee_source"],
    }
    # Second DEX venue (usually Aero): a real two-venue quote, not a
    # second pool by liquidity on the same venue.
    secondary = None
    sec_quote = None
    if asset.get("dex_secondary"):
        secondary = fetch_dex(asset["dex_secondary"])
        fetch_monos.append(secondary["fetched_at_mono"])
        sec_quote = asset["dex_secondary"]["quote_symbol"]
        feeds[asset["dex_secondary"]["feed"]] = {
            "price": secondary["price"], "status": secondary["status"],
            "kind": "dex", "dex_id": secondary["dex_id"],
            "pair_address": secondary["pair_address"],
            "liquidity_usd": secondary["liquidity_usd"],
            "note": asset["dex_secondary"]["note"],
            "url": f"https://api.dexscreener.com/latest/dex/tokens/{asset['dex_secondary']['token']}",
            "fetched_at_utc": secondary["fetched_at_utc"],
            "fee_bps": secondary["fee_bps"],
            "fee_source": secondary["fee_source"],
        }
    dex_price = primary["price"]
    liq = primary["liquidity_usd"]
    # dex_price_2: the second venue's price when available (the real
    # two-venue check); otherwise the primary's second-best pair.
    if secondary is not None and secondary["price"] is not None:
        dex_price_2 = secondary["price"]
        dex_id_2 = secondary["dex_id"]
        dex_price_2_source = secondary["dex_id"] or "secondary"
    else:
        dex_price_2 = primary["price_2"]
        dex_id_2 = primary["dex_id_2"]
        dex_price_2_source = ("same-venue second-best"
                              if dex_price_2 is not None else None)
    # Cross-venue DEX-DEX disagreement (both prices are USD prices of
    # the same token, so the bps difference is meaningful for every
    # asset — for BTCETH it IS the observation).
    dex_dex_spread = None
    if (secondary is not None and dex_price is not None
            and secondary["price"] is not None):
        dex_dex_spread = spread_bps(secondary["price"], dex_price)

    cex_mid = round(statistics.median(cex_prices), 2) if cex_prices else None
    cex_spread = None
    if len(cex_prices) >= 2:
        cex_spread = spread_bps(max(cex_prices), min(cex_prices))
    dex_spread = (spread_bps(dex_price, cex_mid)
                  if dex_price is not None and cex_mid else None)
    flagged = ((dex_spread is not None and abs(dex_spread) >= threshold)
               or (dex_dex_spread is not None
                   and abs(dex_dex_spread) >= threshold))
    fetch_span_s = round(max(fetch_monos) - min(fetch_monos), 3) if fetch_monos else None
    watch_only = bool(asset.get("watch_only"))
    dex_dex_only = bool(asset.get("dex_dex_only"))
    # Fee band for the cross-venue gap (both venues' fees as recorded
    # by the monitor; Aero dynamic fee is None here — paper/shadow
    # recompute excess with the live/stress Aero fee and label it).
    dex_dex_band = fee_band(
        dex_dex_spread, primary["fee_bps"],
        secondary["fee_bps"] if secondary else None,
        f"primary venue ({primary['dex_id'] or 'unknown'}) fee",
        "second venue ("
        + ((secondary["dex_id"] or "unknown") if secondary else "none")
        + ") fee")
    # Route-specific sanity (schema v2). The monitor alone cannot
    # same-block-verify (DexScreener prints, no pinned block), so
    # atomic disagreement lands flagged/requires-verification here;
    # paper/shadow upgrade it when exact pinned-block state exists.
    if watch_only or dex_dex_only:
        _obs = {"status": "observation_only",
                "reason": "observation only — never simulated",
                "same_block_verified": False,
                "requires_same_block_verification": False,
                "fee_band": dex_dex_band,
                "excess_gap_bps": dex_dex_band["excess_gap_bps"]}
        sanity_by_route = {"atomic": dict(_obs), "cex-dex": dict(_obs)}
    else:
        _a_status, _a_reason, _a_det = validate_spread_route(
            "atomic", dex_price, dex_price_2, cex_mid, cex_spread,
            fetch_span_s, liq,
            secondary_liquidity_usd=(secondary["liquidity_usd"]
                                     if secondary else None),
            same_block_verified=False, dex_dex_gap_bps=dex_dex_spread,
            fee_a_bps=primary["fee_bps"],
            fee_b_bps=secondary["fee_bps"] if secondary else None)
        _c_status, _c_reason, _c_det = validate_spread_route(
            "cex-dex", dex_price, dex_price_2, cex_mid, cex_spread,
            fetch_span_s, liq, fee_a_bps=primary["fee_bps"],
            fee_b_bps=None)
        sanity_by_route = {
            "atomic": {"status": _a_status, "reason": _a_reason, **_a_det},
            "cex-dex": {"status": _c_status, "reason": _c_reason, **_c_det},
        }
    if watch_only or dex_dex_only:
        # No CEX-DEX sanity check applies: the spread is the
        # observation, not a claim to validate against a CEX median.
        # Only data completeness is checked.
        if dex_price is None or (secondary is not None
                                 and secondary["price"] is None):
            sanity_status, sanity_reason = (
                "rejected", "missing DEX price (observation only)")
        else:
            sanity_status, sanity_reason = (
                "ok", "observation only — no CEX-DEX sanity check applies")
        tradable = False
    else:
        # Legacy sanity_status/reason stay the CEX-DEX verdict
        # (backward compatible); tradable means at least one route
        # is not rejected — atomic disagreement alone no longer
        # rejects the asset (it flags for same-block verification).
        sanity_status, sanity_reason = validate_spread(
            dex_price, dex_price_2, cex_mid, cex_spread, fetch_span_s, liq)
        tradable = (sanity_by_route["atomic"]["status"] != "rejected"
                    or sanity_status != "rejected")

    # Verdict in risk_assessment.py language. Observing proceeds; a flagged
    # spread only ever means "a human should look at whether this is real"
    # — it is never a green light to trade, and trading is out of scope.
    if watch_only:
        verdict = "proceed"
        verdict_note = ("Watch-only: DEX observation, no CEX reference, "
                        "no simulation. No action.")
        if dex_dex_spread is not None and abs(dex_dex_spread) >= threshold:
            verdict_note += (f" Aero-vs-Uniswap disagreement "
                             f"{dex_dex_spread} bps — look, do not trade.")
    elif dex_dex_only:
        verdict = "proceed"
        verdict_note = ("DEX-DEX cross leg, observation only — no CEX leg, "
                        "no simulation.")
        if dex_dex_spread is not None:
            verdict_note += f" Cross-venue spread {dex_dex_spread} bps."
    elif dex_spread is None:
        verdict = "require human review"
        verdict_note = "No DEX-vs-CEX spread could be computed (feed missing)."
    elif sanity_status == "rejected":
        verdict = "require human review"
        verdict_note = f"Sanity check rejected: {sanity_reason}. Observation only — do not trade."
    elif flagged:
        verdict = "require human review"
        verdict_note = (f"Spread {dex_spread} bps exceeds the {threshold} bps "
                        "threshold. Observation only — verify the quote, fees, "
                        "slippage and liquidity before even thinking about it.")
    else:
        verdict = "proceed"
        verdict_note = "Observation only; spread within threshold. No action."
    if sanity_status == "flagged" and verdict == "proceed":
        verdict = "require human review"
        verdict_note = f"Sanity check flagged: {sanity_reason}. Observation only."

    return {
        "asset": asset["asset"],
        "quote": asset["quote"],
        "threshold_bps": threshold,
        "watch_only": watch_only,
        "dex_dex_only": dex_dex_only,
        "cex_median_usd": cex_mid,
        "cex_feeds_reporting": len(cex_prices),
        "cex_feeds_total": len(asset.get("cex") or []),
        "cex_max_min_spread_bps": cex_spread,
        "schema_version": SCHEMA_VERSION,
        "dex_id": primary["dex_id"],
        "dex_pair_address": primary["pair_address"],
        "dex_secondary_pair_address": (secondary["pair_address"]
                                       if secondary else None),
        "dex_price_usd": dex_price,
        "dex_price_2_usd": dex_price_2,
        "dex_id_2": dex_id_2,
        "dex_price_2_source": dex_price_2_source,
        "dex_liquidity_usd": liq,
        "dex_fee_bps": primary["fee_bps"],
        "dex_fee_source": primary["fee_source"],
        "dex_secondary_quote": sec_quote,
        "dex_secondary_price_usd": (secondary["price"] if secondary else None),
        "dex_secondary_liquidity_usd": (secondary["liquidity_usd"] if secondary else None),
        "dex_secondary_dex_id": (secondary["dex_id"] if secondary else None),
        "dex_secondary_status": (secondary["status"] if secondary else None),
        "dex_secondary_fee_bps": (secondary["fee_bps"] if secondary else None),
        "dex_secondary_fee_source": (secondary["fee_source"] if secondary else None),
        "dex_dex_spread_bps": dex_dex_spread,
        "dex_dex_fee_band": dex_dex_band,
        "dex_dex_excess_gap_bps": dex_dex_band["excess_gap_bps"],
        "sanity_by_route": sanity_by_route,
        "dex_vs_cex_spread_bps": dex_spread,
        "flagged_above_threshold": flagged,
        "sanity_status": sanity_status,
        "sanity_reason": sanity_reason,
        "fetch_span_s": fetch_span_s,
        "tradable": tradable,
        "verdict": verdict,
        "verdict_note": verdict_note,
        "feeds": feeds,
    }


def run_check(threshold_bps=None):
    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    results = [check_asset(a, threshold_bps) for a in WATCHLIST]
    flagged = [r["asset"] for r in results if r["flagged_above_threshold"]]
    failed_feeds = [f"{r['asset']}/{name}"
                    for r in results for name, f in r["feeds"].items()
                    if f["status"] != "ok"]
    report = {
        "schema_version": SCHEMA_VERSION,
        "schema_note": ("v2 additive: per-asset dex_dex_fee_band / "
                        "dex_dex_excess_gap_bps / sanity_by_route; "
                        "sanity_status remains the CEX-DEX verdict. "
                        "v1 reports lack these fields — read with .get()."),
        "run_id": f"spread-{stamp}",
        "generated_at_utc": now.isoformat(),
        "module": "spread_monitor.py",
        "cost": "$0 (public feeds only, no keys)",
        "threshold_bps_default": DEFAULT_THRESHOLD_BPS,
        "assets": results,
        "flagged_assets": flagged,
        "failed_feeds": failed_feeds,
        "disclaimer": ("Spreads here are observations, not profit. Fees, "
                       "slippage, gas and execution risk are not modelled. "
                       "Nothing in this report is a recommendation to trade."),
        # Risk note, in risk_assessment.py terms, for the act of observing:
        "risk_note": {
            "action": "Observe CEX-DEX spreads via public feeds (read-only)",
            "scores": {"spend": 0.0, "pact": 0.0, "operational": 0.1,
                       "trust": 0.0, "learning": 0.1},
            "composite": 0.02,
            "verdict": "proceed",
            "reasoning": ("Read-only public requests: no spend, no keys, no "
                          "orders, no wallet. Any action beyond observing "
                          "(trading a spread) is out of scope and would be "
                          "a block, not a proceed."),
        },
    }
    os.makedirs(REPORT_DIR, exist_ok=True)
    json_path = os.path.join(REPORT_DIR, f"{stamp}.json")
    md_path = os.path.join(REPORT_DIR, f"{stamp}.md")
    with open(json_path, "w") as f:
        json.dump(report, f, indent=2)
    with open(md_path, "w") as f:
        f.write(markdown_summary(report))
    return report, json_path, md_path


def markdown_summary(report):
    lines = [
        f"# CEX-DEX spread check — {report['generated_at_utc']}",
        "",
        f"Run: `{report['run_id']}` — cost $0, public feeds only, no keys.",
        "",
        "| Asset | CEX median | DEX (Base) | Spread vs CEX | Threshold | Flagged |",
        "|---|---|---|---|---|---|",
    ]
    for r in report["assets"]:
        lines.append(
            f"| {r['asset']} | "
            f"{r['cex_median_usd'] if r['cex_median_usd'] is not None else '—'} | "
            f"{r['dex_price_usd'] if r['dex_price_usd'] is not None else '—'} | "
            f"{r['dex_vs_cex_spread_bps'] if r['dex_vs_cex_spread_bps'] is not None else '—'} bps | "
            f"{r['threshold_bps']} bps | {'YES' if r['flagged_above_threshold'] else 'no'} |"
        )
    lines += [
        "",
        f"Flagged assets: {', '.join(report['flagged_assets']) or 'none'}.",
        f"Failed feeds: {', '.join(report['failed_feeds']) or 'none'}.",
        "",
        "## DEX-DEX cross / watch-only (no CEX leg, no simulation)",
        "",
        "| Asset | Primary DEX | Secondary DEX | Cross-venue spread | Fees (primary / secondary) | Excess gap | Liquidity (primary / secondary) |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in report["assets"]:
        if not (r.get("watch_only") or r.get("dex_dex_only")):
            continue
        lines.append(
            f"| {r['asset']} | "
            f"{r['dex_price_usd'] if r['dex_price_usd'] is not None else '—'} | "
            f"{r['dex_secondary_price_usd'] if r['dex_secondary_price_usd'] is not None else '—'} | "
            f"{r['dex_dex_spread_bps'] if r['dex_dex_spread_bps'] is not None else '—'} bps | "
            f"{r.get('dex_fee_bps') if r.get('dex_fee_bps') is not None else 'unknown (dynamic)'} / "
            f"{r.get('dex_secondary_fee_bps') if r.get('dex_secondary_fee_bps') is not None else 'unknown (dynamic)'} bps | "
            f"{r.get('dex_dex_excess_gap_bps') if r.get('dex_dex_excess_gap_bps') is not None else 'unknown'} bps | "
            f"{r['dex_liquidity_usd'] if r['dex_liquidity_usd'] is not None else '—'} / "
            f"{r['dex_secondary_liquidity_usd'] if r['dex_secondary_liquidity_usd'] is not None else '—'} |"
        )
    lines += [
        "",
        "## Two-venue confirmation (CEX-DEX assets)",
        "",
        "| Asset | Primary DEX | Second venue | 2nd price | Agreement | Fee (primary / second) | Excess gap | Atomic sanity |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in report["assets"]:
        if r.get("watch_only") or r.get("dex_dex_only"):
            continue
        lines.append(
            f"| {r['asset']} | {r['dex_price_usd']} | "
            f"{r.get('dex_price_2_source', '—')} | "
            f"{r['dex_price_2_usd'] if r['dex_price_2_usd'] is not None else '—'} | "
            f"{r['dex_dex_spread_bps'] if r['dex_dex_spread_bps'] is not None else '—'} bps | "
            f"{r.get('dex_fee_bps') if r.get('dex_fee_bps') is not None else 'unknown (dynamic)'} / "
            f"{r.get('dex_secondary_fee_bps') if r.get('dex_secondary_fee_bps') is not None else 'unknown (dynamic)'} bps | "
            f"{r.get('dex_dex_excess_gap_bps') if r.get('dex_dex_excess_gap_bps') is not None else 'unknown'} bps | "
            f"{(r.get('sanity_by_route') or {}).get('atomic', {}).get('status', '—')} |"
        )
    lines += [
        "",
        "## Verdicts",
        "",
    ]
    for r in report["assets"]:
        lines.append(f"- **{r['asset']}**: {r['verdict']} — {r['verdict_note']}")
    lines += [
        "",
        "> Spreads here are observations, not profit. Fees, slippage, gas and "
        "execution risk are not modelled. Nothing in this report is a "
        "recommendation to trade.",
        "",
    ]
    return "\n".join(lines)


def print_watchlist():
    print("Watchlist (public feeds only, no keys; default threshold "
          f"{DEFAULT_THRESHOLD_BPS} bps):")
    print("Venues: dexId aero or uniswap only (legacy aerodrome dropped, "
          "PancakeSwap held).")
    for a in WATCHLIST:
        flags = []
        if a.get("watch_only"):
            flags.append("WATCH-ONLY")
        if a.get("dex_dex_only"):
            flags.append("DEX-DEX ONLY")
        print(f"\n{a['asset']}/{a['quote']} — threshold {a['threshold_bps']} bps"
              + (f" [{', '.join(flags)}]" if flags else ""))
        for spec in a.get("cex") or []:
            print(f"  CEX  {spec['feed']:12} {spec['url']}")
        if not a.get("cex"):
            print("  CEX  (none — no CEX leg)")
        d = a["dex"]
        print(f"  DEX  {d['feed']:12} DexScreener token {d['token']} "
              f"(quote {d['quote_symbol']}, Base, dexId {d.get('dex_id', '?')}"
              f"{', pair ' + d['pair_address'] if d.get('pair_address') else ''})")
        print(f"       note: {d['note']}")
        if a.get("dex_secondary"):
            s = a["dex_secondary"]
            print(f"  DEX2 {s['feed']:12} DexScreener token {s['token']} "
                  f"(quote {s['quote_symbol']}, Base, dexId {s.get('dex_id', '?')}"
                  f"{', pair ' + s['pair_address'] if s.get('pair_address') else ''})")
            print(f"       note: {s['note']}")


def main(argv):
    if len(argv) < 2:
        print("usage: spread_monitor.py check [--threshold BPS] | watchlist",
              file=sys.stderr)
        sys.exit(2)
    cmd = argv[1]
    if cmd == "watchlist":
        print_watchlist()
    elif cmd == "check":
        threshold = None
        if "--threshold" in argv:
            try:
                threshold = float(argv[argv.index("--threshold") + 1])
            except (ValueError, IndexError):
                print("--threshold needs a number (basis points)", file=sys.stderr)
                sys.exit(2)
        report, json_path, md_path = run_check(threshold)
        for r in report["assets"]:
            if r.get("watch_only") or r.get("dex_dex_only"):
                print(f"{r['asset']}: DEX ${r['dex_price_usd']} | "
                      f"2nd DEX ${r['dex_secondary_price_usd']} | "
                      f"cross-venue spread {r['dex_dex_spread_bps']} bps | "
                      f"{r['verdict']} (observation only)")
            else:
                print(f"{r['asset']}: CEX median ${r['cex_median_usd']} | "
                      f"DEX ${r['dex_price_usd']} | 2nd DEX "
                      f"${r['dex_price_2_usd']} ({r.get('dex_price_2_source')}) | "
                      f"spread {r['dex_vs_cex_spread_bps']} bps | {r['verdict']}")
        if report["failed_feeds"]:
            print("failed feeds:", ", ".join(report["failed_feeds"]))
        print(f"report: {json_path}")
        print(f"summary: {md_path}")
    else:
        print(f"unknown command: {cmd}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main(sys.argv)
