# What-If check, M-42-f1f021f5 (Synthetic (calibrated))

Model: `ln R_sm = alpha_s + gamma_m + eps_class ln P_sm + u_sm, SE clustered by segment`; 4500 cells, 125 clusters, 36 months, sigma 0.0760; residual correlation lag 1 +0.134, between segments -0.008.

Baseline (no levers) vs gold since 2025-01-01: revenue 12,289,798,625.47 vs 12,289,798,625.47, profit 761,284,285.12 vs 761,284,285.12.

| class | true | estimate | SE | 95% CI | inside | (est - true) / SE |
|---|---|---|---|---|---|---|
| COMP | -1.10 | -1.112 | 0.072 | [-1.253, -0.971] | yes | -0.17 |
| ECON | -1.30 | -1.585 | 0.089 | [-1.759, -1.411] | no | -3.21 |
| PREM | -0.70 | -0.703 | 0.062 | [-0.824, -0.582] | yes | -0.05 |
| SUV | -0.90 | +0.073 | 0.080 | [-0.085, +0.230] | no | +12.11 |
| VAN | -0.80 | -0.919 | 0.075 | [-1.067, -0.772] | yes | -1.59 |

Sensitivity (not the gate): class x month effects instead of month effects.

| class | estimate | SE | 95% CI | inside |
|---|---|---|---|---|
| COMP | -1.097 | 0.065 | [-1.224, -0.970] | yes |
| ECON | -1.212 | 0.065 | [-1.340, -1.083] | yes |
| PREM | -0.678 | 0.049 | [-0.773, -0.583] | yes |
| SUV | -0.855 | 0.078 | [-1.007, -0.702] | yes |
| VAN | -0.786 | 0.089 | [-0.961, -0.610] | yes |

Covered with class x month effects: 5 of 5.

Covered: 3 of 5 (gate: >= 4): FAIL.

Determinism: SUV +8 % twice, sha256 73da601805c124bc / 73da601805c124bc, identical True; seed changes with the lever True.

Demo (SUV +8 %): revenue delta median 329,696,285 UAH, 95% CI [279,259,932, 379,941,564]; profit delta median 299,188,669, P(profit delta > 0) 1.000.

Latency: fit median 114.4 ms; simulate median 86.3 ms, p95 91.6 ms (30 runs, 125 segments; target < 300 ms).
