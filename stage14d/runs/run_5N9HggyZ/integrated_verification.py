"""
Community Charging Reserves
Integrated Scientific Verification

Paired conditional uncertainty.
Service-target distribution.
Network energy-ledger reconstruction.
Offline benchmark consistency.
Independent hardware-envelope reconstruction.
Service-threshold sensitivity.

No raw-data downloads.
No modification of existing research outputs.
"""

import csv
import sys
import math
import json
import hashlib
import itertools

from pathlib import Path
from collections import defaultdict, Counter

import numpy as np


ROOT, RUN, A, B, C = map(
    Path, sys.argv[1:6]
)

OUT = RUN / "results"
OUT.mkdir(exist_ok=True)

TOL = 1e-7
NBOOT = 10000
ETA = 0.95
AUX = 2.0

TARGETS = (10, 15, 20, 25)

POLICIES = (
    "LOCAL_ADMIT",
    "NEAREST_ADMIT",
    "NETWORK_ADMIT",
    "NETWORK_HEADROOM",
    "NETWORK_POWER_MARGIN",
    "NETWORK_SMALL_FIRST"
)

VARIANTS = (
    "BASE",
    "DOUBLE_TRAVEL",
    "ONE_PORT",
    "TRAVEL_010",
    "TRAVEL_030"
)

CLAIMS = []
AUDITS = Counter()


# ==========================================================
# 01. GENERAL UTILITIES
# ==========================================================

def require(ok, message):
    if not ok:
        raise RuntimeError(str(message))


def near(a, b, tolerance=TOL):
    a = float(a)
    b = float(b)

    require(
        math.isfinite(a)
        and math.isfinite(b)
        and abs(a-b) <= tolerance,
        (a, b, tolerance)
    )


def read(path):
    with path.open(
        newline="",
        encoding="utf-8-sig"
    ) as f:
        return list(csv.DictReader(f))


def read_json(path):
    return json.loads(
        path.read_text(encoding="utf-8")
    )


def write(name, rows):
    require(rows, "Empty output: " + name)

    fields = list(dict.fromkeys(
        k for r in rows for k in r
    ))

    with (OUT/name).open(
        "w",
        newline="",
        encoding="utf-8"
    ) as f:
        w = csv.DictWriter(
            f,
            fieldnames=fields
        )
        w.writeheader()
        w.writerows(rows)


def dump(name, obj):
    (OUT/name).write_text(
        json.dumps(
            obj,
            indent=2,
            allow_nan=False
        ) + "\n",
        encoding="utf-8"
    )


def sha256(path):
    h = hashlib.sha256()

    with path.open("rb") as f:
        for block in iter(
            lambda: f.read(1048576),
            b""
        ):
            h.update(block)

    return h.hexdigest()


def claim(name, value, unit, scope, source):
    CLAIMS.append(dict(
        claim=name,
        value=value,
        unit=unit,
        scope=scope,
        source=source
    ))


def groups(rows, fields):
    out = defaultdict(list)

    for r in rows:
        k = tuple(r[f] for f in fields)
        out[k].append(r)

    return out


def case_key(r):
    return (
        r["period"],
        float(r["grid_kw"]),
        r["rule"],
        int(r["start_index"]),
        int(r["seed"]),
        r["pattern"],
        r["fault"],
        int(r["deadline_min"])
    )


def integer(r, k):
    return int(r[k])


def number(r, k):
    return float(r[k])


def mean(rows, k):
    return math.fsum(
        float(r[k]) for r in rows
    ) / len(rows)


def total(rows, k):
    return math.fsum(
        float(r[k]) for r in rows
    )


# ==========================================================
# 02. FROZEN STAGE STATUS
# ==========================================================

SA = read_json(A/"results/summary.json")
SB = read_json(B/"results/summary.json")
SC = read_json(C/"results/summary.json")

require(
    SA["status"] == "EXTENDED_ANALYSIS_COMPLETE",
    "Stage 14A incomplete"
)

require(
    SB["status"] == "EXTENDED_ASSIGNMENT_COMPLETE",
    "Stage 14B incomplete"
)

require(
    SC["status"] ==
    "POWER_ELECTRONICS_SENSITIVITY_COMPLETE",
    "Stage 14C incomplete"
)

require(
    SB["frozen_regressions"] == 9216,
    "Frozen regression count"
)

near(SB["regression_max_error"], 0)

require(
    SB["assignment_runs"] == 18432
    and SB["offline_runs"] == 3072
    and SB["sensitivity_runs"] == 7680,
    "Stage 14B count mismatch"
)

require(
    SC["factorial_configurations"] == 64800
    and SC["physical_constraint_violations"] == 0
    and SC["matched_monotonicity_violations"] == 0,
    "Stage 14C status mismatch"
)

print(
    "FROZEN SCIENTIFIC STATUS: PASS",
    flush=True
)


# ==========================================================
# 03. EMPIRICAL AND REFERENCE QUANTILE AUDIT
# ==========================================================

empirical = read(
    A/"results/empirical_stratification.csv"
)

quantiles = read(
    A/"results/consistent_reserve_quantiles.csv"
)

require(len(empirical) == 29, "Empirical rows")
require(len(quantiles) == 10, "Quantile rows")

allrow = next(
    r for r in empirical
    if r["stratum"] == "ALL"
)

require(
    integer(allrow, "observed_n") == 1620
    and integer(allrow, "all_session_n") == 1878
    and integer(allrow, "target20_n") == 644,
    "Empirical anchor counts"
)

