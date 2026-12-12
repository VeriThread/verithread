#!/usr/bin/env python3
"""Verithread WebSocket state feed — observation only, $0 infrastructure.

Paper-only, read-only, execution DISABLED. There is no execution code
in this module to enable: no orders, no wallet, no signing, no keys.

Why: Base Denim runs 200 ms blocks (~5 canonical heads/second).
1 s polling misses ~5 heads per poll. Polling is fine for slow paper
research; it is not credible competition. This module is the first
step toward an event-driven feed: subscribe to newHeads + Swap logs
on `latest` (never `pending`), keep in-memory pool state per pinned
pair, and MEASURE the observation lag (timestampMs) instead of
assuming the feed is fast.

Design note: ~/workspace/verithread-arb-stage1/ws-aero-quoter-design-2026-12-11.md

Stdlib only — no websocket-client / websockets library is installed
in this sandbox, so the WebSocket client below is a minimal RFC 6455
implementation over socket + ssl (handshake, masked text frames,
ping/pong, close). It is deliberately small and auditable.

Endpoints (hosts only, no keys in code — Taylor enters secrets):
- Primary: wss://mainnet.base.org — public, no key. Whether it
  actually serves WebSocket is UNVERIFIED; this sandbox's first
  test will tell us, and a failure is reported as BLOCKED, not
  papered over with polling. Polling is NOT WebSocket and is never
  presented as if it were.
- Sandbox egress: direct TCP is blocked here, so the client
  CONNECT-tunnels through the runtime's egress proxy (HTTPS_PROXY
  env, read at runtime, never logged or stored) to reach the
  endpoint. If the proxy refuses CONNECT, that is reported too.
- Failover WSS hosts (Chainstack / Alchemy / dRPC) need a keyed URL
  from Taylor (env vars below, NOT filled in here). Until one is
  configured, failover is "not configured", not "failed".

Lag measurement:
- Each new head carries a block timestamp (seconds; Denim headers
  may also carry `timestampMs` — used when present). Lag per head =
  local receive time (time.monotonic / time.time) minus the block
  timestamp, in ms. p50/p99 are reported per observe run.
- Each Swap log updates the pool's sqrtPriceX96 / tick / liquidity
  and its block number; quote age = now minus last update.
- A quote older than the lag budget (default 1000 ms) is STALE:
  `stale_quote_check()` rejects it the same way validate_spread()
  rejects an unconfirmed spread — record it, do not simulate it.
- `timestampMs` is for measurement only, never for contract logic.

Resilience (Gemini): reconnect with backoff, resubscribe on drop,
count reconnects; reorg handling is re-fetching state for reorged
blocks (a second endpoint cross-check is a later step, not here).

Gate: no execution decision may read from this feed until the lag
log shows p99 within budget for a full paper session.

CLI:
    python3 ws_state.py observe [--seconds N] [--wss URL]
        [--lag-budget-ms MS] [--pools ADDR,ADDR,...]
    python3 ws_state.py staleness
        Polling-derived staleness estimate from a live spread_monitor
        run (labelled as polling-derived, NOT WebSocket data).
    python3 ws_state.py pools
        Print the pinned pools this feed would subscribe to.
"""
import base64
import json
import os
import socket
import ssl
import struct
import sys
import time
import urllib.request
import urllib.error
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import spread_monitor

# ---------------------------------------------------------------------------
# Paper-only switch. Flipping this does NOT enable live execution:
# there is no execution code in this module to enable.
PAPER_ONLY = True

# Swap event topic0, computed with the same Keccak-256 as
# paper_arbitrage.py from "Swap(address,address,int256,int256,
# uint160,uint128,int24)":
#   0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67
# Verified by computation Dec 11, 2026 (not copied from memory).
SWAP_TOPIC0 = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"

# Public WSS endpoint, no key. Whether mainnet.base.org serves
# WebSocket at all is UNVERIFIED — observe() reports BLOCKED honestly
# if the handshake fails.
DEFAULT_WSS_URL = "wss://mainnet.base.org"
# Failover WSS: hosts only. A keyed URL must come from Taylor via
# these env vars; they are NOT set here, and no keyed URL is written
# anywhere in this file.
WSS_FAILOVER = [
    {"host": "base-mainnet.core.chainstack.com",
     "env": "VERITHREAD_CHAINSTACK_WSS_URL", "configured": False},
    {"host": "base-mainnet.g.alchemy.com",
     "env": "VERITHREAD_ALCHEMY_WSS_URL", "configured": False},
    {"host": "lb.drpc.live",
     "env": "VERITHREAD_DRPC_WSS_URL", "configured": False},
]
LAG_BUDGET_MS = 1000.0       # stale-quote budget (design note start: 1 s)
RECONNECT_BACKOFF_S = [1.0, 2.0, 4.0, 8.0, 16.0, 30.0]
USER_AGENT = "Verithread-ws-state/1.0 (observation only, no key)"


