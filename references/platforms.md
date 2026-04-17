# Platform Reference

## Manifold Markets (Active — Paper Trading)
- **API Base**: `https://api.manifold.markets/v0`
- **Auth**: No API key needed for reading markets
- **Key Endpoints**:
  - `GET /markets` — list markets (params: sort, order, limit)
  - `GET /market/{id}` — single market detail
  - `GET /market/{id}/bets` — bet history
- **Docs**: https://docs.manifold.markets/api
- **Currency**: Mana (play money) — safe for paper trading

## Polymarket (Geo-blocked in Thailand)
- **API Base**: `https://clob.polymarket.com`
- **Auth**: EIP-712 wallet signing required
- **Docs**: https://docs.polymarket.com

## Kalshi (US only — restricted in Thailand)
- **API Base**: `https://trading-api.kalshi.com`
- **Auth**: API key + header signing
- **Demo**: Available with mock funds
- **Docs**: https://trading-api.readme.io
