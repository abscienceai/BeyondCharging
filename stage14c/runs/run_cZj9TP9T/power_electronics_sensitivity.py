
"""
Community Charging Reserves
Stage 14C - Power Electronics Sensitivity

Measurement-informed reference service requirements.
AC-coupled storage inverter.
Modular AC/DC charging architecture.

Deterministic engineering envelope analysis.

No hardware measurements or transient stability claims.
No external data downloads.
No modifications to frozen research outputs.
"""

import csv
import json
import math
import hashlib
import itertools
import sys

from pathlib import Path
from collections import defaultdict, Counter


ROOT = Path(sys.argv[1]).resolve()

RUN = Path(sys.argv[2]).resolve()

A = Path(sys.argv[3]).resolve()

B = Path(sys.argv[4]).resolve()

OUT = RUN / "results"

OUT.mkdir(parents=True, exist_ok=True)


# ============================================================
# 01. CONSTANTS AND EXPERIMENT CONFIGURATION
# ============================================================

ETA_STORAGE = 0.95

AUX_KW = 2.0

VOLTAGE_LL = 400.0

DURATION_MIN = 15

STEP_SECONDS = 30

STEPS = DURATION_MIN * 60 // STEP_SECONDS

DT_H = STEP_SECONDS / 3600.0

DURATION_H = DURATION_MIN / 60.0

TOL = 1e-8

TARGETS = [10, 15, 20, 25, 30]

QUANTILES = ["P50", "P95"]

INVERTERS = [80, 120, 160]

MODULES = [
    (3, 50),
    (6, 25),
    (4, 50)
]

VOLTAGES = [0.8, 0.9, 1.0]

POWER_FACTORS = [0.9, 1.0]

THERMAL = [
    "NOMINAL",
    "INVERTER_080",
    "MODULES_080",
    "BOTH_080",
    "RAMP_BOTH_100_TO_080"
]

FAULTS = [
    "NO_LOSS",
    "ONE_LOSS_AT_START",
    "ONE_LOSS_AT_MIDPOINT"
]

RESERVES = [15, 25, 40, 60]

OVERLOADS = [
    "CONTINUOUS_ONLY",
    "FIRST_60S_120PCT"
]


# ============================================================
# 02. GENERAL UTILITIES
# ============================================================

def require(ok, message):

    if not ok:

        raise RuntimeError(str(message))


def near(a, b, tol=TOL):

    require(

        abs(float(a) - float(b)) <= tol,

        f"Expected {b}, observed {a}"
    )


def digest(path):

    h = hashlib.sha256()

    with path.open("rb") as f:

        for block in iter(
            lambda: f.read(1024 * 1024),
            b""
        ):

            h.update(block)

    return h.hexdigest()


def load_csv(path):

    with path.open(
        newline="",
        encoding="utf-8-sig"
    ) as f:

        return list(csv.DictReader(f))


def write_csv(name, rows):

    require(bool(rows), f"Empty output: {name}")

    fields = list(rows[0])

    with (OUT / name).open(
        "w",
        newline="",
        encoding="utf-8"
    ) as f:

        writer = csv.DictWriter(
            f,
            fieldnames=fields
        )

        writer.writeheader()

        writer.writerows(rows)


def save_json(name, obj):

    (OUT / name).write_text(

        json.dumps(
            obj,
            indent=2,
            allow_nan=False
        ) + "\n",

        encoding="utf-8"
    )


# ============================================================
# 03. FROZEN SCIENTIFIC INPUTS
# ============================================================

summary_a_path = A / "results/summary.json"

summary_b_path = B / "results/summary.json"

quantile_path = A / "results/consistent_reserve_quantiles.csv"

summary_a = json.loads(summary_a_path.read_text())

summary_b = json.loads(summary_b_path.read_text())

require(

    summary_a["status"]
    == "EXTENDED_ANALYSIS_COMPLETE",

    "Stage 14A incomplete"
)

require(

    summary_b["status"]
    == "EXTENDED_ASSIGNMENT_COMPLETE",

    "Stage 14B incomplete"
)

require(

    summary_b["frozen_regressions"] == 9216,

    "Frozen regression count"
)

near(

    summary_b["regression_max_error"],
    0.0
)

require(

    summary_b["assignment_runs"] == 18432,

    "Assignment run count"
)

require(

    summary_b["offline_runs"] == 3072,

    "Offline benchmark count"
)

require(

    summary_b["sensitivity_runs"] == 7680,

    "Mobility sensitivity count"
)

source_rows = load_csv(quantile_path)

require(

    len(source_rows) == 10,

    "Reference quantile row count"
)

REF = {}

expected_eligible = {

    10: 387,

    15: 270,

    20: 179,

    25: 93,

    30: 47
}

