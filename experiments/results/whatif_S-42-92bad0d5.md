# What-If check, S-42-92bad0d5 (Synthetic (calibrated))

Model: `ln R_sm = alpha_s + gamma_m + eps_class ln P_sm + u_sm, SE clustered by segment`; 1620 cells, 45 clusters, 36 months, sigma 0.1218; residual correlation lag 1 +0.090, between segments -0.021.

Baseline (no levers) vs gold since 2025-01-01: revenue 492,841,962.50 vs 492,841,962.50, profit 32,250,626.81 vs 32,250,626.81.

| class | true | estimate | SE | 95% CI | inside | (est - true) / SE |
|---|---|---|---|---|---|---|
| COMP | -1.10 | -1.292 | 0.132 | [-1.551, -1.033] | yes | -1.45 |
| ECON | -1.30 | -1.508 | 0.172 | [-1.846, -1.170] | yes | -1.21 |
| PREM | -0.70 | -0.645 | 0.187 | [-1.011, -0.278] | yes | +0.30 |
| SUV | -0.90 | -0.061 | 0.173 | [-0.401, +0.279] | no | +4.84 |
| VAN | -0.80 | -0.791 | 0.182 | [-1.147, -0.434] | yes | +0.05 |

Sensitivity (not the gate): class x month effects instead of month effects.

| class | estimate | SE | 95% CI | inside |
|---|---|---|---|---|
| COMP | -1.016 | 0.142 | [-1.294, -0.738] | yes |
| ECON | -0.893 | 0.164 | [-1.214, -0.571] | no |
| PREM | -0.700 | 0.223 | [-1.138, -0.262] | yes |
| SUV | -0.797 | 0.182 | [-1.154, -0.441] | yes |
| VAN | -0.692 | 0.326 | [-1.331, -0.053] | yes |

Covered with class x month effects: 4 of 5.

Covered: 4 of 5 (gate: >= 4): pass.

Determinism: SUV +8 % twice, sha256 b0c0124ea1e27f55 / b0c0124ea1e27f55, identical True; seed changes with the lever True.

Demo (SUV +8 %): revenue delta median 11,297,039 UAH, 95% CI [7,363,391, 15,661,577]; profit delta median 10,288,598, P(profit delta > 0) 1.000.

Latency: fit median 36.1 ms; simulate median 36.8 ms, p95 41.9 ms (30 runs, 45 segments; target < 300 ms).