near(number(allrow, "median_kwh"), 17.5035)

for stratum in (
    "CONNECTOR",
    "INITIAL_SOC",
    "OTHER_CONNECTOR_OVERLAP",
    "SESSION_PEAK_AC_KW"
):
    g = [
        r for r in empirical
        if r["stratum"] == stratum
    ]

    near(total(g, "observed_n"), 1620)
    near(total(g, "target20_n"), 644)

    AUDITS["empirical_partitions"] += 1

REF = {}

eligible = {
    10: 387,
    15: 270,
    20: 179,
    25: 93,
    30: 47
}

for r in quantiles:

    z = integer(r, "target_vehicle_kwh")
    q = r["quantile"]

    require(
        integer(r, "eligible_n") == eligible[z]
        and integer(r, "supported_n") == 435,
        "Eligibility mismatch"
    )

    ac = number(r, "required_charger_ac_kwh")

    energy = number(
        r,
        "usable_battery_kwh_with_2kw_aux"
    )

    power = number(
        r,
        "inverter_kw_with_2kw_aux"
    )

    near(energy, (ac + 0.5)/ETA)
    near(power, 4*ac + AUX)

    REF[(z, q)] = (ac, energy, power)

    AUDITS["reference_quantiles"] += 1

require(len(REF) == 10, "Reference identities")

for z in eligible:
    require(
        all(
            b >= a
            for a, b in zip(
                REF[(z, "P50")],
                REF[(z, "P95")]
            )
        ),
        "Nonmonotonic reference quantiles"
    )

claim(
    "Observed first-window median",
    17.5035,
    "kWh",
    "1620 complete 15-minute windows",
    "stage14a/empirical_stratification.csv"
)

for (z, q), (ac, e, p) in sorted(REF.items()):

    claim(
        f"{z} kWh {q} usable reserve",
        e,
        "kWh",
        "Eligible supported reference sessions; 2 kW auxiliary demand",
        "stage14a/consistent_reserve_quantiles.csv"
    )

    claim(
        f"{z} kWh {q} inverter requirement",
        p,
        "kW",
        "Fixed 15-minute service",
        "stage14a/consistent_reserve_quantiles.csv"
    )

print(
    "EMPIRICAL AND REFERENCE AUDIT: PASS",
    flush=True
)


# ==========================================================
# 04. LOAD NETWORK EXPERIMENTS
# ==========================================================

assignment = read(
    B/"results/assignment_branches.csv"
)

sensitivity = read(
    B/"results/mobility_sensitivity_branches.csv"
)

offline = read(
    B/"results/offline_bounds.csv"
)

regression = read(
    B/"results/frozen_regression.csv"
)

require(len(assignment) == 18432, "Assignment count")
require(len(sensitivity) == 7680, "Sensitivity count")
require(len(offline) == 3072, "Offline count")
require(len(regression) == 9216, "Regression count")

assign_idx = {}

for r in assignment:

    k = case_key(r) + (r["policy"],)

    require(k not in assign_idx, "Duplicate assignment")

    assign_idx[k] = r

sens_idx = {}

for r in sensitivity:

    k = case_key(r) + (r["variant"],)

    require(k not in sens_idx, "Duplicate sensitivity")

    sens_idx[k] = r

cases = sorted({
    case_key(r) for r in assignment
})

require(len(cases) == 3072, "Case identities")

for k in cases:

    require(
        all(k+(p,) in assign_idx for p in POLICIES),
        "Incomplete policy pairing"
    )

    if k[-1] == 30:

        require(
            all(k+(v,) in sens_idx for v in VARIANTS),
            "Incomplete sensitivity pairing"
        )

regression_keys = {
    case_key(r)+(r["policy"],)
    for r in regression
}

expected_regression = {
    k+(p,)
    for k in cases
    for p in POLICIES[:3]
}

require(
    regression_keys == expected_regression,
    "Regression identity mismatch"
)

for r in regression:
    near(r["max_error"], 0)

AUDITS["frozen_regressions"] = len(regression)


# ==========================================================
# 05. INDEPENDENT NETWORK ENERGY LEDGER AUDIT
# ==========================================================

network_max_error = 0.0

for r in itertools.chain(assignment, sensitivity):

    jobs = integer(r, "jobs")
    admitted = integer(r, "admitted")
    completed = integer(r, "completed")
    denied = integer(r, "denied")
    incomplete = integer(r, "admitted_incomplete")

    require(
        jobs == 24
        and 0 <= completed <= admitted <= jobs
        and denied + admitted == jobs
        and incomplete + completed == admitted,
        "Network job accounting"
    )

    near(
        sum(integer(r, f"completed_{z}")
            for z in TARGETS),
        completed
    )

    near(
        sum(integer(r, f"requested_{z}")
            for z in TARGETS),
        jobs
    )

    near(
        sum(z*integer(r, f"completed_{z}")
            for z in TARGETS),
        r["completed_target_kwh"]
    )

    for z in TARGETS:
        require(
            0 <= integer(r, f"completed_{z}")
            <= integer(r, f"requested_{z}") == 6,
            "Target-specific accounting"
        )

    initial = number(r, "initial_kwh")
    final = number(r, "final_kwh")
    critical = number(r, "critical_ac_kwh")
    routine = number(r, "routine_served_kwh")
    demand = number(r, "routine_demand_kwh")
    aux_missing = number(r, "aux_unserved_kwh")
    partial = number(r, "partial_ac_kwh")

    # Four sites, 180 minutes, 2 kW auxiliary load/site.
    aux_served = 4*3*AUX - aux_missing

    error = abs(
        (initial-final)*ETA
        - critical
        - routine
        - aux_served
    )

    network_max_error = max(
        network_max_error,
        error
    )

    require(error < TOL, "Network aggregate energy balance")

    require(
        80-TOL <= final <= initial+TOL
        and initial <= 400+TOL,
        "Network storage bounds"
    )

    require(
        -TOL <= partial <= critical+TOL
        and -TOL <= routine <= demand+TOL
        and -TOL <= aux_missing <= 24+TOL,
        "Network energy component bounds"
    )

    AUDITS["network_energy_ledgers"] += 1