def pinned_pools():
    """Pinned pool addresses this feed subscribes to, from the
    spread_monitor WATCHLIST (the pairs/pools registry)."""
    pools = []
    for asset in spread_monitor.WATCHLIST:
        for leg in (asset.get("dex"), asset.get("dex_secondary")):
            if leg and leg.get("pair_address"):
                pools.append({
                    "asset": asset["asset"],
                    "leg": leg.get("feed", ""),
                    "dex_id": leg.get("dex_id", ""),
                    "pair_address": leg["pair_address"],
                    "quote_symbol": leg.get("quote_symbol", ""),
                })
    return pools


# ---------------------------------------------------------------------------
# Minimal RFC 6455 WebSocket client (stdlib only)
# ---------------------------------------------------------------------------
class WebSocketError(RuntimeError):
    pass


class MinimalWebSocket:
    """A small WebSocket client: handshake, masked text frames,
    ping/pong, close. Text messages only (JSON-RPC). No extensions,
    no fragmentation support beyond single-frame messages (a
    fragmented message raises instead of being silently misread)."""

    def __init__(self, url, timeout=15.0):
        self.url = url
        self.timeout = timeout
        self.sock = None
        self._buf = b""

    def _connect_via_proxy(self, host, port, proxy_url):
        """CONNECT through the sandbox egress proxy (HTTPS_PROXY env).

        The proxy URL (including any auth) is read from the environment
        at runtime only, used in memory, and NEVER logged or written
        anywhere — it is the runtime's own egress credential, not a
        user secret, and this code treats it as such. Direct TCP is
        blocked in this sandbox, so without this tunnel no WebSocket
        can be attempted at all; with it, the handshake reaches the
        real endpoint and its answer is the endpoint's own."""
        from urllib.parse import urlparse
        px = urlparse(proxy_url)
        if not px.hostname or not px.port:
            raise WebSocketError("proxy URL has no host/port")
        s = socket.create_connection((px.hostname, px.port),
                                     timeout=self.timeout)
        req = (f"CONNECT {host}:{port} HTTP/1.1\r\n"
               f"Host: {host}:{port}\r\n")
        if px.username:
            auth = base64.b64encode(
                f"{px.username}:{px.password or ''}".encode()).decode()
            req += f"Proxy-Authorization: Basic {auth}\r\n"
        req += "\r\n"
        s.sendall(req.encode())
        resp = b""
        while b"\r\n\r\n" not in resp:
            chunk = s.recv(4096)
            if not chunk:
                s.close()
                raise WebSocketError("proxy CONNECT: connection closed")
            resp += chunk
            if len(resp) > 65536:
                s.close()
                raise WebSocketError("proxy CONNECT: response too large")
        status = resp.split(b"\r\n", 1)[0].decode(errors="replace")
        if "200" not in status:
            s.close()
            raise WebSocketError(f"proxy CONNECT rejected: {status}")
        return s

    def connect(self):
        if not self.url.startswith("wss://"):
            raise WebSocketError(f"only wss:// URLs supported, got {self.url!r}")
        rest = self.url[len("wss://"):]
        host_port, _, path = rest.partition("/")
        path = "/" + path if path else "/"
        host, _, port = host_port.partition(":")
        port = int(port) if port else 443
        key = base64.b64encode(os.urandom(16)).decode()
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host_port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            f"User-Agent: {USER_AGENT}\r\n"
            "\r\n"
        )
        try:
            proxy_url = (os.environ.get("HTTPS_PROXY")
                         or os.environ.get("https_proxy"))
            if proxy_url:
                raw = self._connect_via_proxy(host, port, proxy_url)
            else:
                raw = socket.create_connection((host, port),
                                               timeout=self.timeout)
            ctx = ssl.create_default_context()
            self.sock = ctx.wrap_socket(raw, server_hostname=host)
            self.sock.settimeout(self.timeout)
            self.sock.sendall(req.encode())
            resp = b""
            while b"\r\n\r\n" not in resp:
                chunk = self.sock.recv(4096)
                if not chunk:
                    raise WebSocketError("handshake: connection closed")
                resp += chunk
                if len(resp) > 65536:
                    raise WebSocketError("handshake: response too large")
        except WebSocketError:
            raise
        except Exception as e:
            raise WebSocketError(f"handshake failed: {type(e).__name__}: {e}")
        head = resp.split(b"\r\n", 1)[0].decode(errors="replace")
        if "101" not in head:
            raise WebSocketError(f"handshake rejected: {head} "
                                 f"(body: {resp[:200]!r})")
        return True

    def _recv_exact(self, n):
        while len(self._buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise WebSocketError("connection closed by peer")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def send_text(self, text):
        payload = text.encode()
        mask = os.urandom(4)
        header = bytearray([0x81])
        n = len(payload)
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", n)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", n)
        header += mask
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def recv_text(self):
        """Receive one text message. Returns (text, None) or
        (None, 'close') on a close frame. Answers pings with pongs."""
        while True:
            b1, b2 = self._recv_exact(2)
            fin = bool(b1 & 0x80)
            opcode = b1 & 0x0F
            masked = bool(b2 & 0x80)
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack(">H", self._recv_exact(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", self._recv_exact(8))[0]
            mask = self._recv_exact(4) if masked else None
            payload = self._recv_exact(length)
            if mask:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if not fin:
                raise WebSocketError("fragmented frames not supported")
            if opcode == 0x9:  # ping -> pong
                self._send_frame(0xA, payload)
                continue
            if opcode == 0x8:  # close
                return None, "close"
            if opcode == 0x1:  # text
                return payload.decode(errors="replace"), None
            # binary / continuation / other: ignore and keep reading
            continue

    def _send_frame(self, opcode, payload):
        mask = os.urandom(4)
        header = bytearray([0x80 | opcode])
        n = len(payload)
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", n)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", n)
        header += mask
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def close(self):
        try:
            if self.sock is not None:
                self._send_frame(0x8, b"")
                self.sock.close()
        except Exception:
            pass
        self.sock = None


# ---------------------------------------------------------------------------
# Pool state + lag measurement
# ---------------------------------------------------------------------------
class PoolStateTracker:
    """In-memory pool state per pinned pair, updated on Swap logs and
    new heads. `latest` state only — never `pending`."""

    def __init__(self, pools):
        self.pools = {p["pair_address"].lower(): dict(p) for p in pools}
        self.state = {}
        for addr, p in self.pools.items():
            self.state[addr] = {
                "asset": p["asset"], "dex_id": p["dex_id"],
                "pair_address": p["pair_address"],
                "sqrt_price_x96": None, "tick": None, "liquidity": None,
                "block_number": None, "block_timestamp_ms": None,
                "updated_at_mono": None, "updated_at_utc": None,
                "updates": 0,
            }
        self.heads = []          # (block_number, timestamp_ms, recv_mono)
        self.head_lags_ms = []   # recv_time_ms - block_timestamp_ms
        self.head_intervals_ms = []
        self._last_head_mono = None
        self.reconnects = 0
        self.logs_seen = 0
        self.unknown_logs = 0

    def on_new_head(self, header):
        """Record a newHeads header. Returns the head record."""
        recv_mono = time.monotonic()
        recv_ms = time.time() * 1000.0
        try:
            block_number = int(header.get("number", "0x0"), 16)
        except (TypeError, ValueError):
            block_number = None
        # Denim headers may carry timestampMs; standard headers carry
        # `timestamp` in seconds. Prefer timestampMs when present.
        if header.get("timestampMs") is not None:
            ts_ms = int(header["timestampMs"], 16) \
                if isinstance(header["timestampMs"], str) else int(header["timestampMs"])
        else:
            ts_ms = int(header.get("timestamp", "0x0"), 16) * 1000
        lag_ms = recv_ms - ts_ms
        self.heads.append((block_number, ts_ms, recv_mono))
        self.head_lags_ms.append(lag_ms)
        if self._last_head_mono is not None:
            self.head_intervals_ms.append((recv_mono - self._last_head_mono) * 1000.0)
        self._last_head_mono = recv_mono
        return {"block_number": block_number, "timestamp_ms": ts_ms,
                "lag_ms": round(lag_ms, 1)}

    def on_swap_log(self, log):
        """Decode a Swap log and update the pool's state. Returns the
        updated pool record, or None if the log is not for a pinned
        pool. Log data layout (V3 Swap): amount0, amount1 (int256),
        sqrtPriceX96 (uint160), liquidity (uint128), tick (int24)."""
        addr = (log.get("address") or "").lower()
        if addr not in self.state:
            self.unknown_logs += 1
            return None
        data = (log.get("data") or "")[2:] if log.get("data", "").startswith("0x") else (log.get("data") or "")
        try:
            raw = bytes.fromhex(data)
            if len(raw) < 160:
                return None
            sqrt_price_x96 = int.from_bytes(raw[64:96], "big")
            liquidity = int.from_bytes(raw[96:128], "big")
            tick = int.from_bytes(raw[128:160], "big", signed=True)
        except (ValueError, IndexError):
            return None
        try:
            block_number = int(log.get("blockNumber", "0x0"), 16)
        except (TypeError, ValueError):
            block_number = None
        st = self.state[addr]
        st.update({"sqrt_price_x96": sqrt_price_x96, "tick": tick,
                   "liquidity": liquidity, "block_number": block_number,
                   "updated_at_mono": time.monotonic(),
                   "updated_at_utc": datetime.now(timezone.utc).isoformat(),
                   "updates": st["updates"] + 1})
        # A log's block timestamp is the head's; keep the head's
        # timestamp when we have it, else leave it unset.
        for bn, ts_ms, _ in reversed(self.heads):
            if bn == block_number:
                st["block_timestamp_ms"] = ts_ms
                break
        self.logs_seen += 1
        return st

    def quote_age_ms(self, pair_address):
        """Age of the pool's last state update in ms, or None if the
        pool has never been updated by a log."""
        st = self.state.get((pair_address or "").lower())
        if st is None or st["updated_at_mono"] is None:
            return None
        return (time.monotonic() - st["updated_at_mono"]) * 1000.0

    def stale_quote_check(self, pair_address, lag_budget_ms=LAG_BUDGET_MS):
        """True if the quote is stale (older than the lag budget) or
        has never been seen. A stale quote is rejected, not simulated."""
        age = self.quote_age_ms(pair_address)
        if age is None:
            return True, "no Swap log seen for this pool yet"
        if age > lag_budget_ms:
            return True, f"quote age {age:.0f} ms > {lag_budget_ms:.0f} ms budget"
        return False, f"quote age {age:.0f} ms within {lag_budget_ms:.0f} ms budget"

    @staticmethod
    def _percentile(values, pct):
        if not values:
            return None
        s = sorted(values)
        k = (len(s) - 1) * pct / 100.0
        f, c = int(k), min(int(k) + 1, len(s) - 1)
        return round(s[f] + (s[c] - s[f]) * (k - f), 1)

    def lag_summary(self):
        return {
            "heads_seen": len(self.heads),
            "logs_seen": self.logs_seen,
            "unknown_logs": self.unknown_logs,
            "reconnects": self.reconnects,
            "head_lag_ms_p50": self._percentile(self.head_lags_ms, 50),
            "head_lag_ms_p99": self._percentile(self.head_lags_ms, 99),
            "head_lag_ms_max": round(max(self.head_lags_ms), 1) if self.head_lags_ms else None,
            "head_interval_ms_p50": self._percentile(self.head_intervals_ms, 50),
            "head_interval_ms_p99": self._percentile(self.head_intervals_ms, 99),
            "pools_tracked": len(self.state),
            "pools_updated": sum(1 for s in self.state.values() if s["updates"] > 0),
        }


def _rpc_subscribe(ws, method, params, req_id):
    ws.send_text(json.dumps({"jsonrpc": "2.0", "id": req_id,
                             "method": method, "params": params}))


def observe(seconds=30.0, wss_url=DEFAULT_WSS_URL, lag_budget_ms=LAG_BUDGET_MS,
            pools=None):
    """Observe newHeads + Swap logs for `seconds`, read-only.

    Returns a report dict. On connection failure the report has
    status "blocked" with the error — no fake heads, no fake lag.
    Reconnects with backoff and resubscribes; each reconnect is
    counted. Execution is disabled: this function only records."""
    if not PAPER_ONLY:
        raise RuntimeError("PAPER_ONLY is False — this module cannot run.")
    pools = pools if pools is not None else pinned_pools()
    tracker = PoolStateTracker(pools)
    started_mono = time.monotonic()
    started_utc = datetime.now(timezone.utc).isoformat()
    addresses = [p["pair_address"] for p in pools]
    errors = []
    connected_once = False
    backoff_idx = 0
    ws = None
    try:
        while time.monotonic() - started_mono < seconds:
            try:
                ws = MinimalWebSocket(wss_url, timeout=15.0)
                ws.connect()
                connected_once = True
                # eth_subscribe newHeads + logs for the pinned pools.
                _rpc_subscribe(ws, "eth_subscribe", ["newHeads"], 1)
                _rpc_subscribe(ws, "eth_subscribe",
                               ["logs", {"address": addresses,
                                         "topics": [SWAP_TOPIC0]}], 2)
                subs = {}
                deadline = started_mono + seconds
                while time.monotonic() < deadline:
                    remaining = deadline - time.monotonic()
                    ws.sock.settimeout(min(5.0, max(0.1, remaining)))
                    try:
                        text, closed = ws.recv_text()
                    except socket.timeout:
                        continue
                    if closed == "close" or text is None:
                        raise WebSocketError("server closed the subscription")
                    try:
                        msg = json.loads(text)
                    except ValueError:
                        continue
                    if "id" in msg and "result" in msg and isinstance(msg["result"], str):
                        subs[msg["id"]] = msg["result"]
                        continue
                    params = msg.get("params") or {}
                    sub = params.get("subscription")
                    result = params.get("result") or {}
                    if sub == subs.get(1) or (sub and result.get("number") is not None and "timestamp" in result):
                        tracker.on_new_head(result)
                    elif sub == subs.get(2) or (sub and result.get("topics")):
                        topics = result.get("topics") or []
                        if topics and topics[0].lower() == SWAP_TOPIC0.lower():
                            tracker.on_swap_log(result)
                break  # observation window finished cleanly
            except Exception as e:
                errors.append(f"{type(e).__name__}: {e}")
                tracker.reconnects += 1
                if ws is not None:
                    ws.close()
                    ws = None
                if time.monotonic() - started_mono >= seconds:
                    break
                wait = RECONNECT_BACKOFF_S[min(backoff_idx, len(RECONNECT_BACKOFF_S) - 1)]
                backoff_idx += 1
                time.sleep(min(wait, max(0.0, started_mono + seconds - time.monotonic())))
    finally:
        if ws is not None:
            ws.close()
    summary = tracker.lag_summary()
    status = "ok" if connected_once and not errors else (
        "blocked" if not connected_once else "degraded")
    report = {
        "module": "ws_state.py",
        "paper_only": True,
        "status": status,
        "wss_url_host": wss_url.split("://", 1)[-1].split("/", 1)[0],
        "started_at_utc": started_utc,
        "observed_seconds": round(time.monotonic() - started_mono, 1),
        "lag_budget_ms": lag_budget_ms,
        "lag": summary,
        "pools": [
            {"pair_address": s["pair_address"], "asset": s["asset"],
             "dex_id": s["dex_id"], "updates": s["updates"],
             "tick": s["tick"], "block_number": s["block_number"],
             "quote_age_ms": (round(tracker.quote_age_ms(s["pair_address"]), 1)
                              if tracker.quote_age_ms(s["pair_address"]) is not None else None)}
            for s in tracker.state.values()
        ],
        "errors": errors,
        "failover": [{"host": f["host"], "env": f["env"],
                      "configured": bool(os.environ.get(f["env"]))}
                     for f in WSS_FAILOVER],
        "note": ("Lag is receive-time minus block timestamp (seconds "
                 "granularity from standard headers; timestampMs used "
                 "when the header carries it). No execution decision "
                 "may read from this feed until p99 lag is within "
                 "budget for a full paper session."),
    }
    if status == "blocked":
        if any("405" in e for e in errors):
            report["blocked_reason"] = (
                "mainnet.base.org answers the WebSocket handshake with "
                "HTTP 405 Method Not Allowed: the public endpoint does "
                "not serve WebSocket (on /). The client itself works — "
                "the CONNECT tunnel + TLS + handshake reach the endpoint "
                "and the endpoint refuses. A keyed WSS URL from Taylor "
                "(Chainstack / Alchemy / dRPC, via the env vars above) "
                "is required for event-driven observation. This is a "
                "BLOCKER, not a pass. Polling (spread_monitor) remains "
                "the working observer; it is NOT WebSocket and is not "
                "presented as such.")
        else:
            report["blocked_reason"] = ("Could not establish a WebSocket "
                "subscription on the public endpoint. This is a BLOCKER for "
                "event-driven observation, not a pass. Polling (spread_monitor) "
                "remains the working observer; it is NOT WebSocket and is not "
                "presented as such.")
    return report


def measure_staleness(threshold_bps=50.0, lag_budget_ms=LAG_BUDGET_MS):
    """Polling-derived staleness estimate, honestly labelled.

    Runs a live spread_monitor check and, for each asset, converts
    the fetch span (seconds between first and last feed fetch) into
    missed Denim heads (span / 0.2 s) and asks whether the spread
    would already be older than the lag budget when the paper
    simulation runs. This is POLLING data, not WebSocket data — it
    measures how stale a polling-derived opportunity is, which is
    the thing the WS feed is meant to fix."""
    report, _, _ = spread_monitor.run_check(threshold_bps)
    rows = []
    for r in report["assets"]:
        span_s = r.get("fetch_span_s")
        heads_missed = round(span_s / 0.2, 1) if span_s is not None else None
        stale = (span_s is not None and span_s * 1000.0 > lag_budget_ms)
        rows.append({
            "asset": r["asset"],
            "spread_bps": r["dex_vs_cex_spread_bps"],
            "fetch_span_s": span_s,
            "heads_missed_at_0_2s": heads_missed,
            "stale_under_1s_budget": stale,
            "sanity_status": r.get("sanity_status"),
        })
    return {
        "module": "ws_state.py",
        "paper_only": True,
        "method": ("polling-derived staleness estimate from a live "
                   "spread_monitor run — NOT WebSocket data"),
        "lag_budget_ms": lag_budget_ms,
        "block_time_s": 0.2,
        "spread_report_id": report["run_id"],
        "assets": rows,
        "note": ("A polling run's fetch span is the floor of its "
                 "staleness: the quote was already span-seconds old "
                 "when the last feed arrived, before simulation even "
                 "starts. At 200 ms blocks, a 2 s span misses ~10 heads."),
    }


def main(argv):
    if len(argv) < 2:
        print("usage: ws_state.py observe [--seconds N] [--wss URL] "
              "[--lag-budget-ms MS] | staleness | pools", file=sys.stderr)
        sys.exit(2)
    cmd = argv[1]
    if cmd == "pools":
        for p in pinned_pools():
            print(f"{p['asset']:7} {p['dex_id']:8} {p['pair_address']} "
                  f"({p['quote_symbol']})")
        print(f"Swap topic0: {SWAP_TOPIC0}")
        print("Failover WSS (env placeholders, not configured):")
        for f in WSS_FAILOVER:
            print(f"  {f['host']} <- ${f['env']} "
                  f"({'configured' if os.environ.get(f['env']) else 'not configured'})")
    elif cmd == "staleness":
        rep = measure_staleness()
        print(json.dumps(rep, indent=2))
        for a in rep["assets"]:
            print(f"{a['asset']}: fetch span {a['fetch_span_s']} s, "
                  f"~{a['heads_missed_at_0_2s']} heads missed, "
                  f"stale under 1 s budget: {a['stale_under_1s_budget']}")
    elif cmd == "observe":
        seconds = 30.0
        wss_url = os.environ.get("VERITHREAD_WSS_URL", DEFAULT_WSS_URL)
        lag_budget_ms = LAG_BUDGET_MS
        if "--seconds" in argv:
            seconds = float(argv[argv.index("--seconds") + 1])
        if "--wss" in argv:
            wss_url = argv[argv.index("--wss") + 1]
        if "--lag-budget-ms" in argv:
            lag_budget_ms = float(argv[argv.index("--lag-budget-ms") + 1])
        rep = observe(seconds=seconds, wss_url=wss_url,
                      lag_budget_ms=lag_budget_ms)
        print(json.dumps(rep, indent=2))
        print(f"status: {rep['status']} | heads: {rep['lag']['heads_seen']} | "
              f"logs: {rep['lag']['logs_seen']} | "
              f"head lag p50/p99: {rep['lag']['head_lag_ms_p50']}/"
              f"{rep['lag']['head_lag_ms_p99']} ms | "
              f"reconnects: {rep['lag']['reconnects']}")
        if rep["errors"]:
            for e in rep["errors"]:
                print(f"  error: {e}")
    else:
        print(f"unknown command: {cmd}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main(sys.argv)