for row in source_rows:

    target = int(row["target_vehicle_kwh"])

    quantile = row["quantile"]

    key = (target, quantile)

    require(

        key not in REF,

        "Duplicate service reference"
    )

    q_ac = float(
        row["required_charger_ac_kwh"]
    )

    e_internal = float(
        row["usable_battery_kwh_with_2kw_aux"]
    )

    p_ac = float(
        row["inverter_kw_with_2kw_aux"]
    )

    eligible = int(row["eligible_n"])

    supported = int(row["supported_n"])

    require(

        eligible == expected_eligible[target],

        "Reference eligibility mismatch"
    )

    require(

        supported == 435,

        "Supported cohort mismatch"
    )

    near(

        e_internal,

        (
            q_ac + AUX_KW * DURATION_H
        ) / ETA_STORAGE
    )

    near(

        p_ac,

        q_ac / DURATION_H + AUX_KW
    )

    # Service-specific equivalent AC/DC efficiency.
    #
    # This is a constant-energy approximation derived
    # from the reference service requirement.
    # It is not a converter efficiency map.

    eta_equivalent = target / q_ac

    require(

        0 < eta_equivalent <= 1,

        "Invalid equivalent conversion efficiency"
    )

    REF[key] = {

        "target_kwh": target,

        "quantile": quantile,

        "required_ac_kwh": q_ac,

        "required_internal_kwh": e_internal,

        "required_inverter_kw": p_ac,

        "equivalent_eta": eta_equivalent,

        "eligible_n": eligible,

        "supported_n": supported
    }


require(

    set(REF) == set(

        itertools.product(
            TARGETS,
            QUANTILES
        )
    ),

    "Missing reference service"
)

near(

    REF[(20, "P95")]["required_inverter_kw"],

    96.26861545456165
)

near(

    REF[(20, "P95")]["required_internal_kwh"],

    25.333846172253068
)

print(

    "FROZEN SCIENTIFIC INPUTS: PASS",

    flush=True
)

print(

    "REFERENCE SERVICE REQUIREMENTS: 10/10 PASS",

    flush=True
)


# ============================================================
# 04. THERMAL OPERATING ENVELOPES
# ============================================================

def thermal_factors(profile, step):

    if profile == "NOMINAL":

        return 1.0, 1.0

    if profile == "INVERTER_080":

        return 0.8, 1.0

    if profile == "MODULES_080":

        return 1.0, 0.8

    if profile == "BOTH_080":

        return 0.8, 0.8

    if profile == "RAMP_BOTH_100_TO_080":

        # Prescribed envelope, not a thermal ODE.
        # Midpoint discretization of a linear ramp.

        fraction = (step + 0.5) / STEPS

        factor = 1.0 - 0.2 * fraction

        return factor, factor

    raise RuntimeError(profile)