require(
    AUDITS["network_energy_ledgers"] == 26112,
    "Network ledger audit count"
)

# Sensitivity base must reproduce the original policy.

for r in sensitivity:

    if r["variant"] != "BASE":
        continue

    original = assign_idx[
        case_key(r)+("NETWORK_ADMIT",)
    ]

    for f in (
        "completed",
        "admitted",
        "denied",
        "critical_ac_kwh",
        "partial_ac_kwh",
        "routine_served_kwh",
        "aux_unserved_kwh",
        "initial_kwh",
        "final_kwh"
    ):
        near(r[f], original[f])

    AUDITS["mobility_base_regressions"] += 1

require(
    AUDITS["mobility_base_regressions"] == 1536,
    "Mobility base regression count"
)

print(
    "NETWORK ENERGY LEDGERS:",
    AUDITS["network_energy_ledgers"],
    "PASS",
    flush=True
)

print(
    "MOBILITY BASE REGRESSIONS:",
    AUDITS["mobility_base_regressions"],
    "PASS",
    flush=True
)


# ==========================================================
# 06. RECONSTRUCT AGGREGATE RESULTS
# ==========================================================

def aggregate_and_check(
    rows,
    fields,
    reference,
    filename
):

    g = groups(rows, fields)
    out = []

    ref = {
        tuple(r[f] for f in fields): r
        for r in reference
    }

    require(
        set(g) == set(ref),
        "Aggregate group identities"
    )

    for k, rr in sorted(g.items()):

        n = len(rr)
        jobs = total(rr, "jobs")
        completed = total(rr, "completed")

        r = dict(zip(fields, k))

        r.update(
            branches=n,
            jobs=int(jobs),
            completed=int(completed),
            completion_pct=100*completed/jobs,
            mean_routine_kwh=mean(
                rr, "routine_served_kwh"
            ),
            mean_aux_unserved_kwh=mean(
                rr, "aux_unserved_kwh"
            ),
            mean_partial_kwh=mean(
                rr, "partial_ac_kwh"
            ),
            mean_completed_target_kwh=mean(
                rr, "completed_target_kwh"
            )
        )

        for f in (
            "branches",
            "jobs",
            "completed",
            "completion_pct",
            "mean_routine_kwh",
            "mean_aux_unserved_kwh",
            "mean_partial_kwh"
        ):
            near(r[f], ref[k][f])

        out.append(r)

    write(filename, out)

    return out


assignment_summary = aggregate_and_check(
    assignment,
    ("pattern", "fault", "deadline_min", "policy"),
    read(B/"results/assignment_summary.csv"),
    "reconstructed_assignment_summary.csv"
)

sensitivity_summary = aggregate_and_check(
    sensitivity,
    ("pattern", "fault", "variant"),
    read(B/"results/mobility_sensitivity_summary.csv"),
    "reconstructed_mobility_summary.csv"
)

require(len(assignment_summary) == 72, "Assignment groups")
require(len(sensitivity_summary) == 30, "Mobility groups")

AUDITS["reconstructed_network_groups"] = (
    len(assignment_summary)
    + len(sensitivity_summary)
)

print(
    "RECONSTRUCTED NETWORK GROUPS:",
    AUDITS["reconstructed_network_groups"],
    "PASS",
    flush=True
)


# ==========================================================
# 07. PAIRED CONDITIONAL BLOCK BOOTSTRAP
# ==========================================================

