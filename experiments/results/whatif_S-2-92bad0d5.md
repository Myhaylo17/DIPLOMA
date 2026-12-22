# What-If check, S-2-92bad0d5 (Synthetic (calibrated))

Model: `ln R_sm = alpha_s + gamma_m + eps_class ln P_sm + u_sm, SE clustered by segment`; 1620 cells, 45 clusters, 36 months, sigma 0.1213.

| class | true | estimate | SE | 95% CI | inside | (est - true) / SE |
|---|---|---|---|---|---|---|
| COMP | -1.10 | -1.020 | 0.121 | [-1.258, -0.782] | yes | +0.66 |
| ECON | -1.30 | -1.479 | 0.126 | [-1.726, -1.232] | yes | -1.42 |
| PREM | -0.70 | -0.547 | 0.270 | [-1.075, -0.018] | yes | +0.57 |
| SUV | -0.90 | +0.095 | 0.205 | [-0.306, +0.497] | no | +4.86 |
| VAN | -0.80 | -0.802 | 0.147 | [-1.090, -0.514] | yes | -0.01 |

Sensitivity (not the gate): class x month effects instead of month effects.

| class | estimate | SE | 95% CI | inside |
|---|---|---|---|---|
| COMP | -0.925 | 0.240 | [-1.394, -0.455] | yes |
| ECON | -0.984 | 0.082 | [-1.144, -0.824] | no |
| PREM | -0.421 | 0.274 | [-0.958, +0.116] | yes |
| SUV | -0.463 | 0.155 | [-0.766, -0.160] | no |
| VAN | -0.840 | 0.181 | [-1.196, -0.485] | yes |

Covered with class x month effects: 3 of 5.

Covered: 4 of 5 (gate: >= 4): pass.

Determinism: SUV +8 % twice, sha256 e05ca17a765e7b00 / e05ca17a765e7b00, identical True; seed changes with the lever True.

Demo (SUV +8 %): revenue delta median 13,275,691 UAH, 95% CI [8,798,160, 17,591,579]; profit delta median 12,047,895, P(profit delta > 0) 1.000.

Latency: fit median 35.7 ms; simulate median 36.4 ms, p95 40.3 ms (30 runs, 45 segments; target < 300 ms).
