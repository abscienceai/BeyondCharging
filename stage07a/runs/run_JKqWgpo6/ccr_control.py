import csv
import gzip
import json
import math
import sys
import statistics

from collections import defaultdict, Counter
from pathlib import Path
from datetime import datetime, timezone

DT = 1/60
ETA = .95
EPS = 1e-8

POLICIES = (
    "GREEDY",
    "ADMIT_ONLY",
    "CCR_GUARD_1",
    "CCR_GUARD_2"
)

GUARDS = {
    "GREEDY": 0,
    "ADMIT_ONLY": 0,
    "CCR_GUARD_1": 1,
    "CCR_GUARD_2": 2
}

def near(a,b,tol=1e-6):
    assert abs(a-b)<=tol,(a,b)

def read(p):

    with p.open(
        newline="",encoding="utf-8"
    ) as f:

        return list(csv.DictReader(f))

def write(p,rows):

    assert rows

    with p.open(
        "w",newline="",encoding="utf-8"
    ) as f:

        w=csv.DictWriter(
            f,fieldnames=list(rows[0])
        )

        w.writeheader()
        w.writerows(rows)

def factor(rule,n):

    assert rule in (
        "ALL_HEADROOM",
        "NO_UNOBSERVED"
    )

    return float(
        rule=="ALL_HEADROOM" or n>0
    )

# ==================================================
# 1. CCR CONTROL AND DYNAMIC ENERGY DISPATCH
# ==================================================