def active_modules(n, fault, step):

    if fault == "NO_LOSS":

        return n

    if fault == "ONE_LOSS_AT_START":

        return n - 1

    if fault == "ONE_LOSS_AT_MIDPOINT":

        return n - int(step >= STEPS // 2)

    raise RuntimeError(fault)


def overload_factor(mode, step):

    if mode == "CONTINUOUS_ONLY":

        return 1.0

    if mode == "FIRST_60S_120PCT":

        return (

            1.2

            if step * STEP_SECONDS < 60

            else 1.0
        )

    raise RuntimeError(mode)


# ============================================================
# 05. PHYSICAL POWER AND ENERGY MODEL
# ============================================================

def simulate(

    target,

    quantile,

    inverter_kva,

    n_modules,

    module_kw,

    voltage_pu,

    power_factor,

    thermal,

    fault,

    reserve_kwh,

    overload
):

    ref = REF[(target, quantile)]

    eta_charger = ref["equivalent_eta"]

    requested_dc_kw = target / DURATION_H

    requested_ac_kw = (

        requested_dc_kw / eta_charger
    )

    voltage_v = VOLTAGE_LL * voltage_pu

    # Balanced three-phase aggregate equivalent.
    #
    # Rated apparent power determines the nominal
    # line-current limit at rated voltage.

    rated_current_a = (

        inverter_kva * 1000.0

        /

        (math.sqrt(3.0) * VOLTAGE_LL)
    )

    battery_remaining = float(reserve_kwh)

    delivered_dc = 0.0

    charger_ac = 0.0

    auxiliary_served = 0.0

    auxiliary_unserved = 0.0

    inverter_ac = 0.0

    unlimited_battery_dc = 0.0

    max_current = 0.0

    max_current_limit_ratio = 0.0

    max_step_error = 0.0

    min_inverter_cap = float("inf")

    min_module_cap = float("inf")

    max_inverter_cap = 0.0

    binding = Counter()

    for step in range(STEPS):

        factor_inv, factor_mod = (

            thermal_factors(
                thermal,
                step
            )
        )

        n_active = active_modules(

            n_modules,
            fault,
            step
        )

        temporary_multiplier = overload_factor(

            overload,
            step
        )

        current_limit_a = (

            rated_current_a

            * factor_inv

            * temporary_multiplier
        )

        # AC active-power envelope:
        #
        # P <= sqrt(3) V_LL I_limit PF
        #
        # The short overload allowance is illustrative.
        # No actual product overload rating is assumed.

        current_limited_kw = (

            math.sqrt(3.0)

            * voltage_v

            * current_limit_a

            * power_factor

            / 1000.0
        )

        rating_limited_kw = (

            inverter_kva

            * factor_inv

            * temporary_multiplier
        )

        inverter_cap_kw = min(

            current_limited_kw,

            rating_limited_kw
        )

        # Charger modules are rated on their DC side.

        module_dc_cap_kw = (

            n_active

            * module_kw

            * factor_mod
        )

        module_ac_cap_kw = (

            module_dc_cap_kw / eta_charger
        )

        battery_ac_cap_kw = max(

            0.0,

            battery_remaining

            * ETA_STORAGE

            / DT_H
        )

        # Auxiliary demand has instantaneous priority.

        aux_kw = min(

            AUX_KW,

            inverter_cap_kw,

            battery_ac_cap_kw
        )

        inverter_margin = max(

            0.0,

            inverter_cap_kw - aux_kw
        )

        battery_margin = max(

            0.0,

            battery_ac_cap_kw - aux_kw
        )

        caps = {

            "SERVICE_REQUEST": requested_ac_kw,

            "INVERTER": inverter_margin,

            "CHARGER_MODULES": module_ac_cap_kw,

            "BATTERY_ENERGY": battery_margin
        }

        service_ac_kw = min(
            caps.values()
        )

        service_dc_kw = (

            service_ac_kw * eta_charger
        )

        # Fixed-rate service profile.
        #
        # No post-disturbance catch-up above the
        # requested service rate is permitted.

        total_ac_kw = (

            aux_kw + service_ac_kw
        )

        internal_draw = (

            total_ac_kw

            * DT_H

            / ETA_STORAGE
        )

        before = battery_remaining

        battery_remaining -= internal_draw

        require(

            battery_remaining >= -TOL,

            "Negative usable battery energy"
        )

        battery_remaining = max(

            0.0,

            battery_remaining
        )

        step_error = abs(

            before

            - battery_remaining

            - internal_draw
        )

        max_step_error = max(

            max_step_error,

            step_error
        )

        actual_current_a = (

            total_ac_kw * 1000.0

            /

            (

                math.sqrt(3.0)

                * voltage_v

                * power_factor
            )
        )

        require(

            actual_current_a

            <= current_limit_a + TOL,

            "Inverter current violation"
        )

        require(

            total_ac_kw

            <= inverter_cap_kw + TOL,

            "Inverter active power violation"
        )

        require(

            service_dc_kw

            <= module_dc_cap_kw + TOL,

            "Module DC power violation"
        )

        require(

            service_dc_kw

            <= requested_dc_kw + TOL,

            "Service rate violation"
        )

        # Independent power-only service envelope.
        #
        # Assumes unlimited storage energy while
        # retaining inverter and module restrictions.

        power_only_ac_kw = min(

            requested_ac_kw,

            max(
                0.0,
                inverter_cap_kw - AUX_KW
            ),

            module_ac_cap_kw
        )

        unlimited_battery_dc += (

            power_only_ac_kw

            * eta_charger

            * DT_H
        )

        delivered_dc += (

            service_dc_kw * DT_H
        )

        charger_ac += (

            service_ac_kw * DT_H
        )

        inverter_ac += (

            total_ac_kw * DT_H
        )

        auxiliary_served += (

            aux_kw * DT_H
        )

        auxiliary_unserved += (

            (AUX_KW - aux_kw) * DT_H
        )

        max_current = max(

            max_current,

            actual_current_a
        )

        max_current_limit_ratio = max(

            max_current_limit_ratio,

            actual_current_a / current_limit_a
        )

        min_inverter_cap = min(

            min_inverter_cap,

            inverter_cap_kw
        )

        max_inverter_cap = max(

            max_inverter_cap,

            inverter_cap_kw
        )

        min_module_cap = min(

            min_module_cap,

            module_dc_cap_kw
        )

        if service_ac_kw < requested_ac_kw - TOL:

            for label, cap in caps.items():

                if (

                    label != "SERVICE_REQUEST"

                    and abs(

                        cap - service_ac_kw

                    ) <= TOL
                ):

                    binding[label] += 1


    # --------------------------------------------------------
    # Independent conservation and feasibility checks
    # --------------------------------------------------------

    storage_balance_error = abs(

        reserve_kwh

        - battery_remaining

        - inverter_ac / ETA_STORAGE
    )

    ac_balance_error = abs(

        inverter_ac

        - charger_ac

        - auxiliary_served
    )

    conversion_balance_error = abs(

        delivered_dc

        - charger_ac * eta_charger
    )

    aux_balance_error = abs(

        auxiliary_served

        + auxiliary_unserved

        - AUX_KW * DURATION_H
    )

    require(

        storage_balance_error <= TOL,

        "Storage balance violation"
    )

    require(

        ac_balance_error <= TOL,

        "AC balance violation"
    )

    require(

        conversion_balance_error <= TOL,

        "Conversion balance violation"
    )

    require(

        aux_balance_error <= TOL,

        "Auxiliary balance violation"
    )

    require(

        delivered_dc <= target + TOL,

        "Delivered energy exceeds target"
    )

    require(

        delivered_dc

        <= unlimited_battery_dc + TOL,

        "Power envelope violation"
    )

    require(

        delivered_dc

        <= reserve_kwh

        * ETA_STORAGE

        * eta_charger + TOL,

        "Energy-only upper bound violation"
    )

    # A stronger energy bound applies when all
    # auxiliary energy is actually served.

    if auxiliary_unserved <= TOL:

        require(

            delivered_dc

            <= max(

                0.0,

                reserve_kwh * ETA_STORAGE

                - AUX_KW * DURATION_H

            ) * eta_charger + TOL,

            "Joint-service energy bound violation"
        )

    energy_adequate = (

        reserve_kwh

        >= ref["required_internal_kwh"] - TOL
    )

    power_adequate = (

        unlimited_battery_dc

        >= target - TOL
    )

    service_complete = (

        delivered_dc >= target - TOL
    )

    joint_complete = (

        service_complete

        and auxiliary_unserved <= TOL
    )

    require(

        joint_complete

        == (energy_adequate and power_adequate),

        "Independent feasibility equivalence failed"
    )

    if energy_adequate and power_adequate:

        limitation = "NONE"

    elif not energy_adequate and not power_adequate:

        limitation = "POWER_AND_ENERGY"

    elif not energy_adequate:

        limitation = "ENERGY_ONLY"

    else:

        limitation = "POWER_ONLY"

    return dict(

        target_kwh=target,

        quantile=quantile,

        eligible_reference_sessions=ref["eligible_n"],

        reference_ac_kwh=ref["required_ac_kwh"],

        reference_internal_kwh=ref["required_internal_kwh"],

        reference_inverter_kw=ref["required_inverter_kw"],

        equivalent_eta=eta_charger,

        inverter_kva=inverter_kva,

        modules=n_modules,

        module_kw=module_kw,

        installed_charger_dc_kw=n_modules * module_kw,

        voltage_pu=voltage_pu,

        power_factor=power_factor,

        thermal=thermal,

        fault=fault,

        usable_reserve_kwh=reserve_kwh,

        overload=overload,

        delivered_dc_kwh=delivered_dc,

        target_shortfall_kwh=max(

            0.0,

            target - delivered_dc
        ),

        charger_ac_kwh=charger_ac,

        inverter_ac_kwh=inverter_ac,

        battery_remaining_kwh=battery_remaining,

        auxiliary_served_kwh=auxiliary_served,

        auxiliary_unserved_kwh=auxiliary_unserved,

        power_only_dc_upper_kwh=unlimited_battery_dc,

        rated_current_a=rated_current_a,

        max_current_a=max_current,

        max_current_limit_ratio=max_current_limit_ratio,

        min_inverter_cap_kw=min_inverter_cap,

        max_inverter_cap_kw=max_inverter_cap,

        min_module_dc_cap_kw=min_module_cap,

        energy_adequate=int(energy_adequate),

        power_adequate=int(power_adequate),

        completed=int(service_complete),

        joint_completed=int(joint_complete),

        limitation=limitation,

        inverter_limited_steps=binding["INVERTER"],

        module_limited_steps=binding["CHARGER_MODULES"],

        energy_limited_steps=binding["BATTERY_ENERGY"],

        max_step_error_kwh=max_step_error,

        storage_balance_error_kwh=storage_balance_error,

        ac_balance_error_kwh=ac_balance_error,

        conversion_balance_error_kwh=conversion_balance_error,

        aux_balance_error_kwh=aux_balance_error
    )


# ============================================================
# 06. TARGETED ANALYTICAL REGRESSION TESTS
# ============================================================

TESTS = []


def test(name, fn):

    fn()

    TESTS.append({

        "test": name,

        "status": "PASS"
    })


def example(

    target=20,

    quantile="P95",

    inverter=120,

    modules=3,

    module_kw=50,

    voltage=1.0,

    pf=1.0,

    thermal="NOMINAL",

    fault="NO_LOSS",

    reserve=40,

    overload="CONTINUOUS_ONLY"
):

    return simulate(

        target,

        quantile,

        inverter,

        modules,

        module_kw,

        voltage,

        pf,

        thermal,

        fault,

        reserve,

        overload
    )


test(

    "REFERENCE_20_P95_NOMINAL",

    lambda: near(

        example()["delivered_dc_kwh"],

        20.0
    )
)

test(

    "REFERENCE_ENERGY_EXACT_BOUNDARY",

    lambda: near(

        example(

            reserve=REF[(20, "P95")][
                "required_internal_kwh"
            ]

        )["delivered_dc_kwh"],

        20.0
    )
)

test(

    "INVERTER_80_INSUFFICIENT",

    lambda: require(

        example(inverter=80)["completed"] == 0,

        "80 kVA inverter unexpectedly completes"
    )
)

test(

    "120_KVA_20_PERCENT_DERATING",

    lambda: require(

        example(

            thermal="INVERTER_080"

        )["completed"] == 0,

        "Derated inverter unexpectedly completes"
    )
)

test(

    "VOLTAGE_AND_POWER_FACTOR_LIMIT",

    lambda: near(

        example(

            voltage=.9,

            pf=.9

        )["min_inverter_cap_kw"],

        120 * .9 * .9
    )
)

test(

    "25_KWH_RESERVE_INSUFFICIENT",

    lambda: require(

        example(reserve=25)["completed"] == 0,

        "Insufficient usable reserve"
    )
)

test(

    "ZERO_ENERGY_ZERO_SERVICE",

    lambda: near(

        example(reserve=0)["delivered_dc_kwh"],

        0.0
    )
)

test(

    "ZERO_ENERGY_AUXILIARY_SHORTFALL",

    lambda: near(

        example(reserve=0)["auxiliary_unserved_kwh"],

        .5
    )
)

test(

    "THREE_MODULE_N_MINUS_ONE",

    lambda: near(

        example(

            target=30,

            inverter=160,

            modules=3,

            module_kw=50,

            fault="ONE_LOSS_AT_START",

            reserve=60

        )["delivered_dc_kwh"],

        25.0
    )
)

test(

    "SIX_MODULE_N_MINUS_ONE",

    lambda: near(

        example(

            target=30,

            inverter=160,

            modules=6,

            module_kw=25,

            fault="ONE_LOSS_AT_START",

            reserve=60

        )["delivered_dc_kwh"],

        30.0
    )
)

test(

    "THREE_MODULE_MIDPOINT_LOSS",

    lambda: near(

        example(

            target=30,

            inverter=160,

            modules=3,

            module_kw=50,

            fault="ONE_LOSS_AT_MIDPOINT",

            reserve=60

        )["delivered_dc_kwh"],

        27.5
    )
)

test(

    "SHORT_OVERLOAD_NOT_CONTINUOUS_RATING",

    lambda: require(

        example(

            thermal="INVERTER_080",

            overload="FIRST_60S_120PCT"

        )["completed"] == 0,

        "Short overload incorrectly treated as continuous"
    )
)

test(

    "OVERLOAD_CAPABILITY_DURATION",

    lambda: require(

        sum(

            overload_factor(

                "FIRST_60S_120PCT",

                k

            ) > 1.0

            for k in range(STEPS)

        ) == 2,

        "Incorrect overload duration"
    )
)

test(

    "BATTERY_CONVERTER_ENERGY_BALANCE",

    lambda: near(

        example()["storage_balance_error_kwh"],

        0.0
    )
)

test(

    "FULL_AUXILIARY_SERVICE",

    lambda: near(

        example()["auxiliary_served_kwh"],

        .5
    )
)

test(

    "30_KWH_P95_160_KVA_NOMINAL",

    lambda: near(

        example(

            target=30,

            inverter=160,

            reserve=60

        )["delivered_dc_kwh"],

        30.0
    )
)

require(

    len(TESTS) == 16,

    "Analytical test count"
)

write_csv(

    "analytical_tests.csv",

    TESTS
)

print(

    "TARGETED ANALYTICAL TESTS: 16/16 PASS",

    flush=True
)


# ============================================================
# 07. FULL FACTORIAL EXPERIMENT
# ============================================================

records = []

lookup = {}

failure_modes = Counter()

total_error = 0.0

max_current_ratio = 0.0

grouped = defaultdict(

    lambda: {

        "cases": 0,

        "completed": 0,

        "joint_completed": 0,

        "power_only": 0,

        "energy_only": 0,

        "power_and_energy": 0,

        "delivered_sum": 0.0,

        "aux_unserved_sum": 0.0
    }
)

configurations = itertools.product(

    TARGETS,

    QUANTILES,

    INVERTERS,

    MODULES,

    VOLTAGES,

    POWER_FACTORS,

    THERMAL,

    FAULTS,

    RESERVES,

    OVERLOADS
)

for (

    target,

    quantile,

    inverter,

    module_config,

    voltage,

    pf,

    thermal,

    fault,

    reserve,

    overload

) in configurations:

    n, m = module_config

    r = simulate(

        target,

        quantile,

        inverter,

        n,

        m,

        voltage,

        pf,

        thermal,

        fault,

        reserve,

        overload
    )

    key = (

        target,

        quantile,

        inverter,

        n,

        m,

        voltage,

        pf,

        thermal,

        fault,

        reserve,

        overload
    )

    require(

        key not in lookup,

        "Duplicate configuration"
    )

    records.append(r)

    lookup[key] = r["delivered_dc_kwh"]

    failure_modes[r["limitation"]] += 1

    total_error = max(

        total_error,

        r["max_step_error_kwh"],

        r["storage_balance_error_kwh"],

        r["ac_balance_error_kwh"],

        r["conversion_balance_error_kwh"],

        r["aux_balance_error_kwh"]
    )

    max_current_ratio = max(

        max_current_ratio,

        r["max_current_limit_ratio"]
    )

    group_key = (

        target,

        quantile,

        inverter,

        n,

        m,

        thermal,

        fault
    )

    g = grouped[group_key]

    g["cases"] += 1

    g["completed"] += r["completed"]

    g["joint_completed"] += r["joint_completed"]

    g["power_only"] += int(

        r["limitation"] == "POWER_ONLY"
    )

    g["energy_only"] += int(

        r["limitation"] == "ENERGY_ONLY"
    )

    g["power_and_energy"] += int(

        r["limitation"] == "POWER_AND_ENERGY"
    )

    g["delivered_sum"] += r["delivered_dc_kwh"]

    g["aux_unserved_sum"] += r["auxiliary_unserved_kwh"]

    if len(records) % 5000 == 0:

        print(

            "HARDWARE CONFIGURATIONS:",

            len(records),

            "/ 64800",

            flush=True
        )


require(

    len(records) == 64800,

    f"Unexpected factorial count: {len(records)}"
)

require(

    len(lookup) == 64800,

    "Configuration uniqueness failure"
)

write_csv(

    "power_electronics_branches.csv",

    records
)

print(

    "FULL FACTORIAL EXPERIMENT: 64800 PASS",

    flush=True
)


# ============================================================
# 08. MATCHED MONOTONICITY VERIFICATION
# ============================================================

monotonicity = Counter()


def compare(key, index, replacement, label):

    changed = list(key)

    changed[index] = replacement

    changed = tuple(changed)

    require(

        changed in lookup,

        "Missing matched configuration"
    )

    require(

        lookup[changed] + TOL >= lookup[key],

        {

            "check": label,

            "original": key,

            "improved": changed,

            "original_energy": lookup[key],

            "improved_energy": lookup[changed]
        }
    )

    monotonicity[label] += 1


for key in lookup:

    (

        target,

        quantile,

        inverter,

        n,

        m,

        voltage,

        pf,

        thermal,

        fault,

        reserve,

        overload

    ) = key

    if inverter == 80:

        compare(

            key, 2, 120,

            "INVERTER_80_TO_120"
        )

    elif inverter == 120:

        compare(

            key, 2, 160,

            "INVERTER_120_TO_160"
        )

    if voltage == .8:

        compare(

            key, 5, .9,

            "VOLTAGE_080_TO_090"
        )

    elif voltage == .9:

        compare(

            key, 5, 1.0,

            "VOLTAGE_090_TO_100"
        )

    if pf == .9:

        compare(

            key, 6, 1.0,

            "POWER_FACTOR"
        )

    if reserve == 15:

        compare(

            key, 9, 25,

            "RESERVE_15_TO_25"
        )

    elif reserve == 25:

        compare(

            key, 9, 40,

            "RESERVE_25_TO_40"
        )

    elif reserve == 40:

        compare(

            key, 9, 60,

            "RESERVE_40_TO_60"
        )

    if fault == "ONE_LOSS_AT_START":

        compare(

            key,

            8,

            "ONE_LOSS_AT_MIDPOINT",

            "DELAYED_MODULE_LOSS"
        )

    elif fault == "ONE_LOSS_AT_MIDPOINT":

        compare(

            key,

            8,

            "NO_LOSS",

            "NO_MODULE_LOSS"
        )

    if thermal == "BOTH_080":

        compare(

            key,

            7,

            "INVERTER_080",

            "MODULE_THERMAL_RECOVERY"
        )

        compare(

            key,

            7,

            "MODULES_080",

            "INVERTER_THERMAL_RECOVERY"
        )

    if thermal != "NOMINAL":

        compare(

            key,

            7,

            "NOMINAL",

            "THERMAL_NOMINAL"
        )

    if overload == "CONTINUOUS_ONLY":

        compare(

            key,

            10,

            "FIRST_60S_120PCT",

            "SHORT_OVERLOAD"
        )


monotonicity_rows = [

    {

        "check": k,

        "matched_pairs": v,

        "violations": 0,

        "status": "PASS"
    }

    for k, v in sorted(monotonicity.items())
]

write_csv(

    "monotonicity_checks.csv",

    monotonicity_rows
)

print(

    "MATCHED MONOTONICITY CHECKS:",

    sum(monotonicity.values()),

    "PASS",

    flush=True
)


# ============================================================
# 09. AGGREGATE DESIGN SUMMARIES
# ============================================================

group_summary = []

for key, g in sorted(grouped.items()):

    (

        target,

        quantile,

        inverter,

        n,

        m,

        thermal,

        fault

    ) = key

    cases = g["cases"]

    group_summary.append(dict(

        target_kwh=target,

        quantile=quantile,

        inverter_kva=inverter,

        modules=n,

        module_kw=m,

        thermal=thermal,

        fault=fault,

        cases=cases,

        completed=g["completed"],

        joint_completed=g["joint_completed"],

        feasible_configuration_pct=(

            100.0

            * g["joint_completed"]

            / cases
        ),

        power_only=g["power_only"],

        energy_only=g["energy_only"],

        power_and_energy=g["power_and_energy"],

        mean_delivered_dc_kwh=(

            g["delivered_sum"]

            / cases
        ),

        mean_aux_unserved_kwh=(

            g["aux_unserved_sum"]

            / cases
        )
    ))

write_csv(

    "hardware_group_summary.csv",

    group_summary
)


# ============================================================
# 10. PRACTICAL DESIGN EXAMPLES
# ============================================================

design_cases = [

    (

        "20KWH_P95_NOMINAL",

        {}
    ),

    (

        "20KWH_P95_80KVA",

        {"inverter": 80}
    ),

    (

        "20KWH_P95_INVERTER_DERATING",

        {"thermal": "INVERTER_080"}
    ),

    (

        "20KWH_P95_DERATING_WITH_SHORT_OVERLOAD",

        {

            "thermal": "INVERTER_080",

            "overload": "FIRST_60S_120PCT"
        }
    ),

    (

        "20KWH_P95_LOW_VOLTAGE",

        {"voltage": .8}
    ),

    (

        "20KWH_P95_VOLTAGE_AND_PF",

        {

            "voltage": .9,

            "pf": .9
        }
    ),

    (

        "20KWH_P95_COMBINED_LIMITS",

        {

            "voltage": .9,

            "pf": .9,

            "thermal": "BOTH_080"
        }
    ),

    (

        "20KWH_P95_HIGHER_RATING",

        {

            "inverter": 160,

            "voltage": .9,

            "pf": .9,

            "thermal": "BOTH_080"
        }
    ),

    (

        "20KWH_P95_INSUFFICIENT_RESERVE",

        {"reserve": 25}
    ),

    (

        "20KWH_P50_SAME_RESERVE",

        {

            "quantile": "P50",

            "reserve": 25
        }
    ),

    (

        "25KWH_P95_ONE_MODULE_LOSS",

        {

            "target": 25,

            "inverter": 120,

            "fault": "ONE_LOSS_AT_START"
        }
    ),

    (

        "30KWH_P95_NOMINAL_3X50",

        {

            "target": 30,

            "inverter": 160,

            "reserve": 60
        }
    ),

    (

        "30KWH_P95_N_MINUS_ONE_3X50",

        {

            "target": 30,

            "inverter": 160,

            "fault": "ONE_LOSS_AT_START",

            "reserve": 60
        }
    ),

    (

        "30KWH_P95_N_MINUS_ONE_6X25",

        {

            "target": 30,

            "inverter": 160,

            "modules": 6,

            "module_kw": 25,

            "fault": "ONE_LOSS_AT_START",

            "reserve": 60
        }
    ),

    (

        "30KWH_P95_N_MINUS_ONE_4X50",

        {

            "target": 30,

            "inverter": 160,

            "modules": 4,

            "module_kw": 50,

            "fault": "ONE_LOSS_AT_START",

            "reserve": 60
        }
    ),

    (

        "30KWH_P95_MIDPOINT_MODULE_LOSS",

        {

            "target": 30,

            "inverter": 160,

            "fault": "ONE_LOSS_AT_MIDPOINT",

            "reserve": 60
        }
    )
]

design_results = []

for label, kwargs in design_cases:

    r = example(**kwargs)

    design_results.append({

        "design_case": label,

        **r
    })

write_csv(

    "design_examples.csv",

    design_results
)


# ============================================================
# 11. INVERTER SIZING ENVELOPE
# ============================================================

sizing = []

for (

    target,

    quantile,

    voltage,

    pf,

    thermal_factor

) in itertools.product(

    TARGETS,

    QUANTILES,

    VOLTAGES,

    POWER_FACTORS,

    [1.0, .8, .65]
):

    r = REF[(target, quantile)]

    p_required = r["required_inverter_kw"]

    s_min = (

        p_required

        /

        (voltage * pf * thermal_factor)
    )

    i_min = (

        s_min * 1000

        /

        (math.sqrt(3.0) * VOLTAGE_LL)
    )

    sizing.append(dict(

        target_kwh=target,

        quantile=quantile,

        voltage_pu=voltage,

        power_factor=pf,

        continuous_thermal_factor=thermal_factor,

        required_ac_active_kw=p_required,

        minimum_nominal_inverter_kva=s_min,

        minimum_nominal_current_a=i_min,

        minimum_usable_storage_kwh=(

            r["required_internal_kwh"]
        ),

        feasible_80_kva=int(

            80 >= s_min - TOL
        ),

        feasible_120_kva=int(

            120 >= s_min - TOL
        ),

        feasible_160_kva=int(

            160 >= s_min - TOL
        )
    ))

require(

    len(sizing) == 180,

    "Inverter sizing row count"
)

write_csv(

    "inverter_sizing_envelope.csv",

    sizing
)


# ============================================================
# 12. MODULAR N-1 DESIGN COMPARISON
# ============================================================

module_comparison = []

for (

    n,

    m,

    thermal_factor,

    target

) in itertools.product(

    MODULES and [3, 6, 4],

    [25, 50],

    [1.0, .8, .65],

    TARGETS
):

    if (n, m) not in MODULES:

        continue

    installed = n * m

    n_minus_one = (

        (n - 1)

        * m

        * thermal_factor
    )

    requested_dc = target / DURATION_H

    module_comparison.append(dict(

        target_kwh=target,

        modules=n,

        module_kw=m,

        installed_dc_kw=installed,

        thermal_factor=thermal_factor,

        available_n_minus_one_dc_kw=n_minus_one,

        required_dc_kw=requested_dc,

        module_margin_kw=(

            n_minus_one - requested_dc
        ),

        module_n_minus_one_feasible=int(

            n_minus_one

            >= requested_dc - TOL
        )
    ))

require(

    len(module_comparison) == 45,

    "Modular architecture comparison count"
)

write_csv(

    "modular_n_minus_one_design.csv",

    module_comparison
)


# ============================================================
# 13. CONFIGURATION AND ASSUMPTION RECORD
# ============================================================

config = {

    "stage": "14C",

    "model": "AC-coupled deterministic service envelope",

    "service_duration_min": DURATION_MIN,

    "step_seconds": STEP_SECONDS,

    "storage_efficiency": ETA_STORAGE,

    "auxiliary_active_kw": AUX_KW,

    "nominal_line_voltage_v": VOLTAGE_LL,

    "targets_kwh": TARGETS,

    "quantiles": QUANTILES,

    "inverter_kva": INVERTERS,

    "charger_module_architectures": MODULES,

    "voltage_pu": VOLTAGES,

    "power_factors": POWER_FACTORS,

    "thermal_profiles": THERMAL,

    "fault_profiles": FAULTS,

    "usable_reserve_kwh": RESERVES,

    "overload_profiles": OVERLOADS,

    "constant_service_rate": True,

    "allow_service_rate_catchup": False,

    "auxiliary_instantaneous_priority": True,

    "balanced_three_phase_equivalent": True,

    "hardware_calibration": False,

    "thermal_dynamics_calibration": False,

    "electromagnetic_transient_model": False,

    "grid_forming_stability_test": False,

    "battery_voltage_soc_model": False,

    "v2g_simulated": False,

    "access_assumed_available": True,

    "single_service_request": True,

    "overload_assumption": (

        "Illustrative 120 percent current allowance "

        "during the first 60 seconds only."
    ),

    "power_factor_assumption": (

        "Prescribed aggregate AC power factor."

    ),

    "charger_efficiency_assumption": (

        "Service-specific constant equivalent "

        "ratio derived from measured-energy "

        "reference requirements."
    ),

    "thermal_assumption": (

        "Prescribed current and module derating "

        "envelopes, not measured thermal states."
    ),

    "input_sha256": {

        "stage14a_summary": digest(summary_a_path),

        "stage14b_summary": digest(summary_b_path),

        "reference_quantiles": digest(quantile_path)
    },

    "scope": (

        "Deterministic engineering sensitivity "

        "under illustrative operating constraints. "

        "Configuration fractions are not empirical "

        "service probabilities."
    )
}

save_json(

    "config.json",

    config
)


# ============================================================
# 14. FINAL SCIENTIFIC AUDIT
# ============================================================

joint_total = sum(

    r["joint_completed"]

    for r in records
)

service_total = sum(

    r["completed"]

    for r in records
)

require(

    sum(failure_modes.values())

    == len(records),

    "Failure classification coverage"
)

require(

    failure_modes["NONE"]

    == joint_total,

    "Feasibility classification mismatch"
)

require(

    joint_total <= service_total,

    "Completion accounting mismatch"
)

require(

    total_error < TOL,

    "Final energy conservation error"
)

require(

    max_current_ratio <= 1.0 + TOL,

    "Final current limit violation"
)

summary = {

    "status": "POWER_ELECTRONICS_SENSITIVITY_COMPLETE",

    "reference_service_profiles": len(REF),

    "factorial_configurations": len(records),

    "simulated_steps": len(records) * STEPS,

    "analytical_tests": len(TESTS),

    "matched_monotonicity_checks": sum(

        monotonicity.values()
    ),

    "matched_monotonicity_violations": 0,

    "hardware_group_summaries": len(group_summary),

    "design_examples": len(design_results),

    "inverter_sizing_cases": len(sizing),

    "module_design_cases": len(module_comparison),

    "service_completed_cases": service_total,

    "joint_service_completed_cases": joint_total,

    "failure_classification": dict(failure_modes),

    "max_energy_balance_error_kwh": total_error,

    "max_current_limit_ratio": max_current_ratio,

    "physical_constraint_violations": 0,

    "original_research_modified": False,

    "hardware_validated": False,

    "scope": config["scope"]
}

save_json(

    "summary.json",

    summary
)


# ============================================================
# 15. COMPACT COPY-PASTE REPORT
# ============================================================

print()

print("=" * 78)

print("COPY-PASTE REPORT - STAGE 14C")

print("=" * 78)

print(

    json.dumps(

        summary,

        indent=2
    )
)

print()

print("REFERENCE SERVICE REQUIREMENTS")

for key in sorted(REF):

    print(

        json.dumps(REF[key])
    )

print()

print("PRACTICAL POWER ELECTRONICS DESIGN EXAMPLES")

for r in design_results:

    selected = {

        k: r[k]

        for k in [

            "design_case",

            "target_kwh",

            "quantile",

            "inverter_kva",

            "modules",

            "module_kw",

            "usable_reserve_kwh",

            "voltage_pu",

            "power_factor",

            "thermal",

            "fault",

            "overload",

            "delivered_dc_kwh",

            "target_shortfall_kwh",

            "auxiliary_unserved_kwh",

            "min_inverter_cap_kw",

            "min_module_dc_cap_kw",

            "joint_completed",

            "limitation"
        ]
    }

    print(

        json.dumps(selected)
    )

print()

print("20 KWH P95 CONTINUOUS INVERTER SIZING")

for r in sizing:

    if (

        r["target_kwh"] == 20

        and r["quantile"] == "P95"

        and r["continuous_thermal_factor"]

        in [1.0, .8]

        and r["voltage_pu"] in [.9, 1.0]
    ):

        print(

            json.dumps(r)
        )

print()

print("30 KWH MODULAR N-1 ARCHITECTURE")

for r in module_comparison:

    if (

        r["target_kwh"] == 30

        and r["thermal_factor"] in [1.0, .8]
    ):

        print(

            json.dumps(r)
        )

print()

print("MONOTONICITY AUDIT")

for row in monotonicity_rows:

    print(

        json.dumps(row)
    )

print()

print("RESULTS DIRECTORY:", OUT)

print()

print(

    "SCOPE: Deterministic power, current, "

    "module and energy envelope analysis."
)

print(

    "No field validation or transient "

    "stability certification is claimed."
)

print("=" * 78)

