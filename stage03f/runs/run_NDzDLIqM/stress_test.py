import csv
import itertools
import json
import math
import statistics
import sys

from collections import Counter, defaultdict
from pathlib import Path
from datetime import datetime, timezone

C = Path(sys.argv[1])
E = Path(sys.argv[2])
OUT = Path(sys.argv[3])

T = 15/60
TOL = 1e-8
ETA_BATTERY = .95

THRESHOLDS = (10,15,20,25,30)
GRID_LEVELS = (0,60,120,172.5)
RESERVES = (0,10,20,40)
INVERTERS = (40,80,120)
OUTPUT_CAPS = (50,100,105,150)

MODELS = (
    "M0_CONSTANT_EFFICIENCY",
    "M1_AFFINE_LOSS"
)

def read_csv(path):
    with path.open(
        encoding="utf-8-sig", newline=""
    ) as f:
        return list(csv.DictReader(f))

def write_csv(name, rows):
    fields = list(dict.fromkeys(
        k for r in rows for k in r
    )) if rows else ["status"]

    with (OUT/name).open(
        "w", newline="", encoding="utf-8"
    ) as f:
        writer = csv.DictWriter(
            f,fieldnames=fields
        )
        writer.writeheader()
        writer.writerows(rows)

def write_json(name, data):
    (OUT/name).write_text(
        json.dumps(
            data,indent=2,allow_nan=False
        ),
        encoding="utf-8"
    )

def quantiles(values):
    if not values:
        return None

    x = sorted(values)

    def q(p):
        z=(len(x)-1)*p
        i=int(z)
        j=min(i+1,len(x)-1)
        return x[i]+(x[j]-x[i])*(z-i)

    return dict(
        n=len(x),
        minimum=x[0],
        p05=q(.05),
        p25=q(.25),
        median=q(.5),
        mean=statistics.fmean(x),
        p75=q(.75),
        p95=q(.95),
        maximum=x[-1]
    )

# ==================================================
# 1. LOAD FROZEN MODEL COEFFICIENTS
# ==================================================

print("LOADING FROZEN MODELS",flush=True)

params = {}

for r in read_csv(E/"model_coefficients.csv"):

    if r["dataset"] != "EPFL_15MIN":
        continue

    if r["fold"] != "CHRONOLOGICAL_HOLDOUT":
        continue

    if r["model"] not in MODELS:
        continue

    params[r["model"]] = {
        key:float(r[key])
        for key in (
            "a","b","c",
            "train_min_kw",
            "train_max_kw"
        )
    }

assert set(params)==set(MODELS)

for model,p in params.items():

    assert abs(p["c"])<TOL
    assert 0<p["b"]<1
    assert p["a"]>=0

    print(model,json.dumps(p))

common_min_kw=max(
    p["train_min_kw"]
    for p in params.values()
)

common_max_kw=min(
    p["train_max_kw"]
    for p in params.values()
)

# ==================================================
# 2. FIRST-WINDOW TEST COHORT
# ==================================================

print(
    "PREPARING FIRST-WINDOW TEST COHORT",
    flush=True
)

split=read_csv(
    E/"epfl_chronological_split.csv"
)

test_first={}

for r in split:

    if r["split"]!="TEST":
        continue

    if int(r["id"].rsplit(":",1)[1])!=0:
        continue

    assert r["group"] not in test_first

    test_first[r["group"]]=r

assert len(test_first)==437

train_groups={
    r["group"] for r in split
    if r["split"]=="TRAIN"
}

assert not set(test_first)&train_groups

all_windows=read_csv(C/"energy_windows.csv")

first_windows={}

for r in all_windows:

    if int(r["window_min"])!=15:
        continue

    key=r["ccs"]+":"+r["metadata_session"]

    assert key not in first_windows
    first_windows[key]=r

assert len(first_windows)==1620

cohort=[]
excluded=[]

for key,r in sorted(test_first.items()):

    w=first_windows[key]

    ac=float(w["ac_trapezoid_kwh"])
    dc=float(w["vehicle_delivered_kwh"])

    assert abs(ac-float(r["pin"])*T)<TOL
    assert abs(dc-float(r["pout"])*T)<TOL

    assert ac>0
    assert 0<=dc<=ac+TOL

    pin=ac/T

    item=dict(
        group=key,
        ccs=w["ccs"],
        session=w["metadata_session"],
        observed_ac_kwh=ac,
        observed_dc_kwh=dc,
        observed_mean_ac_kw=pin,
        initial_soc=w["initial_soc"]
    )

    if not (
        common_min_kw-TOL
        <=pin<=
        common_max_kw+TOL
    ):

        excluded.append(dict(
            **item,
            reason="OUTSIDE_TRAINING_POWER_SUPPORT"
        ))

    else:
        cohort.append(item)

