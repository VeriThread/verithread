# DEX / Wallet MCP verification — Grok report corrected

Date checked: 2026-12-14 EST. Staging only. No trade, sign, send, spend, signup, or key handling in this verification. One read-only `list-tools` and one read-only `get_wallets` through the existing local connector.

## Verdict

Grok is directionally right on modes, limits, chains, and plugin names, but materially overclaims autonomy. The correction that changes the stack:

**Native plugins are documented approval-based workflows. Coinbase says autonomous sessions must stop before unverified plugin sign-in / preparation / write / payment workflows and must not substitute the agent-wallet identity. Only explicitly documented public read-only discovery can run in either mode.**

So Uniswap / KyberSwap / Aerodrome / Balancer / GMGN / Hydrex / o1 plugin calldata is **not proven execute-now headless** merely because `send_calls` exists. Headless `send_calls` accepts only policy-supported bounded calls; unsupported calls are refused and do not fall back to approval. A plugin quote/prepare step can be useful research, but autonomous execution through that exact route is unverified until Coinbase documents it for autonomous mode or a Taylor-approved bounded test proves the exact call shape is accepted. Do not test by surprise.

**Execute now, proven:** native Wallet MCP `swap` in eligible headless agent-wallet mode, within saved rolling-24h budget, supported/bounded route, idempotency key, status polling. This already executed USDC -> THREAD on Base. That is the Clanker-equivalent autonomous play; it does not prove the swap routed through Clanker website, nor that every DEX/plugin is autonomous.

## Primary sources checked

- Coinbase Wallet MCP overview, crawled 2026-12-14: https://docs.cdp.coinbase.com/ai-agents/coinbase-for-agents/wallet-mcp
- Coinbase native plugins, updated 2026-12-08, crawled 2026-12-14: https://docs.cdp.coinbase.com/ai-agents/coinbase-for-agents/wallet-mcp/plugins
- Coinbase custom plugins: https://docs.cdp.coinbase.com/ai-agents/coinbase-for-agents/wallet-mcp/custom-plugins
- Jupiter Trading MCP, updated 2026-12-04: https://developers.jup.ag/docs/ai/trading-mcp
- 1inch MCP tools: https://business.1inch.com/portal/documentation/ai-integration/tools-reference
- Local connector: `~/workspace/custom-connectors/custom.coinbase-wallet-mcp/bin/client.py`
- Live tool list from existing connection: 45 tools.

## Local verified state

Read-only `get_wallets` on 2026-12-14:

- Agent wallet EVM: `0x75Fd14A088180F1a9429A60f855E594F0f14f69B`
- Solana address present: `4Q83BM1qVEfgdHd9vPzanSWAvPByDtiMT3wTsiBJg2ac`
- Delegation: active; inSession: true; baseAccount: null (headless session exposes bound agent wallet only)
- Spend policy: $10.00 rolling 24h, $1.00 spent, $9.00 remaining at check time
- Wallet chains field: base, base-sepolia, ethereum, arbitrum, optimism, polygon, bsc, avalanche, robinhood-chain
- supportedChains also includes solana

Caveats: chains field is not a promise every tool works on every chain. Avalanche autonomous supports `send` only; `swap`/`send_calls` refused there. Base Sepolia only when enabled and swaps are mainnet-only. Other EVM mainnets: wallet pays native gas within per-operation cap; first autonomous write may require EIP-7702 upgrade paid from native gas. Base autonomous network fees sponsored per docs.

Local client allowlist is narrower than live server. Allowed locally: get_wallets, get_portfolio, get_token, search_tokens, chain_rpc_request, get_transaction_history, swap, send, send_calls, sign, fund, top_up_from_main_wallet, get_request_status.

Not allowed locally today, though live server lists them: web_request, get_price_history, get_open_orders, update_spend_limit, x402 tools, perps tools, predictions tools, help, search_x402_services, etc. This matters: many plugins need `web_request` to fetch quotes/calldata. Through the current Muse connector, those plugin flows cannot even fetch prepare data until Taylor approves widening the local allowlist after schema review. Widening allowlist is setup, not autonomy proof.

Live server tool count: 45. Partner-app tools named in docs (`search_apps`, `describe_app`, `app_request`, `list_app_tags`) were not in the live list returned to this connection, so do not assume partner-app discovery is enabled here.

## Modes and limits — corrected

### Approval mode
Agent prepares main-wallet action; Taylor reviews/signs every action via approval link. No agent spending limit; Taylor review is control.

