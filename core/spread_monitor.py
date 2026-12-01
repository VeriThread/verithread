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
import urllib.request
import urllib.error
from datetime import datetime, timezone

REPORT_DIR = os.path.expanduser("~/workspace/verithread-core/spread-monitor/reports")
DEFAULT_THRESHOLD_BPS = 50.0
TIMEOUT = 15
USER_AGENT = "Verithread-spread-monitor/1.0 (observation only, no key)"

# Watchlist: each asset has CEX feeds (name, url, price extractor) and one
# DEX leg (DexScreener token address on Base + the quote symbol to match).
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
            "token": "0x4200000000000000000000000000000000000006",  # WETH on Base
            "quote_symbol": "USDC",
            "note": "WETH/USDC, top pair by USD liquidity on Base",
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
            "token": "0x0555E30da8f98308EdB960aa94C0Db47230d2B9c",  # WBTC on Base
            "quote_symbol": "USDC",
            "note": "WBTC/USDC (wrapped BTC, thin liquidity — spread is noisy)",
        },
    },
]


def fetch_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return json.load(resp)


def fetch_cex(spec):
    """Fetch one CEX feed. Returns (price or None, status string)."""
    try:
        data = fetch_json(spec["url"])
        price = spec["extract"](data)
        if not price or price <= 0:
            return None, "failed: non-positive price in response"
        return price, "ok"
    except urllib.error.HTTPError as e:
        return None, f"failed: HTTP {e.code}"
    except Exception as e:
        return None, f"failed: {type(e).__name__}: {e}"[:200]


def fetch_dex(spec):
    """Fetch the top-liquidity Base pair for a token from DexScreener.

    Returns (price, liquidity_usd, dex_id, pair_address, status)."""
    url = f"https://api.dexscreener.com/latest/dex/tokens/{spec['token']}"
    try:
        data = fetch_json(url)
        pairs = [p for p in (data.get("pairs") or [])
                 if p.get("chainId") == "base"
                 and p.get("quoteToken", {}).get("symbol") == spec["quote_symbol"]]
        if not pairs:
            return None, None, None, None, "failed: no Base pair for quote"
        pairs.sort(key=lambda p: (p.get("liquidity") or {}).get("usd", 0),
                   reverse=True)
        top = pairs[0]
        price = float(top["priceUsd"])
        liq = (top.get("liquidity") or {}).get("usd")
        return price, liq, top.get("dexId"), top.get("pairAddress"), "ok"
    except urllib.error.HTTPError as e:
        return None, None, None, None, f"failed: HTTP {e.code}"
    except Exception as e:
        return None, None, None, None, f"failed: {type(e).__name__}: {e}"[:200]


def spread_bps(price_a, price_b):
    """Signed spread of A vs B in basis points, vs B as the reference."""
    if not price_b:
        return None
    return round((price_a - price_b) / price_b * 10000, 2)


def check_asset(asset, threshold_bps=None):
    threshold = threshold_bps if threshold_bps is not None else asset["threshold_bps"]
    feeds = {}
    cex_prices = []
    for spec in asset["cex"]:
        price, status = fetch_cex(spec)
        feeds[spec["feed"]] = {"price": price, "status": status,
                               "kind": "cex", "url": spec["url"]}
        if price is not None:
            cex_prices.append(price)
    dex_price, liq, dex_id, pair_addr, dex_status = fetch_dex(asset["dex"])
    feeds[asset["dex"]["feed"]] = {
        "price": dex_price, "status": dex_status, "kind": "dex",
        "dex_id": dex_id, "pair_address": pair_addr,
        "liquidity_usd": liq, "note": asset["dex"]["note"],
        "url": f"https://api.dexscreener.com/latest/dex/tokens/{asset['dex']['token']}",
    }

    cex_mid = round(statistics.median(cex_prices), 2) if cex_prices else None
    cex_spread = None
    if len(cex_prices) >= 2:
        cex_spread = spread_bps(max(cex_prices), min(cex_prices))
    dex_spread = (spread_bps(dex_price, cex_mid)
                  if dex_price is not None and cex_mid else None)
    flagged = dex_spread is not None and abs(dex_spread) >= threshold

    # Verdict in risk_assessment.py language. Observing proceeds; a flagged
    # spread only ever means "a human should look at whether this is real"
    # — it is never a green light to trade, and trading is out of scope.
    if dex_spread is None:
        verdict = "require human review"
        verdict_note = "No DEX-vs-CEX spread could be computed (feed missing)."
    elif flagged:
        verdict = "require human review"
        verdict_note = (f"Spread {dex_spread} bps exceeds the {threshold} bps "
                        "threshold. Observation only — verify the quote, fees, "
                        "slippage and liquidity before even thinking about it.")
    else:
        verdict = "proceed"
        verdict_note = "Observation only; spread within threshold. No action."

    return {
        "asset": asset["asset"],
        "quote": asset["quote"],
        "threshold_bps": threshold,
        "cex_median_usd": cex_mid,
        "cex_feeds_reporting": len(cex_prices),
        "cex_feeds_total": len(asset["cex"]),
        "cex_max_min_spread_bps": cex_spread,
        "dex_price_usd": dex_price,
        "dex_liquidity_usd": liq,
        "dex_vs_cex_spread_bps": dex_spread,
        "flagged_above_threshold": flagged,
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
    for a in WATCHLIST:
        print(f"\n{a['asset']}/{a['quote']} — threshold {a['threshold_bps']} bps")
        for spec in a["cex"]:
            print(f"  CEX  {spec['feed']:12} {spec['url']}")
        d = a["dex"]
        print(f"  DEX  {d['feed']:12} DexScreener token {d['token']} "
              f"(quote {d['quote_symbol']}, Base)")
        print(f"       note: {d['note']}")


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
            print(f"{r['asset']}: CEX median ${r['cex_median_usd']} | "
                  f"DEX ${r['dex_price_usd']} | spread "
                  f"{r['dex_vs_cex_spread_bps']} bps | {r['verdict']}")
        if report["failed_feeds"]:
            print("failed feeds:", ", ".join(report["failed_feeds"]))
        print(f"report: {json_path}")
        print(f"summary: {md_path}")
    else:
        print(f"unknown command: {cmd}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main(sys.argv)