assert len(cohort)+len(excluded)==437
assert cohort

write_csv("analysis_cohort.csv",cohort)
write_csv("excluded_sessions.csv",excluded)

print("TEST FIRST WINDOWS:",437)
print("SUPPORTED FIRST WINDOWS:",len(cohort))
print("UNSUPPORTED:",len(excluded))

# ==================================================
# 3. ANCHORED ENERGY RESPONSE MODEL
# ==================================================

# The observed session supplies a reference point,
# NOT an intrinsic EV acceptance curve.
#
# An affine model is anchored to the actual measured
# energy pair. Its intercept cancels when calculating
# the response to a reduction in input energy.
#
# No increase above the observed energy is assumed.
# This is a conditional sensitivity experiment,
# not a causal emergency prediction.

def response(x,ac,dc,slope):

    assert 0<=x<=ac+TOL
    assert 0<slope<=1

    return max(
        0.,
        min(
            dc,
            x,
            dc-slope*(ac-x)
        )
    )

def required_ac(ac,dc,need,slope):

    if dc+TOL<need:
        return None

    required=max(
        need,
        ac-(dc-need)/slope
    )

    assert required<=ac+TOL

    return min(ac,required)

def inverse_oracle(ac,dc,need,slope):

    if dc+TOL<need:
        return None

    lo=0.
    hi=ac

    for _ in range(70):

        mid=(lo+hi)/2

        if response(mid,ac,dc,slope)>=need:
            hi=mid
        else:
            lo=mid

    return hi

# ==================================================
# 4. ANALYTICAL TESTS
# ==================================================

assert response(
    25.,25.,20.,.8
)==20.

assert response(
    0.,25.,20.,.8
)==0.

assert abs(
    response(
        12.5,25.,20.,.8
    )-10.
)<TOL

assert abs(
    required_ac(
        25.,20.,10.,.8
    )-12.5
)<TOL

assert required_ac(
    25.,20.,21.,.8
) is None

assert abs(
    required_ac(
        25.,20.,20.,.8
    )-25.
)<TOL

print("ANALYTICAL RESPONSE TESTS: PASS")

# ==================================================
# 5. RESERVE REQUIREMENT CALCULATION
# ==================================================

print(
    "CALCULATING MINIMUM INPUT REQUIREMENTS",
    flush=True
)

requirements={}
requirement_rows=[]

max_inverse_error=0.
inverse_tests=0
monotonic_tests=0

for r in cohort:

    group=r["group"]
    ac=r["observed_ac_kwh"]
    dc=r["observed_dc_kwh"]

    for model,p in params.items():

        slope=1-p["b"]

        # The anchored model reproduces
        # the original measurement exactly.

        assert abs(
            response(ac,ac,dc,slope)-dc
        )<TOL

        grid=[
            ac*i/100
            for i in range(101)
        ]

        values=[
            response(x,ac,dc,slope)
            for x in grid
        ]

        assert all(
            0<=y<=min(x,dc)+TOL
            for x,y in zip(grid,values)
        )

        assert all(
            b+TOL>=a
            for a,b in zip(
                values,values[1:]
            )
        )

        monotonic_tests+=1

        for need in THRESHOLDS:

            required=required_ac(
                ac,dc,need,slope
            )

            oracle=inverse_oracle(
                ac,dc,need,slope
            )

            if required is None:

                assert oracle is None

                support_status=(
                    "OBSERVED_REPLAY_CEILING"
                )

            else:

                error=abs(required-oracle)

                max_inverse_error=max(
                    max_inverse_error,error
                )

                inverse_tests+=1

                assert error<TOL

                assert abs(
                    response(
                        required,ac,dc,slope
                    )-need
                )<TOL

                # No calibrated positive target
                # is evaluated outside the
                # training input power range.

                assert (
                    common_min_kw-TOL
                    <=required/T
                    <=common_max_kw+TOL
                )

                support_status="SUPPORTED"

            requirements[
                (group,model,need)
            ]=required

            requirement_rows.append(dict(
                group=group,
                ccs=r["ccs"],
                model=model,
                target_dc_kwh=need,
                observed_ac_kwh=ac,
                observed_dc_kwh=dc,
                required_ac_kwh=required,
                required_mean_ac_kw=(
                    required/T
                    if required is not None
                    else None
                ),
                status=support_status
            ))

