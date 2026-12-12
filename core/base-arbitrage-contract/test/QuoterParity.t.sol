// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import "forge-std/Test.sol";

/// @title Quoter parity — M1 gate (skeleton, fork test)
/// @notice Proves the local V3 SwapMath matches the on-chain Quoter,
///         per pool, before any execution pool is trusted. Parity is a
///         TEST, not a production dependency: production execution
///         still uses its own amountOutMinimum and the on-chain
///         profit revert.
/// @dev Paper only, read-only. No funds, no orders, no wallet, no
///      signing. The fork uses the PUBLIC Base RPC
///      (https://mainnet.base.org, no key) unless FORK_URL is set.
///      If the fork RPC is unreachable (403 / RemoteDisconnected —
///      the public endpoint is flaky tonight), these tests FAIL with
///      the RPC error. That is the honest result, not a pass: report
///      the blocker, do not fake it. The pure-math test below needs
///      no RPC and always runs.
///      QuoterV2 on Base (verified Dec 11, 2026, Uniswap docs +
///      BaseScan): 0x3d4e44Eb1374240CE5F1B871ab261CD16335B76a.
///      Aero: PINNED Dec 11, 2026 via the Dromos Metaquoter
///      0x1ddfec5058180c207f55bb77d95acdd0d8227868
///      ("Dromos: Metaquoter", Basescan-verified, created block
///      52881662; dromos-labs/metadex-slipstream-public
///      cl-base.json lists it alongside clFactory 0x9CB2...).
///      It takes the pool address directly and validates it through
///      the Dromos FactoryRegistry (isTargetFactoryApproved(0x9CB2)
///      = true, targetToFactory() = 0x9CB2 for all four pinned
///      pools). The fee is read live from each pool's fee() at
///      quote time — never hardcoded. The legacy MixedQuoterV3
///      0xCd2A7D98... is RULED OUT: its constructor holds only the
///      three legacy factories, and its quotes are the wrong pool.
///      Calibration (live, Dec 11, 2026, WETH/USDC 0.3% pool):
///      local single-tick math matched QuoterV2 EXACTLY (0 wei diff,
///      identical sqrtPriceX96After) on 4/4 quotes, both directions,
///      $0.001 and $100. The pure test below hardcodes two of those
///      fixtures. One subtlety: QuoterV2 reports
///      initializedTicksCrossed=1 even when sqrtPriceX96After stays
///      in the same tick, so the parity gate uses tickAfter ==
///      tickBefore (computed in quoter_parity.py), NOT
///      ticksCrossed == 0. This Solidity file asserts <= 1 wei only
///      on unit fixtures (price move << 1 tick); the full matrix
///      asserts amountOut > 0 and logs the rest, and the Python
///      module does the rigorous tick-gated assertions.
interface IQuoterV2 {
    struct QuoteExactInputSingleParams {
        address tokenIn;
        address tokenOut;
        uint256 amountIn;
        uint24 fee;
        uint160 sqrtPriceLimitX96;
    }

    function quoteExactInputSingle(QuoteExactInputSingleParams memory params)
        external
        returns (uint256 amountOut, uint160 sqrtPriceX96After, uint32 initializedTicksCrossed, uint256 gasEstimate);
}

interface IV3Pool {
    function slot0()
        external
        view
        returns (
            uint160 sqrtPriceX96,
            int24 tick,
            uint16 observationIndex,
            uint16 observationCardinality,
            uint16 observationCardinalityNext,
            uint8 feeProtocol,
            bool unlocked
        );

    function liquidity() external view returns (uint128);

    /// @notice Slipstream / MetaDEX CL pools expose their live
    ///         dynamic fee (pips; 100 pips = 1 bps).
    function fee() external view returns (uint24);
}

