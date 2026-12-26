# E6: universality on real data (hotel bookings)

Real data. Run `hotel_bookings-7c2ae42a` at 2026-12-23T16:29:56+00:00 on Windows-11-10.0.26300-SP0, Python 3.12.10.

## Data set

- Hotel Booking Demand (Antonio, de Almeida, Nunes 2019): <https://raw.githubusercontent.com/rfordatascience/tidytuesday/d75aaa0d31596ad6487ae0db20138067d301e031/data/2020/2020-02-11/hotels.csv>
- SHA-256 `7c2ae42a7353905ea136e5c2287f17c92c5435826598bfbb8491c6f0c7b1fc06`
- 119,390 rows, arrivals 2015-07-01 to 2017-08-31
- Dimensions (number of values): {'hotel': 2, 'room_type': 10}
- Metrics ['revenue'], factors ['volume', 'demand_mix', 'price'], currency EUR
- Revenue 25,885,606.01; room nights 254,264; stays 74,485; cancelled 44,188

## Data quality

Quarantined 717 rows (0.601%), warned 32,946; health score 0.9940.

| Rule | Severity | Name | Rows |
|---|---|---|---|
| H01 | error | missing_required_field | 0 |
| H02 | error | invalid_arrival_date | 0 |
| H03 | error | negative_rate | 1 |
| H04 | error | extreme_rate | 1 |
| H05 | error | no_nights | 715 |
| H06 | warning | no_guests | 110 |
| H07 | warning | zero_rate | 1,066 |
| H08 | warning | missing_guest_count | 4 |
| H09 | warning | repeated_row | 31,930 |
| H10 | error | implausible_arrival_date | 0 |

## LMDI and latency

222 decompositions of revenue (37 month pairs, scopes ['all', 'City Hotel', 'Resort Hotel'], zero modes ['entry_exit', 'delta']).
Largest relative residual 6.71e-16, largest absolute residual 6.98e-10 EUR. Comparisons with a non-zero entry/exit term: {'entry_exit': 30, 'delta': 0}.
One request over HTTP: median 19.8 ms, p95 23.3 ms, max 51.7 ms.

## Latest year on year (2016-08-01 to 2017-08-01)

Revenue 1,822,416.64 to 2,015,302.46. Effects: volume -7,417.90, demand_mix +887.58, price +199,000.15, entry_exit +416.00.

| Method | Relative residual | Spread over factor orders |
|---|---|---|
| lmdi | 6.07e-17 | 1.90e-18 |
| lmdi_delta | 6.07e-17 | 1.90e-18 |
| laspeyres | 1.22e-03 | 3.03e-17 |
| paasche | 1.22e-03 | 3.03e-17 |
| shapley | 6.07e-17 | 2.09e-17 |
| sequential | 6.07e-17 | 7.79e-04 |

## Functions the profile does not have

- whatif_simulate: HTTP 422 `capability_disabled`
- audit_pit: HTTP 422 `capability_disabled`