write_csv(
    "session_energy_requirements.csv",
    requirement_rows
)

print("INDEPENDENT INVERSE TESTS:",inverse_tests)
print("MAX INVERSE ERROR kWh:",max_inverse_error)

# ==================================================
# 6. SCENARIO GENERATION
# ==================================================

scenarios=[]

for grid,reserve,inverter,cap in itertools.product(
    GRID_LEVELS,
    RESERVES,
    INVERTERS,
    OUTPUT_CAPS
):

    scenarios.append(dict(
        scenario_id=(
            f"G{grid:g}_B{reserve}"
            f"_I{inverter}_C{cap}"
        ),
        grid_kw=grid,
        reserve_kwh=reserve,
        inverter_ac_kw=inverter,
        charger_dc_cap_kw=cap,
        grid_available=grid>0,
        island_capable=True,
        accessible=True
    ))

# Explicit no-islanding negative control.

scenarios.append(dict(
    scenario_id="BLACKOUT_NO_ISLAND",
    grid_kw=0.,
    reserve_kwh=40.,
    inverter_ac_kw=120.,
    charger_dc_cap_kw=150.,
    grid_available=False,
    island_capable=False,
    accessible=True
))

# Explicit access-loss negative control.

scenarios.append(dict(
    scenario_id="ACCESS_LOST",
    grid_kw=172.5,
    reserve_kwh=40.,
    inverter_ac_kw=120.,
    charger_dc_cap_kw=150.,
    grid_available=True,
    island_capable=True,
    accessible=False
))

assert len(scenarios)==194
assert len({
    s["scenario_id"] for s in scenarios
})==194

write_csv("scenario_configurations.csv",scenarios)

# ==================================================
# 7. SERVICE FEASIBILITY
# ==================================================

def evaluate(s,need,required):

    live=s["accessible"] and (
        s["grid_available"]
        or s["island_capable"]
    )

    grid_energy=(
        s["grid_kw"]*T
        if live and s["grid_available"]
        else 0.
    )

    battery_power_energy=(
        s["inverter_ac_kw"]*T
        if live else 0.
    )

    battery_available_energy=(
        s["reserve_kwh"]*ETA_BATTERY
        if live else 0.
    )

    max_battery_ac=min(
        battery_power_energy,
        battery_available_energy
    )

    dc_cap=(
        s["charger_dc_cap_kw"]*T
        if live else 0.
    )

    physical_upper=min(
        dc_cap,
        grid_energy+max_battery_ac
    )

    # This upper bound excludes further conversion
    # losses and vehicle acceptance restrictions.
    # It is a necessary energy bound only.

    if not live:
        return "NO_SERVICE_PATH",None

    if need>dc_cap+TOL:
        return "CHARGER_OUTPUT_POWER_LIMIT",None

    if required is None:
        return "OBSERVED_REPLAY_CEILING",None

    battery_ac_need=max(
        0.,required-grid_energy
    )

    power_limited=(
        battery_ac_need
        >battery_power_energy+TOL
    )

    reserve_limited=(
        battery_ac_need
        >battery_available_energy+TOL
    )

    if power_limited and reserve_limited:

        return "BATTERY_POWER_AND_ENERGY_LIMIT",None

    if power_limited:

        return "BATTERY_INVERTER_POWER_LIMIT",None

    if reserve_limited:

        return "BATTERY_ENERGY_LIMIT",None

    # Minimum-energy service dispatch:
    # grid first, battery second.

    grid_used=min(
        required,grid_energy
    )

    battery_ac_used=max(
        0.,required-grid_used
    )

    battery_dc_used=(
        battery_ac_used/ETA_BATTERY
    )

    battery_loss=(
        battery_dc_used-battery_ac_used
    )

    station_loss=required-need

    assert station_loss>=-TOL
    assert battery_loss>=-TOL

    assert (
        battery_dc_used
        <=s["reserve_kwh"]+TOL
    )

    assert (
        battery_ac_used/T
        <=s["inverter_ac_kw"]+TOL
    )

    assert need<=physical_upper+TOL

    ein=grid_used+battery_dc_used

    eout=(
        need
        +station_loss
        +battery_loss
    )

    error=abs(ein-eout)

    assert error<TOL

    ledger=dict(
        grid_kwh=grid_used,
        battery_ac_kwh=battery_ac_used,
        battery_withdrawal_kwh=battery_dc_used,
        battery_conversion_loss_kwh=battery_loss,
        station_conversion_loss_kwh=station_loss,
        delivered_dc_kwh=need,
        energy_balance_error_kwh=error
    )

    return "FEASIBLE_UNDER_REPLAY_ASSUMPTIONS",ledger

