import csv
import gzip
import json
import math
import statistics
import sys

from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

DT=1/60
ETA=.95
TOL=1e-8
RECOVERY=120

DURATIONS=(15,60,180)
INVERTERS=(80,120)

def read(path):

    with path.open(
        encoding="utf-8",newline=""
    ) as f:

        return list(csv.DictReader(f))

def write(path,rows):

    assert rows

    with path.open(
        "w",encoding="utf-8",newline=""
    ) as f:

        w=csv.DictWriter(
            f,fieldnames=list(rows[0])
        )

        w.writeheader()
        w.writerows(rows)

def close(a,b,tol=1e-6):

    assert abs(a-b)<=tol,(a,b)

def avg(values):

    return statistics.fmean(values)

# ==================================================
# 1. ENERGY-CONSERVING DISPATCH
# ==================================================

def dispatch(
    e,routine,critical,grid,
    inv,floor,factor,island=True
):

    assert 20-TOL<=e<=100+TOL

    assert min(
        routine,critical,grid,inv
    )>=0

    # All energy quantities are AC-side kWh,
    # except stored battery energy.

    direct_c=min(
        critical,grid*DT
    )

    direct_r=min(
        routine,
        max(0.,grid*DT-direct_c)
    )

    rem_c=critical-direct_c
    rem_r=routine-direct_r

    available=(
        min(
            inv*DT,
            max(0.,e-floor)*ETA
        )
        if grid>0 or island
        else 0.
    )

    # Critical loads have priority.

    dis_c=min(rem_c,available)

    dis_r=min(
        rem_r,
        max(0.,available-dis_c)
    )

    dis=dis_c+dis_r

    direct=direct_c+direct_r

    charge=(
        min(
            max(0.,grid*DT-direct)*factor,
            60*DT,
            max(0.,100-e)/ETA
        )
        if dis==0
        else 0.
    )

    new=e+ETA*charge-dis/ETA

    c=direct_c+dis_c
    r=direct_r+dis_r

    imp=direct+charge

    loss=(
        charge*(1-ETA)
        +dis*(1/ETA-1)
    )

    err=abs(
        e+imp-new-c-r-loss
    )

    assert err<TOL
    assert 20-TOL<=new<=100+TOL

    # Recovery below the protected floor
    # is permitted without further discharge.

    assert new>=min(e,floor)-TOL

    assert c<=critical+TOL
    assert r<=routine+TOL
    assert imp<=grid*DT+TOL

    assert not (
        charge>TOL and dis>TOL
    )

    return new,r,c,imp,loss,err

def factor(rule,n):

    return (
        1.
        if rule=="ALL_HEADROOM" or n>0
        else 0.
    )

# ==================================================
# 2. OUTAGE AND RECOVERY BRANCH
# ==================================================