def simulate(
    rows,start,duration,pattern,
    inv,floor,grid,rule,q,policy,
    recovery=120
):

    assert policy in POLICIES

    assert (
        start+duration+recovery
        <=len(rows)
    )

    initial=e=rows[start]["before"]

    jobs=(
        list(range(0,duration,30))
        if pattern=="REPEAT_30"
        else [0]
    )

    assert jobs[-1]+15<=duration

    arrivals=set(jobs)

    active=None
    received=0.

    admitted=completed=0

    critical=rout=rrec=imp=loss=0.

    maxerr=0.
    end_out=None

    denied_power=denied_energy=0

    targets=(50.,80.)

    hits={v:None for v in targets}

    hit_initial=None

    qstep=q/15

    power_ok=inv*.25>=q-EPS

    # Additional protected AC energy.
    # No knowledge of future arrivals or
    # actual outage duration is used.

    guard=(
        GUARDS[policy]*q
        if power_ok else 0.
    )

    for j in range(duration+recovery):

        item=rows[start+j]

        demand=item["demand"]/60

        old=e

        # ==========================================
        # OUTAGE OPERATION
        # ==========================================

        if j<duration:

            if j in arrivals:

                assert active is None

                enough_energy=(
                    (e-20)*ETA>=q-EPS
                )

                if (
                    policy=="GREEDY"
                    or (
                        power_ok
                        and enough_energy
                    )
                ):

                    active=j
                    received=0.
                    admitted+=1

                elif not power_ok:

                    denied_power+=1

                else:

                    denied_energy+=1

            available=min(
                inv*DT,
                max(0.,e-20)*ETA
            )

            # First serve active critical job.

            c=(
                min(qstep,available)
                if active is not None
                else 0.
            )

            received+=c

            remaining=(
                max(0.,q-received)
                if active is not None
                else 0.
            )

            # Preserve energy for the unfinished
            # active job and optional future jobs.

            held=(
                remaining+guard
                if policy!="GREEDY"
                else 0.
            )

            routine_allow=max(
                0.,
                (e-20)*ETA-c-held
            )

            r=min(
                demand,
                max(0.,available-c),
                routine_allow
            )

            dis=c+r

            ch=0.
            g=0.

            e-=dis/ETA

            critical+=c
            rout+=r

            if (
                active is not None
                and j-active==14
            ):

                completed+=int(
                    received>=q-EPS
                )

                if policy!="GREEDY":

                    assert received>=q-EPS,(
                        policy,received,q
                    )

                active=None

            if j==duration-1:

                end_out=e

                for v in targets:

                    if e>=v-EPS:

                        hits[v]=0

                if e>=initial-EPS:

                    hit_initial=0

        # ==========================================
        # POST-OUTAGE RECOVERY
        # ==========================================

        else:

            c=0.

            direct=min(
                demand,grid*DT
            )

            dis=min(
                demand-direct,
                120*DT,
                max(0.,e-floor)*ETA
            )

            ch=(
                min(
                    max(
                        0.,grid*DT-direct
                    )*factor(rule,item["n"]),
                    60*DT,
                    max(0.,100-e)/ETA
                )
                if dis==0
                else 0.
            )

            r=direct+dis
            g=direct+ch

            e+=ETA*ch-dis/ETA

            rrec+=r

            for v in targets:

                if (
                    hits[v] is None
                    and e>=v-EPS
                ):

                    hits[v]=j-duration+1

            if (
                hit_initial is None
                and e>=initial-EPS
            ):

                hit_initial=j-duration+1

            assert e>=min(old,floor)-EPS

        # ==========================================
        # PHYSICAL INVARIANTS
        # ==========================================

        l=(
            ch*(1-ETA)
            +dis*(1/ETA-1)
        )

        err=abs(
            old+g-e-c-r-l
        )

        maxerr=max(maxerr,err)

        assert err<EPS

        assert (
            20-EPS<=e<=100+EPS
        )

        assert 0<=r<=demand+EPS

        assert 0<=c<=qstep+EPS

        assert dis<=(
            inv if j<duration else 120
        )*DT+EPS

        assert not(
            ch>EPS and dis>EPS
        )

        imp+=g
        loss+=l

    assert active is None

    assert end_out is not None

    assert (
        admitted
        +denied_power
        +denied_energy
        ==len(jobs)
    )

    assert completed<=admitted<=len(jobs)

    assert completed<=math.floor(
        (initial-20)*ETA/q+EPS
    )

    if not power_ok:

        assert completed==0

    assert critical<=len(jobs)*q+EPS

    # Under the declared deterministic
    # outage assumptions, every admitted
    # CCR job must be completed.

    if policy!="GREEDY":

        assert completed==admitted

        near(
            critical,
            completed*q
        )

    bal=abs(
        initial+imp-e
        -critical-rout-rrec-loss
    )

    assert bal<1e-6

    normal=math.fsum(
        x["served"]
        for x in rows[
            start:start+duration+recovery
        ]
    )

    demand=math.fsum(
        x["demand"]/60
        for x in rows[
            start:start+duration+recovery
        ]
    )

    return dict(
        jobs=len(jobs),
        admitted=admitted,
        completed=completed,

        denied_power=denied_power,
        denied_energy=denied_energy,

        critical_ac_served_kwh=critical,

        partial_job_ac_kwh=max(
            0.,
            critical-completed*q
        ),

        routine_outage_served_kwh=rout,

        routine_recovery_served_kwh=rrec,

        routine_total_unserved_kwh=max(
            0.,
            demand-rout-rrec
        ),

        incremental_routine_service_loss_kwh=(
            normal-rout-rrec
        ),

        initial_kwh=initial,

        end_outage_kwh=end_out,

        end_recovery_kwh=e,

        recovered_to_initial_min=hit_initial,

        reached_50_min=hits[50.],

        reached_80_min=hits[80.],

        grid_import_kwh=imp,

        conversion_loss_kwh=loss,

        max_error_kwh=maxerr,

        horizon_balance_error_kwh=bal
    )

# ==================================================
# 2. ANALYTICAL BOUNDARY TESTS
# ==================================================