# Independent simple scenario checks.

test_case=dict(
    grid_kw=0.,
    reserve_kwh=40.,
    inverter_ac_kw=80.,
    charger_dc_cap_kw=150.,
    grid_available=False,
    island_capable=True,
    accessible=True
)

status,ledger=evaluate(
    test_case,20.,23.
)

assert status=="BATTERY_INVERTER_POWER_LIMIT"

status,ledger=evaluate(
    {**test_case,"inverter_ac_kw":120.},
    20.,23.
)

assert status=="FEASIBLE_UNDER_REPLAY_ASSUMPTIONS"

assert abs(
    ledger["battery_withdrawal_kwh"]
    -23/.95
)<TOL

status,ledger=evaluate(
    {**test_case,"island_capable":False},
    20.,23.
)

assert status=="NO_SERVICE_PATH"

print("SCENARIO BOUNDARY TESTS: PASS")

# ==================================================
# 8. RUN COMPLETE FACTORIAL EXPERIMENT
# ==================================================

print(
    "RUNNING RESERVE AND POWER STRESS TESTS",
    flush=True
)

results=[]
success_sets={}
evaluations=0
max_energy_balance_error=0.

for index,s in enumerate(scenarios,1):

    if index%25==0:
        print(
            f"SCENARIOS: {index}/{len(scenarios)}",
            flush=True
        )

    for model in MODELS:

        for need in THRESHOLDS:

            counts=Counter()
            successful=set()
            battery_draw=[]
            station_losses=[]

            for r in cohort:

                group=r["group"]

                required=requirements[
                    (group,model,need)
                ]

                status,ledger=evaluate(
                    s,need,required
                )

                evaluations+=1
                counts[status]+=1

                if ledger is not None:

                    successful.add(group)

                    battery_draw.append(
                        ledger["battery_withdrawal_kwh"]
                    )

                    station_losses.append(
                        ledger["station_conversion_loss_kwh"]
                    )

                    max_energy_balance_error=max(
                        max_energy_balance_error,
                        ledger["energy_balance_error_kwh"]
                    )

            assert sum(
                counts.values()
            )==len(cohort)

            observed_eligible=sum(
                requirements[
                    (r["group"],model,need)
                ] is not None
                for r in cohort
            )

            assert len(successful)<=observed_eligible

            success_sets[
                (
                    s["scenario_id"],
                    model,
                    need
                )
            ]=successful

            results.append(dict(
                **s,
                model=model,
                target_dc_kwh=need,
                analysis_sessions=len(cohort),
                baseline_observed_sufficient=(
                    observed_eligible
                ),
                replay_feasible=len(successful),
                replay_feasible_percent=(
                    100*len(successful)/len(cohort)
                ),
                retained_observed_service_percent=(
                    100*len(successful)/observed_eligible
                    if observed_eligible
                    else None
                ),
                battery_withdrawal_median_kwh=(
                    statistics.median(battery_draw)
                    if battery_draw else None
                ),
                station_loss_median_kwh=(
                    statistics.median(station_losses)
                    if station_losses else None
                ),
                failure_reasons_json=json.dumps(
                    dict(counts),sort_keys=True
                )
            ))

write_csv("scenario_results.csv",results)

# ==================================================
# 9. MONOTONICITY AND NEGATIVE CONTROLS
# ==================================================

print(
    "AUDITING FACTORIAL MONOTONICITY",
    flush=True
)

def successes(g,b,i,c,model,need):

    name=f"G{g:g}_B{b}_I{i}_C{c}"

    return success_sets[
        (name,model,need)
    ]

scenario_monotonicity_tests=0

