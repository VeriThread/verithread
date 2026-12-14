# Verithread / THREAD launch — Dec 13–14, 2026

Taylor authorized straight-to-mainnet Dec 13, 2026 evening EST, delegated route/name/ticker, excluded the game, and signed the deploy himself. No keys, secrets, passwords, or codes are recorded here or anywhere in this save.

## Token (verified in chat and on-chain)
- Live Dec 14, 2026 about 3:06 AM EST via Clanker v5 on Base mainnet (8453).
- Token: `0xc2A8c303C58CC43065Ea1F7843829c66B0CBccCc`
- Deploy tx: `0x0c7f97c2049f096e43e32db173aa22d7b15d280ebe8af8918c51e3bafd21028d`
- Name Verithread, symbol THREAD, 18 decimals, total supply 1,000,000,000 (name/symbol/decimals/supply read on-chain).
- Pair: USDC (`0x8335...2913`, full Base USDC contract shown in form as 0x8335…2913).
- Buy tax 1% / sell tax 1%; per trade 0.5% Clanker / 0.5% creator.
- Sniper tax on (99% decaying to 1% over 20 seconds). Creator buy 0.
- Start market cap 4,009 USDC; Clanker page at launch showed about $4.0K mcap/liquidity, $0 volume.
- Image: golden thread weaving through five evidence nodes forming a V on charcoal, no text (local file verithread-thread-token.png, 440KB). Editable metadata off.
- Description: "Verithread research system. Truth threaded through evidence, re-checked over time."
- Clanker: https://www.clanker.world/clanker/0xc2A8c303C58CC43065Ea1F7843829c66B0CBccCc
- BaseScan tx: https://basescan.org/tx/0x0c7f97c2049f096e43e32db173aa22d7b15d280ebe8af8918c51e3bafd21028d

## Wallets and roles
- Admin/creator wallet: `0x1Aa0...62d4` (full address not recorded; do not invent). Taylor connected and signed himself; creator rights not transferred.
- Initial reward recipient: @realVeriThread `0x80477431b6459047a0b62038553e16faf7d6c8c0` (0 ETH on Base when checked Dec 13).
- Reward recipient updated Dec 14 about 3:32 AM EST to trading agent wallet `0x75Fd14A088180F1a9429A60f855E594F0f14f69B`, 100% (Reward Index 0). Creator tax lands in the trading wallet.

## Coinbase Wallet MCP (connected and verified)
- Connected and verified Dec 14 about 3:26 AM EST via custom connector `custom.coinbase-wallet-mcp` (local helper ~/workspace/custom-connectors/custom.coinbase-wallet-mcp/bin/client.py with tool allowlist; credential held by connector, never in files/chat).
- Agent wallet `0x75Fd14A088180F1a9429A60f855E594F0f14f69B`, delegation active, in session.
- Daily spend limit $10.00 rolling 24h, remaining $10.00 at verification; balance $0.00 at verification.
- Taylor funding USDC + ETH on Base to that address (amounts unconfirmed at save time).
- OAuth client ID (public identifier, not a secret): cd135709-09e8-495c-887b-2a98e1408713. Server https://wallet-mcp.coinbase.com, scope agent_wallet:transact.

## Trading state
- Trading rules are a proposal only (thread-trading-rules-proposal-2026-12-14.md), not approved. No trade authorized yet; first test trade needs Taylor's explicit go-ahead.
- Read-only checks scheduled: first-hour Dec 14 about 3:50 AM EST, first-day Dec 15 about 2:50 AM EST. Episodes and addresses only, creator tax if measurable, no signing/trading/funding in those checks.

## Prior research included in this save
Token/DEX research Dec 13 (deploy anywhere, seed one pool only) was staged, not pushed, before this save; it is included now in the private repo with its Supabase addendum (18th). This launch superseded its testnet-first sequence by Taylor's explicit straight-to-mainnet direction.

## Risks on record
Tradable asset: securities/tax/market-manipulation exposure, reputation attached to StableExo/Verithread, price can go to zero, creator gets tokens only by buying, tax income only if volume exists. No stable promise, no profit promise.
