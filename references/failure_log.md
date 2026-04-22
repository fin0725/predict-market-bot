# Failure Log

_Every loss gets logged here. The scanner reads this before each run._

| Date | Market | Prediction | Outcome | Loss | Root Cause | Lesson |
|------|--------|-----------|---------|------|------------|--------|
| — | — | — | — | — | No trades yet | — |

---
**Categories**: bad_prediction | bad_timing | bad_execution | external_shock
| 2026-04-22 | Will the Virginia Redistricting Referendum Pass? | 0.63 | 1 | 5.0 | overconfidence | Went NO at p_model=0.37 against a market priced at 0.89 (edge 0.52 on NO side). The model anchored on mid-poll 50-55% YES numbers and GOP off-cycle turnout heuristics while dismissing the market's strong signal. When a liquid market sits at 89% on a statewide referendum, it is typically integrating real-time early-vote telemetry, donor/PAC ad-spend signals, and late private polling that public polls lag by a week. Reality: the measure passed. Takeaway: on political referenda where the market is >80% confident, require BOTH (a) multiple post-market-move independent polls disagreeing AND (b) a mechanical reason the crowd could be miscalibrated (e.g., sampling skew, voter-eligibility confusion). Absent both, cap edge at ~5pp against the market rather than taking 50pp fades. Off-cycle-turnout bias was not sufficient grounds alone. |
