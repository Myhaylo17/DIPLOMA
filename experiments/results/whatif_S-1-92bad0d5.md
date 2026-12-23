# What-If check, S-1-92bad0d5 (Synthetic (calibrated))

Model: `ln R_sm = alpha_s + gamma_m + eps_class ln P_sm + u_sm, SE clustered by segment`; 1620 cells, 45 clusters, 36 months, sigma 0.1184; residual correlation lag 1 -0.009, between segments -0.021.

Baseline (no levers) vs gold since 2025-01-01: revenue 494,986,245.80 vs 494,986,245.80, profit 32,876,002.98 vs 32,876,002.98.

| class | true | estimate | SE | 95% CI | inside | (est - true) / SE |
|---|---|---|---|---|---|---|
| COMP | -1.10 | -0.879 | 0.132 | [-1.139, -0.620] | yes | +1.67 |
| ECON | -1.30 | -1.168 | 0.152 | [-1.466, -0.870] | yes | +0.87 |
| PREM | -0.70 | -0.637 | 0.099 | [-0.830, -0.443] | yes | +0.64 |
| SUV | -0.90 | +0.168 | 0.135 | [-0.096, +0.433] | no | +7.91 |
| VAN | -0.80 | -0.617 | 0.162 | [-0.935, -0.300] | yes | +1.13 |

Sensitivity (not the gate): class x month effects instead of month effects.

| class | estimate | SE | 95% CI | inside |
|---|---|---|---|---|
| COMP | -0.692 | 0.129 | [-0.944, -0.440] | no |
| ECON | -0.906 | 0.151 | [-1.201, -0.611] | no |
| PREM | -0.637 | 0.131 | [-0.894, -0.379] | yes |
| SUV | -0.390 | 0.156 | [-0.696, -0.084] | no |
| VAN | -0.700 | 0.231 | [-1.152, -0.247] | yes |

Covered with class x month effects: 2 of 5.

Covered: 4 of 5 (gate: >= 4): pass.

Determinism: SUV +8 % twice, sha256 de8b7ccbca74b752 / de8b7ccbca74b752, identical True; seed changes with the lever True.

Demo (SUV +8 %): revenue delta median 14,446,595 UAH, 95% CI [11,149,529, 17,804,205]; profit delta median 13,086,258, P(profit delta > 0) 1.000.

Latency: fit median 36.0 ms; simulate median 34.7 ms, p95 36.4 ms (30 runs, 45 segments; target < 300 ms).
