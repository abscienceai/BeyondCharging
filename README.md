# Community Charging Reserves (CCR)

**Beyond Installed Charging Capacity: Community Charging Reserves for Resilient Electric Mobility**
A measurement-informed computational research artifact on electric mobility, power electronics, battery energy reserves and coordinated charging services under infrastructure disruptions.


## 1. Motivation

A charging station can have substantial installed power and still fail to complete a time-constrained charging service. A depleted storage system, a derated inverter, an occupied connector, loss of access or insufficient travel time can all prevent usable energy from reaching the vehicle. This research frames resilience in terms of **deliverable energy, available power, access and time**, rather than nameplate capacity alone.

Community Charging Reserves (CCR) combines local energy storage, island-capable conversion, a protected reserve and service-aware allocation. A coordinated network can redirect requests to suitable stations while preserving the physical limitations of each site. Routine electric mobility and critical mobility (illustratively, emergency and essential-service vehicles) are both considered. The objective is not simply to maximize critical-service count; ordinary charging and auxiliary power continuity matter as well.

## 2. Research questions and contributions

- **Measurement-based service adequacy:** How much energy is observed over a fixed 15-minute window, and how does it differ from an ideal station-power reference?
- **Power electronics:** How do conversion losses, available inverter power and usable battery energy jointly constrain service?
- **Reserve management:** What is the tradeoff between routine operation and preparedness for a hypothetical outage?
- **Network coordination:** Can service-aware redirection improve critical-service completion under identical hardware and starting conditions?
- **Design sensitivity:** How do storage size, converter rating, travel time and the spatial distribution of reserve energy interact?
- **Verification:** Can conservation identities, upper bounds, matched comparisons and reported aggregates be independently checked from saved results?

## 3. Methods and measurement sources

The empirical analysis uses public EV charging measurements from the EPFL Level-3 EV charging dataset and a Dortmund charging measurement dataset. See [Data availability](DATA_AVAILABILITY.md) for persistent links, the pinned EPFL revision, original input hashes and reuse boundaries. No original dataset or individual charging-session table is redistributed here.

The analysis reconciles connector/session identities, distinguishes ac input from vehicle energy counters, aggregates observations over suitable time windows, and compares aggregate loss models. The EPFL affine-loss model is an ac-to-vehicle relationship. The Dortmund data are used within their observed measurement support. Chronologically held-out EPFL observations are used for model assessment; model selection used those results.

The simulated CCR system uses a simplified ac-coupled energy ledger with bounded battery storage, discharge efficiency, auxiliary demand and converter/port limits. Critical requests are uniform 15-minute ac-equivalent demands anchored to selected empirical energy requirements. The four-node network uses staggered segments of the same measured load source, synthetic arrivals and assumed travel times.

## 4. Selected verified findings

| Quantity | Result | Scope |
|---|---:|---|
| EPFL sessions | 1,878 | Original session cohort |
| Observed 15-minute windows | 1,620 | Remaining 258 lack adequate observation; not counted as failures |
| Median observed vehicle energy | 17.5035 kWh | Conditional on 15-minute coverage |
| Windows reaching 20 kWh | 644 / 1,620 (39.75%) | Observed sufficiency, not emergency availability |
| Ideal 172.5-kW station reference | 43.125 kWh | 15 minutes; not a guaranteed individual connector allocation |
| Selected 20-kWh ac-equivalent request | 23.5872 kWh | Nearest-rank p95 of 179 eligible held-out session references |
| Minimum inverter power for that example | 96.35 kW | Constant 15-min service and 2-kW auxiliary load |
| Minimum usable internal energy for that example | 25.355 kWh | 95% discharge efficiency, including auxiliary load |

For the selected reference, with duration `T = 0.25 h`, auxiliary power `P_aux = 2 kW` and discharge efficiency `eta = 0.95`, the necessary conditions are:

- `P_inv >= Q_ac / T + P_aux`
- `E_usable >= (Q_ac + P_aux * T) / eta`
- a compatible, available connector and sufficient total service time.

These conditions are necessary under the simplified constant-rate service model.

### Network coordination:

Four new arrival seeds were evaluated without refitting the model or controller. The following hotspot-demand cases use a 30-minute total deadline, identical hardware and starting states, and 6,144 requests per policy and fault group.

| Fault condition | Local admission | Nearest accessible station | Network admission |
|---|---:|---:|---:|
| Nominal | 1,828 | 1,828 | 2,733 |
| Phased derating | 1,487 | 1,487 | 2,384 |
| Access loss | 1,051 | 1,447 | 2,127 |

