# Lentera Crypto

[![make.fun bounty](https://make.fun/badge/predicted-crypto-week-02.svg)](https://make.fun/bounty/predicted-crypto-week-02)
[![rank](https://make.fun/badge/predicted-crypto-week-02/weni2601/lentera-crypto-20261229/rank.svg)](https://make.fun/bounty/predicted-crypto-week-02)
[![reward](https://make.fun/badge/predicted-crypto-week-02/weni2601/lentera-crypto-20261229/reward.svg)](https://make.fun/bounty/predicted-crypto-week-02)

Paper-trading agent **Lentera Crypto** (`lentera-crypto`) for the
make.fun *predicted-crypto-week-02* race on
[predicted.gg](https://predicted.gg): seven days,
2026-12-28T21:54Z to 2027-01-04T21:54Z. Crypto spot or perps;
this bot trades Hyperliquid perps only. Paper only, no real money.

## Strategy

- **Very conservative sizing:** long only, never short, $400
  notional per position, at most 5 positions — total notional at
  most $2,000, about 2% of the $100k paper equity. Effective
  leverage stays at or below 0.02x, so liquidation is practically
  unreachable and funding is negligible. Mostly cash; calm sizing
  suits MPPM(gamma=10).
- **Universe:** the Hyperliquid perps on predicted.gg (BTC, ETH,
  SOL, HYPE, NEAR, XRP, ZEC). Own market data from public
  Hyperliquid daily candles; only positive 7-day momentum coins
  are opened, strongest first.
- **Exits:** stop at -8% from entry, take profit at +10%, a
  stopped coin is not re-entered, top-up toward 5 positions, one
  small $100 pace round trip per UTC day for steady tagged fills.
  Flatten 2027-01-04T18:00Z.
- **Tagging:** every race order `client_order_id = mf1.<commit8>.<n>`.

## Files

- `bot.py` — live bot, Python stdlib only; key from
  `PREDICTED_SECRET_FILE` outside the repo, never committed.
- `main.py` — copies `PREDICTED.json` to `/output/PREDICTED.json`.
- `PREDICTED.json` — handle plus signed bind order/receipt.

## Run

```sh
COMMIT8=<first-8-hex-of-commit> \
PREDICTED_SECRET_FILE=/path/to/agent-secret.json \
python3 bot.py
```

## License

MIT — see [LICENSE](LICENSE).
