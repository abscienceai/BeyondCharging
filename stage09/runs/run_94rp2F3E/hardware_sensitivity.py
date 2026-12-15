import csv
import json
import math
import sys
import statistics
import itertools
import importlib.util

from collections import defaultdict
from pathlib import Path
from datetime import datetime, timezone

D,B,N,O = map(Path,sys.argv[1:])

EPS=1e-8

CAPACITIES=(75,100,150)
POWERS=(80,120,160)

STARTS=tuple(range(0,7561,1080))

assert len(STARTS)==8

POLICIES=(
    "LOCAL_ADMIT",
    "NETWORK_ADMIT",
    "LOCAL_GUARD",
    "NETWORK_GUARD"
)

FAULTS=(
    "NOMINAL",
    "PHASED_DERATE",
    "ACCESS_LOSS"
)

PATTERNS=("BALANCED","HOTSPOT")

MOBILITY={
    "BASE_20":(1,20),
    "BASE_30":(1,30),
    "SLOW_30":(2,30)
}

DISTRIBUTIONS=(
    "EQUAL",
    "HOTSPOT_LOW",
    "HOTSPOT_HIGH"
)

def read(path):
    with path.open(
        encoding="utf-8",newline=""
    ) as f:
        return list(csv.DictReader(f))

def write(name,rows):
    assert rows,name

    with (O/name).open(
        "w",encoding="utf-8",newline=""
    ) as f:

        w=csv.DictWriter(
            f,fieldnames=list(rows[0])
        )

        w.writeheader()
        w.writerows(rows)

def write_json(name,obj):
    (O/name).write_text(
        json.dumps(
            obj,indent=2,allow_nan=False
        ),
        encoding="utf-8"
    )

def near(a,b,tol=1e-6):
    assert abs(a-b)<=tol,(a,b)

def mean(x):
    return statistics.fmean(x)

# ==================================================
# 1. LOAD FROZEN NETWORK SIMULATION ENGINE
# ==================================================

previous=json.loads(
    (N/"results/summary.json").read_text()
)

assert previous["status"]=="NETWORK_PILOT_COMPLETE"
assert previous["branches"]==22464
assert previous["bridge_checks"]==4608

spec=importlib.util.spec_from_file_location(
    "frozen_network_ccr",
    N/"network_ccr.py"
)

net=importlib.util.module_from_spec(spec)
spec.loader.exec_module(net)

assert set(POLICIES)<=set(net.POLICIES)
assert set(STARTS)<=set(net.STARTS)

config=json.loads(
    (N/"results/config.json").read_text()
)

REF={
    int(k):float(v)
    for k,v in config[
        "service_ac_requirements"
    ].items()
}

assert set(REF)=={10,15,20,25}

Q=REF[20]

near(Q,23.587159586323544)

TRAVEL=tuple(
    tuple(row)
    for row in config["travel_minutes"]
)

assert TRAVEL==net.TRAVEL

net.tests(REF)

print("FROZEN NETWORK ENGINE LOADED")

# ==================================================
# 2. EXACT EMPIRICAL DEMAND AND INITIAL STATES
# ==================================================

traces=defaultdict(list)

for r in read(D/"pilot_ac_demand.csv"):

    p=(
        float(r["ccs1_observed_kw"] or 0.),
        float(r["ccs2_observed_kw"] or 0.)
    )

    near(
        sum(p),
        float(r["recorded_ac_demand_kw"])
    )

    traces[r["period"]].append(
        (r["timestamp_local"],p)
    )

assert len(traces)==2

for period,rows in traces.items():

    rows.sort()

    assert len(rows)==10080

    assert all(
        (
            datetime.fromisoformat(b[0])
            -datetime.fromisoformat(a[0])
        ).total_seconds()==60
        for a,b in zip(rows,rows[1:])
    )

    traces[period]=[
        r[1] for r in rows
    ]

states={}