/// @notice Slipstream / MetaDEX CL pool slot0. Unlike Uniswap V3
///         (7 return values, ending in feeProtocol + unlocked),
///         the Aero CLPool slot0 returns SIX values — the raw
///         return is 192 bytes, not 224. Verified live Dec 11,
///         2026: the 7-value IV3Pool.slot0() ABI-decodes against it
///         and reverts in the test contract. Only the first two
///         words (sqrtPriceX96, tick) are used for parity.
interface IAeroPool {
    function slot0()
        external
        view
        returns (
            uint160 sqrtPriceX96,
            int24 tick,
            uint16 observationIndex,
            uint16 observationCardinality,
            uint16 observationCardinalityNext,
            uint8 feeProtocol
        );

    function liquidity() external view returns (uint128);

    function fee() external view returns (uint24);
}

/// @notice Dromos Metaquoter (Aero MetaDEX03). Takes the pool
///         address directly — no fee, no tickSpacing argument.
///         Selector 0x0a674142 (per GBMRAFLI src/abi.ts).
interface IMetaquoter {
    function quoteExactInputSingleV3(address pool, address tokenIn, uint256 amountIn, uint160 sqrtPriceLimitX96)
        external
        returns (uint256 amountOut, uint160 sqrtPriceX96After, uint32 initializedTicksCrossed);
}