for model,need in itertools.product(
    MODELS,THRESHOLDS
):

    for g,i,c in itertools.product(
        GRID_LEVELS,
        INVERTERS,
        OUTPUT_CAPS
    ):

        for a,b in zip(
            RESERVES,RESERVES[1:]
        ):

            assert successes(
                g,a,i,c,model,need
            )<=successes(
                g,b,i,c,model,need
            )

            scenario_monotonicity_tests+=1

    for g,b,c in itertools.product(
        GRID_LEVELS,
        RESERVES,
        OUTPUT_CAPS
    ):

        for a,z in zip(
            INVERTERS,INVERTERS[1:]
        ):

            assert successes(
                g,b,a,c,model,need
            )<=successes(
                g,b,z,c,model,need
            )

            scenario_monotonicity_tests+=1

    for g,b,i in itertools.product(
        GRID_LEVELS,
        RESERVES,
        INVERTERS
    ):

        for a,z in zip(
            OUTPUT_CAPS,OUTPUT_CAPS[1:]
        ):

            assert successes(
                g,b,i,a,model,need
            )<=successes(
                g,b,i,z,model,need
            )

            scenario_monotonicity_tests+=1

    for b,i,c in itertools.product(
        RESERVES,
        INVERTERS,
        OUTPUT_CAPS
    ):

        for a,z in zip(
            GRID_LEVELS,GRID_LEVELS[1:]
        ):

            assert successes(
                a,b,i,c,model,need
            )<=successes(
                z,b,i,c,model,need
            )

            scenario_monotonicity_tests+=1

    for name in (
        "BLACKOUT_NO_ISLAND",
        "ACCESS_LOST"
    ):

        assert not success_sets[
            (name,model,need)
        ]

print("FACTORIAL MONOTONICITY: PASS")
print("NEGATIVE CONTROLS: PASS")

# ==================================================
# 10. MODEL SENSITIVITY
# ==================================================

sensitivity=[]

for s in scenarios:

    for need in THRESHOLDS:

        A=success_sets[
            (s["scenario_id"],MODELS[0],need)
        ]

        B=success_sets[
            (s["scenario_id"],MODELS[1],need)
        ]

        sensitivity.append(dict(
            scenario_id=s["scenario_id"],
            target_dc_kwh=need,
            m0_feasible=len(A),
            m1_feasible=len(B),
            both_models_feasible=len(A&B),
            either_model_feasible=len(A|B),
            model_disagreements=len(A^B),
            disagreement_percent=(
                100*len(A^B)/len(cohort)
            )
        ))

write_csv(
    "model_sensitivity.csv",
    sensitivity
)

# ==================================================
# 11. REQUIRED BATTERY POWER AND ENERGY
# ==================================================

reserve_sizing=[]

for model,need,g in itertools.product(
    MODELS,
    THRESHOLDS,
    GRID_LEVELS
):

    values=[
        requirements[(r["group"],model,need)]
        for r in cohort
        if requirements[
            (r["group"],model,need)
        ] is not None
    ]

    battery_ac=[
        max(0.,v-g*T)
        for v in values
    ]

    reserve_sizing.append(dict(
        model=model,
        target_dc_kwh=need,
        grid_kw=g,
        observed_baseline_eligible=len(values),
        minimum_usable_battery_kwh=quantiles([
            x/ETA_BATTERY
            for x in battery_ac
        ]),
        minimum_inverter_ac_kw=quantiles([
            x/T for x in battery_ac
        ])
    ))

write_json(
    "reserve_sizing_distributions.json",
    reserve_sizing
)

# ==================================================
# 12. SELECTED SCENARIOS FOR THE FINAL REPORT
# ==================================================

selected_ids=[
    "G172.5_B0_I80_C150",
    "G120_B0_I80_C150",
    "G60_B0_I80_C150",
    "G60_B10_I80_C150",
    "G60_B20_I80_C150",
    "G60_B40_I80_C150",
    "G0_B10_I80_C150",
    "G0_B20_I80_C150",
    "G0_B40_I80_C150",
    "G0_B40_I40_C150",
    "G0_B40_I120_C150",
    "G0_B40_I120_C100",
    "G0_B40_I120_C105",
    "G0_B40_I120_C50",
    "BLACKOUT_NO_ISLAND",
    "ACCESS_LOST"
]

lookup={
    (
        r["scenario_id"],
        r["model"],
        r["target_dc_kwh"]
    ):r
    for r in results
}

selected=[
    lookup[(name,MODELS[1],20)]
    for name in selected_ids
]

write_csv(
    "selected_20kwh_scenarios.csv",
    selected
)