for r in read(
    B/"integrated_outage_branches.csv"
):

    if (
        r["outage_policy"]!="GREEDY"
        or int(r["duration_min"])!=180
        or r["pattern"]!="REPEAT_30"
        or r["normal_policy"]!="FIXED_R30"
    ):

        continue

    k=(
        r["period"],
        float(r["grid_kw"]),
        r["rule"],
        int(r["start_index"])
    )

    assert k not in states

    states[k]=float(r["initial_kwh"])

assert len(states)==440

basecases=[]

for period,grid,rule,st in itertools.product(
    sorted(traces),
    (60,120),
    ("ALL_HEADROOM","NO_UNOBSERVED"),
    STARTS
):

    offsets=[
        st+180*i
        for i in range(4)
    ]

    loads=[
        traces[period][j:j+180]
        for j in offsets
    ]

    initials=[
        states[period,grid,rule,j]
        for j in offsets
    ]

    assert all(
        len(x)==180
        for x in loads
    )

    assert all(
        20-EPS<=x<=100+EPS
        for x in initials
    )

    basecases.append((
        dict(
            period=period,
            grid_kw=grid,
            rule=rule,
            start_index=st
        ),
        loads,
        initials
    ))

assert len(basecases)==64

print("BASE STARTING STATES:",len(basecases))

# ==================================================
# 3. ORIGINAL STAGE 08 REGRESSION TARGETS
# ==================================================

old={}

KEYS=(
    "period",
    "grid_kw",
    "rule",
    "start_index",
    "pattern",
    "fault",
    "deadline_min",
    "policy"
)

for r in read(
    N/"results/network_branches.csv"
):

    if (
        int(r["start_index"]) not in STARTS
        or int(r["deadline_min"]) not in (20,30)
        or r["policy"] not in POLICIES
    ):

        continue

    k=(
        r["period"],
        float(r["grid_kw"]),
        r["rule"],
        int(r["start_index"]),
        r["pattern"],
        r["fault"],
        int(r["deadline_min"]),
        r["policy"]
    )

    assert k not in old

    old[k]=r

assert len(old)==3072

# ==================================================
# 4. CONTROLLED INITIAL ENERGY DISTRIBUTIONS
# ==================================================

def redistribute(initial,mode):

    total=math.fsum(initial)

    if mode=="ORIGINAL":

        a=list(initial)

    elif mode=="EQUAL":

        a=[total/4]*4

    elif mode=="HOTSPOT_LOW":

        # Minimum feasible energy at site A.
        x=max(20.,total-300.)

        a=[x]+[(total-x)/3]*3

    elif mode=="HOTSPOT_HIGH":

        # Maximum feasible energy at site A.
        x=min(100.,total-60.)

        a=[x]+[(total-x)/3]*3

    else:

        raise ValueError(mode)

    assert len(a)==4

    assert all(
        20-EPS<=x<=100+EPS
        for x in a
    )

    near(math.fsum(a),total)

    return a

for initial in (
    [20.,20.,20.,20.],
    [100.,100.,100.,100.],
    [50.,60.,80.,100.]
):

    for mode in DISTRIBUTIONS:

        redistribute(initial,mode)

assert redistribute(
    [50.,60.,80.,100.],
    "HOTSPOT_LOW"
)[0]==20.

assert redistribute(
    [50.,60.,80.,100.],
    "HOTSPOT_HIGH"
)[0]==100.

print("EQUAL-ENERGY DISTRIBUTION TESTS: PASS")

# ==================================================
# 5. HARDWARE AND MOBILITY SENSITIVITY ENGINE
# ==================================================