def selftest(q):

    def trace(e,d=0):

        return [
            dict(
                before=e,
                demand=d,
                n=1,
                served=d/60
            )
            for _ in range(300)
        ]

    for p in POLICIES:

        # Test A: full battery and six arrivals.

        x=simulate(
            trace(100),
            0,180,"REPEAT_30",
            120,50,60,
            "ALL_HEADROOM",q,p
        )

        assert x["completed"]==min(
            6,
            math.floor(80*ETA/q+EPS)
        )

        # Test B: insufficient battery energy.

        x=simulate(
            trace(30),
            0,15,"ONE",
            120,50,60,
            "ALL_HEADROOM",q,p
        )

        assert x["completed"]==0

        if p!="GREEDY":

            near(
                x["critical_ac_served_kwh"],
                0.
            )

        # Test C: insufficient inverter power.

        x=simulate(
            trace(100),
            0,15,"ONE",
            80,50,60,
            "ALL_HEADROOM",q,p
        )

        assert x["completed"]==0

        if p!="GREEDY":

            near(
                x["critical_ac_served_kwh"],
                0.
            )

        # Test D: competing routine load.

        x=simulate(
            trace(100,120),
            0,60,"REPEAT_30",
            120,50,60,
            "ALL_HEADROOM",q,p
        )

        if GUARDS[p]:

            assert x["completed"]==2

    print(
        "ANALYTICAL CHECKS: 16/16 PASS",
        flush=True
    )

# ==================================================
# 3. MAIN EXPERIMENT
# ==================================================