### Eligible agent-wallet / headless mode
Dedicated agent wallet + expiring signing grant + saved USD limit over rolling 24 hours. Supported actions run without per-action approval within limit. No implicit starter allowance. Agent cannot raise own limit; `update_spend_limit` returns Taylor link where enabled, but that tool is not in local allowlist.

Counts toward budget: native/token sends, supported approvals/spending authorizations, autonomous swap input, x402 payments/deposits, Hyperliquid/Polymarket deposits where enabled. Pending operations reserve budget. Unrecognized/unpriced/unbounded operation refused. Revert/refund does not guarantee budget restoration. Allowances not automatically revoked when window passes. Supported generic token-spending authorizations must expire within one hour; budget charge counts through expiry and following rolling window.

This is not a universal wallet lock or arbitrary-contract policy engine. It constrains MCP-initiated actions, not Taylor's personal transactions.

### Local Agent Wallet
Separate self-custodial key on Taylor/Muse computer, OS keychain, no Coinbase sign-in, no user spending limit, per-address rate limits only. Prompt injection / any command as user can read/sign. Grok correctly flags higher risk. Recommendation: do not use for Verithread; current headless wallet already gives bounded autonomy without hot-key custody.

## Native swap — fees, slippage, limits

Live `swap` schema has no slippage, min-out, deadline, route, fee-tier, or venue parameter. Parameters: fromAsset, toAsset, amount, chain, optional toChain, decimals helpers, idempotencyKey, agentWalletId ignored/scoping.

Implications:

- Muse cannot set 0.5-1% slippage on native `swap`. Grok checklist item "slippage set tight" applies to plugin/API calldata routes, not native swap.
- Quote/minimum protection is whatever Wallet MCP route returns/enforces; prior THREAD test quote/minimum were observed in execution result, but schema does not let Muse demand a minimum.
- Coinbase docs checked do not state a universal Wallet MCP swap percentage fee. Do not repeat Grok "~1% observed in related products" as verified Wallet MCP fee. Pool fee, tax hooks, price impact, routing/aggregator economics, and gas/sponsorship must be measured from quote/receipt per trade.
- Base autonomous network fees sponsored per docs; other chains wallet-paid native gas. Cross-chain delivery is separate from source confirmation; poll status and destination balance/history.
- Swap mainnet-only. Testnet swap not supported.
- Cross-chain swap destination is executing wallet's own address, not arbitrary recipient. Solana routes where enabled; SPL non-SOL/USDC may be market-priced, capped, or disabled; Token-2022 mint sends refused.
- Spot limit orders: live server has `get_open_orders` read tool, but no spot limit-order placement tool in the 45-tool list and local allowlist excludes even the read. Do not claim native spot limit orders execute-now. Hyperliquid perps limit orders exist as separate tools, leverage/geo/separate approval, excluded from default stack.

## Plugin-by-plugin correction

All 20 native plugins: approval-based documented workflows; autonomous stop before unverified workflows. Public read-only discovery explicitly documented can run either mode if no identity/auth/signature/preparation/payment/side effect.