Network admission increased aggregate completed critical services in all 96 seed-by-condition comparisons against the two baselines. These are descriptive paired simulation results on reused empirical traces, not independent statistical trials. Individual branches can perform worse. The nearest baseline selects the closest accessible station before checking feasibility.

**Tradeoff:** in the phased-derating hotspot case, network admission increased completion from 24.20% to 38.80%, while mean routine ac energy fell from 66.78 to 46.50 kWh and mean unserved auxiliary energy rose from 3.57 to 4.81 kWh. A higher critical-service count is not equivalent to universal improvement, economic savings or guaranteed service continuity.

![Fresh arrival validation across three fault conditions](stage11/runs/run_WqyWFNNW/figures/png/Fig10_Fresh_Network_Validation.png)

### Hardware sensitivity and spatial energy allocation

The four-site reference uses 100 kWh nominal storage, 120 kW inverter power and two charging connections per site. Controlled sensitivities cross 75, 100 and 150 kWh with 80, 120 and 160 kW. Initial SOC fractions are preserved when changing battery size. Spatial counterfactuals preserve total initial energy and hardware, while redistributing stored energy between sites. These are controlled experiments rather than optimized investment recommendations.

![Joint storage and inverter sensitivity](stage11/runs/run_WqyWFNNW/figures/png/Fig09_Hardware_Matrix.png)

## 5. Research workflow and repository map

Original successful run paths are retained so that scripts, configurations and numerical results can be traced to the frozen experiments. The repository intentionally excludes development failures, private logs, virtual environments, raw measurements and individual-session tables.

| Stage | Research component |
|---|---|
| 01–02 | Physical energy accounting; synthetic modular converter model and regression tests |
| 03A–03B2 | Source acquisition audit, quality checks and identity reconciliation |
| 03C–03D | Measured energy windows and aggregate conversion characterization |
| 03E–03F | Empirical loss model assessment and measurement-informed stress tests |
| 04–05 | Dynamic storage, ordinary demand replay and reserve sensitivity |
| 06 | Repeated outage service experiments |
| 07A–07C | Admission, reserve guards, integrated operation, faults and shared ports |
| 08 | Four-station coordination, local and nearest-station controls |
| 09 | Hardware sensitivity and equal-total-energy counterfactuals |
| 10 | Independent arithmetic verification and fresh arrival stress tests |
| 11 | Ten figures, two tables, captions and figure generation source |

- `SOURCE_MANIFEST.csv`: original and release hashes, paths, and any privacy transformations.
- `SHA256SUMS.txt`: hashes for all packaged files other than the manifest itself.
- `verify_release.py`: executable verification of the distributed artifact.
- `requirements.txt`: recorded figure environment dependencies, not a full dependency lock for raw-data processing.
- `docs/PYTHON_IMPORTS.txt`: static import inventory of packaged Python scripts.
- `REPRODUCIBILITY.md`: verification commands, scope and omitted inputs.
- `DATA_AVAILABILITY.md`: original data records, source revision and attribution boundaries.
- `docs/RELEASE_REVIEW.md`: rights, privacy and publication review checklist.

## 6. Quick verification

Extract the ZIP into an empty directory. From the repository root, use Python 3.10+:

```sh
python3 verify_release.py
```

The verifier checks all distributed hashes, Stage 09 energy ledgers and 684 grouped results, Stage 10 fresh-scenario aggregates, 96 positive seed-group records and the frozen Stage 08 synthetic boundary tests. It requires only the Python standard library. On a POSIX system, file integrity can also be checked with:

```sh
sha256sum --strict -c SHA256SUMS.txt
```

For figure-related work, a separate environment can be created:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

See the reproducibility guide before running individual stage scripts. Some require intermediate files intentionally excluded from the release. The complete raw-data-to-results pipeline is not claimed to be executable from this reduced archive alone.

## 7. Verification record

The archived Stage 10 run reported 43,776 audited hardware branches, 21,888 paired checks, 684 aggregate checks, 2,304 equal-energy comparisons, 9,216 fresh simulation runs and zero physical upper-bound violations. The maximum independently reconstructed battery-balance error was approximately `1.07e-12 kWh`, a numerical residual under the implemented model. The 95-entry claim registry supports numerical traceability. These checks establish internal computational consistency.

Key files:

- [Final verification summary](stage10/runs/run_jTnQE58C/results/summary.json)
- [Verified claim registry](stage10/runs/run_jTnQE58C/results/verified_manuscript_claims.csv)
- [Recomputed hardware summary](stage10/runs/run_jTnQE58C/results/recomputed_hardware_summary.csv)
- [Fresh scenario summary](stage10/runs/run_jTnQE58C/results/fresh_validation_summary.csv)
- [Seed-specific effects](stage10/runs/run_jTnQE58C/results/seed_specific_effects.csv)
- [Figure captions](stage11/runs/run_WqyWFNNW/metadata/Figure_Captions.txt)
- [Service requirements](stage11/runs/run_WqyWFNNW/tables/Table_I_Service_Requirements.csv)
- [Spatial reserve sensitivity](stage11/runs/run_WqyWFNNW/tables/Table_II_Spatial_Reserves.csv)

---

## Extended scientific analysis - v1.1.0

This version preserves the original computational artifact and
adds measurement stratification, consistent reference quantiles,
paired conditional uncertainty, stronger online assignment
comparisons, relaxed offline optimization benchmarks, and
deterministic power-electronics operating-envelope experiments.

### Empirical characterization

The 1,878-session cohort contains 1,620 complete first
15-minute observation windows. The remaining 258 sessions
lack sufficient observation for this comparison.

The observed median vehicle-delivered energy is 17.5035 kWh.
A total of 644 complete windows reach the illustrative
20-kWh target.

| Initial SOC | Observed windows | Median delivered energy |
|---|---:|---:|
| 0 to below 20% | 418 | 21.41655 kWh |
| 20 to below 50% | 901 | 18.277 kWh |
| 50 to below 80% | 273 | 12.150 kWh |
| 80 to 100% | 28 | 7.128 kWh |

Without another recorded connector session overlapping the
15-minute window, the median is 18.787 kWh (1,135 windows).
With a recorded overlap, the median is 14.777 kWh (485 windows).

These are descriptive associations. Recorded overlap does
not establish physical occupancy, power sharing, vehicle
acceptance limits, or a causal effect.

![Empirical characterization](publication/figures/png/FigA_Empirical_Characterization.png)

### Consistent service-reference quantiles

The extended analysis uses a supported chronological
reference cohort of 435 sessions. Eligibility requires
that the observed baseline can meet the selected energy
target under the frozen reference model.

All targets now have both linearly interpolated p50 and p95
requirements.

| Vehicle target | Eligible / 435 | Usable reserve p50 / p95 (kWh) | Inverter p50 / p95 (kW) |
|---|---:|---:|---:|
| 10 kWh | 387 | 12.59 / 13.47 | 47.84 / 51.18 |
| 15 kWh | 270 | 18.58 / 19.44 | 70.62 / 73.87 |
| 20 kWh | 179 | 24.49 / 25.33 | 93.06 / 96.27 |
| 25 kWh | 93 | 30.33 / 31.19 | 115.27 / 118.53 |
| 30 kWh | 47 | 35.86 / 36.75 | 136.26 / 139.63 |

The conditions are a fixed 15-minute service, 2 kW of
auxiliary demand, and 95% storage discharge efficiency.

The quantiles apply to eligible reference sessions, not all
vehicles. The original network experiments retain their
frozen reference values. In particular, the original
nearest-rank 20-kWh p95 reference and the new interpolated
p95 value are distinct and must not be substituted
retroactively.

### Stronger network-assignment comparisons

The extended study evaluates 18,432 online assignment
runs across 3,072 matched cases.

The original 9,216 results are reproduced with zero
reported numerical regression error.

Three additional online rules rank feasible sites by
remaining reserve, available power margin, or small-request
priority among simultaneous arrivals.

For the synthetic hotspot-demand, 30-minute-deadline cases:

| Policy | Nominal | Phased derating | Access loss |
|---|---:|---:|---:|
| Local admission | 1828 | 1487 | 1051 |
| Nearest accessible admission | 1828 | 1487 | 1447 |
| Network admission | 2733 | 2384 | 2127 |
| Headroom | 2720 | 2404 | 2124 |
| Power margin | 2719 | 2448 | 2131 |
| Small first | 2779 | 2411 | 2173 |
| Relaxed offline upper bound | 3703 | 3279 | 2961 |

Each policy-condition group contains 6,144 synthetic
requests across 256 branches.

The network advantage also occurs under nominal operation.
It cannot be attributed solely to disaster resilience.
Demand redistribution is an important component of the
observed advantage.

The relaxed offline benchmark uses future information and
relaxes routine charging and unsuccessful-service energy.
It is not a deployable optimum. Across all 3,072 problems,
the solver reported 3,001 optimal cases and 71 nonoptimal
cases with retained bounds.