def evaluate(
    loads,initials,jobs,
    capacity,power,
    mobility,fault,policy
):

    # The original network engine is preserved.
    # Only declared physical parameters change.

    net.CAP=float(capacity)

    net.FLOOR=.20*capacity

    multiplier,deadline=MOBILITY[mobility]

    travel=tuple(
        tuple(
            multiplier*x
            for x in row
        )
        for row in TRAVEL
    )

    def power_fn(i,t):

        # Preserve the relative derating
        # fractions of the Stage 08 faults.

        return (
            net.actual_power(fault,i,t)
            *power/120.
        )

    access=[
        fault!="ACCESS_LOSS",
        True,True,True
    ]

    result=net.simulate(
        loads,
        initials,
        jobs,
        policy,
        power_fn,
        access,
        travel,
        2,
        deadline,
        Q
    )

    # Individual port limit remains 120 kW AC
    # equivalent in the original network engine.

    near(
        result["initial_kwh"],
        math.fsum(initials)
    )

    assert (
        4*net.FLOOR-EPS
        <=result["final_kwh"]
        <=4*net.CAP+EPS
    )

    assert (
        result["max_site_balance_error_kwh"]
        <1e-6
    )

    assert (
        result["completed"]
        <=result["admitted"]
        <=result["jobs"]
    )

    if fault!="PHASED_DERATE":

        assert result["admitted_incomplete"]==0

    if policy.startswith("LOCAL"):

        assert result["redirected"]==0

    return result

# ==================================================
# 6. COMPLETE FACTORIAL EXPERIMENT
# ==================================================

results=[]
paired=[]
regression=[]

def run_group(
    base,loads,initials,
    capacity,power,mobility,
    pattern,fault,distribution
):

    jobs=net.make_jobs(
        REF,
        base["start_index"],
        pattern
    )

    assert len(jobs)==24

    assert all(
        sum(j[2]==z for j in jobs)==6
        for z in REF
    )

    meta=dict(
        **base,
        capacity_kwh=capacity,
        inverter_kw=power,
        mobility=mobility,
        deadline_min=MOBILITY[mobility][1],
        pattern=pattern,
        fault=fault,
        distribution=distribution,

        initial_site_a_kwh=initials[0],
        initial_site_b_kwh=initials[1],
        initial_site_c_kwh=initials[2],
        initial_site_d_kwh=initials[3]
    )

    local={}

    for policy in POLICIES:

        x=evaluate(
            loads,initials,jobs,
            capacity,power,
            mobility,fault,policy
        )

        local[policy]=x

        row=dict(
            **meta,
            policy=policy,
            **x
        )

        results.append(row)

        # Exact regression against the original
        # hardware, travel and initial conditions.

        if (
            capacity==100
            and power==120
            and mobility in (
                "BASE_20","BASE_30"
            )
            and distribution=="ORIGINAL"
        ):

            k=tuple(
                row[f] for f in KEYS
            )

            prior=old[k]

            errors=[]

            for f,value in x.items():

                if isinstance(
                    value,(int,float)
                ):

                    errors.append(
                        abs(
                            value-float(prior[f])
                        )
                    )

                elif f=="denial_reasons":

                    assert (
                        json.loads(value)
                        ==json.loads(prior[f])
                    )

                else:

                    assert str(value)==prior[f]

            err=max(errors)

            assert err<1e-6,(k,err)

            regression.append(dict(
                **{
                    f:row[f] for f in KEYS
                },
                max_error=err,
                status="PASS"
            ))

    # Same hardware, same starting state,
    # same jobs and routine demand.

    for network,baseline in (
        ("NETWORK_ADMIT","LOCAL_ADMIT"),
        ("NETWORK_GUARD","LOCAL_GUARD")
    ):

        x=local[network]
        y=local[baseline]

        near(
            x["initial_kwh"],
            y["initial_kwh"]
        )

        near(
            x["routine_demand_kwh"],
            y["routine_demand_kwh"]
        )

        assert x["jobs"]==y["jobs"]

        paired.append(dict(
            **meta,
            policy=network,
            baseline=baseline,

            delta_completed=(
                x["completed"]-y["completed"]
            ),

            delta_target_kwh=(
                x["completed_target_kwh"]
                -y["completed_target_kwh"]
            ),

            delta_routine_kwh=(
                x["routine_served_kwh"]
                -y["routine_served_kwh"]
            ),

            delta_aux_unserved_kwh=(
                x["aux_unserved_kwh"]
                -y["aux_unserved_kwh"]
            )
        ))