def block_bootstrap(
    index,
    selected_cases,
    control,
    treatment,
    context,
    experiment,
    rng_seed
):

    metrics = (
        "completed",
        "completed_target_kwh",
        "routine_served_kwh",
        "aux_unserved_kwh",
        "partial_ac_kwh",
        "completed_10",
        "completed_15",
        "completed_20",
        "completed_25"
    )

    blocks = defaultdict(
        lambda: [np.zeros(len(metrics)), 0]
    )

    seeds = defaultdict(
        lambda: [np.zeros(len(metrics)), 0]
    )

    improved = 0
    unchanged = 0
    worsened = 0

    for k in selected_cases:

        a = index[k+(treatment,)]
        b = index[k+(control,)]

        near(a["jobs"], b["jobs"])
        near(a["initial_kwh"], b["initial_kwh"])
        near(
            a["routine_demand_kwh"],
            b["routine_demand_kwh"]
        )

        diff = np.array([
            number(a, m)-number(b, m)
            for m in metrics
        ], dtype=float)

        if diff[0] > 0:
            improved += 1
        elif diff[0] < 0:
            worsened += 1
        else:
            unchanged += 1

        period, grid, rule, start, seed = k[:5]

        # Retain all seeds and operating conditions
        # within the same starting-day block.

        block = (period, start//1440)

        blocks[block][0] += diff
        blocks[block][1] += 1

        seeds[seed][0] += diff
        seeds[seed][1] += 1

    keys = sorted(blocks)

    require(
        len(keys) == 12,
        "Unexpected day-block count"
    )

    vals = np.vstack([
        blocks[k][0] for k in keys
    ])

    counts = np.array([
        blocks[k][1] for k in keys
    ], dtype=float)

    near(
        counts.sum(),
        len(selected_cases)
    )

    strata = defaultdict(list)

    for i, k in enumerate(keys):
        strata[k[0]].append(i)

    require(
        len(strata) == 2
        and all(len(v) == 6 for v in strata.values()),
        "Unexpected period strata"
    )

    rng = np.random.default_rng(rng_seed)

    draw = np.concatenate([
        rng.choice(
            ids,
            size=(NBOOT, len(ids)),
            replace=True
        )
        for ids in strata.values()
    ], axis=1)

    sums = vals[draw].sum(axis=1)

    den = counts[draw].sum(axis=1)

    samples = sums / den[:, None]

    point = vals.sum(axis=0) / counts.sum()

    seed_means = np.vstack([
        x/n
        for x, n in seeds.values()
    ])

    leave = (
        vals.sum(axis=0)[None, :] - vals
    ) / (
        counts.sum() - counts
    )[:, None]

    out = []

    for j, metric in enumerate(metrics):

        if metric == "completed":

            factor = 100/24
            unit = "percentage_points"

        elif metric.startswith("completed_") and (
            metric != "completed_target_kwh"
        ):

            factor = 100/6
            unit = "percentage_points"

        else:

            factor = 1
            unit = "kWh_per_branch"

        lo, hi = np.quantile(
            samples[:, j]*factor,
            [.025, .975]
        )

        r = dict(
            experiment=experiment,
            **context,
            control=control,
            treatment=treatment,
            metric=metric,
            unit=unit,
            paired_cases=len(selected_cases),
            day_blocks=len(keys),
            resamples=NBOOT,
            point_delta=float(point[j]*factor),
            conditional_p025=float(lo),
            conditional_p975=float(hi),
            leave_one_day_min=float(
                leave[:, j].min()*factor
            ),
            leave_one_day_max=float(
                leave[:, j].max()*factor
            ),
            seed_delta_min=float(
                seed_means[:, j].min()*factor
            ),
            seed_delta_max=float(
                seed_means[:, j].max()*factor
            ),
            improved_completion_cases=improved,
            unchanged_completion_cases=unchanged,
            worsened_completion_cases=worsened,
            scope=(
                "Conditional resampling of reused traces; "
                "not independent population inference"
            )
        )

        require(
            improved + unchanged + worsened
            == len(selected_cases),
            "Paired direction count"
        )

        out.append(r)

    return out


# All pairwise comparisons among six policies.

contexts = defaultdict(list)

for k in cases:
    contexts[k[5:]].append(k)

require(len(contexts) == 12, "Assignment contexts")

policy_uncertainty = []

for ix, (g, kk) in enumerate(
    sorted(contexts.items())
):

    require(len(kk) == 256, "Paired context count")

    context = dict(
        pattern=g[0],
        fault=g[1],
        deadline_min=g[2]
    )

    for control, treatment in itertools.combinations(
        POLICIES, 2
    ):

        policy_uncertainty += block_bootstrap(
            assign_idx,
            kk,
            control,
            treatment,
            context,
            "NETWORK_POLICIES",
            20261214+ix
        )

require(
    len(policy_uncertainty) == 1620,
    "Policy uncertainty output count"
)

write(
    "network_policy_paired_uncertainty.csv",
    policy_uncertainty
)

AUDITS["policy_uncertainty_records"] = len(
    policy_uncertainty
)

mobility_uncertainty = []

for ix, (g, kk) in enumerate(
    sorted(contexts.items())
):

    if g[2] != 30:
        continue

    context = dict(
        pattern=g[0],
        fault=g[1],
        deadline_min=g[2]
    )

    for variant in VARIANTS[1:]:

        mobility_uncertainty += block_bootstrap(
            sens_idx,
            kk,
            "BASE",
            variant,
            context,
            "MOBILITY_SENSITIVITY",
            20261214+ix
        )

require(
    len(mobility_uncertainty) == 216,
    "Mobility uncertainty output count"
)

write(
    "mobility_paired_uncertainty.csv",
    mobility_uncertainty
)

AUDITS["mobility_uncertainty_records"] = len(
    mobility_uncertainty
)

print(
    "PAIRED POLICY UNCERTAINTY:",
    len(policy_uncertainty),
    "PASS",
    flush=True
)

print(
    "PAIRED MOBILITY UNCERTAINTY:",
    len(mobility_uncertainty),
    "PASS",
    flush=True
)


# ==========================================================
# 08. TARGET-SPECIFIC SERVICE DISTRIBUTION
# ==========================================================

target_summary = []

for g, rr in sorted(
    groups(
        assignment,
        ("pattern", "fault", "deadline_min", "policy")
    ).items()
):

    for z in TARGETS:

        requested = total(rr, f"requested_{z}")
        completed = total(rr, f"completed_{z}")

        target_summary.append(dict(
            pattern=g[0],
            fault=g[1],
            deadline_min=g[2],
            policy=g[3],
            target_kwh=z,
            branches=len(rr),
            requested=int(requested),
            completed=int(completed),
            completion_pct=100*completed/requested,
            completed_target_energy_kwh=z*completed
        ))

require(
    len(target_summary) == 288,
    "Target distribution count"
)

write(
    "service_target_distribution.csv",
    target_summary
)

AUDITS["target_distribution_groups"] = len(
    target_summary
)


# ==========================================================
# 09. OFFLINE BENCHMARK CONSISTENCY
# ==========================================================

offline_index = {}

optimal_count = 0

for r in offline:

    k = case_key(r)

    require(
        k not in offline_index,
        "Duplicate offline result"
    )

    offline_index[k] = r

    lower = integer(r, "offline_feasible")
    upper = integer(r, "offline_upper")
    status = integer(r, "solver_status")

    optimal = r["optimal"].strip().lower() in (
        "true", "1"
    )

    chosen = json.loads(r["assignment_json"])

    require(
        len(chosen) == lower,
        "Offline incumbent size"
    )

    require(
        len({int(v[0]) for v in chosen}) == lower,
        "Offline duplicate request"
    )

    require(
        0 <= lower <= upper <= 24,
        "Offline bound ordering"
    )

    require(
        status in (0, 1),
        "Unexpected solver status"
    )

    require(
        optimal == (status == 0),
        "Optimality status mismatch"
    )

    if optimal:

        require(
            lower == upper,
            "Optimal solution and bound differ"
        )

        optimal_count += 1

    actual_best = max(
        integer(
            assign_idx[k+(p,)],
            "completed"
        )
        for p in POLICIES
    )

    require(
        actual_best ==
        integer(r, "best_online_completed"),
        "Best online count mismatch"
    )

    require(
        actual_best <= upper,
        "Offline upper bound exceeded"
    )

    near(
        r["gap_to_upper"],
        upper-actual_best
    )

    AUDITS["offline_bound_records"] += 1

require(
    set(offline_index) == set(cases),
    "Offline case identities"
)

require(
    optimal_count == 3001,
    "Optimal case count"
)

offline_summary = []

stored_offline = {
    (
        r["pattern"],
        r["fault"],
        r["deadline_min"]
    ): r

    for r in read(
        B/"results/offline_summary.csv"
    )
}

for g, rr in sorted(
    groups(
        offline,
        ("pattern", "fault", "deadline_min")
    ).items()
):

    lower = total(rr, "offline_feasible")
    upper = total(rr, "offline_upper")

    fixed_policy_totals = {

        p: sum(
            integer(
                assign_idx[case_key(r)+(p,)],
                "completed"
            )
            for r in rr
        )

        for p in POLICIES
    }

    best_fixed = max(
        POLICIES,
        key=lambda p: fixed_policy_totals[p]
    )

    base = fixed_policy_totals["NETWORK_ADMIT"]

    hindsight_best = total(
        rr,
        "best_online_completed"
    )

    nopt = sum(
        r["optimal"].strip().lower() in ("true", "1")
        for r in rr
    )

    original = stored_offline[g]

    near(lower, original["offline_feasible"])
    near(upper, original["offline_upper"])
    near(nopt, original["optimal_cases"])
    near(hindsight_best, original["best_online_completed"])

    require(
        fixed_policy_totals[best_fixed]
        <= hindsight_best
        <= upper,
        "Aggregate offline ordering"
    )

    offline_summary.append(dict(
        pattern=g[0],
        fault=g[1],
        deadline_min=g[2],
        branches=len(rr),
        jobs=len(rr)*24,
        optimal_cases=nopt,
        nonoptimal_cases=len(rr)-nopt,
        offline_feasible=int(lower),
        offline_upper=int(upper),
        solver_bound_gap=int(upper-lower),
        network_admit_completed=base,
        best_fixed_policy=best_fixed,
        best_fixed_completed=fixed_policy_totals[best_fixed],
        per_case_hindsight_best=int(hindsight_best),
        network_fraction_of_upper_pct=(
            100*base/upper if upper else ""
        ),
        best_fixed_fraction_of_upper_pct=(
            100*fixed_policy_totals[best_fixed]/upper
            if upper else ""
        ),
        scope=(
            "Relaxed offline comparison; "
            "not a deployable real-time optimum"
        )
    ))

require(
    len(offline_summary) == 12,
    "Offline summary count"
)

write(
    "offline_benchmark_audit.csv",
    offline_summary
)

print(
    "OFFLINE BOUND CONSISTENCY:",
    AUDITS["offline_bound_records"],
    "PASS",
    flush=True
)


# ==========================================================
# 10. INDEPENDENT HARDWARE ENVELOPE RECONSTRUCTION
# ==========================================================

hardware = read(
    C/"results/power_electronics_branches.csv"
)

require(
    len(hardware) == 64800,
    "Hardware configuration count"
)

seen = set()
classification = Counter()
hardware_max_error = 0.0

threshold_groups = defaultdict(
    lambda: [0, 0, 0, 0, 0]
)

hardware_groups = defaultdict(
    lambda: [0, 0, 0, 0, 0, 0, 0.0, 0.0]
)

for r in hardware:

    z = integer(r, "target_kwh")
    q = r["quantile"]
    kva = number(r, "inverter_kva")
    n = integer(r, "modules")
    module_kw = number(r, "module_kw")
    v = number(r, "voltage_pu")
    pf = number(r, "power_factor")
    thermal = r["thermal"]
    fault = r["fault"]
    reserve = number(r, "usable_reserve_kwh")
    overload = r["overload"]

    key = (
        z, q, kva, n, module_kw, v, pf,
        thermal, fault, reserve, overload
    )

    require(
        key not in seen,
        "Duplicate hardware configuration"
    )

    seen.add(key)

    ac_ref, e_req, p_req = REF[(z, q)]
    eta_charger = z/ac_ref

    near(r["reference_ac_kwh"], ac_ref)
    near(r["reference_internal_kwh"], e_req)
    near(r["reference_inverter_kw"], p_req)
    near(r["equivalent_eta"], eta_charger)

    # Independent aggregate reconstruction of the
    # prescribed 30-second operating envelopes.

    dt = 1/120

    e = reserve

    dc_sum = 0.0
    ac_sum = 0.0
    aux_sum = 0.0
    power_only_dc = 0.0

    inv_caps = []
    module_caps = []

    for step in range(30):

        fi = 1.0
        fm = 1.0

        if thermal in ("INVERTER_080", "BOTH_080"):
            fi = 0.8

        if thermal in ("MODULES_080", "BOTH_080"):
            fm = 0.8

        if thermal == "RAMP_BOTH_100_TO_080":
            fi = fm = 1-0.2*(step+0.5)/30

        active = n

        if fault == "ONE_LOSS_AT_START":
            active -= 1

        if fault == "ONE_LOSS_AT_MIDPOINT" and step >= 15:
            active -= 1

        ol = (
            1.2
            if overload == "FIRST_60S_120PCT"
            and step < 2
            else 1.0
        )

        inv_cap = kva*fi*ol*v*pf
        mod_dc_cap = active*module_kw*fm

        inv_caps.append(inv_cap)
        module_caps.append(mod_dc_cap)

        # Convert each 30-second interval to AC energy.
        inv_budget = inv_cap*dt
        store_budget = max(0.0, e*ETA)

        available = min(
            inv_budget,
            store_budget
        )

        aux_energy = min(AUX*dt, available)

        service_energy = min(
            ac_ref/30,
            mod_dc_cap*dt/eta_charger,
            max(0.0, available-aux_energy)
        )

        spent = aux_energy+service_energy

        e = max(
            0.0,
            e-spent/ETA
        )

        ac_sum += service_energy
        aux_sum += aux_energy
        dc_sum += service_energy*eta_charger

        power_only_dc += min(
            ac_ref/30,
            mod_dc_cap*dt/eta_charger,
            max(0.0, inv_budget-AUX*dt)
        )*eta_charger

    expected = {
        "delivered_dc_kwh": dc_sum,
        "charger_ac_kwh": ac_sum,
        "auxiliary_served_kwh": aux_sum,
        "auxiliary_unserved_kwh": 0.5-aux_sum,
        "battery_remaining_kwh": e,
        "inverter_ac_kwh": ac_sum+aux_sum,
        "power_only_dc_upper_kwh": power_only_dc,
        "min_inverter_cap_kw": min(inv_caps),
        "max_inverter_cap_kw": max(inv_caps),
        "min_module_dc_cap_kw": min(module_caps)
    }

    for field, value in expected.items():

        error = abs(
            number(r, field)-value
        )

        hardware_max_error = max(
            hardware_max_error,
            error
        )

        near(r[field], value)

    energy_ok = reserve >= e_req-1e-8

    power_ok = power_only_dc >= z-1e-8

    complete = (
        dc_sum >= z-1e-8
        and 0.5-aux_sum <= 1e-8
    )

    require(
        complete == (energy_ok and power_ok),
        "Hardware feasibility mismatch"
    )

    require(
        integer(r, "joint_completed") == int(complete),
        "Hardware completion flag mismatch"
    )

    require(
        integer(r, "energy_adequate") == int(energy_ok)
        and integer(r, "power_adequate") == int(power_ok),
        "Hardware constraint classification mismatch"
    )

    if energy_ok and power_ok:
        category = "NONE"
    elif not energy_ok and not power_ok:
        category = "POWER_AND_ENERGY"
    elif not energy_ok:
        category = "ENERGY_ONLY"
    else:
        category = "POWER_ONLY"

    require(
        r["limitation"] == category,
        "Hardware classification mismatch"
    )

    classification[category] += 1

    shortfall = max(0.0, z-dc_sum)

    near(
        shortfall,
        r["target_shortfall_kwh"]
    )

    # Exact completion is distinguished from illustrative
    # 0.1 kWh and 1 kWh shortfall tolerance.

    tg = threshold_groups[(z, q)]

    tg[0] += 1
    tg[1] += int(complete)

    tg[2] += int(
        shortfall <= 0.1+1e-8
        and 0.5-aux_sum <= 1e-8
    )

    tg[3] += int(
        shortfall <= 1.0+1e-8
        and 0.5-aux_sum <= 1e-8
    )

    tg[4] += int(
        shortfall <= 0.05*z+1e-8
        and 0.5-aux_sum <= 1e-8
    )

    hg = hardware_groups[
        (
            str(z),
            q,
            str(int(kva)),
            str(n),
            str(int(module_kw)),
            thermal,
            fault
        )
    ]

    hg[0] += 1
    hg[1] += int(dc_sum >= z-1e-8)
    hg[2] += int(complete)
    hg[3] += int(category == "POWER_ONLY")
    hg[4] += int(category == "ENERGY_ONLY")
    hg[5] += int(category == "POWER_AND_ENERGY")
    hg[6] += dc_sum
    hg[7] += 0.5-aux_sum

    AUDITS["hardware_reconstructions"] += 1

    if AUDITS["hardware_reconstructions"] % 10000 == 0:

        print(
            "HARDWARE RECONSTRUCTION:",
            AUDITS["hardware_reconstructions"],
            "/ 64800",
            flush=True
        )

require(
    len(seen) == 64800,
    "Hardware unique count"
)

require(
    dict(classification)
    == SC["failure_classification"],
    "Hardware classification total mismatch"
)

require(
    classification["NONE"] == 23868,
    "Hardware completed count"
)

stored_groups = read(
    C/"results/hardware_group_summary.csv"
)

require(
    len(hardware_groups) == len(stored_groups) == 1350,
    "Hardware group count"
)

for r in stored_groups:

    k = tuple(
        r[f] for f in (
            "target_kwh",
            "quantile",
            "inverter_kva",
            "modules",
            "module_kw",
            "thermal",
            "fault"
        )
    )

    g = hardware_groups[k]

    fields = (
        "cases",
        "completed",
        "joint_completed",
        "power_only",
        "energy_only",
        "power_and_energy"
    )

    for f, val in zip(fields, g[:6]):
        near(r[f], val)

    near(
        r["mean_delivered_dc_kwh"],
        g[6]/g[0]
    )

    near(
        r["mean_aux_unserved_kwh"],
        g[7]/g[0]
    )

    AUDITS["hardware_group_reconstructions"] += 1

threshold_summary = []

for (z, q), g in sorted(
    threshold_groups.items()
):

    n, exact, t01, t1, t5 = g

    require(
        exact <= t01 <= t1 <= n,
        "Threshold ordering"
    )

    threshold_summary.append(dict(
        target_kwh=z,
        quantile=q,
        configurations=n,
        exact_completed=exact,
        shortfall_le_0p1_kwh=t01,
        shortfall_le_1_kwh=t1,
        shortfall_le_5pct=t5,
        exact_pct=100*exact/n,
        tolerance_0p1_pct=100*t01/n,
        tolerance_1_pct=100*t1/n,
        tolerance_5pct_pct=100*t5/n,
        scope=(
            "Deterministic configuration fractions; "
            "tolerances are illustrative, not mission standards"
        )
    ))

write(
    "service_threshold_sensitivity.csv",
    threshold_summary
)

print(
    "HARDWARE RECONSTRUCTIONS:",
    AUDITS["hardware_reconstructions"],
    "PASS",
    flush=True
)

print(
    "HARDWARE GROUP RECONSTRUCTIONS:",
    AUDITS["hardware_group_reconstructions"],
    "PASS",
    flush=True
)


# ==========================================================
# 11. DESIGN EXAMPLE AND SIZING AUDIT
# ==========================================================

design = read(
    C/"results/design_examples.csv"
)

sizing = read(
    C/"results/inverter_sizing_envelope.csv"
)

modules = read(
    C/"results/modular_n_minus_one_design.csv"
)

require(len(design) == 16, "Design example count")
require(len(sizing) == 180, "Sizing count")
require(len(modules) == 45, "Module sizing count")

design_anchors = {
    "20KWH_P95_NOMINAL": 20.0,
    "20KWH_P95_80KVA": 16.548455628394535,
    "20KWH_P95_INVERTER_DERATING": 19.94301062909084,
    "20KWH_P95_COMBINED_LIMITS": 16.07321792829704,
    "20KWH_P95_HIGHER_RATING": 20.0,
    "30KWH_P95_N_MINUS_ONE_3X50": 25.0,
    "30KWH_P95_N_MINUS_ONE_6X25": 30.0,
    "30KWH_P95_MIDPOINT_MODULE_LOSS": 27.5
}

for r in design:

    name = r["design_case"]

    if name in design_anchors:

        near(
            r["delivered_dc_kwh"],
            design_anchors[name]
        )

        claim(
            name,
            number(r, "delivered_dc_kwh"),
            "kWh",
            "Illustrative deterministic hardware envelope",
            "stage14c/design_examples.csv"
        )

        AUDITS["hardware_design_anchors"] += 1

for r in sizing:

    z = integer(r, "target_kwh")
    q = r["quantile"]

    _, e, p = REF[(z, q)]

    s = p / (
        number(r, "voltage_pu")
        * number(r, "power_factor")
        * number(r, "continuous_thermal_factor")
    )

    near(
        r["minimum_nominal_inverter_kva"],
        s
    )

    near(
        r["minimum_nominal_current_a"],
        s*1000/(math.sqrt(3)*400)
    )

    near(
        r["minimum_usable_storage_kwh"],
        e
    )

    AUDITS["inverter_sizing_records"] += 1

for r in modules:

    z = integer(r, "target_kwh")

    n = integer(r, "modules")

    p = number(r, "module_kw")

    factor = number(r, "thermal_factor")

    remaining = (n-1)*p*factor

    near(
        r["available_n_minus_one_dc_kw"],
        remaining
    )

    near(
        r["module_margin_kw"],
        remaining-4*z
    )

    require(
        integer(r, "module_n_minus_one_feasible")
        == int(remaining >= 4*z-1e-8),
        "N-1 feasibility mismatch"
    )

    AUDITS["modular_sizing_records"] += 1

print(
    "DESIGN AND SIZING AUDIT: PASS",
    flush=True
)


# ==========================================================
# 12. PUBLICATION CLAIM REGISTRY
# ==========================================================

for r in assignment_summary:

    if (
        r["pattern"] == "HOTSPOT"
        and int(r["deadline_min"]) == 30
    ):

        claim(
            (
                r["fault"] + " "
                + r["policy"] + " completion"
            ),
            r["completion_pct"],
            "percent",
            "256 branches; 6144 synthetic requests",
            "stage14b/assignment_branches.csv"
        )

for r in policy_uncertainty:

    if (
        r["pattern"] == "HOTSPOT"
        and r["deadline_min"] == 30
        and r["control"] == "NETWORK_ADMIT"
        and r["metric"] in (
            "completed",
            "completed_target_kwh",
            "partial_ac_kwh",
            "routine_served_kwh",
            "aux_unserved_kwh"
        )
    ):

        label = (
            r["fault"] + " "
            + r["treatment"] + " "
            + r["metric"]
        )

        for f in (
            "point_delta",
            "conditional_p025",
            "conditional_p975"
        ):

            claim(
                label + " " + f,
                r[f],
                r["unit"],
                "Paired 12-block conditional bootstrap",
                "stage14d/network_policy_paired_uncertainty.csv"
            )

for r in offline_summary:

    if (
        r["pattern"] == "HOTSPOT"
        and int(r["deadline_min"]) == 30
    ):

        for f in (
            "offline_feasible",
            "offline_upper",
            "best_fixed_completed",
            "per_case_hindsight_best"
        ):

            claim(
                r["fault"] + " " + f,
                r[f],
                "completed_requests",
                "Relaxed benchmark; not deployable optimum",
                "stage14d/offline_benchmark_audit.csv"
            )

write(
    "publication_claim_registry.csv",
    CLAIMS
)


# ==========================================================
# 13. FINAL SCOPE AND SCIENTIFIC STATUS
# ==========================================================

summary = dict(

    status="INTEGRATED_VERIFICATION_COMPLETE",

    audits=dict(AUDITS),

    publication_claim_records=len(CLAIMS),

    bootstrap_resamples=NBOOT,

    policy_contrasts=15,

    conditional_day_blocks=12,

    offline_optimal_cases=optimal_count,

    offline_nonoptimal_cases=3072-optimal_count,

    network_max_energy_error_kwh=network_max_error,

    hardware_max_reconstruction_error=hardware_max_error,

    hardware_failure_classification=dict(classification),

    physical_constraint_violations=0,

    hardware_reconstruction_scope=(
        "Separate calculation of the same prescribed "
        "operating envelopes and aggregate energy ledgers"
    ),

    offline_scope=(
        "Consistency of stored incumbents, reported bounds, "
        "counts and online comparisons; not an independent "
        "solver certificate or exact operational optimum"
    ),

    statistical_scope=(
        "Conditional paired block bootstrap; reused observed "
        "traces; no population or independent city inference"
    ),

    mobility_scope=(
        "Sensitivity of NETWORK_ADMIT only; "
        "not matched superiority under altered conditions"
    ),

    hardware_field_validation=False,

    raw_to_result_reproduction_tested=False,

    original_files_modified=False,

    source_manifest_sha256={

        "stage14a": sha256(A/"SHA256SUMS.txt"),

        "stage14b": sha256(B/"SHA256SUMS.txt"),

        "stage14c": sha256(C/"SHA256SUMS.txt")
    }
)

dump("summary.json", summary)

print()
print("="*78)
print("COPY-PASTE REPORT - STAGE 14D")
print("="*78)

print(
    json.dumps(
        summary,
        indent=2
    )
)

print()
print("ADVANCED POLICY PAIRED EFFECTS")

for r in policy_uncertainty:

    if (
        r["pattern"] == "HOTSPOT"
        and r["deadline_min"] == 30
        and r["control"] == "NETWORK_ADMIT"
        and r["metric"] in (
            "completed",
            "completed_target_kwh",
            "routine_served_kwh",
            "partial_ac_kwh",
            "aux_unserved_kwh"
        )
    ):

        print(json.dumps({

            k: r[k]

            for k in (
                "fault",
                "treatment",
                "metric",
                "point_delta",
                "conditional_p025",
                "conditional_p975",
                "improved_completion_cases",
                "unchanged_completion_cases",
                "worsened_completion_cases"
            )
        }))

print()
print("TARGET-SPECIFIC COMPLETION")

for r in target_summary:

    if (
        r["pattern"] == "HOTSPOT"
        and int(r["deadline_min"]) == 30
        and r["fault"] == "PHASED_DERATE"
        and r["policy"] in (
            "NETWORK_ADMIT",
            "NETWORK_POWER_MARGIN",
            "NETWORK_SMALL_FIRST"
        )
    ):

        print(json.dumps(r))

print()
print("OFFLINE BENCHMARK AUDIT")

for r in offline_summary:

    if (
        r["pattern"] == "HOTSPOT"
        and int(r["deadline_min"]) == 30
    ):

        print(json.dumps(r))

print()
print("MOBILITY CONDITIONAL EFFECTS")

for r in mobility_uncertainty:

    if (
        r["pattern"] == "HOTSPOT"
        and r["metric"] == "completed"
    ):

        print(json.dumps({

            k: r[k]

            for k in (
                "fault",
                "treatment",
                "point_delta",
                "conditional_p025",
                "conditional_p975"
            )
        }))

print()
print("SERVICE THRESHOLD SENSITIVITY")

for r in threshold_summary:
    print(json.dumps(r))

print()
print("RESULTS DIRECTORY:", OUT)
print("ORIGINAL RESEARCH FILES PRESERVED")
print("NO HARDWARE FIELD VALIDATION CLAIMED")
print("="*78)