![Network comparison](publication/figures/png/FigB_Network_Assignment.png)

### Paired uncertainty and service distribution

Uncertainty intervals are calculated using 10,000 paired
block resamples of 12 starting-day blocks, stratified by
the two original observation periods.

All repeated seeds and operating conditions within each
starting-day block remain grouped during resampling.

These are conditional sensitivity intervals on reused
observed traces. They are not independent-city estimates
or population confidence intervals.

Under hotspot demand and phased derating, power-margin
assignment changes the completion fraction by +1.04
percentage points compared with network admission.
The conditional interval is approximately +0.44 to +1.84.

The corresponding mean changes per simulation branch are:

| Metric | Change | Conditional 95% interval |
|---|---:|---:|
| Routine energy served | +3.38 kWh | +1.47 to +5.35 |
| Auxiliary energy unserved | -0.37 kWh | -0.65 to -0.14 |
| Partial-service ac consumption | -9.86 kWh | -14.74 to -6.14 |
| Completed target energy | +0.45 kWh | -2.39 to +4.04 |

The higher service count is accompanied by reduced
completion fractions for the 20- and 25-kWh targets.
Maximizing service count is therefore not equivalent to
maximizing delivered mission energy or ensuring equitable
access across service classes.

![Service tradeoffs](publication/figures/png/FigC_Service_Tradeoffs.png)

### Power-electronics design envelopes

The extended hardware study evaluates 64,800 deterministic
configurations and 1,944,000 simulation steps.

The experiment crosses converter rating, module granularity,
voltage, power factor, prescribed thermal derating,
single-module faults, usable battery reserves and short
overload allowances.

The 20-kWh interpolated p95 reference requires approximately
96.27 kW continuous active power and 25.33 kWh usable storage.

With 0.9 pu voltage, 0.9 power factor and a 0.8 current
derating factor, the simplified minimum inverter rating is
148.56 kVA.

Two nominally 150-kW charging architectures demonstrate
different single-module-loss capacities:

- 3 x 50 kW: 100 kW remaining.
- 6 x 25 kW: 125 kW remaining.

Under the specified nominal inverter and reserve conditions,
the corresponding delivered energy for a 30-kWh,
15-minute service is 25 and 30 kWh respectively.

A prescribed 20% module derating reduces the remaining
capacity of the 6 x 25 kW configuration to 100 kW.

The models assume balanced three-phase equivalent power,
constant service-specific conversion ratios, prescribed
operating envelopes and fixed charging rates. There is no
electromagnetic transient, calibrated thermal, grid-forming
stability, battery electrochemical, or V2G validation.


![Converter design](publication/figures/png/FigD_Converter_Design.png)

### Computational verification

The integrated analysis records:

- 26,112 reconstructed network energy ledgers.
- 1,536 mobility baseline regressions.
- 3,072 offline bound consistency checks.
- 64,800 separately reconstructed hardware configurations.
- 1,620 paired policy uncertainty records.
- 216 paired mobility uncertainty records.
- 194 numerical publication claim records.

The maximum reconstructed network energy balance residual
is approximately 1.03e-12 kWh.

These checks establish consistency of the archived numerical
outputs and prescribed models. They do not constitute
independent field validation or a new solver certificate.

### Extended artifact structure

- `stage14a/`: empirical aggregate analysis, reference
  quantiles and conditional uncertainty.
- `stage14b/`: network assignment, offline benchmarks and
  mobility sensitivity.
- `stage14c/`: power-electronics operating envelopes.
- `stage14d/`: integrated verification and claim registry.
- `publication/`: new figures, tables, captions and plotting
  source code.
- `provenance/`: original source manifests and release
  provenance.
- `verify_extended.py`: reconstruction from distributed,
  derived outputs.

Historical source manifests are retained in `provenance/`.
They describe the original research runs, including files
that are intentionally not redistributed. The root
`SHA256SUMS.txt` describes only the actual distributed
release.

### Verification and reproduction

Install the documented numerical and plotting environment:

```sh
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
```

Verify the original and extended artifacts:

```sh
python3 verify_release.py
python3 verify_extended.py
```

The extended verifier decompresses the large hardware
result file inside a temporary workspace and reruns the
integrated analysis. It compares the regenerated aggregate,
uncertainty and publication-claim records with the
distributed results.

To regenerate the new publication figures:

```sh
python3 publication/create_figures.py . regenerated_figures
```

The original measured datasets and individual
charging-session records are not distributed. Obtain
third-party measurements from their original sources,
as documented in DATA_AVAILABILITY.md.