def branch(
    rows,start,duration,pattern,
    inv,floor,grid,rule,q,
    recovery=120,island=True
):

    initial=rows[start]["before"]
    e=initial

    jobs=(
        list(range(0,duration,30))
        if pattern=="REPEAT_30"
        else [0]
    )

    assert jobs[-1]+15<=duration

    requested=0.
    delivered=0.

    routine_out=0.
    routine_rec=0.

    imp=0.
    loss=0.
    maxerr=0.

    completed=0
    received=0.

    jset=set(jobs)
    active=-100

    for j in range(duration+recovery):

        item=rows[start+j]

        outage=j<duration

        if j in jset:

            active=j
            received=0.
            requested+=q

        # Synthetic uniform AC request for
        # the 15-minute critical service.

        urgent=(
            q/15
            if outage and 0<=j-active<15
            else 0.
        )

        e,r,c,g,l,err=dispatch(
            e,
            item["demand"]/60,
            urgent,

            0. if outage else grid,

            inv if outage else 120.,

            20. if outage else floor,

            0. if outage
            else factor(rule,item["n"]),

            island
        )

        received+=c
        delivered+=c

        imp+=g
        loss+=l

        maxerr=max(maxerr,err)

        if outage:

            routine_out+=r

            if j-active==14:

                completed+=int(
                    received>=q-TOL
                )

        else:

            routine_rec+=r

        if j==duration-1:

            end_out=e

            restored=(
                0 if e>=initial-TOL
                else None
            )

        if (
            not outage
            and restored is None
            and e>=initial-TOL
        ):

            restored=j-duration+1

    balance=abs(
        initial+imp-e
        -routine_out-routine_rec
        -delivered-loss
    )

    assert balance<1e-6

    assert completed<=len(jobs)
    assert delivered<=requested+TOL
    assert completed*q<=delivered+TOL

    # Independent outage energy upper bound.

    assert completed<=math.floor(
        (initial-20)*ETA/q+TOL
    )

    # A 15-minute job cannot finish if
    # the inverter power is insufficient.

    if inv*.25<q-TOL:

        assert completed==0

    if not island:

        assert routine_out==0
        assert delivered==0

    outage_rows=rows[
        start:start+duration
    ]

    recovery_rows=rows[
        start+duration:
        start+duration+recovery
    ]

    baseline_routine=math.fsum(
        x["served"]
        for x in outage_rows+recovery_rows
    )

    routine_demand=math.fsum(
        x["demand"]/60
        for x in outage_rows+recovery_rows
    )

    return dict(
        jobs=len(jobs),
        completed=completed,

        critical_ac_requested_kwh=requested,

        critical_ac_served_kwh=delivered,

        partial_job_ac_kwh=max(
            0.,
            delivered-completed*q
        ),

        routine_outage_demand_kwh=math.fsum(
            x["demand"]/60
            for x in outage_rows
        ),

        routine_outage_served_kwh=routine_out,

        routine_recovery_served_kwh=routine_rec,

        routine_total_unserved_kwh=max(
            0.,
            routine_demand
            -routine_out-routine_rec
        ),

        no_outage_baseline_routine_served_kwh=(
            baseline_routine
        ),

        incremental_routine_service_loss_kwh=(
            baseline_routine
            -routine_out-routine_rec
        ),

        initial_kwh=initial,
        end_outage_kwh=end_out,
        end_recovery_kwh=e,

        recovered_to_initial_min=restored,

        recovery_censored=restored is None,

        max_error_kwh=maxerr,

        horizon_balance_error_kwh=balance
    )

# ==================================================
# 3. ANALYTICAL BOUNDARY TESTS
# ==================================================

def selftest():

    rows=[
        dict(
            before=100.,
            demand=0.,
            n=0,
            served=0.
        )
        for _ in range(300)
    ]

    tests=0

    for duration in DURATIONS:

        for pattern in (
            "ONE","REPEAT_30"
        ):

            for inv in INVERTERS:

                for island in (False,True):

                    x=branch(
                        rows,0,duration,
                        pattern,inv,50,60,
                        "ALL_HEADROOM",24.,
                        island=island
                    )

                    if island and inv==120:

                        assert x["completed"]==min(
                            3,x["jobs"]
                        )

                    else:

                        assert x["completed"]==0

                    tests+=1

    assert tests==24

    # Recovery below protected floor.

    x=dispatch(
        25.,0.,0.,60.,120.,
        50.,1.
    )

    close(x[0],25.95)

    # Cannot discharge below protected floor.

    x=dispatch(
        25.,2.,0.,0.,120.,
        50.,0.
    )

    close(x[0],25.)
    close(x[1],0.)

    # Critical priority with concurrent demand.

    x=dispatch(
        80.,2.,1.5,0.,120.,
        20.,0.
    )

    close(x[2],1.5)
    close(x[1],.5)

    print("ANALYTICAL TESTS: 27/27 PASS")

    return 27

# ==================================================
# 4. AGGREGATION
# ==================================================

def aggregate(rows):

    groups=defaultdict(list)

    for r in rows:

        k=(
            r["period"],
            r["grid_kw"],
            r["floor_kwh"],
            r["rule"],
            r["inverter_kw"],
            r["duration_min"],
            r["pattern"]
        )

        groups[k].append(r)

    result=[]

    for k,x in sorted(groups.items()):

        period,grid,floor,rule,inv,duration,pattern=k

        jobs=sum(r["jobs"] for r in x)

        completed=sum(
            r["completed"] for r in x
        )

        recovered=[
            r["recovered_to_initial_min"]
            for r in x
            if not r["recovery_censored"]
        ]

        result.append(dict(
            period=period,
            grid_kw=grid,
            floor_kwh=floor,
            protected_usable_kwh=floor-20,

            rule=rule,
            inverter_kw=inv,
            duration_min=duration,
            pattern=pattern,

            outage_starts=len(x),

            critical_jobs=jobs,
            completed_jobs=completed,

            completion_percent=(
                100*completed/jobs
            ),

            all_jobs_completed_percent=(
                100*sum(
                    r["completed"]==r["jobs"]
                    for r in x
                )/len(x)
            ),

            mean_completed_jobs=avg([
                r["completed"] for r in x
            ]),

            mean_initial_kwh=avg([
                r["initial_kwh"] for r in x
            ]),

            mean_end_outage_kwh=avg([
                r["end_outage_kwh"] for r in x
            ]),

            mean_routine_service_loss_kwh=avg([
                r["incremental_routine_service_loss_kwh"]
                for r in x
            ]),

            mean_partial_job_ac_kwh=avg([
                r["partial_job_ac_kwh"]
                for r in x
            ]),

            recovery_within_120min_percent=(
                100*len(recovered)/len(x)
            ),

            median_recovery_min_if_recovered=(
                statistics.median(recovered)
                if recovered else None
            )
        ))

    return result

