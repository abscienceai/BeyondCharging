
## Table I. Empirical service requirements

| vehicle_target_kwh | equivalent_ac_kwh | usable_internal_kwh_with_aux | minimum_inverter_kw_with_aux | reference_percentile | eligible_sessions |
| --- | --- | --- | --- | --- | --- |
| 10 | 11.459 | 12.589 | 47.84 | 50 | 387 |
| 15 | 17.153 | 18.582 | 70.61 | 50 | 270 |
| 20 | 23.587 | 25.355 | 96.35 | 95 | 179 |
| 25 | 28.318 | 30.334 | 115.27 | 50 | 93 |

Targets are 15-min vehicle-energy requirements. Values include an assumed 2-kW auxiliary load and 95% battery discharge efficiency. The 20-kWh reference uses p95; other targets use the median-ranked eligible session.

## Table II. Spatial reserve distribution

| distribution | mean_initial_network_kwh | completed_services | completion_pct | completed_vehicle_target_kwh | mean_routine_ac_kwh |
| --- | --- | --- | --- | --- | --- |
| ORIGINAL | 356.801 | 518 | 33.724 | 8480.0 | 28.552 |
| EQUAL | 356.801 | 520 | 33.854 | 8465.0 | 28.634 |
| HOTSPOT_LOW | 356.801 | 559 | 36.393 | 9105.0 | 31.414 |
| HOTSPOT_HIGH | 356.801 | 498 | 32.422 | 8015.0 | 27.463 |

Four-site network, identical hardware and total initial energy, hotspot demand and site-A access loss. Each row includes 1,536 requests. The distributions are controlled counterfactuals, not predictive allocation policies.
