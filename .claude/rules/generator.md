---
paths:
  - "src/kpitree/generator/**"
  - "src/kpitree/contracts/**"
---

- Schemas are defined once in `kpitree.contracts` (Arrow + Pandera). Never redeclare a column anywhere else.
- Money: `decimal.Decimal` quantized to 2 places, stored as `decimal128(12,2)`. Never float.
- Timestamps: timezone-aware UTC; business-day logic in `Europe/Kyiv` with explicit DST handling.
- Randomness: only named streams from `SeedSequence`; never `np.random.seed` or the global generator.
- Defects are appended rows; never mutate clean rows.
- No Python loops over individual bookings; vectorize per day across segments.
- Every calibrated parameter records `source: real | assumed`.
