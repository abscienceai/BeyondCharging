import csv
import json
import math
import sys
import statistics

from collections import defaultdict, Counter
from datetime import datetime, timezone
from pathlib import Path

D,B,F,O = map(Path,sys.argv[1:])

ETA=.95
EPS=1e-8
FLOOR=20.
DURATION=180
SERVICE_MIN=15
ROBUST_MIN_KW=80.
PORT_CAP_KW=120.
AUX_KW=2.

NORMAL_POLICIES=(
    "FREE",
    "FIXED_R30",
    "SERVICE_2",
    "CCR_ADAPTIVE"
)

POLICIES=(
    "GREEDY",
    "ADMIT_NOW",
    "CCR_GUARD",
    "CCR_ROBUST"
)

FAULTS=(
    "NOMINAL",
    "DERATE_80",
    "DERATE_50"
)

PATTERNS=(
    "REGULAR",
    "OVERLAPPING"
)

TARGETS=(10,15,20,25)

def near(a,b,tol=1e-6):
    assert abs(a-b)<=tol,(a,b)

def read(path):
    with path.open(
        encoding="utf-8",
        newline=""
    ) as f:
        return list(csv.DictReader(f))

def write(name,rows):
    assert rows,name

    with (O/name).open(
        "w",encoding="utf-8",
        newline=""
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
# 1. FROZEN INPUT VALIDATION
# ==================================================

previous=json.loads(
    (B/"summary.json").read_text()
)

assert previous["status"]==(
    "INTEGRATED_CCR_EVALUATION_COMPLETE"
)

assert previous["integrated_branches"]==61600
assert previous["outage_regression_checks"]==17600
assert previous["admitted_but_incomplete"]==0

# ==================================================
# 2. REAL-REFERENCE SERVICE REQUIREMENTS
# ==================================================

requirements=defaultdict(list)

for r in read(
    F/"session_energy_requirements.csv"
):

    if (
        r["model"]!="M1_AFFINE_LOSS"
        or r["status"]!="SUPPORTED"
    ):
        continue

    target=int(float(r["target_dc_kwh"]))

    if target not in TARGETS:
        continue

    q=float(r["required_ac_kwh"])

    assert q>=target-EPS

    requirements[target].append(
        (q,r["group"])
    )

reference={}
reference_rows=[]

for target in TARGETS:

    values=sorted(requirements[target])

    assert values

    # Freeze a nearest-rank observed reference.
    # 20 kWh uses the exact Stage 06 reference.
    # Other targets use their median-ranked case.

    percentile=.95 if target==20 else .50

    rank=math.ceil(
        percentile*len(values)
    )

    q,group=values[rank-1]

    reference[target]=q

    reference_rows.append(dict(
        target_vehicle_kwh=target,
        required_ac_kwh=q,
        required_internal_kwh=q/ETA,
        minimum_ac_kw=q*4,
        minimum_with_aux_kw=q*4+AUX_KW,
        percentile=percentile,
        rank=rank,
        reference_group=group,
        eligible_reference_sessions=len(values)
    ))

assert len(requirements[20])==179

Q=reference[20]

near(Q,23.587159586323544)

write(
    "empirical_service_references.csv",
    reference_rows
)

print("SERVICE REFERENCES:")

for r in reference_rows:
    print(json.dumps(r))

# ==================================================
# 3. DEMAND TRACE AND PRE-OUTAGE STATES
# ==================================================

traces=defaultdict(list)

for r in read(D/"pilot_ac_demand.csv"):

    p1=float(r["ccs1_observed_kw"] or 0.)
    p2=float(r["ccs2_observed_kw"] or 0.)

    p=float(r["recorded_ac_demand_kw"])

    near(p1+p2,p)

    assert min(p1,p2)>=0

    traces[r["period"]].append(dict(
        timestamp=r["timestamp_local"],
        powers=(p1,p2)
    ))

assert len(traces)==2

for rows in traces.values():

    rows.sort(
        key=lambda r:r["timestamp"]
    )

    assert len(rows)==10080

    for a,b in zip(rows,rows[1:]):

        near(
            (
                datetime.fromisoformat(
                    b["timestamp"]
                )
                -datetime.fromisoformat(
                    a["timestamp"]
                )
            ).total_seconds(),
            60.
        )

old={}

for r in read(
    B/"integrated_outage_branches.csv"
):

    if (
        int(r["duration_min"])!=180
        or r["pattern"]!="REPEAT_30"
        or r["normal_policy"]
            not in NORMAL_POLICIES
    ):
        continue

    k=(
        r["period"],
        float(r["grid_kw"]),
        r["rule"],
        r["normal_policy"],
        int(r["start_index"])
    )

    p=r["outage_policy"]

    assert p not in old.setdefault(k,{})

    old[k][p]=r

assert len(old)==1760

for k,x in old.items():

    assert len(x)==4

    initial=float(
        x["GREEDY"]["initial_kwh"]
    )

    for r in x.values():

        near(
            float(r["initial_kwh"]),
            initial
        )

        assert (
            traces[k[0]][k[4]]["timestamp"]
            ==r["start_local"]
        )

print("FROZEN STARTING STATES:",len(old))

# ==================================================
# 4. HARDWARE FAULT SCHEDULE
# ==================================================

def inverter_power(fault,t):

    if fault=="NOMINAL":
        return 120.

    if fault=="DERATE_80":
        return 120. if t<45 else 80.

    if fault=="DERATE_50":

        if t<45:
            return 120.

        if t<90:
            return 80.

        return 50.

    raise ValueError(fault)

# ==================================================
# 5. SYNTHETIC CRITICAL ARRIVALS
# ==================================================

def make_jobs(pattern):

    if pattern=="REGULAR":

        times=(0,30,60,90,120,150)

    elif pattern=="OVERLAPPING":

        times=(0,8,30,38,60,90,120,150)

    else:
        raise ValueError(pattern)

    jobs=[]

    for i,t in enumerate(times):

        target=TARGETS[i%len(TARGETS)]

        jobs.append(dict(
            arrival=t,
            target=target,
            q=reference[target]
        ))

    assert all(
        r["arrival"]+SERVICE_MIN<=DURATION
        for r in jobs
    )

    return jobs

# ==================================================
# 6. CAUSAL OUTAGE CONTROLLER
# ==================================================

def simulate(
    initial,rows,jobs,
    policy,fault,ports,
    aux_kw=AUX_KW,
    port_cap=PORT_CAP_KW,
    guard_q=Q
):

    assert policy in POLICIES
    assert len(rows)==DURATION
    assert FLOOR-EPS<=initial<=100+EPS

    e=initial

    arrivals=defaultdict(list)

    for i,r in enumerate(jobs):

        arrivals[r["arrival"]].append(
            dict(
                id=i,
                arrival=r["arrival"],
                deadline=(
                    r["arrival"]+SERVICE_MIN
                ),
                target=r["target"],
                q=r["q"],
                rate=r["q"]/SERVICE_MIN,
                received=0.
            )
        )

    active=[]

    denied=Counter()
    completed_by_target=Counter()

    admitted=completed=0

    admitted_target_kwh=0.
    completed_target_kwh=0.

    partial=0.
    critical_energy=0.

    routine_energy=0.
    routine_demand=0.

    routine_port_limited=0.
    routine_power_energy_limited=0.

    auxiliary_served=0.
    auxiliary_requested=aux_kw*DURATION/60

    losses=0.
    maxerr=0.

    peak_active=0

    for t,row in enumerate(rows):

        power=inverter_power(
            fault,t
        )

        old_e=e

        # All dispatch quantities are AC kWh
        # over one minute, except internal SOC.

        available=min(
            power/60,
            max(0.,e-FLOOR)*ETA
        )

        aux=min(
            aux_kw/60,
            available
        )

        auxiliary_served+=aux

        budget=max(
            0.,available-aux
        )

        # ==========================================
        # Admission: current observations only.
        # No access to future arrivals or faults.
        # ==========================================

        for job in arrivals.get(t,[]):

            reason=None

            if len(active)>=ports:

                reason="PORT_OCCUPIED"

            elif policy!="GREEDY":

                design_power=(
                    min(
                        power,
                        ROBUST_MIN_KW
                    )
                    if policy=="CCR_ROBUST"
                    else power
                )

                required_rate=(
                    job["rate"]
                    +math.fsum(
                        j["rate"]
                        for j in active
                    )
                )

                if (
                    job["rate"]
                    >port_cap/60+EPS

                    or required_rate
                    >(design_power-aux_kw)/60+EPS
                ):

                    reason="POWER_LIMIT"

                else:

                    active_remaining=(
                        math.fsum(
                            max(
                                0.,
                                j["q"]-j["received"]
                            )
                            for j in active
                        )
                    )

                    # Admission takes place after
                    # current auxiliary allocation.
                    # Reserve subsequent auxiliary
                    # energy through latest deadline.

                    last_deadline=max(
                        [job["deadline"]]
                        +[
                            j["deadline"]
                            for j in active
                        ]
                    )

                    future_aux=(
                        max(
                            0,last_deadline-t-1
                        )
                        *aux_kw/60
                    )

                    required_energy=(
                        active_remaining
                        +job["q"]
                        +future_aux
                    )

                    available_energy=(
                        max(0.,e-FLOOR)*ETA
                        -aux
                    )

                    if (
                        available_energy
                        <required_energy-EPS
                    ):

                        reason="ENERGY_LIMIT"

            if reason is not None:

                denied[reason]+=1

            else:

                active.append(job)
                admitted+=1

                admitted_target_kwh+=(
                    job["target"]
                )

        assert len(active)<=ports

        peak_active=max(
            peak_active,len(active)
        )

        # ==========================================
        # Earliest-deadline critical priority.
        # Each job receives a uniform AC request.
        # ==========================================

        active.sort(
            key=lambda j:(
                j["deadline"],j["id"]
            )
        )

        c=0.

        for job in active:

            remaining=max(
                0.,
                job["q"]-job["received"]
            )

            delivered=min(
                remaining,
                job["rate"],
                port_cap/60,
                max(0.,budget-c)
            )

            job["received"]+=delivered
            c+=delivered

        critical_energy+=c

        # ==========================================
        # Reserve unfinished service energy.
        # Optionally guard one future reference.
        # ==========================================

        held=0.

        if policy!="GREEDY":

            held=math.fsum(
                max(
                    0.,
                    job["q"]-job["received"]
                )
                for job in active
            )

            if active:

                last=max(
                    j["deadline"]
                    for j in active
                )

                held+=(
                    max(0,last-t-1)
                    *aux_kw/60
                )

            if policy in (
                "CCR_GUARD",
                "CCR_ROBUST"
            ):

                held+=guard_q

        # ==========================================
        # Routine demand shares available ports.
        # Optimistic minute-level reassignment:
        # largest recorded loads served first.
        # No physical replugging or queue model.
        # ==========================================

        ordinary=sorted(
            (
                max(0.,p)/60
                for p in row["powers"]
            ),
            reverse=True
        )

        requested=math.fsum(ordinary)

        routine_demand+=requested

        free_ports=max(
            0,ports-len(active)
        )

        port_eligible=math.fsum(
            min(p,port_cap/60)
            for p in ordinary[:free_ports]
        )

        routine_port_limited+=(
            requested-port_eligible
        )

        routine_energy_allow=max(
            0.,
            (e-FLOOR)*ETA
            -aux-c-held
        )

        r=min(
            port_eligible,
            max(0.,budget-c),
            routine_energy_allow
        )

        routine_energy+=r

        routine_power_energy_limited+=(
            port_eligible-r
        )

        discharge=aux+c+r

        withdrawal=discharge/ETA

        loss=withdrawal-discharge

        e-=withdrawal

        losses+=loss

        # ==========================================
        # Finish or expire critical services.
        # ==========================================

        remaining_jobs=[]

        for job in active:

            if t+1==job["deadline"]:

                if (
                    job["received"]
                    >=job["q"]-EPS
                ):

                    completed+=1

                    completed_target_kwh+=(
                        job["target"]
                    )

                    completed_by_target[
                        job["target"]
                    ]+=1

                else:

                    partial+=job["received"]

            else:

                remaining_jobs.append(job)

        active=remaining_jobs

        # ==========================================
        # Physical boundary checks.
        # ==========================================

        error=abs(
            old_e-e-discharge-loss
        )

        maxerr=max(maxerr,error)

        assert error<EPS

        assert (
            FLOOR-EPS<=e<=100+EPS
        )

        assert (
            discharge<=power/60+EPS
        )

        assert (
            c+r+aux<=available+EPS
        )

        assert r<=requested+EPS
        assert min(c,r,aux)>=0

    assert not active

    assert (
        admitted+sum(denied.values())
        ==len(jobs)
    )

    assert completed<=admitted

    balance=abs(
        initial-e
        -critical_energy
        -routine_energy
        -auxiliary_served
        -losses
    )

    assert balance<1e-6

    near(
        routine_demand-routine_energy,
        routine_port_limited
        +routine_power_energy_limited
    )

    if (
        policy=="CCR_ROBUST"
        and fault in (
            "NOMINAL","DERATE_80"
        )
    ):

        assert (
            completed==admitted
        ),(
            policy,fault,
            admitted,completed
        )

    return dict(
        jobs=len(jobs),
        admitted=admitted,
        completed=completed,

        admitted_incomplete=(
            admitted-completed
        ),

        denied_port=denied["PORT_OCCUPIED"],
        denied_power=denied["POWER_LIMIT"],
        denied_energy=denied["ENERGY_LIMIT"],

        requested_vehicle_target_kwh=(
            math.fsum(
                j["target"] for j in jobs
            )
        ),

        admitted_vehicle_target_kwh=(
            admitted_target_kwh
        ),

        completed_vehicle_target_kwh=(
            completed_target_kwh
        ),

        completed_10=completed_by_target[10],
        completed_15=completed_by_target[15],
        completed_20=completed_by_target[20],
        completed_25=completed_by_target[25],

        critical_ac_served_kwh=critical_energy,

        partial_job_ac_kwh=partial,

        routine_demand_kwh=routine_demand,
        routine_served_kwh=routine_energy,

        routine_unserved_kwh=max(
            0.,routine_demand-routine_energy
        ),

        routine_port_limited_kwh=(
            routine_port_limited
        ),

        routine_power_energy_limited_kwh=(
            routine_power_energy_limited
        ),

        auxiliary_requested_kwh=(
            auxiliary_requested
        ),

        auxiliary_served_kwh=auxiliary_served,

        auxiliary_unserved_kwh=max(
            0.,
            auxiliary_requested
            -auxiliary_served
        ),

        initial_kwh=initial,
        final_kwh=e,

        conversion_loss_kwh=losses,

        maximum_active_critical=peak_active,

        max_step_balance_error_kwh=maxerr,

        horizon_balance_error_kwh=balance
    )

# ==================================================
# 7. ANALYTICAL TESTS
# ==================================================

def selftest():

    rows=[
        dict(powers=(0.,0.))
        for _ in range(DURATION)
    ]

    def job(t,q):

        return dict(
            arrival=t,
            target=10,
            q=q
        )

    tests=[]

    # Nominal service.

    r=simulate(
        100.,rows,[job(0,10.)],
        "ADMIT_NOW","NOMINAL",1
    )

    assert r["completed"]==1
    near(r["critical_ac_served_kwh"],10.)

    tests.append("NOMINAL_SERVICE")

    # Port occupied by existing service.

    r=simulate(
        100.,rows,
        [job(0,10.),job(0,10.)],
        "ADMIT_NOW","NOMINAL",1
    )

    assert r["completed"]==1
    assert r["denied_port"]==1

    tests.append("SHARED_PORT_LIMIT")

    # Concurrent services allowed by 120 kW.

    r=simulate(
        100.,rows,
        [job(0,10.),job(0,10.)],
        "ADMIT_NOW","NOMINAL",2
    )

    assert r["completed"]==2

    tests.append("CONCURRENT_SERVICE")

    # Concurrent service rejected at robust
    # design bound including 2 kW auxiliary.

    r=simulate(
        100.,rows,
        [job(0,10.),job(0,10.)],
        "CCR_ROBUST","NOMINAL",2
    )

    assert r["completed"]==1
    assert r["denied_power"]==1

    tests.append("ROBUST_SHARED_POWER")

    # Insufficient energy.

    r=simulate(
        25.,rows,[job(0,10.)],
        "ADMIT_NOW","NOMINAL",1
    )

    assert r["admitted"]==0
    assert r["denied_energy"]==1

    tests.append("INSUFFICIENT_ENERGY")

    # Unexpected derating during a service.

    r=simulate(
        100.,rows,[job(40,Q)],
        "ADMIT_NOW","DERATE_80",1
    )

    assert r["admitted"]==1
    assert r["admitted_incomplete"]==1

    tests.append("MID_SERVICE_DERATING")

    # Robust controller rejects this target
    # before the derating is observed.

    r=simulate(
        100.,rows,[job(40,Q)],
        "CCR_ROBUST","DERATE_80",1
    )

    assert r["admitted"]==0
    assert r["denied_power"]==1

    tests.append("ROBUST_ADMISSION")

    # A smaller service survives the 80 kW fault.

    r=simulate(
        100.,rows,[job(40,15.)],
        "CCR_ROBUST","DERATE_80",1
    )

    assert r["completed"]==1

    tests.append("WITHIN_DESIGN_ENVELOPE")

    # The 50 kW fault violates the stated
    # robust power envelope.

    r=simulate(
        100.,rows,[job(85,15.)],
        "CCR_ROBUST","DERATE_50",1
    )

    assert r["admitted"]==1
    assert r["admitted_incomplete"]==1

    tests.append("OUTSIDE_DESIGN_ENVELOPE")

    # Auxiliary energy must never be free.

    r=simulate(
        100.,rows,[],
        "GREEDY","NOMINAL",1
    )

    near(r["auxiliary_served_kwh"],6.)
    near(r["final_kwh"],100-6/ETA)

    tests.append("AUXILIARY_ENERGY_LEDGER")

    # Shared-port service limitation.

    load=[
        dict(powers=(40.,40.))
        for _ in range(DURATION)
    ]

    r=simulate(
        100.,load,[job(0,10.)],
        "ADMIT_NOW","NOMINAL",1
    )

    assert r["routine_port_limited_kwh"]>0

    tests.append("ROUTINE_PORT_COMPETITION")

    # Guard energy prevents ordinary loads
    # from consuming the whole battery.

    a=simulate(
        100.,load,[],
        "ADMIT_NOW","NOMINAL",2
    )

    b=simulate(
        100.,load,[],
        "CCR_GUARD","NOMINAL",2
    )

    assert b["final_kwh"]>=a["final_kwh"]-EPS

    tests.append("FUTURE_SERVICE_GUARD")

    assert len(tests)==12

    write(
        "analytical_tests.csv",
        [
            dict(test=t,status="PASS")
            for t in tests
        ]
    )

    print("ANALYTICAL TESTS: 12/12 PASS")

selftest()

# ==================================================
# 8. BRIDGE REGRESSION TO STAGE 07B
# ==================================================

# Restore Stage 07B ideal assumptions:
# - no auxiliary load
# - three ports (dedicated critical + two routine)
# - no individual port cap
# - constant 120 kW
# - uniform identical critical services

bridge_jobs=[
    dict(arrival=t,target=20,q=Q)
    for t in range(0,180,30)
]

bridge_mapping={
    "GREEDY":"GREEDY",
    "ADMIT_NOW":"ADMIT_ONLY",
    "CCR_GUARD":"CCR_GUARD_1"
}

bridge=[]

for k,policies in sorted(old.items()):

    period,grid,rule,normal,start=k

    rows=traces[period][start:start+180]

    for p,old_policy in bridge_mapping.items():

        prior=policies[old_policy]

        initial=float(prior["initial_kwh"])

        x=simulate(
            initial,rows,bridge_jobs,
            p,"NOMINAL",3,
            aux_kw=0.,
            port_cap=float("inf")
        )

        mapping={
            "completed":"completed",
            "admitted":"admitted",
            "critical_ac_served_kwh":
                "critical_ac_served_kwh",
            "partial_job_ac_kwh":
                "partial_job_ac_kwh",
            "routine_served_kwh":
                "routine_outage_served_kwh",
            "final_kwh":"end_outage_kwh"
        }

        err=max(
            abs(x[a]-float(prior[b]))
            for a,b in mapping.items()
        )

        assert err<1e-6,(
            k,p,err
        )

        bridge.append(dict(
            period=period,
            grid_kw=grid,
            rule=rule,
            normal_policy=normal,
            start_index=start,
            policy=p,
            max_error=err,
            status="PASS"
        ))

assert len(bridge)==5280

write("stage07b_bridge_regression.csv",bridge)

print(
    "STAGE 07B BRIDGE REGRESSION:",
    len(bridge),"PASS"
)

# ==================================================
# 9. FULL STRESS EXPERIMENT
# ==================================================

results=[]
paired=[]
groups=defaultdict(list)

scenario_count=0

for k,prior in sorted(old.items()):

    period,grid,rule,normal,start=k

    rows=traces[period][start:start+180]

    initial=float(
        prior["GREEDY"]["initial_kwh"]
    )

    for pattern in PATTERNS:

        jobs=make_jobs(pattern)

        for fault in FAULTS:

            for ports in (1,2):

                local={}

                meta=dict(
                    period=period,
                    grid_kw=grid,
                    rule=rule,
                    normal_policy=normal,
                    start_index=start,
                    pattern=pattern,
                    fault=fault,
                    ports=ports
                )

                for policy in POLICIES:

                    x=simulate(
                        initial,rows,jobs,
                        policy,fault,ports
                    )

                    local[policy]=x

                    record=dict(
                        **meta,
                        policy=policy,
                        **x
                    )

                    results.append(record)

                    group=(
                        period,grid,rule,normal,
                        pattern,fault,ports,policy
                    )

                    groups[group].append(record)

                baseline=local["GREEDY"]

                for policy in POLICIES[1:]:

                    x=local[policy]

                    assert (
                        x["jobs"]==baseline["jobs"]
                    )

                    near(
                        x["initial_kwh"],
                        baseline["initial_kwh"]
                    )

                    paired.append(dict(
                        **meta,
                        policy=policy,

                        delta_completed=(
                            x["completed"]
                            -baseline["completed"]
                        ),

                        delta_completed_target_kwh=(
                            x["completed_vehicle_target_kwh"]
                            -baseline[
                                "completed_vehicle_target_kwh"
                            ]
                        ),

                        delta_routine_served_kwh=(
                            x["routine_served_kwh"]
                            -baseline["routine_served_kwh"]
                        ),

                        delta_partial_ac_kwh=(
                            x["partial_job_ac_kwh"]
                            -baseline["partial_job_ac_kwh"]
                        )
                    ))

                scenario_count+=1

    if len(results)%5280==0:

        print(
            "STRESS BRANCHES:",
            len(results),"/ 84480",
            flush=True
        )

assert scenario_count==21120
assert len(results)==84480
assert len(paired)==63360
assert len(groups)==1536

write("stress_branches.csv",results)
write("paired_stress_effects.csv",paired)

# ==================================================
# 10. AGGREGATE STRESS PERFORMANCE
# ==================================================

aggregate=[]

for k,rr in sorted(groups.items()):

    assert len(rr)==55

    (
        period,grid,rule,normal,
        pattern,fault,ports,policy
    )=k

    nj=sum(r["jobs"] for r in rr)
    na=sum(r["admitted"] for r in rr)
    nc=sum(r["completed"] for r in rr)

    aggregate.append(dict(
        period=period,
        grid_kw=grid,
        rule=rule,
        normal_policy=normal,
        pattern=pattern,
        fault=fault,
        ports=ports,
        policy=policy,

        starts=len(rr),

        jobs=nj,
        admitted=na,
        completed=nc,

        completion_pct=100*nc/nj,

        admission_pct=100*na/nj,

        admitted_completion_pct=(
            100*nc/na
            if na else None
        ),

        admitted_incomplete=na-nc,

        denied_port=sum(
            r["denied_port"] for r in rr
        ),

        denied_power=sum(
            r["denied_power"] for r in rr
        ),

        denied_energy=sum(
            r["denied_energy"] for r in rr
        ),

        completed_vehicle_target_kwh=sum(
            r["completed_vehicle_target_kwh"]
            for r in rr
        ),

        mean_routine_served_kwh=avg([
            r["routine_served_kwh"]
            for r in rr
        ]),

        mean_port_limited_kwh=avg([
            r["routine_port_limited_kwh"]
            for r in rr
        ]),

        mean_partial_ac_kwh=avg([
            r["partial_job_ac_kwh"]
            for r in rr
        ]),

        mean_auxiliary_unserved_kwh=avg([
            r["auxiliary_unserved_kwh"]
            for r in rr
        ])
    ))

write("aggregated_stress_results.csv",aggregate)

# ==================================================
# 11. PAIRED POLICY EFFECTS BY FAULT
# ==================================================

effects=[]

for fault in FAULTS:

    for p in POLICIES[1:]:

        rr=[
            r for r in paired
            if r["fault"]==fault
            and r["policy"]==p
        ]

        assert len(rr)==7040

        effects.append(dict(
            fault=fault,
            policy=p,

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

            net_completed_target_kwh=sum(
                r["delta_completed_target_kwh"]
                for r in rr
            ),

            mean_delta_routine_kwh=avg([
                r["delta_routine_served_kwh"]
                for r in rr
            ])
        ))

write("policy_effects_by_fault.csv",effects)

# ==================================================
# 12. ROBUSTNESS AND DENIAL AUDIT
# ==================================================

robust_audit=[]

for fault in FAULTS:

    for p in POLICIES:

        rr=[
            r for r in results
            if r["fault"]==fault
            and r["policy"]==p
        ]

        nj=sum(r["jobs"] for r in rr)
        na=sum(r["admitted"] for r in rr)
        nc=sum(r["completed"] for r in rr)

        entry=dict(
            fault=fault,
            policy=p,
            branches=len(rr),

            jobs=nj,
            admitted=na,
            completed=nc,

            completion_pct=100*nc/nj,
            admission_pct=100*na/nj,

            admitted_completion_pct=(
                100*nc/na if na else None
            ),

            admitted_incomplete=na-nc,

            denied_port=sum(
                r["denied_port"] for r in rr
            ),

            denied_power=sum(
                r["denied_power"] for r in rr
            ),

            denied_energy=sum(
                r["denied_energy"] for r in rr
            ),

            partial_job_ac_kwh=math.fsum(
                r["partial_job_ac_kwh"]
                for r in rr
            )
        )

        assert nj==(
            na
            +entry["denied_port"]
            +entry["denied_power"]
            +entry["denied_energy"]
        )

        robust_audit.append(entry)

write("robustness_audit.csv",robust_audit)

# ==================================================
# 13. TARGET-SPECIFIC SERVICE OUTCOMES
# ==================================================

target_audit=[]

for fault in FAULTS:

    for policy in POLICIES:

        rr=[
            r for r in results
            if r["fault"]==fault
            and r["policy"]==policy
        ]

        for target in TARGETS:

            count=sum(
                r[f"completed_{target}"]
                for r in rr
            )

            requested=sum(
                sum(
                    j["target"]==target
                    for j in make_jobs(r["pattern"])
                )
                for r in rr
            )

            assert count<=requested

            target_audit.append(dict(
                fault=fault,
                policy=policy,
                target_vehicle_kwh=target,
                requested=requested,
                completed=count,
                completion_pct=(
                    100*count/requested
                )
            ))

write("target_specific_results.csv",target_audit)

# ==================================================
# 14. FINAL VALIDATION
# ==================================================

within=[
    r for r in results
    if r["policy"]=="CCR_ROBUST"
    and r["fault"]!="DERATE_50"
]

outside=[
    r for r in results
    if r["policy"]=="CCR_ROBUST"
    and r["fault"]=="DERATE_50"
]

assert within and outside

assert sum(
    r["admitted_incomplete"]
    for r in within
)==0

summary=dict(
    stage="STAGE_07C",

    created_utc=datetime.now(
        timezone.utc
    ).isoformat(),

    analytical_tests_passed=12,

    stage07b_bridge_regression_passed=len(bridge),

    max_bridge_error=max(
        r["max_error"] for r in bridge
    ),

    starting_state_cases=len(old),

    infrastructure_and_arrival_cases=(
        scenario_count
    ),

    stress_branches=len(results),

    paired_comparisons=len(paired),

    aggregated_cases=len(aggregate),

    stress_simulation_steps=(
        len(results)*DURATION
    ),

    robust_within_envelope_branches=len(within),

    robust_within_envelope_admitted=sum(
        r["admitted"] for r in within
    ),

    robust_within_envelope_incomplete=sum(
        r["admitted_incomplete"]
        for r in within
    ),

    robust_outside_envelope_branches=len(outside),

    robust_outside_envelope_admitted=sum(
        r["admitted"] for r in outside
    ),

    robust_outside_envelope_incomplete=sum(
        r["admitted_incomplete"]
        for r in outside
    ),

    max_step_balance_error_kwh=max(
        r["max_step_balance_error_kwh"]
        for r in results
    ),

    max_horizon_balance_error_kwh=max(
        r["horizon_balance_error_kwh"]
        for r in results
    ),

    future_fault_schedule_used_by_controller=False,

    actual_emergency_validation=False,

    external_hardware_validation=False,

    physical_vehicle_queue_model=False,

    final_policy_selected=False,

    status="CCR_DYNAMIC_STRESS_TEST_COMPLETE"
)

write_json("summary.json",summary)

write_json("config.json",dict(
    normal_policies=NORMAL_POLICIES,
    outage_policies=POLICIES,
    battery_capacity_kwh=100,
    physical_floor_kwh=FLOOR,
    discharge_efficiency=ETA,
    shared_ports=[1,2],
    port_cap_ac_kw=PORT_CAP_KW,
    auxiliary_kw=AUX_KW,
    robust_design_power_kw=ROBUST_MIN_KW,
    nominal_inverter_kw=120,
    fault_1_minute=45,
    fault_2_minute=90,
    outage_minutes=DURATION,
    service_minutes=SERVICE_MIN,
    reference_requirements=reference,
    synthetic_arrivals={
        p:make_jobs(p) for p in PATTERNS
    },
    outage_only=True,
    routine_dispatch=(
        "Optimistic minute-level allocation "
        "to available shared ports"
    ),
    critical_requests=(
        "Uniform AC equivalent requests "
        "anchored to empirical energy targets"
    ),
    robust_envelope_is_assumed=True
))

# ==================================================
# 15. COPY-PASTE REPORT
# ==================================================

print()
print("="*90)
print("COPY-PASTE REPORT - STAGE 07C")
print("="*90)

print()
print("FINAL VALIDATION SUMMARY:")
print(json.dumps(summary,indent=2))

print()
print("EMPIRICAL SERVICE REQUIREMENTS:")

for r in reference_rows:
    print(json.dumps(r))

print()
print("ROBUSTNESS AUDIT:")

for r in robust_audit:
    print(json.dumps(r))

print()
print("PAIRED POLICY EFFECTS:")

for r in effects:
    print(json.dumps(r))

print()
print("TARGET-SPECIFIC PERFORMANCE:")

for r in target_audit:
    print(json.dumps(r))

print()
print(
    "SELECTED SHARED-PORT STRESS CASES"
)

for r in aggregate:

    if (
        r["normal_policy"]=="CCR_ADAPTIVE"
        and r["grid_kw"]==60
        and r["rule"]=="NO_UNOBSERVED"
        and r["pattern"]=="OVERLAPPING"
    ):

        print(json.dumps(r))

print()
print("OUTPUT FILES:")

for p in sorted(O.iterdir()):
    print(p.name,p.stat().st_size,"bytes")

print()
print(
    "STAGE_07C_STATUS:",
    summary["status"]
)

print("="*90)