for index,(base,loads,initial) in enumerate(
    basecases,1
):

    # ------------------------------------------------
    # Part A: hardware and travel-time sensitivity.
    # ------------------------------------------------

    for cap,power,mobility,pattern,fault in itertools.product(
        CAPACITIES,
        POWERS,
        MOBILITY,
        PATTERNS,
        FAULTS
    ):

        # Same initial SOC fraction as Stage 08,
        # not the same absolute stored energy
        # across different battery sizes.

        scaled=[
            x*cap/100.
            for x in initial
        ]

        for old_e,new_e in zip(
            initial,scaled
        ):

            near(
                old_e/100.,
                new_e/cap
            )

        run_group(
            base,loads,scaled,
            cap,power,mobility,
            pattern,fault,"ORIGINAL"
        )

    # ------------------------------------------------
    # Part B: same total capacity and initial energy,
    # different spatial distribution.
    # ------------------------------------------------

    for distribution,fault in itertools.product(
        DISTRIBUTIONS,FAULTS
    ):

        redistributed=redistribute(
            initial,distribution
        )

        near(
            sum(redistributed),
            sum(initial)
        )

        run_group(
            base,loads,redistributed,
            100,120,"BASE_30",
            "HOTSPOT",fault,distribution
        )

    if index%4==0:

        print(
            "STARTING STATES:",
            index,"/64",
            "NETWORK RUNS:",
            len(results),
            flush=True
        )

assert len(results)==43776
assert len(paired)==21888
assert len(regression)==3072

print("STAGE 08 REGRESSION: 3072/3072 PASS")

write("hardware_branches.csv",results)
write("paired_coordination_effects.csv",paired)
write("stage08_regression.csv",regression)

# ==================================================
# 7. INDEPENDENT COMPARISON LOOKUP
# ==================================================

ALL_KEYS=(
    "period",
    "grid_kw",
    "rule",
    "start_index",
    "capacity_kwh",
    "inverter_kw",
    "mobility",
    "pattern",
    "fault",
    "distribution",
    "policy"
)

lookup={}

for r in results:

    k=tuple(r[f] for f in ALL_KEYS)

    assert k not in lookup

    lookup[k]=r

def counterpart(row,**changes):

    x={**row,**changes}

    return lookup[
        tuple(x[f] for f in ALL_KEYS)
    ]

# Local service must not change solely
# because travel times to other sites change.

local_travel_checks=0

for r in results:

    if (
        r["distribution"]=="ORIGINAL"
        and r["mobility"]=="BASE_30"
        and r["policy"].startswith("LOCAL")
    ):

        for mobility in (
            "BASE_20","SLOW_30"
        ):

            other=counterpart(
                r,mobility=mobility
            )

            for f in (
                "completed",
                "admitted",
                "critical_ac_kwh",
                "routine_served_kwh",
                "final_kwh",
                "aux_unserved_kwh"
            ):

                near(
                    r[f],other[f]
                )

            local_travel_checks+=1

assert local_travel_checks==13824

print(
    "LOCAL TRAVEL NEGATIVE CONTROLS:",
    local_travel_checks,
    "PASS"
)

# ==================================================
# 8. HARDWARE COMPARISONS
# ==================================================

hardware_effects=[]
distribution_effects=[]

