# What-If check, S-4-92bad0d5 (Synthetic (calibrated))

Model: `ln R_sm = alpha_s + gamma_m + eps_class ln P_sm + u_sm, SE clustered by segment`; 1620 cells, 45 clusters, 36 months, sigma 0.1218.

| class | true | estimate | SE | 95% CI | inside | (est - true) / SE |
|---|---|---|---|---|---|---|
| COMP | -1.10 | -1.081 | 0.137 | [-1.351, -0.812] | yes | +0.14 |
| ECON | -1.30 | -1.562 | 0.164 | [-1.884, -1.241] | yes | -1.60 |
| PREM | -0.70 | -0.719 | 0.156 | [-1.024, -0.414] | yes | -0.12 |
| SUV | -0.90 | +0.018 | 0.124 | [-0.225, +0.261] | no | +7.41 |
| VAN | -0.80 | -0.913 | 0.228 | [-1.361, -0.466] | yes | -0.50 |

Sensitivity (not the gate): class x month effects instead of month effects.

| class | estimate | SE | 95% CI | inside |
|---|---|---|---|---|
| COMP | -0.600 | 0.156 | [-0.905, -0.296] | no |
| ECON | -0.996 | 0.116 | [-1.224, -0.769] | no |
| PREM | -0.821 | 0.171 | [-1.156, -0.486] | yes |
| SUV | -0.630 | 0.186 | [-0.994, -0.266] | yes |
| VAN | -0.976 | 0.245 | [-1.456, -0.495] | yes |

Covered with class x month effects: 3 of 5.

Covered: 4 of 5 (gate: >= 4): pass.

Determinism: SUV +8 % twice, sha256 c20e0eb02e428704 / c20e0eb02e428704, identical True; seed changes with the lever True.

Demo (SUV +8 %): revenue delta median 12,195,960 UAH, 95% CI [9,572,019, 14,787,391]; profit delta median 11,083,491, P(profit delta > 0) 1.000.

Latency: fit median 35.7 ms; simulate median 36.7 ms, p95 38.3 ms (30 runs, 45 segments; target < 300 ms).