contract QuoterParityTest is Test {
    IQuoterV2 internal constant QUOTER =
        IQuoterV2(0x3d4e44Eb1374240CE5F1B871ab261CD16335B76a);
    IMetaquoter internal constant METAQUOTER =
        IMetaquoter(0x1dDfeC5058180C207F55BB77D95AcDd0d8227868);
    address internal constant USDC = 0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913;
    address internal constant WETH = 0x4200000000000000000000000000000000000006;
    address internal constant CBTC = 0xcbB7C0000aB88B473b1f5aFd9ef808440eed33Bf;
    address internal constant NVDAC = 0xb20000000000000000000078ee7ce2fE4908108C;

    uint256 internal constant Q96 = 2 ** 96;
    uint256 internal constant TARGET_NOTIONAL_USD = 10_000;

    struct PoolInfo {
        address pool;
        address token0;
        address token1;
        uint24 fee;
        string name;
    }

    PoolInfo[] internal pools;

    struct AeroPoolInfo {
        address pool;
        address token0;
        address token1;
        int24 tickSpacing;
        string name;
    }

    AeroPoolInfo[] internal aeroPools;

    function setUp() public {
        // token0/token1 are by ADDRESS order (Uniswap sorts by
        // address), NOT by the pair name. USDC (0x83..) < cbBTC
        // (0xcb..), so in cbBTC pools USDC is token0; WETH (0x42..)
        // is token0 in both WETH pools. Getting this wrong made the
        // BTC price come out 0.214 instead of ~46,700, which turned
        // a $1 matrix cell into a ~$218k swap and panicked the
        // Quoter callback (division by zero) — fixed Dec 11, 2026.
        pools.push(PoolInfo(0x6c561B446416E1A00E8E93E221854d6eA4171372, WETH, USDC, 3000, "WETH/USDC 0.3%"));
        pools.push(PoolInfo(0xd0b53D9277642d899DF5C87A3966A349A798F224, WETH, USDC, 500, "WETH/USDC 0.05%"));
        pools.push(PoolInfo(0xfBB6Eed8e7aa03B138556eeDaF5D271A5E1e43ef, USDC, CBTC, 500, "cbBTC/USDC 0.05%"));
        pools.push(PoolInfo(0x7AeA2E8A3843516afa07293a10Ac8E49906dabD1, WETH, CBTC, 500, "cbBTC/WETH 0.05%"));
        // Aero MetaDEX03 pools (factory 0x9CB2...). token0/token1 by
        // address order: WETH 0x42 < USDC 0x83 < NVDAc 0xb2 < cbBTC
        // 0xcb. Fees are read live per quote — never hardcoded.
        aeroPools.push(AeroPoolInfo(0x4A7af46bC8aBc00048c6c7920a1488DAF568366c, WETH, USDC, 50, "WETH/USDC Aero"));
        aeroPools.push(AeroPoolInfo(0x42609aA1E58C5dD7E5a012DC74118fFf975F0Eac, USDC, CBTC, 50, "cbBTC/USDC Aero"));
        aeroPools.push(AeroPoolInfo(0xbB5507DaaE822ba89C4dA61BbfDf4b49a1666BAc, WETH, CBTC, 10, "cbBTC/WETH Aero"));
        aeroPools.push(AeroPoolInfo(0xF668e21993f0ACd7ab00BB1cFbAeD0df28A3C8EC, USDC, NVDAC, 10, "NVDAc/USDC Aero"));
    }

    /// @notice Exact single-tick V3 SwapMath for an exact-input swap.
    /// @dev Fee floored, sqrtNext ceiled (token0 in) / floored
    ///      (token1 in), amountOut floored — matching Uniswap's
    ///      rounding. Valid ONLY while the price stays in the current
    ///      tick (no initialized tick crossed, liquidity constant).
    ///      Amounts here are unit-fixture sized; the multiplications
    ///      fit in uint256 for those sizes by construction.
    function localQuoteSingleTick(uint160 sqrtPX96, uint128 liquidity, uint256 amountIn, uint24 fee, bool zeroForOne)
        internal
        pure
        returns (uint160 sqrtNext, uint256 amountOut)
    {
        uint256 amountInAfterFee = amountIn * (1e6 - fee) / 1e6;
        if (zeroForOne) {
            // token0 -> token1, price down. sqrtNext rounded UP.
            // Exact form: ceil(L*sqrtP / (L + afterFee*sqrtP/Q96)).
            // Multiply through by Q96 so the division is exact —
            // flooring afterFee*sqrtP/Q96 first (the naive form)
            // shifts sqrtNext by ~1.8e5 units vs the Quoter.
            uint256 numerator = uint256(liquidity) * sqrtPX96 * Q96;
            uint256 denominator = uint256(liquidity) * Q96 + amountInAfterFee * sqrtPX96;
            sqrtNext = uint160((numerator + denominator - 1) / denominator);
            amountOut = uint256(liquidity) * (sqrtPX96 - sqrtNext) / Q96;
        } else {
            // token1 -> token0, price up. sqrtNext rounded DOWN.
            sqrtNext = uint160(sqrtPX96 + amountInAfterFee * Q96 / uint256(liquidity));
            amountOut = uint256(liquidity) * (sqrtNext - sqrtPX96) * Q96 / (uint256(sqrtPX96) * sqrtNext);
        }
    }

    /// @notice Pure math test, no fork, no RPC. Hardcoded fixtures
    ///         from the live calibration (Dec 11, 2026, WETH/USDC
    ///         0.3% pool, slot0 sqrtPriceX96 =
    ///         3007836465240988212037908, liquidity =
    ///         13939153039925549493, tick -203588).
    function test_LocalQuoteMatchesCalibratedFixture() public pure {
        uint160 sqrtP = 3007836465240988212037908;
        uint128 liq = 13939153039925549493;
        // USDC -> WETH, 1000 base units ($0.001), fee 3000, token1 in.
        (uint160 sqrtNext1, uint256 out1) = localQuoteSingleTick(sqrtP, liq, 1000, 3000, false);
        assertEq(sqrtNext1, 3007836465246655018177454, "USDC->WETH sqrtNext");
        assertEq(out1, 691744771870, "USDC->WETH amountOut");
        // WETH -> USDC, 1e12 wei (~$0.0014), fee 3000, token0 in.
        (uint160 sqrtNext2, uint256 out2) = localQuoteSingleTick(sqrtP, liq, 1e12, 3000, true);
        assertEq(sqrtNext2, 3007836465232820740521170, "WETH->USDC sqrtNext");
        assertEq(out2, 1436, "WETH->USDC amountOut");
    }

    function _fork() internal {
        // Forks at latest. If the public RPC is unreachable this
        // reverts with the RPC error — the honest result.
        string memory url = vm.envOr("FORK_URL", string("https://mainnet.base.org"));
        vm.createSelectFork(url);
    }

    function _usdPrice(address pool, bool usdcIsToken0, uint8 decNonUsdc, uint8 decUsdc)
        internal
        view
        returns (uint256)
    {
        // Whole USDC per whole unit of the non-USDC token, from slot0.
        // ratio = (sqrtP/Q96)^2 = token1/token0 in base units.
        // USDC is token1: price = ratio * 10^(decNonUsdc-decUsdc).
        // USDC is token0: price = 10^(decNonUsdc-decUsdc) / ratio.
        (uint160 sqrtP,,,,,,) = IV3Pool(pool).slot0();
        uint256 ratio = uint256(sqrtP) * uint256(sqrtP);
        uint256 scale = 10 ** (decNonUsdc - decUsdc);
        if (usdcIsToken0) {
            return scale * Q96 * Q96 / ratio;
        }
        return ratio * scale / (Q96 * Q96);
    }

    function _amountForNotional(address token, uint256 notionalUsd, uint256 ethPrice, uint256 btcPrice)
        internal
        pure
        returns (uint256)
    {
        if (token == USDC) return notionalUsd * 1e6;
        if (token == WETH) return notionalUsd * 1e18 / ethPrice;
        require(token == CBTC, "unknown token");
        return notionalUsd * 1e8 / btcPrice;
    }

    /// @notice One unit-fixture check, factored out so the caller
    ///         stays under the stack limit.
    function _checkUnit(PoolInfo memory p, uint160 sqrtP, uint128 liq, address tokenIn, address tokenOut) internal {
        uint256 amountIn = _unitAmount(tokenIn);
        (uint160 sqrtNext, uint256 localOut) =
            localQuoteSingleTick(sqrtP, liq, amountIn, p.fee, tokenIn < tokenOut);
        (uint256 quoterOut, uint160 sqrtAfter,,) = QUOTER.quoteExactInputSingle(
            IQuoterV2.QuoteExactInputSingleParams({
                tokenIn: tokenIn,
                tokenOut: tokenOut,
                amountIn: amountIn,
                fee: p.fee,
                sqrtPriceLimitX96: 0
            })
        );
        emit log_named_string("pool", p.name);
        assertEq(sqrtAfter, sqrtNext, "sqrtAfter != local sqrtNext");
        uint256 diff = quoterOut > localOut ? quoterOut - localOut : localOut - quoterOut;
        assertLe(diff, 1, "|quoter-local| > 1 wei");
    }

    /// @notice Fork test: unit fixtures, every Uniswap pool, both
    ///         directions. Asserts |quoter - local| <= 1 wei and
    ///         sqrtPriceX96After == local sqrtNext. Unit amounts move
    ///         the price << 1 tick, so the single-tick model applies.
    function testFork_QuoterParityUnitFixtures() public {
        _fork();
        for (uint256 i = 0; i < pools.length; i++) {
            PoolInfo memory p = pools[i];
            (uint160 sqrtP,) = _slot0Tick(p.pool);
            uint128 liq = IV3Pool(p.pool).liquidity();
            _checkUnit(p, sqrtP, liq, p.token0, p.token1);
            _checkUnit(p, sqrtP, liq, p.token1, p.token0);
        }
    }

    /// @notice One matrix cell, factored out so the caller stays
    ///         under the stack limit. USD prices come from storage
    ///         (set once by the matrix test) instead of the stack.
    uint256 internal _ethPriceStored;
    uint256 internal _btcPriceStored;

    function _checkMatrixOne(PoolInfo memory p, uint160 sqrtP, uint128 liq, address tokenIn, address tokenOut, uint256 notional)
        internal
    {
        uint256 amountIn = _amountForNotional(tokenIn, notional, _ethPriceStored, _btcPriceStored);
        bool zeroForOne = tokenIn < tokenOut;
        (uint160 sqrtNext, uint256 localOut) = localQuoteSingleTick(sqrtP, liq, amountIn, p.fee, zeroForOne);
        IQuoterV2.QuoteExactInputSingleParams memory params = IQuoterV2.QuoteExactInputSingleParams({
            tokenIn: tokenIn,
            tokenOut: tokenOut,
            amountIn: amountIn,
            fee: p.fee,
            sqrtPriceLimitX96: 0
        });
        (uint256 quoterOut, uint160 sqrtAfter, uint32 ticksCrossed,) = QUOTER.quoteExactInputSingle(params);
        assertGt(quoterOut, 0, "quoter amountOut is 0");
        string memory tag = string.concat(p.name, " notional $", _uintToString(notional), " ");
        emit log_named_uint(string.concat(tag, "quoterOut"), quoterOut);
        emit log_named_uint(string.concat(tag, "localOut"), localOut);
        emit log_named_uint(string.concat(tag, "ticksCrossed"), ticksCrossed);
        // sqrtAfter is recorded, not asserted: it diverges from the
        // single-tick sqrtNext exactly when ticks are crossed, which
        // the Python module measures.
        emit log_named_uint(string.concat(tag, "sqrtAfter"), sqrtAfter);
        emit log_named_uint(string.concat(tag, "sqrtNextLocal"), sqrtNext);
    }

    function _notionalAt(uint256 f) internal pure returns (uint256) {
        // Size ladder, 0.01%-100% of $10k, without a memory array
        // (keeps the caller's stack shallow).
        if (f == 0) return 1;
        if (f == 1) return 10;
        if (f == 2) return 100;
        if (f == 3) return 500;
        if (f == 4) return 1000;
        if (f == 5) return 2500;
        if (f == 6) return 5000;
        return 10000;
    }

    /// @notice Fork test: full size matrix, 0.01%-100% of $10k
    ///         notional, both directions. Asserts amountOut > 0 and
    ///         logs quoter vs local + ticks crossed per size. The
    ///         <= 1 wei assertion is NOT applied here: larger sizes
    ///         cross initialized ticks, where the single-tick model
    ///         does not apply (see quoter_parity.py for the rigorous
    ///         tick-gated assertions). A large diff on a multi-tick
    ///         quote is expected divergence, not a parity failure.
    function testFork_QuoterParityMatrix() public {
        _fork();
        // WETH/USDC: USDC is token1, WETH 18 dec. cbBTC/USDC: USDC is
        // token0, cbBTC 8 dec.
        _ethPriceStored = _usdPrice(pools[0].pool, false, 18, 6);
        _btcPriceStored = _usdPrice(pools[2].pool, true, 8, 6);
        for (uint256 i = 0; i < pools.length; i++) {
            PoolInfo memory p = pools[i];
            (uint160 sqrtP,) = _slot0Tick(p.pool);
            uint128 liq = IV3Pool(p.pool).liquidity();
            for (uint256 d = 0; d < 2; d++) {
                address tokenIn = d == 0 ? p.token0 : p.token1;
                address tokenOut = d == 0 ? p.token1 : p.token0;
                for (uint256 f = 0; f < 8; f++) {
                    _checkMatrixOne(p, sqrtP, liq, tokenIn, tokenOut, _notionalAt(f));
                }
            }
        }
    }

    /// @notice One Aero unit-fixture check, factored out so the
    ///         caller stays under the stack limit. The live fee is
    ///         read from the pool at quote time.
    /// @dev NVDAc is special: the B20 token's transfer path uses an
    ///      opcode revm does not implement (OpcodeNotFound on
    ///      NVDAc.transfer, both Cancun and Prague EVM, Dec 11,
    ///      2026), so the Metaquoter simulation reverts in the fork
    ///      even though the same quote succeeds against the live
    ///      node (Python quoter_parity.py: NVDAc 8/8 unit fixtures,
    ///      0 wei diff). NVDAc is therefore try/caught here and
    ///      skipped with a log, NOT asserted — the Python matrix is
    ///      the rigorous gate for NVDAc. The skip is scoped to
    ///      NVDAc only; every other Aero pool keeps the hard
    ///      assert path, so a real parity failure still fails.
    function _checkAeroUnit(AeroPoolInfo memory p, uint160 sqrtP, uint128 liq, address tokenIn, address tokenOut)
        internal
    {
        uint24 fee = IAeroPool(p.pool).fee();
        uint256 amountIn = _unitAmount(tokenIn);
        (uint160 sqrtNext, uint256 localOut) =
            localQuoteSingleTick(sqrtP, liq, amountIn, fee, tokenIn < tokenOut);
        emit log_named_string("pool", p.name);
        emit log_named_uint(string.concat(p.name, " live fee pips"), fee);
        if (tokenIn == NVDAC || tokenOut == NVDAC) {
            try METAQUOTER.quoteExactInputSingleV3(p.pool, tokenIn, amountIn, 0) returns (
                uint256 quoterOut, uint160 sqrtAfter, uint32
            ) {
                assertEq(sqrtAfter, sqrtNext, "sqrtAfter != local sqrtNext");
                uint256 diff = quoterOut > localOut ? quoterOut - localOut : localOut - quoterOut;
                assertLe(diff, 1, "|metaquoter-local| > 1 wei");
            } catch {
                emit log_named_string(
                    "SKIPPED (fork EVM opcode gap, NVDAc transfer)",
                    "live node + Python matrix cover NVDAc; see quoter_parity.py"
                );
            }
            return;
        }
        (uint256 quoterOut, uint160 sqrtAfter,) =
            METAQUOTER.quoteExactInputSingleV3(p.pool, tokenIn, amountIn, 0);
        assertEq(sqrtAfter, sqrtNext, "sqrtAfter != local sqrtNext");
        uint256 diff = quoterOut > localOut ? quoterOut - localOut : localOut - quoterOut;
        assertLe(diff, 1, "|metaquoter-local| > 1 wei");
    }

    /// @notice Fork test: Aero Metaquoter unit fixtures, every
    ///         MetaDEX03 pool, both directions. Same <= 1 wei gate
    ///         as the Uniswap fixtures. Live calibration Dec 11,
    ///         2026, block 69225561: 3/3 probes matched exactly
    ///         (0 wei diff). The legacy MixedQuoterV3 is NOT used
    ///         here — its constructor holds only the three legacy
    ///         factories and its quotes are the wrong pool.
    function testFork_AeroMetaquoterUnitFixtures() public {
        _fork();
        for (uint256 i = 0; i < aeroPools.length; i++) {
            AeroPoolInfo memory p = aeroPools[i];
            (uint160 sqrtP,) = _slot0TickAero(p.pool);
            uint128 liq = IAeroPool(p.pool).liquidity();
            _checkAeroUnit(p, sqrtP, liq, p.token0, p.token1);
            _checkAeroUnit(p, sqrtP, liq, p.token1, p.token0);
        }
    }

    function _slot0TickAero(address pool) internal view returns (uint160 sqrtP, int24 tick) {
        (sqrtP, tick,,,,) = IAeroPool(pool).slot0();
    }

    function _slot0Tick(address pool) internal view returns (uint160 sqrtP, int24 tick) {
        (sqrtP, tick,,,,,) = IV3Pool(pool).slot0();
    }

    function _unitAmount(address token) internal pure returns (uint256) {
        if (token == USDC) return 1000;
        if (token == WETH) return 1e12;
        if (token == NVDAC) return 100;
        require(token == CBTC, "unknown token");
        return 100;
    }

    function _uintToString(uint256 v) internal pure returns (string memory) {
        if (v == 0) return "0";
        uint256 digits;
        uint256 x = v;
        while (x != 0) {
            digits++;
            x /= 10;
        }
        bytes memory buf = new bytes(digits);
        while (v != 0) {
            digits -= 1;
            buf[digits] = bytes1(uint8(48 + v % 10));
            v /= 10;
        }
        return string(buf);
    }
}
