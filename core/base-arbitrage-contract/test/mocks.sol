// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

/// @notice Test-only mocks for VerithreadArb. NEVER deploy these anywhere real.
///         They exist so the Foundry tests can run without a mainnet fork.
///         Compilable with plain solc (no forge-std dependency).

// ---------------------------------------------------------------------------
// MockERC20 — mintable ERC20 with configurable decimals
// ---------------------------------------------------------------------------
contract MockERC20 {
    string public name;
    string public symbol;
    uint8 public decimals;
    uint256 public totalSupply;
    mapping(address => uint256) public balanceOf;
    mapping(address => mapping(address => uint256)) public allowance;

    event Transfer(address indexed from, address indexed to, uint256 amount);
    event Approval(address indexed owner, address indexed spender, uint256 amount);

    constructor(string memory name_, string memory symbol_, uint8 decimals_) {
        name = name_;
        symbol = symbol_;
        decimals = decimals_;
    }

    function mint(address to, uint256 amount) external {
        balanceOf[to] += amount;
        totalSupply += amount;
        emit Transfer(address(0), to, amount);
    }

    function transfer(address to, uint256 amount) external returns (bool) {
        require(balanceOf[msg.sender] >= amount, "MockERC20: insufficient balance");
        balanceOf[msg.sender] -= amount;
        balanceOf[to] += amount;
        emit Transfer(msg.sender, to, amount);
        return true;
    }

    function transferFrom(address from, address to, uint256 amount) external returns (bool) {
        require(balanceOf[from] >= amount, "MockERC20: insufficient balance");
        require(allowance[from][msg.sender] >= amount, "MockERC20: insufficient allowance");
        allowance[from][msg.sender] -= amount;
        balanceOf[from] -= amount;
        balanceOf[to] += amount;
        emit Transfer(from, to, amount);
        return true;
    }

    function approve(address spender, uint256 amount) external returns (bool) {
        allowance[msg.sender][spender] = amount;
        emit Approval(msg.sender, spender, amount);
        return true;
    }
}

// ---------------------------------------------------------------------------
// MockPool — mimics Aave V3 Pool.flashLoanSimple + FLASHLOAN_PREMIUM_TOTAL
// ---------------------------------------------------------------------------
interface IFlashLoanReceiver {
    function executeOperation(
        address asset,
        uint256 amount,
        uint256 premium,
        address initiator,
        bytes calldata params
    ) external returns (bool);
}

contract MockPool {
    address public immutable asset;
    uint128 public premiumTotal = 5; // 5 bps = 0.05%, the settled on-chain value

    // Test hook: when set, the pool passes THIS premium to the callback
    // instead of the one derived from premiumTotal — lets tests prove the
    // contract rejects a premium that does not match the live fee.
    uint256 public premiumOverride;
    bool public usePremiumOverride;

    constructor(address asset_) {
        asset = asset_;
    }

    function setPremiumTotal(uint128 bps) external {
        premiumTotal = bps;
    }

    function setPremiumOverride(uint256 premium) external {
        premiumOverride = premium;
        usePremiumOverride = true;
    }

    function clearPremiumOverride() external {
        usePremiumOverride = false;
    }

    function FLASHLOAN_PREMIUM_TOTAL() external view returns (uint128) {
        return premiumTotal;
    }

    function flashLoanSimple(
        address receiverAddress,
        address asset_,
        uint256 amount,
        bytes calldata params,
        uint16 /* referralCode */
    ) external {
        require(asset_ == asset, "MockPool: wrong asset");
        uint256 premium = usePremiumOverride
            ? premiumOverride
            : (amount * premiumTotal + 5000) / 10000; // Aave PercentageMath, half-up
        require(
            MockERC20(asset).transfer(receiverAddress, amount),
            "MockPool: loan transfer failed"
        );
        require(
            IFlashLoanReceiver(receiverAddress).executeOperation(
                asset_, amount, premium, receiverAddress, params
            ),
            "MockPool: callback failed"
        );
        // Aave pulls amount + premium back via transferFrom — the receiver
        // must have approved the pool inside the callback.
        require(
            MockERC20(asset).transferFrom(receiverAddress, address(this), amount + premium),
            "MockPool: repayment failed"
        );
    }
}

// ---------------------------------------------------------------------------
// MockRouter — mimics Uniswap V3 SwapRouter.exactInputSingle
// ---------------------------------------------------------------------------
contract MockRouter {
    // Rate per (tokenIn, tokenOut), fixed point: amountOut = amountIn * rate / 1e18.
    mapping(address => mapping(address => uint256)) public rateE18;

    error AmountOutTooLow(uint256 amountOut, uint256 amountOutMinimum);
    error DeadlineExpired();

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

    function setRate(address tokenIn, address tokenOut, uint256 rate_) external {
        rateE18[tokenIn][tokenOut] = rate_;
    }

    function exactInputSingle(ExactInputSingleParams calldata params)
        external
        payable
        returns (uint256 amountOut)
    {
        if (params.deadline < block.timestamp) revert DeadlineExpired();
        uint256 rate = rateE18[params.tokenIn][params.tokenOut];
        require(rate > 0, "MockRouter: no rate set");
        amountOut = (params.amountIn * rate) / 1e18;
        if (amountOut < params.amountOutMinimum) {
            revert AmountOutTooLow(amountOut, params.amountOutMinimum);
        }
        require(
            MockERC20(params.tokenIn).transferFrom(msg.sender, address(this), params.amountIn),
            "MockRouter: pull failed"
        );
        require(
            MockERC20(params.tokenOut).transfer(params.recipient, amountOut),
            "MockRouter: payout failed"
        );
    }
}