# ==================================================
# 5. MAIN EXPERIMENT
# ==================================================

def main():

    S,F,O=map(Path,sys.argv[1:])

    tests=selftest()

    previous=json.loads(
        (S/"summary.json").read_text()
    )

    assert previous["status"]==(
        "NORMAL_OPERATION_SENSITIVITY_COMPLETE"
    )

    # Load supported real-reference requirements.

    req=[]

    for r in read(
        F/"session_energy_requirements.csv"
    ):

        if (
            r["model"]=="M1_AFFINE_LOSS"
            and float(r["target_dc_kwh"])==20
            and r["status"]=="SUPPORTED"
        ):

            req.append((
                float(r["required_ac_kwh"]),
                r["group"]
            ))

    req.sort()

    assert len(req)==179

    # Nearest-rank empirical 95th percentile.
    # No interpolation into a fictional session.

    rank=math.ceil(.95*len(req))

    q,reference_group=req[rank-1]

    assert 20<q<=30

    print(
        "REFERENCE GROUP:",reference_group
    )

    print(
        "REFERENCE AC REQUIREMENT kWh:",q
    )

    print(
        "REFERENCE INTERNAL BATTERY kWh:",q/ETA
    )

    print(
        "REFERENCE MINIMUM AC POWER kW:",q*4
    )

    # Load exact pre-outage states from Stage 05.

    traces=defaultdict(list)

    with gzip.open(
        S/"selected_state_trace.csv.gz",
        "rt",encoding="utf-8",newline=""
    ) as f:

        for r in csv.DictReader(f):

            key=(
                r["period"],
                float(r["grid_kw"]),
                float(r["floor_kwh"]),
                r["rule"]
            )

            traces[key].append(dict(
                timestamp=r["timestamp"],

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

    # ==================================================
    # 6. EXACT NORMAL-STATE REGRESSION
    # ==================================================

    checks=0
    max_regression_error=0.
    demand_reference={}

    for key,rows in sorted(traces.items()):

        period,grid,floor,rule=key

        rows.sort(
            key=lambda r:r["timestamp"]
        )

        assert len(rows)==10080

        close(rows[0]["before"],80.)

        signature=[
            (
                r["timestamp"],
                r["demand"],
                r["n"]
            )
            for r in rows
        ]

        if period in demand_reference:

            assert (
                signature
                ==demand_reference[period]
            )

        else:

            demand_reference[period]=signature

        for i,r in enumerate(rows):

            if i>0:

                close(
                    rows[i-1]["after"],
                    r["before"]
                )

                assert (
                    datetime.fromisoformat(
                        r["timestamp"]
                    )
                    -datetime.fromisoformat(
                        rows[i-1]["timestamp"]
                    )
                ).total_seconds()==60

            x=dispatch(
                r["before"],
                r["demand"]/60,
                0.,grid,120.,floor,
                factor(rule,r["n"])
            )

            err=max(
                abs(x[0]-r["after"]),
                abs(x[1]-r["served"])
            )

            assert err<1e-8

            max_regression_error=max(
                max_regression_error,err
            )

            checks+=1

    assert checks==161280

    print(
        "NORMAL STATE REGRESSION:",
        checks,"PASS"
    )

    # ==================================================
    # 7. FIXED OUTAGE STARTS
    # ==================================================

    starts=list(range(
        0,
        10080-max(DURATIONS)-RECOVERY+1,
        180
    ))

    assert len(starts)==55

    results=[]

    simulation_steps=0

    for key,rows in sorted(traces.items()):

        period,grid,floor,rule=key

        for start in starts:

            for duration in DURATIONS:

                patterns=(
                    ("ONE",)
                    if duration==15
                    else ("ONE","REPEAT_30")
                )

                for pattern in patterns:

                    for inv in INVERTERS:

                        x=branch(
                            rows,start,
                            duration,pattern,
                            inv,floor,grid,
                            rule,q,RECOVERY
                        )

                        results.append(dict(
                            period=period,
                            grid_kw=grid,

                            floor_kwh=floor,
                            rule=rule,

                            start_index=start,

                            start_local=(
                                rows[start]["timestamp"]
                            ),

                            inverter_kw=inv,
                            duration_min=duration,
                            pattern=pattern,

                            **x
                        ))

                        simulation_steps+=(
                            duration+RECOVERY
                        )

        print(
            "COMPLETED:",key,
            "TOTAL BRANCHES:",len(results),
            flush=True
        )

    assert len(results)==8800

    # ==================================================
    # 8. PAIRED EQUAL-HARDWARE AUDIT
    # ==================================================

    paired=defaultdict(dict)

    for r in results:

        k=(
            r["period"],
            r["grid_kw"],
            r["rule"],
            r["start_index"],
            r["inverter_kw"],
            r["duration_min"],
            r["pattern"]
        )

        floor=r["floor_kwh"]

        assert floor not in paired[k]

        paired[k][floor]=r

    differences=[]

    for k,values in sorted(paired.items()):

        assert set(values)=={20.,50.}

        free=values[20.]
        protected=values[50.]

        assert (
            protected["initial_kwh"]+TOL
            >=free["initial_kwh"]
        )

        assert protected["jobs"]==free["jobs"]

        assert (
            protected["completed"]
            >=free["completed"]
        )

        assert (
            protected["routine_outage_served_kwh"]+TOL
            >=free["routine_outage_served_kwh"]
        )

        differences.append(dict(
            period=k[0],
            grid_kw=k[1],
            rule=k[2],
            start_index=k[3],
            inverter_kw=k[4],
            duration_min=k[5],
            pattern=k[6],

            jobs=free["jobs"],

            free_completed=free["completed"],

            protected_completed=(
                protected["completed"]
            ),

            additional_completed=(
                protected["completed"]
                -free["completed"]
            ),

            additional_initial_energy_kwh=(
                protected["initial_kwh"]
                -free["initial_kwh"]
            ),

            additional_outage_routine_served_kwh=(
                protected["routine_outage_served_kwh"]
                -free["routine_outage_served_kwh"]
            )
        ))

    assert len(differences)==4400

    # All reference requirements exceed
    # the 80 kW inverter's 15-minute limit.

    assert all(
        r["completed"]==0
        for r in results
        if r["inverter_kw"]==80
    )

    print("PAIRED OUTAGE AUDIT: PASS")

    summaries=aggregate(results)

    assert len(summaries)==160

    write(
        O/"outage_branches.csv",
        results
    )

    write(
        O/"aggregated_outages.csv",
        summaries
    )

    write(
        O/"paired_reserve_effects.csv",
        differences
    )

    config=dict(
        battery_capacity_kwh=100,
        physical_floor_kwh=20,
        normal_floors_kwh=[20,50],

        inverter_efficiency=ETA,

        outage_durations_min=list(
            DURATIONS
        ),

        inverter_capacities_kw=list(
            INVERTERS
        ),

        start_indices=starts,

        recovery_horizon_min=RECOVERY,

        reference_group=reference_group,

        reference_target_vehicle_kwh=20,

        reference_ac_requirement_kwh=q,

        reference_nearest_rank=rank,

        reference_population=179,

        critical_request_profile=(
            "Uniform AC input over 15 minutes"
        ),

        outage_dispatch=(
            "Critical priority, then routine demand"
        ),

        ordinary_load=(
            "Recorded EPFL AC demand only"
        ),

        dedicated_compatible_critical_path_assumed=True,

        actual_emergency_measurements=False
    )

    (O/"config.json").write_text(
        json.dumps(config,indent=2)
    )

    summary=dict(
        stage="STAGE_06",

        created_utc=datetime.now(
            timezone.utc
        ).isoformat(),

        analytical_tests_passed=tests,

        normal_state_regression_checks=checks,

        max_normal_regression_error_kwh=(
            max_regression_error
        ),

        starts_per_period=len(starts),

        normal_state_traces=len(traces),

        outage_branches=len(results),

        aggregated_scenarios=len(summaries),

        paired_policy_comparisons=len(
            differences
        ),

        paired_monotonicity="PASS",

        simulation_steps=simulation_steps,

        critical_job_requests=sum(
            r["jobs"] for r in results
        ),

        additional_completed_job_cases=sum(
            r["additional_completed"]
            for r in differences
        ),

        paired_cases_with_reserve_benefit=sum(
            r["additional_completed"]>0
            for r in differences
        ),

        max_step_balance_error_kwh=max(
            r["max_error_kwh"]
            for r in results
        ),

        max_horizon_balance_error_kwh=max(
            r["horizon_balance_error_kwh"]
            for r in results
        ),

        eighty_kw_negative_control="PASS",

        recovery_horizon_min=RECOVERY,

        actual_emergency_validation=False,

        prospective_vehicle_forecast=False,

        status="DYNAMIC_OUTAGE_EXPERIMENTS_COMPLETE"
    )

    (O/"summary.json").write_text(
        json.dumps(summary,indent=2)
    )

    # ==================================================
    # 9. COPY-PASTE REPORT
    # ==================================================

    print()
    print("="*90)
    print("COPY-PASTE REPORT - STAGE 06")
    print("="*90)

    print()
    print("REFERENCE CRITICAL SERVICE:")

    print(json.dumps({
        "group":reference_group,
        "target_vehicle_kwh":20,
        "required_ac_kwh":q,
        "required_battery_internal_kwh":q/ETA,
        "minimum_inverter_kw":q*4
    },indent=2))

    print()
    print("FINAL VALIDATION SUMMARY:")

    print(
        json.dumps(summary,indent=2)
    )

    print()
    print(
        "60 kW GRID - 120 kW INVERTER - "
        "SINGLE AND REPEATED CRITICAL SERVICES"
    )

    print(
        f"{'PERIOD':10s}"
        f" {'RULE':15s}"
        f"{'RESERVE':>8s}"
        f"{'OUTAGE':>8s}"
        f" {'PATTERN':10s}"
        f"{'DONE%':>9s}"
        f"{'ALL%':>9s}"
        f"{'RECOV%':>9s}"
    )

    for r in summaries:

        if (
            r["grid_kw"]!=60
            or r["inverter_kw"]!=120
        ):

            continue

        print(
            f"{r['period']:10s}"
            f" {r['rule']:15s}"
            f"{r['protected_usable_kwh']:8.0f}"
            f"{r['duration_min']:8d}"
            f" {r['pattern']:10s}"
            f"{r['completion_percent']:9.3f}"
            f"{r['all_jobs_completed_percent']:9.3f}"
            f"{r['recovery_within_120min_percent']:9.3f}"
        )

    print()
    print(
        "THREE-HOUR OUTAGE - "
        "REPEATED CRITICAL SERVICES"
    )

    for r in summaries:

        if (
            r["inverter_kw"]==120
            and r["duration_min"]==180
            and r["pattern"]=="REPEAT_30"
        ):

            print(json.dumps(r))

    print()
    print("PAIRED RESERVE BENEFIT:")

    for period in (
        "EARLY_7D","LATE_7D"
    ):

        for grid in (60,120):

            for rule in (
                "ALL_HEADROOM",
                "NO_UNOBSERVED"
            ):

                x=[
                    r for r in differences
                    if r["period"]==period
                    and r["grid_kw"]==grid
                    and r["rule"]==rule
                    and r["inverter_kw"]==120
                    and r["duration_min"]==180
                    and r["pattern"]=="REPEAT_30"
                ]

                assert len(x)==55

                print(json.dumps(dict(
                    period=period,
                    grid_kw=grid,
                    rule=rule,
                    paired_starts=len(x),

                    free_completed=sum(
                        r["free_completed"]
                        for r in x
                    ),

                    protected_completed=sum(
                        r["protected_completed"]
                        for r in x
                    ),

                    additional_completed=sum(
                        r["additional_completed"]
                        for r in x
                    ),

                    improved_starts=sum(
                        r["additional_completed"]>0
                        for r in x
                    )
                )))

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
        "STAGE_06_STATUS:",
        summary["status"]
    )

    print("="*90)

if __name__=="__main__":

    main()
