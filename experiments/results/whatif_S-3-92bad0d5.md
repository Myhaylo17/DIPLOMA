# What-If check, S-3-92bad0d5 (Synthetic (calibrated))

Model: `ln R_sm = alpha_s + gamma_m + eps_class ln P_sm + u_sm, SE clustered by segment`; 1620 cells, 45 clusters, 36 months, sigma 0.1170; residual correlation lag 1 +0.055, between segments -0.021.

Baseline (no levers) vs gold since 2025-01-01: revenue 509,167,402.52 vs 509,167,402.52, profit 39,392,186.44 vs 39,392,186.44.

| class | true | estimate | SE | 95% CI | inside | (est - true) / SE |
|---|---|---|---|---|---|---|
| COMP | -1.10 | -0.966 | 0.124 | [-1.210, -0.722] | yes | +1.08 |
| ECON | -1.30 | -1.486 | 0.161 | [-1.801, -1.171] | yes | -1.16 |
| PREM | -0.70 | -0.423 | 0.133 | [-0.683, -0.163] | no | +2.09 |
| SUV | -0.90 | -0.004 | 0.103 | [-0.207, +0.198] | no | +8.66 |
| VAN | -0.80 | -0.894 | 0.194 | [-1.274, -0.514] | yes | -0.48 |

Sensitivity (not the gate): class x month effects instead of month effects.

| class | estimate | SE | 95% CI | inside |
|---|---|---|---|---|
| COMP | -0.800 | 0.218 | [-1.228, -0.372] | yes |
| ECON | -1.022 | 0.163 | [-1.341, -0.704] | yes |
| PREM | -0.470 | 0.147 | [-0.758, -0.183] | yes |
| SUV | -0.562 | 0.188 | [-0.931, -0.194] | yes |
| VAN | -0.995 | 0.245 | [-1.476, -0.514] | yes |

Covered with class x month effects: 5 of 5.

Covered: 3 of 5 (gate: >= 4): FAIL.

Determinism: SUV +8 % twice, sha256 04704dab0409f3b7 / 04704dab0409f3b7, identical True; seed changes with the lever True.

Demo (SUV +8 %): revenue delta median 13,037,664 UAH, 95% CI [10,229,742, 15,843,033]; profit delta median 11,850,713, P(profit delta > 0) 1.000.

Latency: fit median 35.7 ms; simulate median 36.1 ms, p95 38.3 ms (30 runs, 45 segments; target < 300 ms).