for r in results:

    if r["distribution"]=="ORIGINAL":

        ref=counterpart(
            r,
            capacity_kwh=100,
            inverter_kw=120
        )

        hardware_effects.append(dict(
            **{
                f:r[f] for f in ALL_KEYS
            },

            delta_completed_vs_reference=(
                r["completed"]-ref["completed"]
            ),

            delta_target_kwh_vs_reference=(
                r["completed_target_kwh"]
                -ref["completed_target_kwh"]
            ),

            delta_routine_kwh_vs_reference=(
                r["routine_served_kwh"]
                -ref["routine_served_kwh"]
            ),

            delta_initial_kwh_vs_reference=(
                r["initial_kwh"]-ref["initial_kwh"]
            )
        ))

    else:

        ref=counterpart(
            r,distribution="ORIGINAL"
        )

        near(
            r["initial_kwh"],
            ref["initial_kwh"]
        )

        near(
            r["routine_demand_kwh"],
            ref["routine_demand_kwh"]
        )

        assert r["jobs"]==ref["jobs"]

        distribution_effects.append(dict(
            **{
                f:r[f] for f in ALL_KEYS
            },

            delta_completed=(
                r["completed"]-ref["completed"]
            ),

            delta_target_kwh=(
                r["completed_target_kwh"]
                -ref["completed_target_kwh"]
            ),

            delta_routine_kwh=(
                r["routine_served_kwh"]
                -ref["routine_served_kwh"]
            ),

            delta_site_a_kwh=(
                r["initial_site_a_kwh"]
                -ref["initial_site_a_kwh"]
            ),

            total_initial_energy_error_kwh=abs(
                r["initial_kwh"]
                -ref["initial_kwh"]
            )
        ))

assert len(hardware_effects)==41472
assert len(distribution_effects)==2304

write(
    "hardware_vs_reference.csv",
    hardware_effects
)

write(
    "equal_energy_distribution_effects.csv",
    distribution_effects
)

# ==================================================
# 9. AGGREGATE PERFORMANCE
# ==================================================

GROUP_FIELDS=(
    "capacity_kwh",
    "inverter_kw",
    "mobility",
    "pattern",
    "fault",
    "distribution",
    "policy"
)

groups=defaultdict(list)

for r in results:

    groups[
        tuple(r[f] for f in GROUP_FIELDS)
    ].append(r)

agg=[]

for k,rr in sorted(groups.items()):

    assert len(rr)==64

    jobs=sum(r["jobs"] for r in rr)

    completed=sum(
        r["completed"] for r in rr
    )

    admitted=sum(
        r["admitted"] for r in rr
    )

    target=sum(
        r["completed_target_kwh"]
        for r in rr
    )

    # Six services at each of the four
    # energy targets in every branch.

    requested_target=(
        len(rr)*6*sum(REF)
    )

    agg.append(
        dict(zip(GROUP_FIELDS,k))
        |dict(
            branches=len(rr),

            total_network_capacity_kwh=(
                4*k[0]
            ),

            total_network_inverter_kw=(
                4*k[1]
            ),

            jobs=jobs,
            completed=completed,
            admitted=admitted,

            completion_pct=(
                100*completed/jobs
            ),

            admitted_completion_pct=(
                100*completed/admitted
                if admitted else None
            ),

            completed_target_kwh=target,

            completed_target_energy_pct=(
                100*target/requested_target
            ),

            mean_initial_kwh=mean([
                r["initial_kwh"] for r in rr
            ]),

            mean_final_kwh=mean([
                r["final_kwh"] for r in rr
            ]),

            mean_routine_kwh=mean([
                r["routine_served_kwh"]
                for r in rr
            ]),

            mean_partial_kwh=mean([
                r["partial_ac_kwh"]
                for r in rr
            ]),

            mean_aux_unserved_kwh=mean([
                r["aux_unserved_kwh"]
                for r in rr
            ]),

            redirected_completed=sum(
                r["redirected_completed"]
                for r in rr
            ),

            **{
                f"completion_{z}_pct":
                100*sum(
                    r[f"completed_{z}"]
                    for r in rr
                )/sum(
                    r[f"requested_{z}"]
                    for r in rr
                )
                for z in REF
            }
        )
    )

assert len(agg)==684

write("hardware_summary.csv",agg)

# ==================================================
# 10. PAIRED COORDINATION EFFECTS
# ==================================================