| Venue/plugin | Verified route | Autonomous verdict | Setup / blockers |
|---|---|---|---|
| Native Wallet MCP swap | Semantic swap, headless supported bounded routes | **Execute now** within cap | Already connected; idempotency; quote/receipt logging; no slippage parameter |
| Uniswap | Base only plugin; V2/V3/V4 swaps + LP; trade/liquidity APIs -> send_calls; proxy approval, no Permit2 | **Read/quote setup; autonomous execution unverified** | Needs web_request allowlist locally; approval workflow documented; exact bounded call acceptance unproven |
| KyberSwap | Aggregator 50+ sources; Base/Ethereum/Arbitrum/Optimism/Polygon/BSC/Avalanche plugin; routes API -> build -> send_calls | **Read/quote setup; autonomous execution unverified** | Needs web_request; ERC-20 approve+router batch; Avalanche swap/send_calls refused headless despite plugin chain list; slippage in API route, not native swap |
| Aerodrome | Base; Sugar SDK CLI local; swaps basic pools + LP/stake/claim -> send_calls | **Setup/read; autonomous execution unverified** | CLI-only, shell available here, RPC reliability, slippage parameter in Sugar; approval documented |
| Balancer | Base/Ethereum/Arbitrum/Optimism/Avalanche; API + @balancer/sdk CLI -> send_calls | **Setup/read; autonomous execution unverified** | CLI-only Node/SDK/RPC; v2/v3 approval shapes; Avalanche headless swap/send_calls refused |
| GMGN | Base; HTTP API unsigned calldata/trending/gas -> send_calls | **Setup/read only until key/policy solved** | CLI-only and API-key authenticated; key must never enter chat/logs; current local client lacks web_request; trending text is prompt-injection surface |
| Clawnch | Base discovery public API; buys via native swap; launch calldata send_calls | **Discovery read-only; buy execute-now only as native swap after checks; launch not autonomous-approved** | Never auto-buy discovery; confirm address/amount; launch irreversible, Taylor gate |
| Bankr | Base public launch feed; buy via native swap | **Discovery read-only; buy execute-now only as native swap after checks** | Feed unfiltered, low-liquidity memes; no Bankr wallet/API key needed for this plugin path, contrary to separate Bankr agent-wallet route |
| Flaunch | Base discovery/launch via mcp.flaunch.gg; deployed token trades via native swap; launch prepare send_calls | **Discovery setup; buy execute-now only if native swap routes; launch Taylor gate** | External MCP/API; if swap cannot route, stop, do not invent calldata |
| Virtuals | ACP MCP server; Wallet MCP only SIWE sign; then Virtuals backend/JWT | **Not a DEX autonomous route** | Install/connect ACP MCP, session auth ~1h, approval sign documented; agent cards/email/backend risks; do not treat as swap venue |
| Hydrex | Base MetaDEX prepare server -> send_calls; swaps/LP | **Setup/read; autonomous execution unverified** | Prepare server/chat paste fallback; approval documented; needs web_request or shell HTTP |
| o1.exchange | Base/BSC HTTP unsigned tx -> send_calls; Permit2 private relay separate | **Setup/read; autonomous execution unverified; MEV claim narrow** | Shared API token in plugin; standard send_calls public mempool, only Permit2 /order/complete private relay; Permit2 authorization risk |
| Clanker direct | Token/pool discovery/read onchain; buy/sell token through native swap if route supports | **Execute now for supported token swap; launch Taylor signs** | THREAD itself excluded from trading/price support by Taylor/Muse rules; other Clanker tokens thin/tax/honeypot checks mandatory |
| 1inch MCP | Separate MCP; execution tools auth API key/OAuth or x402 per call; swap/orderbook/product_api/walletconnect | **Setup, not Wallet MCP autonomous** | WalletConnect path: Taylor approves each signature/tx in wallet; classic tx or Fusion typed data then resubmit; slippage default 0.5%; API/x402 cost; not headless agent-wallet execution unless separately proven with bounded sign/send_calls and Taylor consent |
| Jupiter MCP | Hosted mcp.jup.ag; key optional rate limit; swap/trigger/DCA/lend/prediction domains | **Setup/read; execution signing gap** | Docs: fund-moving prompts return unsigned tx, client signs/submits. Wallet MCP Solana swap is separate native route; Jupiter MCP does not by itself give Muse Solana signing authority. Trigger/DCA need challenge/vault/deposit flows |
| Sushi/Pancake/Curve/CoW | No native Wallet MCP plugin verified in docs checked | **Read via aggregator/API; execution setup/unverified** | Calldata via send_calls only if exact bounded shape accepted and Taylor consents to non-Wallet-MCP-verified route; CoW intent signing separate |
| Hyperliquid/Avantis/GMX/dYdX/Vertex | Perps tools/plugin or external | **Kill for default stack** | Leverage, geo, builder fee, liquidation; separate Taylor approval required. Hyperliquid tools exist live but local allowlist excludes them |
| DexScreener/GeckoTerminal/Birdeye/GMGN trending | Data APIs | **Read-only** | Terms/rate limits/API keys unverified here; treat metadata/social text untrusted |

## What Grok got right

- Three modes and headless rolling-24h saved limit, no starter allowance.
- Base always; other EVM/Solana where enabled.
- Plugin names and broad prepare -> send_calls / semantic swap patterns.
- Aerodrome/Balancer/GMGN CLI-only.
- Bankr/Clawnch/Flaunch buys use semantic swap; Virtuals SIWE.
- 1inch and Jupiter MCP exist.
- Illiquid memecoin/honeypot/MEV warnings; idempotency and receipt logging.
- Local Agent Wallet higher risk.

## Overclaims / corrections

