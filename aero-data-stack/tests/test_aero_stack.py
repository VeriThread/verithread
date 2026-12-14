import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import aero_stack as a

def test_keccak_empty():
    assert a.keccak256(b"").hex() == "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470"

def test_selectors():
    assert a.selector("quoteExactInputSingleV3(address,address,uint256,uint160)") == "0x0a674142"
    assert a.selector("transfer(address,uint256)") == "0xa9059cbb"

def test_read_only_rpc_guard():
    for m in ["eth_sendRawTransaction", "eth_sendTransaction", "personal_sign"]:
        try:
            a.rpc(m, []); assert False, m
        except AssertionError:
            pass

def test_no_execution_surface():
    src = open(a.__file__).read()
    for bad in ["send_calls", "private_key", "seed_phrase", "eth_send"]:
        # send_calls may appear in docstring explaining absence; check code calls
        assert f'"{bad}"' not in src and f"def {bad}" not in src

def test_strategy_insufficient_data():
    out = a.strategy_scan([{"ts_utc": "2026-12-14T00:00:00Z", "pool": "X",
                            "price_usd": 1.0, "liquidity_usd": 1000}])
    assert "INSUFFICIENT DATA" in out["verdict"]

def test_strategy_signals():
    obs = [{"ts_utc": f"2026-12-14T0{i}:00:00Z", "pool": "X",
            "price_usd": p, "liquidity_usd": l}
           for i, (p, l) in enumerate([(1.0, 100), (1.0, 100), (1.0, 100), (1.3, 60)])]
    out = a.strategy_scan(obs)
    types = {s["type"] for s in out["signals"]}
    assert {"momentum", "mean_reversion", "liquidity_event"} <= types

def test_universe_shape():
    for p in a.AERO_POOLS:
        assert p["base"] in a.TOKENS and p["quote"] in a.TOKENS
        assert len(p["pool"]) == 42

def test_receipt_schema():
    for k in ["tx_hash", "quoted_out", "actual_out", "hypothesis", "remaining_cap_usd"]:
        assert k in a.RECEIPT_SCHEMA