summary=dict(
    stage="STAGE_03F",

    created_utc=datetime.now(
        timezone.utc
    ).isoformat(),

    original_test_first_windows=437,

    supported_analysis_sessions=len(cohort),

    unsupported_sessions=len(excluded),

    cohort_by_connector=dict(Counter(
        r["ccs"] for r in cohort
    )),

    input_power_support_kw=[
        common_min_kw,
        common_max_kw
    ],

    infrastructure_scenarios=len(scenarios),

    energy_thresholds_kwh=list(THRESHOLDS),

    models=list(MODELS),

    scenario_model_threshold_combinations=len(
        results
    ),

    individual_session_evaluations=evaluations,

    independent_inverse_tests=inverse_tests,

    max_inverse_error_kwh=max_inverse_error,

    anchored_response_monotonicity_tests=(
        monotonic_tests
    ),

    scenario_monotonicity_tests=(
        scenario_monotonicity_tests
    ),

    negative_controls="PASS",

    max_energy_balance_error_kwh=(
        max_energy_balance_error
    ),

    max_model_disagreement_percent=max(
        r["disagreement_percent"]
        for r in sensitivity
    ),

    empirical_replay=True,

    prospective_forecasting=False,

    actual_emergency_measurements=False,

    dynamic_charger_validation=False,

    model_scope=(
        "15-minute average system-level "
        "anchored sensitivity"
    ),

    battery_architecture=(
        "AC-coupled storage with assumed "
        "inverter efficiency"
    ),

    battery_efficiency=ETA_BATTERY,

    independent_final_test=False,

    status="RESERVE_STRESS_TEST_COMPLETE"
)

write_json("summary.json",summary)

print()
print("="*90)
print("COPY-PASTE REPORT - STAGE 03F")
print("="*90)

print()
print("FINAL VALIDATION SUMMARY:")
print(json.dumps(summary,indent=2))

print()
print("OBSERVED BASELINE ENERGY SUFFICIENCY:")

for need in THRESHOLDS:

    eligible=sum(
        r["observed_dc_kwh"]>=need
        for r in cohort
    )

    print(
        f"{need:2d} kWh:",
        f"{eligible}/{len(cohort)}",
        f"({100*eligible/len(cohort):.3f}%)"
    )

print()
print("SELECTED SCENARIOS - 20 kWh REQUIREMENT")

print(
    f"{'SCENARIO':30s}"
    f"{'FEASIBLE':>10s}"
    f"{'RATE%':>10s}"
    f"{'RETAINED%':>12s}"
)

for r in selected:

    retained=r[
        "retained_observed_service_percent"
    ]

    retained_text=(
        f"{retained:.3f}"
        if retained is not None
        else "NA"
    )

    print(
        f"{r['scenario_id']:30s}"
        f"{r['replay_feasible']:10d}"
        f"{r['replay_feasible_percent']:10.3f}"
        f"{retained_text:>12s}"
    )

print()
print("20 kWh RESERVE SIZING:")

for r in reserve_sizing:

    if (
        r["target_dc_kwh"]==20
        and r["model"]==MODELS[1]
    ):
        print(json.dumps(r))

print()
print("BLACKOUT - M1 - 150 kW CHARGER")
print("BATTERY ENERGY VS INVERTER POWER")

print(
    f"{'RESERVE':>10s}"
    f"{'INVERTER':>12s}"
    f"{'10kWh%':>10s}"
    f"{'15kWh%':>10s}"
    f"{'20kWh%':>10s}"
    f"{'25kWh%':>10s}"
    f"{'30kWh%':>10s}"
)

for b,i in itertools.product(
    RESERVES,INVERTERS
):

    name=f"G0_B{b}_I{i}_C150"

    rates=[
        lookup[
            (name,MODELS[1],need)
        ]["replay_feasible_percent"]
        for need in THRESHOLDS
    ]

    print(
        f"{b:10.0f}"
        f"{i:12.0f}"
        +"".join(
            f"{v:10.3f}"
            for v in rates
        )
    )

print()
print("SELECTED FAILURE REASONS:")

for r in selected:

    print(
        r["scenario_id"],
        r["failure_reasons_json"]
    )

print()
print("OUTPUT FILES:")

for p in sorted(OUT.iterdir()):

    print(
        p.name,
        p.stat().st_size,
        "bytes"
    )

print()
print(
    "STAGE_03F_STATUS:",
    summary["status"]
)

print("="*90)
