// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

/// @title VerithreadArb — minimal single-purpose flash-loan arbitrage executor for Base
/// @notice A COMPLETE NEW contract, designed from scratch. NOT a patch of FlashSwapV2,
///         FlashSwapV3, or any Warden contract. Built how Verithread sees it.
///
/// @dev Design in one paragraph:
///   Borrow one asset from the Aave V3 Pool on Base, swap it through exactly two
///   legs (asset -> intermediate -> asset) on Uniswap V3, repay the loan plus the
///   premium Aave charges, and send 100% of any profit to a single owner.
///   If the trade would not clear the minimum-profit threshold after repaying,
///   the whole transaction reverts — the borrow is never at risk, the only
///   loss is the gas spent attempting it.
///
///   Gas: NONE of the gas logic lives here. The contract is called by the owner's
///   smart account (Coinbase CDP wallet); transactions are sponsored by the CDP
///   paymaster under ERC-4337. This contract never pays gas, holds no gas wallet,
///   and contains no gas-payment code of any kind.
///
///   Payout: 100% to ONE owner. No split logic exists anywhere in this file —
///   Taylor's decision, 2026-12-01: the 70/30 split is gone, simplified to 100%.
///
///   Economics (must match core/paper_arbitrage.py):
///   - Aave flash premium is read LIVE from the pool every trade
///     (FLASHLOAN_PREMIUM_TOTAL()), never from a doc constant. Settled on-chain
///     2026-12-01: 0.05% (5 bps). The old TypeScript value (0.09%) is wrong.
///   - Minimum profit: $10 in the borrowed asset's smallest units (default).
///     A candidate that does not clear it is a revert, not a trade.
///   - Per-trade size cap: $10,000 in the borrowed asset's smallest units
///     (default). No scaling until Stage 3 has published trades.
///
///   Fixes vs the Warden AUDIT.md Highs (each has a Foundry test — see
///   test/VerithreadArb.t.sol and README.md for the mapping):
///   - V2-H1 (executeOperation assumes one asset/amount/premium): this contract
///     only implements flashLoanSimple (single asset by API) AND binds the
///     callback to the exact asset, amount, and premium — the premium is
///     re-derived from the pool's live FLASHLOAN_PREMIUM_TOTAL() and must match
///     what Aave passed, to the wei.
///   - V2-H2 (whole borrowed balance read as profit): residual funds held by
///     the contract before the loan are measured and EXCLUDED from profit.
///     Profit = balanceAfter - residualBefore - amountOwed.
///   - V2-H3 (path[0].tokenIn unchecked): route.tokenIn must equal the
///     borrowed asset, enforced in executeArb AND in the callback.
///   - V3-H1 (no token continuity / path-length / return-to-borrowed checks):
///     exactly two legs, tokenMid != asset, leg 2 must return to the borrowed
///     asset, each leg enforces its own amountOutMinimum.
///   - V3-H2 (path.borrowAmount initializes the first swap): the first swap's
///     amountIn is the amount Aave itself passed to the callback, and the
///     borrowed balance is measured independently from the token contract.
///   - V3-H3 (callback data not bound to initiator/amount): executeOperation
///     requires msg.sender == pool, initiator == address(this), and the
///     amount encoded in params == the amount Aave passed.
///   - V3-H4 (profit 100% to owner, no split): RESOLVED BY DESIGN — Taylor
///     decided 100% to the owner, single beneficiary. There is no split to
///     enforce because there is no split.
///
///
/// @notice STATUS: NOT DEPLOYED. No testnet or mainnet transaction has ever
///         touched this contract. Testnet deploy is a Stage 1 gate requiring
///         Taylor's explicit go-ahead (see README.md).
interface IERC20 {
    function balanceOf(address account) external view returns (uint256);
    function transfer(address to, uint256 amount) external returns (bool);
    function transferFrom(address from, address to, uint256 amount) external returns (bool);
    function approve(address spender, uint256 amount) external returns (bool);
}