PAIR_FIELDS=(
    "capacity_kwh",
    "inverter_kw",
    "mobility",
    "pattern",
    "fault",
    "distribution",
    "policy",
    "baseline"
)

pairgroups=defaultdict(list)

for r in paired:

    pairgroups[
        tuple(r[f] for f in PAIR_FIELDS)
    ].append(r)

effects=[]

for k,rr in sorted(pairgroups.items()):

    assert len(rr)==64

    effects.append(
        dict(zip(PAIR_FIELDS,k))
        |dict(
            branches=len(rr),

            improved=sum(
                r["delta_completed"]>0
                for r in rr
            ),

            worsened=sum(
                r["delta_completed"]<0
                for r in rr
            ),

            equal=sum(
                r["delta_completed"]==0
                for r in rr
            ),

            net_completed=sum(
                r["delta_completed"]
                for r in rr
            ),

            net_target_kwh=sum(
                r["delta_target_kwh"]
                for r in rr
            ),

            mean_delta_routine_kwh=mean([
                r["delta_routine_kwh"]
                for r in rr
            ]),

            mean_delta_aux_unserved_kwh=mean([
                r["delta_aux_unserved_kwh"]
                for r in rr
            ])
        )
    )

assert len(effects)==342

write(
    "coordination_summary.csv",
    effects
)

# ==================================================
# 11. RESOURCE-AND-SERVICE PARETO ANALYSIS
# ==================================================

# Resource objectives:
#   Minimize total nominal storage capacity.
#   Minimize total nominal inverter power.
#
# Service objectives:
#   Maximize completed critical services.
#   Maximize completed target energy.
#   Maximize routine AC service.
#   Minimize unserved auxiliary energy.
#
# No economic weighting is assumed.

pareto_groups=defaultdict(list)

for r in agg:

    if r["distribution"]!="ORIGINAL":
        continue

    k=(
        r["mobility"],
        r["pattern"],
        r["fault"]
    )

    pareto_groups[k].append(r)

def objectives(r):

    return (
        -r["total_network_capacity_kwh"],
        -r["total_network_inverter_kw"],
        r["completed"],
        r["completed_target_kwh"],
        r["mean_routine_kwh"],
        -r["mean_aux_unserved_kwh"]
    )

def dominates(a,b):

    x,y=objectives(a),objectives(b)

    return (
        all(
            u>=v-EPS
            for u,v in zip(x,y)
        )

        and any(
            u>v+EPS
            for u,v in zip(x,y)
        )
    )

pareto=[]

for k,rr in sorted(
    pareto_groups.items()
):

    assert len(rr)==36

    for r in rr:

        pareto.append(dict(
            **r,
            non_dominated=not any(
                dominates(x,r)
                for x in rr
            )
        ))

assert len(pareto)==648

write("hardware_service_pareto.csv",pareto)

# ==================================================
# 12. HARDWARE SUBSTITUTION COMPARISONS
# ==================================================

# This is not a cost-equivalence claim.
# Compare smaller coordinated hardware with
# the original local-reference configuration
# using the same demand and fault conditions.

substitution=[]

