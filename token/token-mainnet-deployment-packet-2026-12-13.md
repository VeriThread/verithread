# Verithread token mainnet deployment packet
Prepared Dec 13, 2026 evening EST. Taylor delegated route/name/ticker, said set it up your way, I'll follow your lead. No deployment executed yet. Taylor approves wallet creation, funding, and deploy transaction; Taylor enters passwords/codes himself; no keys in chat/repo.

## Chosen route
Clanker v5 on Base mainnet (8453). Rationale: gas-only, no liquidity capital required, full 1B supply into Uniswap v4 pool, LP permanently hook-locked, sniper fee protection, creator tax share to agentic wallet.

## Parameters (frozen at launch, check before signing)
- Name: Verithread
- Ticker: THREAD
- Network: Base
- Pair: USDC (Clanker Base default)
- Supply: 1,000,000,000 (Clanker fixed)
- Buy tax: 1% / Sell tax: 1% (minimum, most credible)
- Clanker share: larger of 10% of tax or 0.5% of trade, capped 1%; at 1% tax, Clanker 0.5%, creator 0.5%
- Sniper fee: ON (99% decaying to normal tax over 20s, all to Clanker)
- Creator buy: NONE unless Taylor names exact ETH amount before deploy
- Reward recipient: @realVeriThread wallet 0x80477431b6459047a0b62038553e16faf7d6c8c0 (Taylor supplied address Dec 13 about 10:07 PM EST; balance then 0 ETH on Base). Form reads "Your wallet" — verify connected wallet equals this address before deploying.
- Image: Taylor chose the prepared image Dec 13 about 10:01 PM EST (~/workspace/proactivity/thread-token-2026-12-13/verithread-thread-token.png, 440KB). Upload attempt before sign-in was rejected ("Sign in to upload an image") and is not retained; re-upload after sign-in and verify preview before deploy.
- Description in form: "Verithread research system. Truth threaded through evidence, re-checked over time." Socials blank.
- Taylor wants the agentic wallet autonomous on Muse's side via Coinbase Wallet MCP (Dec 13 about 10:09 PM EST); connect card sent, authorization and low daily limit are Taylor's steps. Launch sequence checklist: ~/workspace/proactivity/thread-launch-2026-12-13/launch-sequence-checklist.md
- Metadata editable: prefer NO if option exists, credibility

## Wallet
Coinbase agentic wallet (Wallet MCP) or CDP server wallet. Taylor signs in, creates dedicated agentic wallet, sets low daily spend limit, funds small Base ETH for gas only. Known blocker Dec 1: CDP 2FA SMS to dead phone, API key not created; if still dead, stop for Coinbase account recovery.
Guardrails: daily limit low, disconnect anytime, no main wallet connection, approve deploy tx explicitly.

## Risks stated to Taylor
Tradable asset: securities/tax/market-manipulation exposure, reputation attached to StableExo/Verithread, price can go to zero, no outside buyers = no gain, creator gets tokens only by buying, tax income only if volume exists. No stable promise, no profit promise, no promotion claims.

## Verification after deploy
Token address, factory isLaunchToken, pool address, pair, tax rates, sniper setting, LP lock, reward recipient, first trades. Save report + Supabase addendum, GitHub save with Taylor approval. Never record keys/secrets/full keyed URLs.