1. "Uniswap execute now" and "KyberSwap execute now/with setup" as headless: not established. Plugins approval-documented; autonomous must stop before unverified workflows.
2. "Clanker already demonstrated via website": prior execution was Wallet MCP swap USDC -> THREAD, not proof website route or Clanker plugin autonomy.
3. "Semantic swap also available" does not make Uniswap plugin autonomous; native swap is separate venue-agnostic route with no venue/slippage control.
4. Kyber/Balancer Avalanche: plugin chain list conflicts with headless rule Avalanche send-only, swap/send_calls refused.
5. GMGN: omitted API-key requirement in top-tier summary; key handling is blocker, not mere setup.
6. o1 MEV-protected: only Permit2 private-relay completion, standard send_calls public mempool.
7. Virtuals: not DEX liquidity; ACP backend after SIWE, session JWT, cards/email.
8. 1inch: WalletConnect signing is Taylor approval per signature/tx; auth/x402 costs; not autonomous agent-wallet play.
9. Jupiter: unsigned transactions, client signs; optional API key only rate limit. Solana native Wallet MCP swap may execute headless where enabled, but that is Coinbase route, not Jupiter MCP signing.
10. Fees: no verified universal ~1% Wallet MCP swap fee in primary docs checked. Measure quote vs fill, pool/tax/impact/gas.
11. Slippage: native swap has no slippage input. Plugin/API routes may.
12. Limit orders: no native spot placement tool in live list; get_open_orders read only and not locally allowed.
13. Partner apps: docs mention search_apps etc., live connection tool list did not include them.
14. Current Muse connector allowlist blocks web_request and several read tools, so plugin quote fetching is not wired today.

## Exact stack recommendation

### Wire/use first
1. **Native Wallet MCP swap + reads already allowed**: search_tokens, get_token, get_portfolio, chain_rpc_request, get_transaction_history, get_request_status. This is only proven autonomous DEX execution.
2. **Read-only quote comparison layer** before any widening execution: Uniswap/Kyber/Aerodrome/Balancer public quote APIs or local SDKs, no keys in chat, numeric/address fields only. Purpose: measure native swap quote quality, fees/impact, sellability. This is research setup, Taylor approves allowlist/code changes.
3. **Clawnch/Bankr public discovery read-only** only as untrusted feed; never auto-buy. Any buy still native swap after dual address confirmation, liquidity/volume/age, sell simulation/quote, tax/honeypot checks.
4. **1inch quoteOnly / Jupiter read tools** only if Taylor approves separate connector/auth/x402 cost. Execution remains approval/signing-gap unless proven bounded.
5. **Plugin send_calls execution**: park until Coinbase documents autonomous plugin workflow or Taylor explicitly approves a tiny bounded-shape test with prewritten stop rules. Refusal is data; do not fallback silently.

### Setup Taylor vs Muse
Taylor: fund wallet, set/change cap, approve allowlist widening, approve any plugin test/trade strategy, sign approval-mode/plugin/launch/irreversible steps, hold keys/OTP, decide leverage/perps/predictions separately.
Muse: read market, verify addresses two sources, quote/simulate, log decision before trade, execute native swap only inside authorized strategy/cap, poll status, receipt vs quote, stop anomalies.

## Pre-trade checklist corrected

- Strategy/asset authorization explicit; THREAD excluded; no wash/price support.
- get_wallets: bound wallet, delegation, remaining budget, chains.
- Token address confirmed two independent sources; decimals verified.
- Liquidity, 24h volume, age, holder/pool concentration, tax/hook, sell quote/simulation.
- Native swap: record quote/minimum if returned, but remember no slippage parameter; abort if quote impact/fees exceed prewritten bar.
- Plugin/API route: slippage/min-out explicit in calldata; decode calls; approval amount exact/bounded, no unlimited approval; recipient/router/chain verified.
- Size within remaining rolling budget and native gas; idempotency key unique.
- Log before execution; poll get_request_status; accepted != confirmed; cross-chain destination proof separate.
- Stop: refusal, unknown outcome, quote moves, low liquidity, unexpected approval, injection text, geo/ToS flag, cap near exhaustion.

## Bottom line

Autonomous play today is real but narrow: **Coinbase native swap/send/send_calls bounded shapes inside $10/day**, not the whole plugin catalog. DEX breadth is mostly quote/discovery/approval preparation until autonomous plugin execution is documented or explicitly tested under Taylor gate. Best next build is quote-quality measurement against native swap, not wiring more execution venues blindly.