/// @notice Minimal Aave V3 Pool interface — only what this contract uses.
interface IPool {
    function flashLoanSimple(
        address receiverAddress,
        address asset,
        uint256 amount,
        bytes calldata params,
        uint16 referralCode
    ) external;

    /// @notice Returns the flash-loan premium in bps (Aave PercentageMath, /10000).
    ///         Read live on-chain 2026-12-01: 5 (= 0.05%).
    function FLASHLOAN_PREMIUM_TOTAL() external view returns (uint128);
}

/// @notice Aave V3 flash-loan callback interface.
interface IFlashLoanSimpleReceiver {
    function executeOperation(
        address asset,
        uint256 amount,
        uint256 premium,
        address initiator,
        bytes calldata params
    ) external returns (bool);
}

/// @notice Minimal Uniswap V3 SwapRouter interface — only exactInputSingle.
interface ISwapRouter {
    struct ExactInputSingleParams {
        address tokenIn;
        address tokenOut;
        uint24 fee;
        address recipient;
        uint256 deadline;
        uint256 amountIn;
        uint256 amountOutMinimum;
        uint160 sqrtPriceLimitX96;
    }

    function exactInputSingle(ExactInputSingleParams calldata params)
        external
        payable
        returns (uint256 amountOut);
}

contract VerithreadArb is IFlashLoanSimpleReceiver {
    // ------------------------------------------------------------------
    // Errors
    // ------------------------------------------------------------------
    error NotOwner();
    error NotPendingOwner();
    error Paused();
    error ZeroAddress();
    error ZeroAmount();
    error TradeTooLarge(uint256 amount, uint256 maxTradeSize);
    error BadRoute();
    error DeadlineExpired();
    error NotPool();
    error BadInitiator();
    error AmountMismatch();
    error PremiumMismatch(uint256 premiumPassed, uint256 premiumExpected);
    error InsufficientProfit(uint256 profit, uint256 minProfit);
    error AccountingMismatch(uint256 balanceAfter, uint256 expectedMinimum);
    error Reentrancy();
    error TransferFailed();

    // ------------------------------------------------------------------
    // Events
    // ------------------------------------------------------------------
    event ArbitrageExecuted(
        address indexed asset,
        uint256 amount,
        uint256 premium,
        uint256 feeBps,
        uint256 profit,
        address indexed owner
    );
    event ContractPaused(address indexed by);
    event ContractUnpaused(address indexed by);
    event MaxTradeSizeUpdated(uint256 oldSize, uint256 newSize);
    event MinProfitUpdated(uint256 oldMin, uint256 newMin);
    event OwnershipNominated(address indexed oldOwner, address indexed pendingOwner);
    event OwnershipTransferred(address indexed oldOwner, address indexed newOwner);
    event RescueToken(address indexed token, address indexed to, uint256 amount);
    event RescueETH(address indexed to, uint256 amount);

    // ------------------------------------------------------------------
    // Immutable config — set once at deploy, never changeable
    // ------------------------------------------------------------------
    IPool public immutable pool;
    ISwapRouter public immutable router;

    /// @notice Aave V3 Pool on Base (verified live 2026-12-01):
    ///         0xA238Dd80C259a72e81d7e4664a9801593F98d1c5
    /// @notice Uniswap V3 SwapRouter on Base:
    ///         0x2626664c2603336E57B271c5C0b26F421741e481
    ///         (kept here as documentation; the deployer passes both addresses)

    // ------------------------------------------------------------------
    // Mutable config — owner only
    // ------------------------------------------------------------------
    address public owner;
    address public pendingOwner;
    bool public paused;
    uint256 public maxTradeSize;
    uint256 public minProfit;

    // ------------------------------------------------------------------
    // Reentrancy guard (inline — no external dependencies)
    // ------------------------------------------------------------------
    uint256 private constant _NOT_ENTERED = 1;
    uint256 private constant _ENTERED = 2;
    uint256 private _status = _NOT_ENTERED;

    modifier nonReentrant() {
        if (_status == _ENTERED) revert Reentrancy();
        _status = _ENTERED;
        _;
        _status = _NOT_ENTERED;
    }

    modifier onlyOwner() {
        if (msg.sender != owner) revert NotOwner();
        _;
    }

    modifier whenNotPaused() {
        if (paused) revert Paused();
        _;
    }

    /// @param pool_      Aave V3 Pool on Base.
    /// @param router_    Uniswap V3 SwapRouter on Base.
    /// @param owner_     The single beneficiary. 100% of every profit goes here.
    ///                   In production this is the owner's Coinbase CDP smart
    ///                   account address — the account whose transactions the
    ///                   CDP paymaster sponsors (gasless).
    /// @param maxTradeSize_ Per-trade borrow cap, in the borrowed asset's
    ///                   smallest units. Default for USDC ($10,000): 10_000e6.
    /// @param minProfit_ Minimum net profit per trade, in the borrowed asset's
    ///                   smallest units. Default for USDC ($10): 10e6.
    constructor(
        address pool_,
        address router_,
        address owner_,
        uint256 maxTradeSize_,
        uint256 minProfit_
    ) {
        if (pool_ == address(0) || router_ == address(0) || owner_ == address(0)) {
            revert ZeroAddress();
        }
        if (maxTradeSize_ == 0) revert ZeroAmount();
        pool = IPool(pool_);
        router = ISwapRouter(router_);
        owner = owner_;
        maxTradeSize = maxTradeSize_;
        minProfit = minProfit_;
    }

    // ------------------------------------------------------------------
    // Route — the entire trade, specified off-chain, enforced on-chain
    // ------------------------------------------------------------------
    struct Route {
        address tokenIn; // must equal the borrowed asset (V2-H3 / V3-H1)
        address tokenMid; // intermediate token; must differ from tokenIn
        uint24 feeLeg1; // pool fee tier, leg 1 (asset -> mid)
        uint24 feeLeg2; // pool fee tier, leg 2 (mid -> asset)
        uint256 amountOutMinLeg1; // slippage guard, leg 1
        uint256 amountOutMinLeg2; // slippage guard, leg 2
        uint256 deadline; // both swaps must execute before this
    }

    /// @notice Start one arbitrage: borrow `amount` of `asset`, run the route,
    ///         repay, and pay 100% of the profit to the owner.
    /// @dev Called by the owner (the CDP smart account). The paymaster sponsors
    ///      the gas — this function contains no gas logic at all.
    /// @dev No reentrancy guard here, deliberately: the flash-loan callback
    ///      (executeOperation) IS a reentrant call by design — the pool calls
    ///      back into this contract mid-loan. Guarding executeArb would block
    ///      the legitimate callback. The guard lives on executeOperation
    ///      instead, and executeArb is protected by onlyOwner + whenNotPaused.
    function executeArb(address asset, uint256 amount, Route calldata route)
        external
        onlyOwner
        whenNotPaused
    {
        if (asset == address(0)) revert ZeroAddress();
        if (amount == 0) revert ZeroAmount();
        if (amount > maxTradeSize) revert TradeTooLarge(amount, maxTradeSize);
        _validateRoute(asset, route);

        // Single asset, single amount, bound into params so the callback can
        // verify it (V2-H1 fix: the amount is never assumed, it is checked).
        pool.flashLoanSimple(address(this), asset, amount, abi.encode(route, amount), 0);
    }

    /// @notice Aave flash-loan callback. Only the pool may call it, only for a
    ///         loan this contract itself initiated, for the exact amount encoded.
    function executeOperation(
        address asset,
        uint256 amount,
        uint256 premium,
        address initiator,
        bytes calldata params
    ) external override nonReentrant returns (bool) {
        // V3-H3 fix: the callback is bound to the pool AND to this contract
        // as initiator. A call from anyone else, for anyone else, reverts.
        if (msg.sender != address(pool)) revert NotPool();
        if (initiator != address(this)) revert BadInitiator();

        (Route memory route, uint256 encodedAmount) = abi.decode(params, (Route, uint256));
        // V2-H1 fix: the amount in the callback data must be the amount Aave
        // passed. A mismatch means the callback is not for this loan.
        if (encodedAmount != amount) revert AmountMismatch();
        _validateRoute(asset, route);

        // V2-H2 fix: measure the borrowed balance INDEPENDENTLY. The balance
        // now holds (residual funds + borrowed amount); the residual is
        // balance - amount and is NEVER counted as profit.
        uint256 residualBefore = IERC20(asset).balanceOf(address(this)) - amount;

        // Fee verification: re-derive the premium from the pool's LIVE
        // FLASHLOAN_PREMIUM_TOTAL() and require Aave's passed premium to
        // match it exactly. Aave PercentageMath rounds half-up
        // (value * bps + 5000) / 10000. The fee is never taken from a doc.
        uint256 feeBps = pool.FLASHLOAN_PREMIUM_TOTAL();
        uint256 expectedPremium = (amount * feeBps + 5000) / 10000;
        if (premium != expectedPremium) revert PremiumMismatch(premium, expectedPremium);

        // Legs 1 and 2 run in a helper so executeOperation stays under the
        // stack limit (and so the swap logic is readable on its own).
        uint256 amountOut2 = _swapLegs(asset, amount, route);

        // Settlement runs in a helper for the same reason: accounting,
        // profit, repayment, payout, and the event.
        _settle(asset, amount, premium, feeBps, residualBefore, amountOut2);
        return true;
    }

    /// @notice The two swap legs. Separated from executeOperation so the
    ///         callback stays under the stack limit.
    /// @dev Leg 1 amountIn is the amount Aave itself passed to the callback
    ///      (V3-H2 fix: never a path field, never an assumption). Leg 2 must
    ///      return to the borrowed asset (V3-H1 fix: token continuity enforced
    ///      by construction — the second leg's tokenOut IS the borrowed asset).
    /// @return amountOut2 The final borrowed-asset balance the swaps returned.
    function _swapLegs(address asset, uint256 amount, Route memory route)
        internal
        returns (uint256 amountOut2)
    {
        // Leg 1: borrowed asset -> intermediate.
        IERC20(asset).approve(address(router), amount);
        uint256 amountOut1 = router.exactInputSingle(
            ISwapRouter.ExactInputSingleParams({
                tokenIn: asset,
                tokenOut: route.tokenMid,
                fee: route.feeLeg1,
                recipient: address(this),
                deadline: route.deadline,
                amountIn: amount,
                amountOutMinimum: route.amountOutMinLeg1,
                sqrtPriceLimitX96: 0
            })
        );

        // Leg 2: intermediate -> borrowed asset.
        IERC20(route.tokenMid).approve(address(router), amountOut1);
        amountOut2 = router.exactInputSingle(
            ISwapRouter.ExactInputSingleParams({
                tokenIn: route.tokenMid,
                tokenOut: asset,
                fee: route.feeLeg2,
                recipient: address(this),
                deadline: route.deadline,
                amountIn: amountOut1,
                amountOutMinimum: route.amountOutMinLeg2,
                sqrtPriceLimitX96: 0
            })
        );
    }

    /// @notice Settlement: accounting check, revert-on-loss, repayment
    ///         approval, and the 100% profit payout. Separated from
    ///         executeOperation so the callback stays under the stack limit.
    /// @return profit The net profit paid to the owner.
    function _settle(
        address asset,
        uint256 amount,
        uint256 premium,
        uint256 feeBps,
        uint256 residualBefore,
        uint256 amountOut2
    ) internal returns (uint256 profit) {
        uint256 amountOwed = amount + premium;
        uint256 balanceAfter = IERC20(asset).balanceOf(address(this));
        // Accounting check: the final balance must be at least the residual
        // plus what leg 2 returned. If a token took a fee on transfer, or a
        // router misbehaved, this catches it before any profit is computed.
        if (balanceAfter < residualBefore + amountOut2) {
            revert AccountingMismatch(balanceAfter, residualBefore + amountOut2);
        }
        // Revert-on-loss + minimum-profit threshold. If the swaps did not
        // leave at least (residual + amount owed + minProfit), the whole
        // transaction reverts and the borrow never happened.
        if (balanceAfter < residualBefore + amountOwed + minProfit) {
            revert InsufficientProfit(
                balanceAfter > residualBefore + amountOwed
                    ? balanceAfter - residualBefore - amountOwed
                    : 0,
                minProfit
            );
        }
        profit = balanceAfter - residualBefore - amountOwed;

        // Repay exactly what is owed — approve the exact amount, no more.
        // Aave pulls it via transferFrom after this callback returns.
        IERC20(asset).approve(address(pool), amountOwed);

        // 100% of the profit to the single owner. No split. Ever.
        if (!IERC20(asset).transfer(owner, profit)) revert TransferFailed();

        emit ArbitrageExecuted(asset, amount, premium, feeBps, profit, owner);
    }

    /// @notice Route validation, shared by executeArb and the callback.
    ///         V2-H3 + V3-H1: tokenIn must be the borrowed asset, the
    ///         intermediate must differ, both legs must have a fee tier and
    ///         a slippage floor, and the deadline must not have passed.
    function _validateRoute(address asset, Route memory route) internal view {
        if (
            route.tokenIn != asset ||
            route.tokenMid == address(0) ||
            route.tokenMid == asset ||
            route.feeLeg1 == 0 ||
            route.feeLeg2 == 0 ||
            route.amountOutMinLeg1 == 0 ||
            route.amountOutMinLeg2 == 0
        ) revert BadRoute();
        if (route.deadline < block.timestamp) revert DeadlineExpired();
    }

    // ------------------------------------------------------------------
    // Owner controls
    // ------------------------------------------------------------------

    /// @notice Pause: the soft kill switch. Stops the NEXT trade; it cannot
    ///         unwind a transaction already submitted (atomic, seconds).
    function pause() external onlyOwner {
        paused = true;
        emit ContractPaused(msg.sender);
    }

    function unpause() external onlyOwner {
        paused = false;
        emit ContractUnpaused(msg.sender);
    }

    /// @notice Lower or raise the per-trade borrow cap. Default $10k (USDC).
    function setMaxTradeSize(uint256 newSize) external onlyOwner {
        if (newSize == 0) revert ZeroAmount();
        uint256 oldSize = maxTradeSize;
        maxTradeSize = newSize;
        emit MaxTradeSizeUpdated(oldSize, newSize);
    }

    /// @notice Lower or raise the minimum net profit per trade. Default $10 (USDC).
    function setMinProfit(uint256 newMin) external onlyOwner {
        uint256 oldMin = minProfit;
        minProfit = newMin;
        emit MinProfitUpdated(oldMin, newMin);
    }

    /// @notice Two-step ownership transfer. The new owner must accept.
    function nominateOwner(address newOwner) external onlyOwner {
        if (newOwner == address(0)) revert ZeroAddress();
        pendingOwner = newOwner;
        emit OwnershipNominated(owner, newOwner);
    }

    function acceptOwnership() external {
        if (msg.sender != pendingOwner) revert NotPendingOwner();
        address oldOwner = owner;
        owner = pendingOwner;
        pendingOwner = address(0);
        emit OwnershipTransferred(oldOwner, owner);
    }

    // ------------------------------------------------------------------
    // Emergency rescue (AUDIT Low against V3: no emergency withdrawal)
    // ------------------------------------------------------------------

    /// @notice Rescue tokens stuck in the contract (e.g. residual funds, or
    ///         dust from a failed route). Owner only, non-reentrant — it
    ///         cannot run in the middle of a loan.
    function rescueToken(address token, uint256 amount) external onlyOwner nonReentrant {
        if (token == address(0)) revert ZeroAddress();
        if (!IERC20(token).transfer(owner, amount)) revert TransferFailed();
        emit RescueToken(token, owner, amount);
    }

    /// @notice Rescue ETH stuck in the contract (e.g. forced via selfdestruct).
    ///         There is no receive() — this contract is not meant to hold ETH.
    function rescueETH() external onlyOwner nonReentrant {
        uint256 balance = address(this).balance;
        (bool ok, ) = owner.call{value: balance}("");
        if (!ok) revert TransferFailed();
        emit RescueETH(owner, balance);
    }
}
