# UniswapX residual-flow exact shadow — bars written BEFORE measuring
Written 2026-12-13 ~05:50 EST, before any new data fetched. Paper/read-only only.
Taylor approved Dec 13 2026 5:50 AM EST. No capital/signing/deployment/accounts.

Universe pinned: UniswapX Dutch_V3 Base (8453, primary), Dutch_V2 Ethereum
(1, secondary). Episode = one order. Residual episode = order still unfilled
at exclusivity expiry (exclusiveFiller window end; orders with no exclusive
filler are residual from creation), OR filled/expired only after that point.
Sizes: newcomer filler $500-$10,000; orders outside are recorded, net capped
analysis at $10k where divisible (Dutch orders are not divisible: flag >$10k
as out-of-size, exclude from headline net rate, count separately).
Lag points: exclusivity expiry +2s and +5s (headline +5s; +2s diagnostic).
Net = exact pool-reference value of input received minus output owed at
decayed limit price at lag point, minus fill gas, minus stated buffer.
Pool reference: exact quoter (Uniswap QuoterV2 / Aero Metaquoter on Base)
at pinned block nearest lag time, actual pool fee, impact included.
If archive quote unavailable, label approximate/upper-bound, never exact.

ADVANCE (all, in at least Base):
- >=100 residual episodes measured exact
- >=10% of residual episodes exact net >=$2 after gas at +5s
- median positive exact net >=$2
- EV/day >0 with 95% CI excluding 0 (episodes/day x mean net, capture-rate
  sensitivity stated; capture assumed <=50% for EV headline)

KILL (any):
- median positive exact net <$2, or
- <3% of residual episodes exact net >=$2 at +5s, or
- residual flow <20 episodes/day on Base (frequency too low)

PARK:
- <100 residual episodes obtainable read-only, or exact reference pricing
  unavailable for >50% of residual episodes (unmeasured, never zero)

Capture concentration labelled lower bound (exclusiveFiller != proven filler;
actual filler from tx where fetched). Rate limits respected; 429 = stop
that provider scope.
