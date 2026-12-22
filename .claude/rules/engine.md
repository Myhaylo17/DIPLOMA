---
paths:
  - "src/kpitree/engine/**"
---

- Pure functions only: no file, network, DuckDB or FastAPI imports (import-linter enforces it).
- float64 throughout; document tolerances. Docstring of every public function states the formula, units and reference.
- LMDI: zero residual for positives, zeros (modes `entry_exit` and `delta`) and entry/exit segments; order-independent; additive over segments; `L(a, a) = a` handled numerically stably near `a ≈ b`.
- Return typed result models containing per-segment, per-factor contributions and the residual, so the UI can aggregate by any dimension.
- Each function ships with property-based tests written before the implementation.
