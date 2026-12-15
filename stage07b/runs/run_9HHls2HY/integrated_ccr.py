import csv
import gzip
import json
import math
import sys
import statistics
import importlib.util

from bisect import bisect_right
from collections import defaultdict, deque, Counter
from datetime import datetime, timezone
from pathlib import Path

D,S,A,F,O = map(Path,sys.argv[1:])

DT=1/60
ETA=.95
EPS=1e-8
HISTORY=60
RECOVERY=120
CAP=100.
PHYSICAL=20.
INITIAL=80.

NORMAL_POLICIES=(
    "FREE",
    "FIXED_R30",
    "FIXED_R40",
    "FIXED_R50",
    "SERVICE_1",
    "SERVICE_2",
    "CCR_ADAPTIVE"
)

FIXED={
    "FREE":20.,
    "FIXED_R30":50.,
    "FIXED_R40":60.,
    "FIXED_R50":70.
}

RULES=(
    "ALL_HEADROOM",
    "NO_UNOBSERVED"
)

OUTAGE_CASES=(
    (15,"ONE"),
    (60,"ONE"),
    (60,"REPEAT_30"),
    (180,"ONE"),
    (180,"REPEAT_30")
)

STARTS=list(range(0,10080-180-120+1,180))

assert len(STARTS)==55

def near(a,b,tol=1e-6):
    assert abs(a-b)<=tol,(a,b)