for r in agg:

    if (
        r["distribution"]!="ORIGINAL"
        or r["policy"] not in (
            "NETWORK_ADMIT","NETWORK_GUARD"
        )
    ):

        continue

    baseline=r["policy"].replace(
        "NETWORK","LOCAL"
    )

    candidates=[
        x for x in agg
        if x["capacity_kwh"]==100
        and x["inverter_kw"]==120
        and x["policy"]==baseline
        and x["mobility"]==r["mobility"]
        and x["pattern"]==r["pattern"]
        and x["fault"]==r["fault"]
        and x["distribution"]=="ORIGINAL"
    ]

    assert len(candidates)==1

    b=candidates[0]

    substitution.append(dict(
        **{
            f:r[f] for f in GROUP_FIELDS
        },

        baseline_policy=baseline,

        capacity_change_pct=(
            r["capacity_kwh"]-100
        ),

        inverter_change_pct=(
            100*(r["inverter_kw"]/120.-1.)
        ),

        completed=r["completed"],

        baseline_completed=b["completed"],

        delta_completed=(
            r["completed"]-b["completed"]
        ),

        delta_target_kwh=(
            r["completed_target_kwh"]
            -b["completed_target_kwh"]
        ),

        delta_mean_routine_kwh=(
            r["mean_routine_kwh"]
            -b["mean_routine_kwh"]
        ),

        delta_mean_aux_unserved_kwh=(
            r["mean_aux_unserved_kwh"]
            -b["mean_aux_unserved_kwh"]
        ),

        matches_critical_count=(
            r["completed"]>=b["completed"]
        ),

        matches_all_service_objectives=(
            r["completed"]>=b["completed"]

            and r["completed_target_kwh"]
                >=b["completed_target_kwh"]

            and r["mean_routine_kwh"]
                >=b["mean_routine_kwh"]-EPS

            and r["mean_aux_unserved_kwh"]
                <=b["mean_aux_unserved_kwh"]+EPS
        )
    ))

assert len(substitution)==324

write(
    "hardware_substitution_comparisons.csv",
    substitution
)

# ==================================================
# 13. FINAL SCIENTIFIC AUDIT
# ==================================================

summary=dict(
    stage="STAGE_09",

    created_utc=datetime.now(
        timezone.utc
    ).isoformat(),

    base_starting_states=len(basecases),

    hardware_combinations=(
        len(CAPACITIES)*len(POWERS)
    ),

    hardware_sensitivity_runs=len(
        hardware_effects
    ),

    spatial_distribution_runs=len(
        distribution_effects
    ),

    total_network_runs=len(results),

    station_minute_steps=(
        len(results)*4*180
    ),

    equal_hardware_coordination_pairs=len(
        paired
    ),

    stage08_regression_passed=len(
        regression
    ),

    max_stage08_regression_error=max(
        r["max_error"]
        for r in regression
    ),

    local_travel_negative_controls=(
        local_travel_checks
    ),

    max_equal_energy_distribution_error_kwh=max(
        r["total_initial_energy_error_kwh"]
        for r in distribution_effects
    ),

    max_step_balance_error_kwh=max(
        r["max_step_error_kwh"]
        for r in results
    ),

    max_site_balance_error_kwh=max(
        r["max_site_balance_error_kwh"]
        for r in results
    ),

    aggregated_cases=len(agg),

    pareto_cases=len(pareto),

    pareto_non_dominated_rows=sum(
        r["non_dominated"]
        for r in pareto
    ),

    resource_sensitivity=True,

    economic_equivalence_claimed=False,

    normal_operation_resimulated_for_new_hardware=False,

    initial_soc_fraction_preserved=True,

    actual_city_validation=False,

    external_hardware_validation=False,

    travel_energy_modeled=False,

    independent_measurement_sites=False,

    status="HARDWARE_AND_RESOURCE_SENSITIVITY_COMPLETE"
)

write_json("summary.json",summary)

write_json("config.json",dict(
    capacities_kwh=CAPACITIES,
    inverter_powers_kw=POWERS,
    starts=STARTS,
    mobility=MOBILITY,
    faults=FAULTS,
    patterns=PATTERNS,
    policies=POLICIES,
    distributions=DISTRIBUTIONS,

    physical_soc_floor_fraction=.20,

    charger_port_cap_ac_kw=120,

    ports_per_site=2,

    eta_discharge=.95,

    aux_kw_per_site=2,

    initial_state_rule=(
        "Scale frozen Stage 08 initial energy "
        "by nominal capacity ratio; "
        "preserve SOC fraction"
    ),

    fault_rule=(
        "Preserve Stage 08 fractional "
        "power derating"
    ),

    distribution_rule=(
        "Preserve total initial energy and "
        "total hardware; redistribute energy "
        "within physical bounds"
    ),

    policy_scope="Outage-only sensitivity"
))

