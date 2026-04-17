# PolyBot — Core Formulas Reference

## Edge Detection
```
edge = p_model - p_market
Trade only when |edge| > 0.04 (4%)
```

## Expected Value
```
EV = p * b - (1 - p)
  p = your model probability
  b = net odds = (1 / p_market) - 1
```

## Kelly Criterion (Position Sizing)
```
f* = (p * b - q) / b
  p = win probability
  q = 1 - p
  b = net odds
```
Always use **Fractional Kelly** → multiply f* by 0.25 (quarter-Kelly)
Max position = 5% of bankroll regardless of Kelly output

## Mispricing Score (Delta)
```
delta = (p_model - p_market) / std_deviation
Z-score of model vs market divergence. Higher = stronger signal.
```

## Brier Score (Calibration Tracking)
```
BS = (1/n) * Σ(predicted - outcome)²
Lower is better. Target < 0.25 for a well-calibrated model.
```

## Max Drawdown
```
MDD = (Peak - Trough) / Peak
Block new trades if MDD > 8%
```

## Sharpe Ratio
```
SR = (E[R] - Rf) / σ(R)
Target > 2.0
```

## Profit Factor
```
PF = gross_profit / gross_loss
Target > 1.5
```

## Risk Limits Summary
| Rule | Limit |
|------|-------|
| Min edge to trade | 4% |
| Max position size | 5% of bankroll |
| Max concurrent positions | 15 |
| Max daily loss | 15% of bankroll |
| Max drawdown (kill switch) | 8% |
| Kelly fraction | 0.25 (quarter-Kelly) |
| Max total exposure | 50% of bankroll |