def read(p):
    with p.open(
        encoding="utf-8",
        newline=""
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

def avg(x):
    return statistics.fmean(x)

# ==================================================
# 1. LOAD FROZEN STAGE 07A CONTROL
# ==================================================

previous=json.loads(
    (A/"results/summary.json").read_text()
)

assert previous["status"]==(
    "CCR_POLICY_COMPARISON_COMPLETE"
)

assert previous["baseline_regression"]==8800
assert previous["admitted_but_incomplete"]==0

Q=float(previous["reference_ac_kwh"])
U=Q/ETA

TARGET1=PHYSICAL+U
TARGET2=PHYSICAL+2*U

RECHARGE_TRIGGER=Q/(ETA*ETA)

near(Q,23.587159586323544)

assert TARGET2<CAP
assert INITIAL>=TARGET2
assert 120*.25>=Q
assert 80*.25<Q

# Reuse Stage 07A without executing its main().

spec=importlib.util.spec_from_file_location(
    "frozen_ccr_control",
    A/"ccr_control.py"
)

ccr=importlib.util.module_from_spec(spec)
spec.loader.exec_module(ccr)

OUTAGE_POLICIES=tuple(ccr.POLICIES)

assert len(OUTAGE_POLICIES)==4

print("FROZEN CCR CONTROLLER LOADED")

ccr.selftest(Q)

# ==================================================
# 2. REFERENCE REQUIREMENTS
# ==================================================

REQ=[]

for r in read(
    F/"session_energy_requirements.csv"
):

    if (
        r["model"]=="M1_AFFINE_LOSS"
        and float(r["target_dc_kwh"])==20
        and r["status"]=="SUPPORTED"
    ):

        v=float(r["required_ac_kwh"])

        assert 0<v<=30+EPS

        REQ.append(v/ETA)

REQ.sort()

assert len(REQ)==179

near(
    REQ[math.ceil(.95*len(REQ))-1],
    U
)

# ==================================================
# 3. CAUSAL NORMAL RESERVE POLICY
# ==================================================

def reserve_floor(policy,history):

    if policy in FIXED:
        return FIXED[policy]

    if policy=="SERVICE_1":
        return TARGET1

    if policy=="SERVICE_2":
        return TARGET2

    if policy=="CCR_ADAPTIVE":

        assert len(history)==HISTORY

        # Previous 60 minutes only.
        #
        # Potential AC recharge energy needed
        # to restore one complete service.
        #
        # This is a causal availability indicator,
        # not an outage or demand forecast.

        return (
            TARGET1
            if math.fsum(history)
               >=RECHARGE_TRIGGER-EPS
            else TARGET2
        )

    raise ValueError(policy)

def recharge_factor(rule,n):

    assert rule in RULES

    return float(
        rule=="ALL_HEADROOM" or n>0
    )

def potential_headroom(demand,grid,rule,n):

    return min(
        60*DT,
        max(
            0.,
            grid*DT-demand
        )*recharge_factor(rule,n)
    )

def initial_history():

    # Conservative cold start.
    # Unknown historical availability is zero.

    return deque(
        [0.]*HISTORY,
        maxlen=HISTORY
    )

# ==================================================
# 4. ENERGY-CONSERVING NORMAL DISPATCH
# ==================================================

def normal_step(e,demand,grid,floor,rule,n):

    assert PHYSICAL-EPS<=e<=CAP+EPS
    assert PHYSICAL<=floor<=CAP

    assert demand>=0 and grid>=0

    direct=min(
        demand,grid*DT
    )

    discharge=min(
        demand-direct,
        120*DT,
        max(0.,e-floor)*ETA
    )

    charge=(
        min(
            max(
                0.,
                grid*DT-direct
            )*recharge_factor(rule,n),
            60*DT,
            max(0.,CAP-e)/ETA
        )
        if discharge==0.
        else 0.
    )

    new=e+ETA*charge-discharge/ETA

    served=direct+discharge
    imp=direct+charge

    loss=(
        charge*(1-ETA)
        +discharge*(1/ETA-1)
    )

    err=abs(
        e+imp-new-served-loss
    )

    assert err<EPS

    assert (
        PHYSICAL-EPS
        <=new<=CAP+EPS
    )

    # A dynamic target can rise above current SOC.
    # Such a target does not create energy.
    # Further discharge is prohibited until recovery.

    assert new>=min(e,floor)-EPS

    assert served<=demand+EPS
    assert imp<=grid*DT+EPS

    assert charge<=60*DT+EPS
    assert discharge<=120*DT+EPS

    assert not(
        charge>EPS and discharge>EPS
    )

    if e<floor-EPS:
        assert discharge<=EPS

    return (
        new,served,imp,
        charge,discharge,loss,err
    )

# ==================================================
# 5. INDEPENDENT BOUNDARY TESTS
# ==================================================

def selftest():

    h=initial_history()

    near(
        reserve_floor("CCR_ADAPTIVE",h),
        TARGET2
    )

    h=deque(
        [1.]*HISTORY,maxlen=HISTORY
    )

    near(
        reserve_floor("CCR_ADAPTIVE",h),
        TARGET1
    )

    x=normal_step(
        30.,2.,60.,TARGET2,
        "ALL_HEADROOM",1
    )

    near(x[0],30.)
    near(x[1],1.)
    near(x[4],0.)

    x=normal_step(
        30.,0.,60.,TARGET2,
        "ALL_HEADROOM",1
    )

    near(x[0],30.+ETA)

    x=normal_step(
        99.5,0.,60.,TARGET1,
        "ALL_HEADROOM",1
    )

    near(x[0],100.)

    x=normal_step(
        TARGET1,2.,60.,TARGET1,
        "ALL_HEADROOM",1
    )

    near(x[0],TARGET1)
    near(x[1],1.)

    x=normal_step(
        80.,0.,60.,TARGET1,
        "NO_UNOBSERVED",0
    )

    near(x[0],80.)
    near(x[2],0.)

    near(
        potential_headroom(
            0.,60.,"NO_UNOBSERVED",0
        ),
        0.
    )

    near(
        potential_headroom(
            0.,60.,"ALL_HEADROOM",0
        ),
        1.
    )

    near(
        potential_headroom(
            2.,60.,"ALL_HEADROOM",1
        ),
        0.
    )

    print("STAGE 07B BOUNDARY TESTS: 10/10 PASS")

selftest()

# ==================================================
# 6. LOAD IDENTICAL EMPIRICAL DEMAND
# ==================================================

data=defaultdict(list)

for r in read(D/"pilot_ac_demand.csv"):

    t=r["timestamp_local"]
    p=float(r["recorded_ac_demand_kw"])
    n=int(r["observed_connectors"])

    assert p>=0
    assert n in (0,1,2)
    assert n!=0 or p==0

    data[r["period"]].append(
        dict(t=t,demand=p,n=n)
    )

assert set(data)=={
    "EARLY_7D","LATE_7D"
}

for rows in data.values():

    rows.sort(key=lambda r:r["t"])

    assert len(rows)==10080

    for a,b in zip(rows,rows[1:]):

        dt=(
            datetime.fromisoformat(b["t"])
            -datetime.fromisoformat(a["t"])
        ).total_seconds()

        near(dt,60.)

# ==================================================
# 7. NORMAL OPERATION AND DYNAMIC RESERVE
# ==================================================

def normal_run(period,rows,grid,rule,policy):

    e=INITIAL
    h=initial_history()

    totals=defaultdict(float)
    trace=[]

    ready=full=one=two=0
    below_target=0

    floor_counts=Counter()

    minimum=e
    maxerr=0.

    for r in rows:

        demand=r["demand"]*DT

        floor=reserve_floor(policy,h)

        before=e

        usable=max(0.,before-PHYSICAL)

        nready=bisect_right(
            REQ,usable+EPS
        )

        ready+=nready

        full+=int(
            nready==len(REQ)
        )

        one+=int(
            before>=TARGET1-EPS
        )

        two+=int(
            before>=TARGET2-EPS
        )

        below_target+=int(
            before<floor-EPS
        )

        floor_counts[floor]+=1

        x=normal_step(
            e,demand,grid,floor,
            rule,r["n"]
        )

        e,y,imp,ch,dis,loss,err=x

        potential=potential_headroom(
            demand,grid,rule,r["n"]
        )

        # Current information enters history
        # only after the current decision.

        h.append(potential)

        trace.append(dict(
            **r,
            before=before,
            after=e,
            served=y,
            floor=floor,
            potential=potential
        ))

        totals["demand"]+=demand
        totals["served"]+=y
        totals["import"]+=imp
        totals["charge"]+=ch
        totals["discharge"]+=dis
        totals["loss"]+=loss

        maxerr=max(maxerr,err)
        minimum=min(minimum,e)

    err=abs(
        INITIAL+totals["import"]
        -e-totals["served"]
        -totals["loss"]
    )

    assert err<1e-6

    near(
        e-INITIAL,
        ETA*totals["charge"]
        -totals["discharge"]/ETA
    )

    n=len(rows)

    summary=dict(
        period=period,
        grid_kw=grid,
        rule=rule,
        normal_policy=policy,

        demand_kwh=totals["demand"],
        served_kwh=totals["served"],

        unserved_kwh=max(
            0.,
            totals["demand"]-totals["served"]
        ),

        served_pct=(
            100*totals["served"]/totals["demand"]
        ),

        minimum_stored_kwh=minimum,
        final_stored_kwh=e,

        grid_import_kwh=totals["import"],
        charge_ac_kwh=totals["charge"],
        discharge_ac_kwh=totals["discharge"],

        conversion_loss_kwh=totals["loss"],

        readiness_pct=(
            100*ready/(n*len(REQ))
        ),

        full_reference_readiness_pct=(
            100*full/n
        ),

        one_reference_ready_pct=100*one/n,

        two_reference_ready_pct=100*two/n,

        below_current_target_pct=(
            100*below_target/n
        ),

        mean_protected_usable_kwh=(
            math.fsum(
                (f-PHYSICAL)*count
                for f,count in floor_counts.items()
            )/n
        ),

        floor_counts_json=json.dumps(
            dict(floor_counts)
        ),

        max_step_balance_error_kwh=maxerr,

        balance_error_kwh=err
    )

    return trace,summary

normal_results=[]
traces={}
normal_lookup={}

for period,rows in sorted(data.items()):

    for grid in (60,120):

        for rule in RULES:

            for policy in NORMAL_POLICIES:

                k=(period,grid,rule,policy)

                tr,s=normal_run(
                    period,rows,grid,rule,policy
                )

                traces[k]=tr
                normal_lookup[k]=s
                normal_results.append(s)

            print(
                "NORMAL OPERATION:",
                period,grid,rule,"PASS",
                flush=True
            )

assert len(normal_results)==56

write(
    "normal_policy_results.csv",
    normal_results
)

# ==================================================
# 8. EXACT STAGE 05 NORMAL REGRESSION
# ==================================================

old_normal={}

for r in read(
    S/"normal_operation_results.csv"
):

    if r["hardware"]!="BESS":
        continue

    old_normal[
        (
            r["period"],
            float(r["grid_kw"]),
            r["rule"],
            float(r["floor_kwh"])
        )
    ]=r

normal_reg=[]

normal_fields={
    "demand_kwh":"demand_kwh",
    "served_kwh":"served_kwh",
    "unserved_kwh":"unserved_kwh",
    "minimum_stored_kwh":"minimum_stored_kwh",
    "final_stored_kwh":"final_stored_kwh",
    "grid_import_kwh":"grid_import_kwh",
    "charge_ac_kwh":"charge_ac_kwh",
    "discharge_ac_kwh":"discharge_ac_kwh",
    "readiness_pct":"readiness_percent"
}

for k,r in normal_lookup.items():

    period,grid,rule,policy=k

    if policy not in FIXED:
        continue

    old=old_normal[
        period,grid,rule,FIXED[policy]
    ]

    err=max(
        abs(r[a]-float(old[b]))
        for a,b in normal_fields.items()
    )

    assert err<1e-6,(k,err)

    normal_reg.append(dict(
        period=period,
        grid_kw=grid,
        rule=rule,
        normal_policy=policy,
        max_error=err,
        status="PASS"
    ))

assert len(normal_reg)==32

write(
    "stage05_regression.csv",
    normal_reg
)

print("STAGE 05 REGRESSION: 32/32 PASS")

# ==================================================
# 9. PREFIX CAUSALITY TEST
# ==================================================

# Change future demand without changing the past.
# All previous reserve decisions and SOC states
# must remain identical.

causality_checks=0

for period,rows in sorted(data.items()):

    cut=1440

    modified=[
        dict(r)
        for r in rows
    ]

    for r in modified[cut:]:
        r["demand"]*=1.5

    for grid in (60,120):

        for rule in RULES:

            original=traces[
                period,grid,rule,"CCR_ADAPTIVE"
            ]

            altered,_=normal_run(
                period,modified,grid,
                rule,"CCR_ADAPTIVE"
            )

            for a,b in zip(
                original[:cut],altered[:cut]
            ):

                near(a["floor"],b["floor"])
                near(a["before"],b["before"])
                near(a["after"],b["after"])

                causality_checks+=1

            near(
                original[cut]["floor"],
                altered[cut]["floor"]
            )

assert causality_checks==11520

print(
    "PREFIX CAUSALITY:",
    causality_checks,"PASS"
)

# ==================================================
# 10. OUTAGE AND DYNAMIC RECOVERY
# ==================================================

def branch(
    rows,start,duration,pattern,
    grid,rule,normal_policy,outage_policy
):

    initial=rows[start]["before"]

    # Execute the frozen Stage 07A outage
    # controller without its recovery phase.

    out=ccr.simulate(
        rows,start,duration,pattern,
        120.,50.,grid,rule,Q,
        outage_policy,
        recovery=0
    )

    e=out["end_outage_kwh"]

    # Reconstruct causal history available
    # at the instant of outage.

    h=initial_history()

    for r in rows[
        max(0,start-HISTORY):start
    ]:

        h.append(r["potential"])

    # No grid recharge headroom during outage.

    for _ in range(min(duration,HISTORY)):
        h.append(0.)

    targets={
        "initial":initial,
        "service1":TARGET1,
        "service2":TARGET2,
        "50":50.,
        "80":80.
    }

    hits={
        name:(
            0 if e>=target-EPS else None
        )
        for name,target in targets.items()
    }

    routine_rec=0.
    imp=out["grid_import_kwh"]
    loss=out["conversion_loss_kwh"]

    maxerr=out["max_error_kwh"]

    for minute in range(RECOVERY):

        r=rows[start+duration+minute]

        demand=r["demand"]*DT

        floor=reserve_floor(
            normal_policy,h
        )

        x=normal_step(
            e,demand,grid,floor,
            rule,r["n"]
        )

        e,y,i,ch,dis,l,err=x

        h.append(
            potential_headroom(
                demand,grid,rule,r["n"]
            )
        )

        routine_rec+=y
        imp+=i
        loss+=l

        maxerr=max(maxerr,err)

        for name,target in targets.items():

            if (
                hits[name] is None
                and e>=target-EPS
            ):

                hits[name]=minute+1

    horizon=rows[
        start:start+duration+RECOVERY
    ]

    demand=math.fsum(
        r["demand"]*DT
        for r in horizon
    )

    baseline=math.fsum(
        r["served"]
        for r in horizon
    )

    routine=(
        out["routine_outage_served_kwh"]
        +routine_rec
    )

    balance=abs(
        initial+imp-e
        -routine
        -out["critical_ac_served_kwh"]
        -loss
    )

    assert balance<1e-6

    assert (
        out["completed"]
        <=math.floor(
            (initial-PHYSICAL)*ETA/Q+EPS
        )
    )

    if outage_policy!="GREEDY":
        assert out["completed"]==out["admitted"]

    return dict(
        jobs=out["jobs"],
        admitted=out["admitted"],
        completed=out["completed"],

        denied_power=out["denied_power"],
        denied_energy=out["denied_energy"],

        critical_ac_served_kwh=(
            out["critical_ac_served_kwh"]
        ),

        partial_job_ac_kwh=(
            out["partial_job_ac_kwh"]
        ),

        routine_outage_served_kwh=(
            out["routine_outage_served_kwh"]
        ),

        routine_recovery_served_kwh=routine_rec,

        routine_total_served_kwh=routine,

        routine_total_unserved_kwh=max(
            0.,demand-routine
        ),

        incremental_routine_service_loss_kwh=(
            baseline-routine
        ),

        initial_kwh=initial,

        end_outage_kwh=out["end_outage_kwh"],

        end_recovery_kwh=e,

        recovered_to_initial_min=hits["initial"],

        reached_50_min=hits["50"],
        reached_80_min=hits["80"],

        reached_service1_min=hits["service1"],
        reached_service2_min=hits["service2"],

        grid_import_kwh=imp,

        conversion_loss_kwh=loss,

        max_error_kwh=maxerr,

        horizon_balance_error_kwh=balance
    )

# ==================================================
# 11. LOAD STAGE 07A REGRESSION TARGETS
# ==================================================

old_branches={}

for r in read(
    A/"results/outage_policy_results.csv"
):

    if float(r["inverter_kw"])!=120.:
        continue

    floor=float(r["floor_kwh"])

    policy={
        20.:"FREE",
        50.:"FIXED_R30"
    }[floor]

    k=(
        r["period"],
        float(r["grid_kw"]),
        r["rule"],
        policy,
        int(r["start_index"]),
        int(r["duration_min"]),
        r["pattern"],
        r["policy"]
    )

    assert k not in old_branches

    old_branches[k]=r

assert len(old_branches)==17600

regression_fields=(
    "jobs",
    "admitted",
    "completed",
    "denied_power",
    "denied_energy",
    "critical_ac_served_kwh",
    "partial_job_ac_kwh",
    "routine_outage_served_kwh",
    "routine_recovery_served_kwh",
    "routine_total_unserved_kwh",
    "incremental_routine_service_loss_kwh",
    "initial_kwh",
    "end_outage_kwh",
    "end_recovery_kwh",
    "grid_import_kwh",
    "conversion_loss_kwh"
)

# ==================================================
# 12. COMPLETE INTEGRATED EXPERIMENT
# ==================================================

branches=[]
groups=defaultdict(list)

regression_count=0
max_regression_error=0.

steps=0

for k,rows in sorted(traces.items()):

    period,grid,rule,normal_policy=k

    for start in STARTS:

        for duration,pattern in OUTAGE_CASES:

            for outage_policy in OUTAGE_POLICIES:

                x=branch(
                    rows,start,duration,pattern,
                    grid,rule,
                    normal_policy,outage_policy
                )

                key=(
                    *k,start,duration,
                    pattern,outage_policy
                )

                if normal_policy in (
                    "FREE","FIXED_R30"
                ):

                    old=old_branches[key]

                    err=max(
                        abs(x[n]-float(old[n]))
                        for n in regression_fields
                    )

                    assert err<1e-6,(
                        key,err
                    )

                    for n in (
                        "recovered_to_initial_min",
                        "reached_50_min",
                        "reached_80_min"
                    ):

                        prior=(
                            int(float(old[n]))
                            if old[n]!=""
                            else None
                        )

                        assert x[n]==prior,(
                            key,n,x[n],prior
                        )

                    regression_count+=1

                    max_regression_error=max(
                        max_regression_error,err
                    )

                meta=dict(
                    period=period,
                    grid_kw=grid,
                    rule=rule,
                    normal_policy=normal_policy,
                    outage_policy=outage_policy,
                    start_index=start,
                    start_local=rows[start]["t"],
                    duration_min=duration,
                    pattern=pattern
                )

                r=dict(**meta,**x)

                branches.append(r)

                groups[
                    (
                        *k,
                        duration,pattern,
                        outage_policy
                    )
                ].append(r)

                steps+=duration+RECOVERY

    print(
        "INTEGRATED RUN:",
        k,
        "BRANCHES:",len(branches),
        flush=True
    )

assert len(branches)==61600
assert regression_count==17600
assert steps==13490400
assert len(groups)==1120

print(
    "STAGE 07A REGRESSION:",
    regression_count,"PASS"
)

write(
    "integrated_outage_branches.csv",
    branches
)

# ==================================================
# 13. AGGREGATED ENGINEERING PERFORMANCE
# ==================================================

aggregated=[]

for k,rr in sorted(groups.items()):

    (
        period,grid,rule,normal_policy,
        duration,pattern,outage_policy
    )=k

    assert len(rr)==55

    n=normal_lookup[
        period,grid,rule,normal_policy
    ]

    jobs=sum(r["jobs"] for r in rr)
    completed=sum(
        r["completed"] for r in rr
    )

    reach1=[
        r["reached_service1_min"]
        for r in rr
        if r["reached_service1_min"]
           is not None
    ]

    reach2=[
        r["reached_service2_min"]
        for r in rr
        if r["reached_service2_min"]
           is not None
    ]

    aggregated.append(dict(
        period=period,
        grid_kw=grid,
        rule=rule,
        normal_policy=normal_policy,

        duration_min=duration,
        pattern=pattern,
        outage_policy=outage_policy,

        starts=len(rr),

        normal_weekly_served_kwh=(
            n["served_kwh"]
        ),

        normal_weekly_served_pct=(
            n["served_pct"]
        ),

        normal_readiness_pct=(
            n["readiness_pct"]
        ),

        normal_one_service_ready_pct=(
            n["one_reference_ready_pct"]
        ),

        normal_two_service_ready_pct=(
            n["two_reference_ready_pct"]
        ),

        normal_mean_protected_kwh=(
            n["mean_protected_usable_kwh"]
        ),

        jobs=jobs,
        completed=completed,

        completion_pct=100*completed/jobs,

        all_jobs_pct=100*sum(
            r["completed"]==r["jobs"]
            for r in rr
        )/len(rr),

        mean_initial_kwh=avg([
            r["initial_kwh"] for r in rr
        ]),

        mean_routine_outage_kwh=avg([
            r["routine_outage_served_kwh"]
            for r in rr
        ]),

        mean_routine_total_kwh=avg([
            r["routine_total_served_kwh"]
            for r in rr
        ]),

        mean_routine_unserved_kwh=avg([
            r["routine_total_unserved_kwh"]
            for r in rr
        ]),

        mean_partial_job_ac_kwh=avg([
            r["partial_job_ac_kwh"]
            for r in rr
        ]),

        recovery_service1_pct=(
            100*len(reach1)/len(rr)
        ),

        recovery_service2_pct=(
            100*len(reach2)/len(rr)
        ),

        median_service1_recovery_min=(
            statistics.median(reach1)
            if reach1 else None
        ),

        median_service2_recovery_min=(
            statistics.median(reach2)
            if reach2 else None
        )
    ))

assert len(aggregated)==1120

# ==================================================
# 14. THREE-OBJECTIVE PARETO FRONT
# ==================================================

# Maximize:
#   1. Weekly normal routine service
#   2. Completed critical services
#   3. Routine service during outage + recovery
#
# Absolute routine service is used because
# incremental losses relative to different
# normal policies are not directly comparable.

by_case=defaultdict(list)

for r in aggregated:

    k=(
        r["period"],
        r["grid_kw"],
        r["rule"],
        r["duration_min"],
        r["pattern"]
    )

    by_case[k].append(r)

OBJECTIVES=(
    "normal_weekly_served_kwh",
    "completed",
    "mean_routine_total_kwh"
)

pareto=[]

for k,rr in sorted(by_case.items()):

    assert len(rr)==28

    for r in rr:

        dominated=any(
            all(
                x[n]>=r[n]-EPS
                for n in OBJECTIVES
            )
            and any(
                x[n]>r[n]+EPS
                for n in OBJECTIVES
            )
            for x in rr
        )

        pareto.append(dict(
            **r,
            non_dominated=not dominated
        ))

assert len(pareto)==1120

write(
    "integrated_policy_pareto.csv",
    pareto
)

# ==================================================
# 15. PAIRED COMPARISON AGAINST FIXED R30
# ==================================================

lookup={}

for r in branches:

    k=(
        r["period"],
        r["grid_kw"],
        r["rule"],
        r["start_index"],
        r["duration_min"],
        r["pattern"],
        r["outage_policy"],
        r["normal_policy"]
    )

    assert k not in lookup

    lookup[k]=r

paired=[]

for r in branches:

    p=r["normal_policy"]

    if p=="FIXED_R30":
        continue

    k=(
        r["period"],
        r["grid_kw"],
        r["rule"],
        r["start_index"],
        r["duration_min"],
        r["pattern"],
        r["outage_policy"],
        "FIXED_R30"
    )

    ref=lookup[k]

    assert ref["jobs"]==r["jobs"]

    n=normal_lookup[
        r["period"],
        r["grid_kw"],
        r["rule"],
        p
    ]

    nref=normal_lookup[
        r["period"],
        r["grid_kw"],
        r["rule"],
        "FIXED_R30"
    ]

    paired.append(dict(
        period=r["period"],
        grid_kw=r["grid_kw"],
        rule=r["rule"],
        start_index=r["start_index"],
        duration_min=r["duration_min"],
        pattern=r["pattern"],
        normal_policy=p,
        outage_policy=r["outage_policy"],

        delta_completed=(
            r["completed"]-ref["completed"]
        ),

        delta_initial_kwh=(
            r["initial_kwh"]-ref["initial_kwh"]
        ),

        delta_routine_outage_recovery_kwh=(
            r["routine_total_served_kwh"]
            -ref["routine_total_served_kwh"]
        ),

        delta_weekly_normal_served_kwh=(
            n["served_kwh"]-nref["served_kwh"]
        )
    ))

assert len(paired)==52800

write(
    "paired_against_fixed_r30.csv",
    paired
)

# ==================================================
# 16. SCIENTIFIC AUDIT
# ==================================================

config=dict(
    normal_policies=NORMAL_POLICIES,
    outage_policies=OUTAGE_POLICIES,

    battery_capacity_kwh=CAP,
    initial_kwh=INITIAL,
    physical_floor_kwh=PHYSICAL,

    service_ac_kwh=Q,
    service_internal_kwh=U,

    one_service_total_floor_kwh=TARGET1,
    two_service_total_floor_kwh=TARGET2,

    adaptive_history_minutes=HISTORY,
    adaptive_recharge_trigger_ac_kwh=(
        RECHARGE_TRIGGER
    ),

    adaptive_cold_start=(
        "zero prior recharge opportunity"
    ),

    adaptive_input=(
        "past potential grid recharge headroom"
    ),

    future_outage_information_used=False,

    recovery_minutes=RECOVERY,

    inverter_kw=120,

    eta_charge=ETA,
    eta_discharge=ETA,

    fixed_start_indices=STARTS,

    normal_load_scope=(
        "Recorded EPFL AC demand only"
    ),

    hardware_parameters="ILLUSTRATIVE",

    dedicated_critical_connection_assumed=True
)

write_json("config.json",config)

summary=dict(
    stage="STAGE_07B",

    created_utc=datetime.now(
        timezone.utc
    ).isoformat(),

    normal_runs=len(normal_results),

    primary_normal_steps=(
        len(normal_results)*10080
    ),

    normal_regression_checks=len(normal_reg),

    normal_max_regression_error=max(
        r["max_error"]
        for r in normal_reg
    ),

    prefix_causality_checks=causality_checks,

    outage_regression_checks=regression_count,

    outage_max_regression_error_kwh=(
        max_regression_error
    ),

    integrated_branches=len(branches),

    outage_recovery_steps=steps,

    aggregate_cases=len(aggregated),

    paired_fixed_r30_comparisons=len(paired),

    pareto_non_dominated_rows=sum(
        r["non_dominated"]
        for r in pareto
    ),

    admitted_but_incomplete=sum(
        r["admitted"]-r["completed"]
        for r in branches
        if r["outage_policy"]!="GREEDY"
    ),

    max_normal_balance_error_kwh=max(
        r["balance_error_kwh"]
        for r in normal_results
    ),

    max_outage_balance_error_kwh=max(
        r["horizon_balance_error_kwh"]
        for r in branches
    ),

    actual_emergency_validation=False,

    external_hardware_validation=False,

    final_policy_selected=False,

    status="INTEGRATED_CCR_EVALUATION_COMPLETE"
)

assert summary["admitted_but_incomplete"]==0

write_json("summary.json",summary)

# ==================================================
# 17. FINAL COPY-PASTE REPORT
# ==================================================

print()
print("="*90)
print("COPY-PASTE REPORT - STAGE 07B")
print("="*90)

print()
print("FINAL VALIDATION SUMMARY:")
print(json.dumps(summary,indent=2))

print()
print("SERVICE-ORIENTED RESERVE PARAMETERS:")

print(json.dumps(dict(
    reference_ac_kwh=Q,
    reference_internal_kwh=U,
    one_service_floor_kwh=TARGET1,
    two_service_floor_kwh=TARGET2,
    recharge_trigger_ac_kwh=RECHARGE_TRIGGER
),indent=2))

print()
print("NORMAL OPERATION - ALL POLICIES")

print(
    f"{'PERIOD':10s} "
    f"{'GRID':>5s} "
    f"{'RULE':15s} "
    f"{'POLICY':15s} "
    f"{'SERVED%':>9s} "
    f"{'READY1%':>9s} "
    f"{'READY2%':>9s} "
    f"{'RESERVE':>9s}"
)

for r in normal_results:

    print(
        f"{r['period']:10s} "
        f"{r['grid_kw']:5.0f} "
        f"{r['rule']:15s} "
        f"{r['normal_policy']:15s} "
        f"{r['served_pct']:9.3f} "
        f"{r['one_reference_ready_pct']:9.3f} "
        f"{r['two_reference_ready_pct']:9.3f} "
        f"{r['mean_protected_usable_kwh']:9.3f}"
    )

print()
print("ADAPTIVE POLICY NORMAL DETAILS:")

for r in normal_results:

    if r["normal_policy"]=="CCR_ADAPTIVE":
        print(json.dumps(r))

print()
print(
    "THREE-HOUR OUTAGE - 60 kW GRID - "
    "NON-DOMINATED POLICY COMBINATIONS"
)

for r in pareto:

    if (
        r["grid_kw"]==60
        and r["duration_min"]==180
        and r["pattern"]=="REPEAT_30"
        and r["non_dominated"]
    ):

        print(json.dumps({
            n:r[n]
            for n in (
                "period",
                "rule",
                "normal_policy",
                "outage_policy",
                "normal_weekly_served_pct",
                "completed",
                "completion_pct",
                "mean_routine_total_kwh",
                "recovery_service1_pct",
                "recovery_service2_pct"
            )
        }))

print()
print(
    "ADAPTIVE VERSUS FIXED R30 - "
    "PAIRED EFFECTS"
)

for rule in RULES:

    for outage_policy in OUTAGE_POLICIES:

        rr=[
            r for r in paired
            if r["normal_policy"]=="CCR_ADAPTIVE"
            and r["rule"]==rule
            and r["outage_policy"]==outage_policy
        ]

        assert rr

        print(json.dumps(dict(
            rule=rule,
            outage_policy=outage_policy,
            paired_branches=len(rr),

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

            mean_delta_routine_kwh=avg([
                r["delta_routine_outage_recovery_kwh"]
                for r in rr
            ])
        )))

print()
print("ADAPTIVE PARETO COVERAGE:")

for rule in RULES:

    rr=[
        r for r in pareto
        if r["normal_policy"]=="CCR_ADAPTIVE"
        and r["rule"]==rule
    ]

    print(json.dumps(dict(
        rule=rule,
        adaptive_combinations=len(rr),

        non_dominated=sum(
            r["non_dominated"]
            for r in rr
        )
    )))

print()
print("OUTPUT FILES:")

for p in sorted(O.iterdir()):

    print(p.name,p.stat().st_size,"bytes")

print()
print("STAGE_07B_STATUS:",summary["status"])
print("="*90)