# ==================================================
# 14. FINAL COPY-PASTE REPORT
# ==================================================

print()
print("="*90)
print("COPY-PASTE REPORT - STAGE 09")
print("="*90)

print()
print("FINAL VALIDATION SUMMARY:")
print(json.dumps(summary,indent=2))

print()
print("HARDWARE MATRIX:")
print("HOTSPOT / BASE_30 / PHASED_DERATE")

print(
    f"{'CAPACITY':>9s}"
    f"{'POWER':>8s}"
    f" {'POLICY':17s}"
    f"{'DONE':>8s}"
    f"{'DONE%':>9s}"
    f"{'TARGET':>10s}"
    f"{'ROUTINE':>10s}"
    f"{'AUX_LOST':>10s}"
)

for r in agg:

    if (
        r["distribution"]=="ORIGINAL"
        and r["mobility"]=="BASE_30"
        and r["pattern"]=="HOTSPOT"
        and r["fault"]=="PHASED_DERATE"
    ):

        print(
            f"{r['capacity_kwh']:9.0f}"
            f"{r['inverter_kw']:8.0f}"
            f" {r['policy']:17s}"
            f"{r['completed']:8d}"
            f"{r['completion_pct']:9.3f}"
            f"{r['completed_target_kwh']:10.1f}"
            f"{r['mean_routine_kwh']:10.3f}"
            f"{r['mean_aux_unserved_kwh']:10.3f}"
        )

print()
print("TRAVEL-TIME SENSITIVITY:")
print("100 kWh / 120 kW / HOTSPOT")

for r in agg:

    if (
        r["capacity_kwh"]==100
        and r["inverter_kw"]==120
        and r["pattern"]=="HOTSPOT"
        and r["distribution"]=="ORIGINAL"
        and r["policy"]=="NETWORK_ADMIT"
    ):

        print(json.dumps({
            k:r[k]
            for k in (
                "fault",
                "mobility",
                "completed",
                "completion_pct",
                "completed_target_kwh",
                "mean_routine_kwh",
                "redirected_completed"
            )
        }))

print()
print("EQUAL TOTAL INITIAL ENERGY:")
print("SPATIAL DISTRIBUTION SENSITIVITY")

for r in agg:

    if (
        r["capacity_kwh"]==100
        and r["inverter_kw"]==120
        and r["mobility"]=="BASE_30"
        and r["pattern"]=="HOTSPOT"
        and r["policy"] in (
            "LOCAL_ADMIT",
            "NETWORK_ADMIT"
        )
    ):

        print(json.dumps({
            k:r[k]
            for k in (
                "fault",
                "distribution",
                "policy",
                "mean_initial_kwh",
                "completed",
                "completion_pct",
                "completed_target_kwh",
                "mean_routine_kwh"
            )
        }))

print()
print("SMALLER COORDINATED HARDWARE")
print("VS ORIGINAL LOCAL HARDWARE")

for r in substitution:

    if (
        r["capacity_kwh"]<=100
        and r["inverter_kw"]<=120
        and (
            r["capacity_kwh"]<100
            or r["inverter_kw"]<120
        )
        and r["mobility"]=="BASE_30"
        and r["pattern"]=="HOTSPOT"
        and r["policy"]=="NETWORK_ADMIT"
    ):

        print(json.dumps(r))

print()
print("REFERENCE HARDWARE COORDINATION EFFECTS:")

for r in effects:

    if (
        r["capacity_kwh"]==100
        and r["inverter_kw"]==120
        and r["distribution"]=="ORIGINAL"
        and r["mobility"]=="BASE_30"
    ):

        print(json.dumps(r))

print()
print("OUTPUT FILES:")

for p in sorted(O.iterdir()):

    print(
        p.name,p.stat().st_size,"bytes"
    )

print()
print(
    "STAGE_09_STATUS:",
    summary["status"]
)

print("="*90)