def main():

    S,U,O=map(Path,sys.argv[1:])

    config=json.loads(
        (U/"config.json").read_text()
    )

    q=float(
        config["reference_ac_requirement_kwh"]
    )

    near(
        q,
        23.587159586323544
    )

    previous=json.loads(
        (U/"summary.json").read_text()
    )

    assert previous["status"]==(
        "DYNAMIC_OUTAGE_EXPERIMENTS_COMPLETE"
    )

    selftest(q)

    # ==============================================
    # 4. LOAD EXACT PRE-OUTAGE STATES
    # ==============================================

    traces=defaultdict(list)

    with gzip.open(
        S/"selected_state_trace.csv.gz",
        "rt",newline="",encoding="utf-8"
    ) as f:

        for r in csv.DictReader(f):

            k=(
                r["period"],
                float(r["grid_kw"]),
                float(r["floor_kwh"]),
                r["rule"]
            )

            traces[k].append(dict(
                t=r["timestamp"],

                before=float(
                    r["stored_start_kwh"]
                ),

                after=float(
                    r["stored_end_kwh"]
                ),

                demand=float(
                    r["demand_kw"]
                ),

                n=int(
                    r["recorded_connectors"]
                ),

                served=float(
                    r["served_ac_kwh"]
                )
            ))

    assert len(traces)==16

    for rows in traces.values():

        rows.sort(
            key=lambda r:r["t"]
        )

        assert len(rows)==10080

        for a,b in zip(
            rows,rows[1:]
        ):

            near(
                a["after"],
                b["before"]
            )

    old=read(
        U/"outage_branches.csv"
    )

    assert len(old)==8800

    results=[]
    paired=[]

    regression=0
    maxreg=0.

    seen=set()
    steps=0

    numeric=(
        "jobs",
        "completed",
        "critical_ac_served_kwh",
        "partial_job_ac_kwh",
        "routine_outage_served_kwh",
        "routine_recovery_served_kwh",
        "routine_total_unserved_kwh",
        "incremental_routine_service_loss_kwh",
        "initial_kwh",
        "end_outage_kwh",
        "end_recovery_kwh"
    )

    # ==============================================
    # 5. PAIRED POLICY EXPERIMENT
    # ==============================================

    for idx,r in enumerate(old,1):

        k=(
            r["period"],
            float(r["grid_kw"]),
            float(r["floor_kwh"]),
            r["rule"]
        )

        rows=traces[k]

        start=int(r["start_index"])

        dur=int(r["duration_min"])

        pattern=r["pattern"]

        inv=float(r["inverter_kw"])

        key=(
            *k,start,dur,pattern,inv
        )

        assert key not in seen

        seen.add(key)

        assert rows[start]["t"]==r["start_local"]

        meta=dict(
            period=k[0],
            grid_kw=k[1],
            floor_kwh=k[2],
            rule=k[3],

            start_index=start,

            start_local=r["start_local"],

            duration_min=dur,

            pattern=pattern,

            inverter_kw=inv
        )

        local={}

        for p in POLICIES:

            x=simulate(
                rows,start,dur,
                pattern,inv,
                k[2],k[1],k[3],
                q,p
            )

            # Independent reconstruction of
            # every Stage 06 GREEDY branch.

            if p=="GREEDY":

                err=max(
                    abs(
                        x[n]-float(r[n])
                    )
                    for n in numeric
                )

                assert err<1e-6,(
                    key,err
                )

                maxreg=max(
                    maxreg,err
                )

                regression+=1

                previous_recovery=(
                    int(
                        r["recovered_to_initial_min"]
                    )
                    if r["recovered_to_initial_min"]
                    else None
                )

                assert (
                    x["recovered_to_initial_min"]
                    ==previous_recovery
                )

            local[p]=x

            results.append(dict(
                **meta,
                policy=p,
                **x
            ))

            steps+=dur+120

        g=local["GREEDY"]

        for p in POLICIES[1:]:

            x=local[p]

            paired.append(dict(
                **meta,
                policy=p,

                delta_completed=(
                    x["completed"]
                    -g["completed"]
                ),

                delta_outage_routine_kwh=(
                    x["routine_outage_served_kwh"]
                    -g["routine_outage_served_kwh"]
                ),

                delta_total_routine_kwh=(
                    x["routine_outage_served_kwh"]
                    +x["routine_recovery_served_kwh"]
                    -g["routine_outage_served_kwh"]
                    -g["routine_recovery_served_kwh"]
                ),

                delta_partial_ac_kwh=(
                    x["partial_job_ac_kwh"]
                    -g["partial_job_ac_kwh"]
                )
            ))

        if idx%1100==0:

            print(
                "BASE BRANCHES:",
                idx,"/ 8800",
                flush=True
            )

    assert regression==8800

    assert len(results)==35200

    assert len(paired)==26400

    assert steps==7708800

    # ==============================================
    # 6. POLICY AGGREGATION
    # ==============================================

    fields=(
        "period",
        "grid_kw",
        "floor_kwh",
        "rule",
        "duration_min",
        "pattern",
        "inverter_kw",
        "policy"
    )

    groups=defaultdict(list)

    for r in results:

        groups[
            tuple(r[f] for f in fields)
        ].append(r)

    agg=[]

    for k,rr in sorted(groups.items()):

        assert len(rr)==55

        nj=sum(
            r["jobs"] for r in rr
        )

        nc=sum(
            r["completed"] for r in rr
        )

        reached50=[
            r["reached_50_min"]
            for r in rr
            if r["reached_50_min"] is not None
        ]

        reached80=[
            r["reached_80_min"]
            for r in rr
            if r["reached_80_min"] is not None
        ]

        agg.append(
            dict(zip(fields,k))
            | dict(
                starts=len(rr),
                jobs=nj,
                completed=nc,

                completion_pct=100*nc/nj,

                all_jobs_pct=(
                    100*sum(
                        r["completed"]==r["jobs"]
                        for r in rr
                    )/len(rr)
                ),

                mean_partial_ac_kwh=(
                    statistics.fmean(
                        r["partial_job_ac_kwh"]
                        for r in rr
                    )
                ),

                mean_routine_outage_kwh=(
                    statistics.fmean(
                        r["routine_outage_served_kwh"]
                        for r in rr
                    )
                ),

                mean_routine_loss_kwh=(
                    statistics.fmean(
                        r["incremental_routine_service_loss_kwh"]
                        for r in rr
                    )
                ),

                reach_50_pct=(
                    100*len(reached50)/len(rr)
                ),

                reach_80_pct=(
                    100*len(reached80)/len(rr)
                ),

                median_reach_50_if_hit=(
                    statistics.median(reached50)
                    if reached50 else None
                ),

                median_reach_80_if_hit=(
                    statistics.median(reached80)
                    if reached80 else None
                )
            )
        )

    assert len(agg)==640

    # ==============================================
    # 7. TWO-OBJECTIVE PARETO COMPARISON
    # ==============================================

    # Maximize completed critical services.
    # Minimize routine service loss.
    # No arbitrary weighting or final selection.

    by=defaultdict(list)

    for r in agg:

        by[
            tuple(
                r[f]
                for f in fields[:-1]
            )
        ].append(r)

    pareto=[]

    for k,rr in sorted(by.items()):

        for r in rr:

            dom=any(
                x["completed"]>=r["completed"]

                and x["mean_routine_loss_kwh"]
                    <=r["mean_routine_loss_kwh"]+EPS

                and (
                    x["completed"]>r["completed"]

                    or x["mean_routine_loss_kwh"]
                       <r["mean_routine_loss_kwh"]-EPS
                )

                for x in rr
            )

            pareto.append(dict(
                **r,
                non_dominated=not dom
            ))

    write(
        O/"outage_policy_results.csv",
        results
    )

    write(
        O/"paired_policy_effects.csv",
        paired
    )

    write(
        O/"policy_summary.csv",
        pareto
    )

    # ==============================================
    # 8. FINAL SCIENTIFIC AUDIT
    # ==============================================

    summary=dict(
        stage="STAGE_07A",

        status="CCR_POLICY_COMPARISON_COMPLETE",

        baseline_regression=regression,

        max_regression_error_kwh=maxreg,

        branches=len(results),

        paired_comparisons=len(paired),

        aggregated_cases=len(agg),

        simulation_steps=steps,

        reference_ac_kwh=q,

        reference_internal_kwh=q/ETA,

        minimum_inverter_kw=q*4,

        max_balance_error_kwh=max(
            r["horizon_balance_error_kwh"]
            for r in results
        ),

        admitted_but_incomplete=sum(
            r["admitted"]-r["completed"]
            for r in results
            if r["policy"]!="GREEDY"
        ),

        actual_emergency_validation=False,

        policy_selected=False
    )

    assert (
        summary["admitted_but_incomplete"]==0
    )

    (O/"summary.json").write_text(
        json.dumps(summary,indent=2)
    )

    (O/"config.json").write_text(
        json.dumps(dict(
            policies=POLICIES,
            guards=GUARDS,

            normal_prestate="frozen Stage 05",

            recovery_minutes=120,

            recovery_targets_kwh=[50,80],

            guard_rule=(
                "Fixed next-service buffer "
                "in AC kWh; no future arrivals "
                "or outage duration used "
                "by dispatch"
            ),

            critical_service=(
                "Uniform AC target; dedicated "
                "compatible path assumed"
            ),

            policy_selected=False

        ),indent=2)
    )

    # ==============================================
    # 9. COPY-PASTE REPORT
    # ==============================================

    print()
    print("="*90)
    print("COPY-PASTE REPORT - STAGE 07A")
    print("="*90)

    print()
    print("FINAL VALIDATION SUMMARY:")

    print(
        json.dumps(summary,indent=2)
    )

    print()
    print("PAIRED EFFECTS BY POLICY:")
    print("Descriptive repeated branches")

    for p in POLICIES[1:]:

        rr=[
            r for r in paired
            if r["policy"]==p
        ]

        print(json.dumps(dict(
            policy=p,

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

            mean_delta_routine_kwh=(
                statistics.fmean(
                    r["delta_total_routine_kwh"]
                    for r in rr
                )
            )
        )))

    print()
    print(
        "60 kW GRID / 120 kW INVERTER / "
        "180 MIN / REPEATED SERVICES"
    )

    for r in pareto:

        if (
            r["grid_kw"]==60
            and r["inverter_kw"]==120
            and r["duration_min"]==180
            and r["pattern"]=="REPEAT_30"
        ):

            print(json.dumps(r))

    print()
    print("OUTPUT FILES:")

    for p in sorted(O.iterdir()):

        print(
            p.name,
            p.stat().st_size,
            "bytes"
        )

    print()
    print(
        "STAGE_07A_STATUS:",
        summary["status"]
    )

    print("="*90)

if __name__=="__main__":

    main()
