// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import "forge-std/Test.sol";
import "../src/VerithreadArb.sol";
import "./mocks.sol";

/// @title VerithreadArb tests
/// @notice Test-first: this file was written FROM the AUDIT.md Highs before the
///         contract was written — each test names the High it covers. The
///         contract exists to make these tests pass. (The red→green run itself
///         is a Stage 1 gate: it needs forge + forge-std, not available in the
///         build sandbox. See README.md.)
///
/// @dev Numbers: tests use USDC (6 decimals) as the borrowed asset and WETH
///      (18 decimals) as the intermediate, at ~$1,700/WETH — the paper engine's
///      live prices. Borrow size $10,000 = 10_000e6 USDC, min profit $10 = 10e6.
///      Rates are fixed-point E18: amountOut = amountIn * rate / 1e18.
///        buy rate (USDC -> WETH) at price P (USDC/WETH, 18 dec): 1e48 / P
///        sell rate (WETH -> USDC) at price P: P / 1e12
///      Worked: borrow 10_000e6 USDC, buy at $1,700 -> ~5.8823 WETH,
///      sell at $1,720 -> ~$10,117.65, premium $5.00, profit ~$112.65.
contract VerithreadArbTest is Test {
    MockERC20 internal usdc;
    MockERC20 internal weth;
    MockPool internal pool;
    MockRouter internal router;
    VerithreadArb internal arb;

    address internal owner = address(this);
    address internal attacker = address(0xA77A);
    uint256 internal constant BORROW = 10_000e6; // $10,000 USDC
    uint256 internal constant MIN_PROFIT = 10e6; // $10 USDC

    event ArbitrageExecuted(
        address indexed asset,
        uint256 amount,
        uint256 premium,
        uint256 feeBps,
        uint256 profit,
        address indexed owner
    );

    function setUp() public {
        usdc = new MockERC20("USD Coin", "USDC", 6);
        weth = new MockERC20("Wrapped Ether", "WETH", 18);
        pool = new MockPool(address(usdc));
        router = new MockRouter();
        arb = new VerithreadArb(
            address(pool), address(router), owner, BORROW, MIN_PROFIT
        );

        // Fund the pool (the lender) and the router (the market maker).
        usdc.mint(address(pool), 1_000_000e6);
        usdc.mint(address(router), 1_000_000e6);
        weth.mint(address(router), 1_000 ether);
    }

    // -- rate helpers -------------------------------------------------------
    // Rates are fixed-point E18: amountOut = amountIn * rate / 1e18.
    // USDC has 6 decimals, WETH 18. For a price P (USDC per WETH, 18 dec):
    //   buy  (USDC -> WETH): out_wei = in * 1e30 / P  -> rate = 1e48 / P
    //   sell (WETH -> USDC): out = in * P / 1e12      -> rate = P / 1e12
    // Check at P = 1700e18, in = 10_000e6 USDC:
    //   buy rate = 1e48/1.7e21 = 5.882352941176470588e26
    //   out = 1e10 * 5.882e26 / 1e18 = 5.882352941176470588e18 wei (~5.8823 WETH)
    //   sell rate at $1,720 = 1.72e21/1e12 = 1.72e9
    //   out = 5.882352941176470588e18 * 1.72e9 / 1e18 = 10,117,647,058 (~$10,117.65)
    function _buyRate(uint256 priceE18) internal pure returns (uint256) {
        return 1e48 / priceE18; // USDC -> WETH at price P USDC/WETH
    }

    function _sellRate(uint256 priceE18) internal pure returns (uint256) {
        return priceE18 / 1e12; // WETH -> USDC at price P USDC/WETH
    }

    function _setRates(uint256 buyPriceE18, uint256 sellPriceE18) internal {
        router.setRate(address(usdc), address(weth), _buyRate(buyPriceE18));
        router.setRate(address(weth), address(usdc), _sellRate(sellPriceE18));
    }

    function _route() internal view returns (VerithreadArb.Route memory) {
        return VerithreadArb.Route({
            tokenIn: address(usdc),
            tokenMid: address(weth),
            feeLeg1: 500, // 0.05% tier
            feeLeg2: 500,
            amountOutMinLeg1: 1, // floor only; slippage guard tested separately
            amountOutMinLeg2: 1,
            deadline: block.timestamp + 1 hours
        });
    }

    // -- HAPPY PATH ----------------------------------------------------------
    /// @notice Highs covered: V2-H2 (residual accounting), V3-H2 (verified
    ///         borrowed balance). A profitable trade pays the owner exactly
    ///         the net profit — 100%, no split — and nothing else leaves.
    function test_ProfitableTradePaysOwner100Percent() public {
        _setRates(1700e18, 1720e18); // buy $1,700, sell $1,720
        uint256 ownerBefore = usdc.balanceOf(owner);

        arb.executeArb(address(usdc), BORROW, _route());

        uint256 ownerAfter = usdc.balanceOf(owner);
        uint256 paid = ownerAfter - ownerBefore;
        assertGt(paid, MIN_PROFIT, "owner must receive more than min profit");
        // Profit math: sell ~$10,117.65 - borrow $10,000 - premium $5.00.
        assertApproxEqAbs(paid, 112.65e6, 1e6, "profit must match the route math");
        assertEq(usdc.balanceOf(address(arb)), 0, "contract keeps no trade funds");
        assertEq(usdc.balanceOf(address(pool)), 1_000_000e6 + 5e6, "pool got premium");
    }

    // -- REVERT-ON-LOSS ------------------------------------------------------
    /// @notice The minimum-profit threshold: a trade that would lose money
    ///         (or profit less than $10) reverts the whole transaction, so
    ///         the borrow never happened and balances are unchanged.
    function test_UnprofitableTradeReverts() public {
        _setRates(1700e18, 1690e18); // buy $1,700, sell $1,690 — a loss
        vm.expectRevert(
            abi.encodeWithSelector(
                VerithreadArb.InsufficientProfit.selector, 0, MIN_PROFIT
            )
        );
        arb.executeArb(address(usdc), BORROW, _route());
        assertEq(usdc.balanceOf(address(pool)), 1_000_000e6, "pool untouched");
        assertEq(usdc.balanceOf(address(arb)), 0, "contract untouched");
    }

    /// @notice Same guard, finer edge: a small positive profit BELOW the $10
    ///         minimum still reverts. "Profitable" is not enough — it must
    ///         clear the threshold.
    function test_ProfitBelowMinimumReverts() public {
        _setRates(1700e18, 1701e18); // ~$0.88 profit, below the $10 floor
        vm.expectRevert();
        arb.executeArb(address(usdc), BORROW, _route());
    }

    /// @notice The slippage guard: if leg 1 cannot meet its amountOutMinimum,
    ///         the router reverts and the whole trade reverts with it.
    function test_SlippageGuardReverts() public {
        _setRates(1700e18, 1720e18);
        VerithreadArb.Route memory route = _route();
        route.amountOutMinLeg1 = 100 ether; // impossible: ~5.88 WETH expected
        vm.expectRevert();
        arb.executeArb(address(usdc), BORROW, route);
    }

    // -- ACCESS CONTROL ------------------------------------------------------
    function test_NonOwnerCannotExecute() public {
        _setRates(1700e18, 1720e18);
        vm.prank(attacker);
        vm.expectRevert(VerithreadArb.NotOwner.selector);
        arb.executeArb(address(usdc), BORROW, _route());
    }

    function test_PausedContractReverts() public {
        _setRates(1700e18, 1720e18);
        arb.pause();
        vm.expectRevert(VerithreadArb.Paused.selector);
        arb.executeArb(address(usdc), BORROW, _route());
    }

    function test_SizeCapEnforced() public {
        _setRates(1700e18, 1720e18);
        vm.expectRevert(
            abi.encodeWithSelector(
                VerithreadArb.TradeTooLarge.selector, BORROW + 1, BORROW
            )
        );
        arb.executeArb(address(usdc), BORROW + 1, _route());
    }

    function test_OnlyOwnerCanPause() public {
        vm.prank(attacker);
        vm.expectRevert(VerithreadArb.NotOwner.selector);
        arb.pause();
    }

    /// @notice Two-step ownership: nominate, then the new owner accepts.
    ///         A nomination alone changes nothing.
    function test_OwnershipTransferTwoStep() public {
        arb.nominateOwner(attacker);
        assertEq(arb.owner(), owner, "nomination alone must not transfer");
        vm.prank(attacker);
        arb.acceptOwnership();
        assertEq(arb.owner(), attacker, "acceptance transfers ownership");
    }

    // -- AUDIT HIGH: TOKEN CONTINUITY (V2-H3, V3-H1) ------------------------
    /// @notice route.tokenIn must equal the borrowed asset, and the
    ///         intermediate must differ from it. A route that starts with
    ///         the wrong token, or loops a token into itself, reverts.
    function test_TokenContinuityEnforced() public {
        _setRates(1700e18, 1720e18);
        VerithreadArb.Route memory badIn = _route();
        badIn.tokenIn = address(weth); // borrowed asset is USDC, not WETH
        vm.expectRevert(VerithreadArb.BadRoute.selector);
        arb.executeArb(address(usdc), BORROW, badIn);

        VerithreadArb.Route memory badMid = _route();
        badMid.tokenMid = address(usdc); // intermediate == borrowed asset
        vm.expectRevert(VerithreadArb.BadRoute.selector);
        arb.executeArb(address(usdc), BORROW, badMid);
    }

    // -- AUDIT HIGH: RESIDUAL FUNDS (V2-H2) ---------------------------------
    /// @notice The contract may hold residual USDC before a trade (dust,
    ///         a prior rescue, a rounding remainder). That residual must NOT
    ///         be counted as profit: the owner gets only the trade's net,
    ///         and the residual stays in the contract.
    function test_ResidualFundsNotCountedAsProfit() public {
        _setRates(1700e18, 1720e18);
        uint256 residual = 500e6; // $500 sitting in the contract beforehand
        usdc.mint(address(arb), residual);

        uint256 ownerBefore = usdc.balanceOf(owner);
        arb.executeArb(address(usdc), BORROW, _route());
        uint256 paid = usdc.balanceOf(owner) - ownerBefore;

        assertApproxEqAbs(paid, 112.65e6, 1e6, "profit must exclude the residual");
        assertEq(
            usdc.balanceOf(address(arb)), residual, "residual must stay put"
        );
    }

    // -- AUDIT HIGH: CALLBACK BINDING (V3-H3, V2-H1) ------------------------
    /// @notice executeOperation may only be called by the Aave pool.
    function test_CallbackOnlyFromPool() public {
        VerithreadArb.Route memory route = _route();
        vm.expectRevert(VerithreadArb.NotPool.selector);
        arb.executeOperation(
            address(usdc), BORROW, 5e6, address(arb), abi.encode(route, BORROW)
        );
    }

    /// @notice ...and only for a loan this contract itself initiated.
    function test_CallbackInitiatorMustBeSelf() public {
        VerithreadArb.Route memory route = _route();
        vm.prank(address(pool));
        vm.expectRevert(VerithreadArb.BadInitiator.selector);
        arb.executeOperation(
            address(usdc), BORROW, 5e6, attacker, abi.encode(route, BORROW)
        );
    }

    /// @notice ...and the amount encoded in the callback data must be the
    ///         amount Aave passed. A mismatch means the callback is not for
    ///         this loan.
    function test_AmountMismatchReverts() public {
        VerithreadArb.Route memory route = _route();
        vm.prank(address(pool));
        vm.expectRevert(VerithreadArb.AmountMismatch.selector);
        arb.executeOperation(
            address(usdc), BORROW, 5e6, address(arb), abi.encode(route, BORROW + 1)
        );
    }

    /// @notice ...and the premium Aave passed must equal the premium derived
    ///         from the pool's LIVE FLASHLOAN_PREMIUM_TOTAL(). If the pool
    ///         ever charged more than its own published fee, the trade reverts
    ///         instead of overpaying.
    function test_PremiumMismatchReverts() public {
        _setRates(1700e18, 1720e18);
        // Pool publishes 5 bps but passes a 9 bps premium to the callback.
        pool.setPremiumOverride(9e6);
        vm.expectRevert();
        arb.executeArb(address(usdc), BORROW, _route());
    }

    // -- EMERGENCY RESCUE (AUDIT Low against V3) ----------------------------
    function test_OwnerCanRescueStuckFunds() public {
        uint256 stuck = 25e6;
        usdc.mint(address(arb), stuck);
        uint256 ownerBefore = usdc.balanceOf(owner);
        arb.rescueToken(address(usdc), stuck);
        assertEq(usdc.balanceOf(owner) - ownerBefore, stuck, "rescue pays owner");
        assertEq(usdc.balanceOf(address(arb)), 0, "contract drained of stuck funds");
    }

    function test_NonOwnerCannotRescue() public {
        usdc.mint(address(arb), 25e6);
        vm.prank(attacker);
        vm.expectRevert(VerithreadArb.NotOwner.selector);
        arb.rescueToken(address(usdc), 25e6);
    }

    // -- FEE SANITY ----------------------------------------------------------
    /// @notice The settled fee: the pool's live premium is 5 bps (0.05%).
    ///         If it ever reads differently, the tests — and the contract's
    ///         economics — must be re-checked, not silently assumed.
    function test_FeeIsFiveBpsOnChain() public view {
        assertEq(
            uint256(pool.FLASHLOAN_PREMIUM_TOTAL()),
            5,
            "fee must be 5 bps"
        );
    }
}
