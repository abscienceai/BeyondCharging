import csv
import json
import math
import sys
import gzip

from bisect import bisect_right
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

DT = 1/60
ETA = .95
TOL = 1e-8

FLOORS = (20,30,40,50,60,70,80)

RULES = (
    "ALL_HEADROOM",
    "HALF_UNOBSERVED",
    "NO_UNOBSERVED",
    "BOTH_CONNECTORS_ONLY"
)

def read(p):

    with p.open(
        newline="",
        encoding="utf-8"
    ) as f:

        return list(csv.DictReader(f))

def write(p,rows):

    with p.open(
        "w",
        newline="",
        encoding="utf-8"
    ) as f:

        w=csv.DictWriter(
            f,
            fieldnames=list(rows[0])
        )

        w.writeheader()
        w.writerows(rows)

def close(a,b,tol=1e-6):

    assert abs(a-b)<=tol,(a,b)

# ==================================================
# 1. DYNAMIC AC ENERGY DISPATCH
# ==================================================

def step(
    e,d,g,floor,cap,
    charge_kw,discharge_kw,factor
):

    # AC-side energy quantities are in kWh.
    # Storage energy is internal battery energy.

    direct=min(d,g*DT)

    dis=min(
        d-direct,
        discharge_kw*DT,
        max(0,e-floor)*ETA
    )

    ch=(
        min(
            max(0,g*DT-direct)*factor,
            charge_kw*DT,
            max(0,cap-e)/ETA
        )
        if dis==0
        else 0.
    )

    new=e+ETA*ch-dis/ETA

    served=direct+dis
    imp=direct+ch

    loss=(
        ch*(1-ETA)
        +dis*(1/ETA-1)
    )

    err=abs(
        e+imp-new-served-loss
    )

    assert err<TOL

    assert floor-TOL<=new<=cap+TOL

    assert imp<=g*DT+TOL
    assert served<=d+TOL

    assert not (
        ch>TOL and dis>TOL
    )

    return (
        new,served,imp,ch,dis,loss,err
    )

def factor(rule,n):

    if rule=="ALL_HEADROOM":
        return 1.

    if rule=="HALF_UNOBSERVED":
        return .5 if n==0 else 1.

    if rule=="NO_UNOBSERVED":
        return float(n>0)

    if rule=="BOTH_CONNECTORS_ONLY":
        return float(n==2)

    raise ValueError(rule)

# ==================================================
# 2. INDEPENDENT ANALYTICAL TESTS
# ==================================================

def selftest():

    x=step(
        80,2,60,20,100,60,120,1
    )

    close(x[1],2)
    close(x[0],80-1/ETA)

    x=step(
        50,2,60,50,100,60,120,1
    )

    close(x[1],1)
    close(x[0],50)

    x=step(
        99.5,0,60,20,100,60,120,1
    )

    close(x[0],100)
    close(x[3],.5/ETA)

    x=step(
        80,0,60,20,100,60,120,0
    )

    close(x[0],80)
    close(x[2],0)

    x=step(
        0,2,60,0,0,0,0,1
    )

    close(x[1],1)
    close(x[0],0)

    assert [
        factor(r,0) for r in RULES
    ]==[1,.5,0,0]

    assert [
        factor(r,1) for r in RULES
    ]==[1,1,1,0]

    print("ANALYTICAL CHECKS: PASS")

# ==================================================
# 3. NORMAL OPERATION SIMULATION
# ==================================================

def run(
    period,rows,grid,floor,
    rule,req,trace=None
):

    bess=floor is not None

    cap=100. if bess else 0.
    fl=float(floor) if bess else 0.

    e=initial=80. if bess else 0.

    ckw=60. if bess else 0.
    dkw=120. if bess else 0.

    demand=served=imp=ch=dis=loss=0.

    cost_flat=cost_tou=gap_charge=0.

    minimum=e
    maxerr=0.

    ready_sum=ready_obs=0
    full=observed=short=0

    nreq=len(req)

    for t,p,n,h in rows:

        # Independent hypothetical readiness
        # test at the start of each minute.
        #
        # This does not consume stored energy.
        # It is not a sequence of actual outages.

        ready=(
            bisect_right(
                req,max(0,e-20)+TOL
            )
            if bess else 0
        )

        ready_sum+=ready

        full+=int(ready==nreq)

        if n>0:

            ready_obs+=ready
            observed+=1

        before=e

        e,y,i,c,z,l,err=step(
            e,p*DT,grid,fl,cap,
            ckw,dkw,factor(rule,n)
        )

        demand+=p*DT
        served+=y
        imp+=i
        ch+=c
        dis+=z
        loss+=l

        # Illustrative tariffs only.
        # These are NOT actual electricity prices.

        cost_flat+=.25*i

        price=(
            .15 if h<7
            else (
                .40 if 17<=h<22
                else .25
            )
        )

        cost_tou+=price*i

        if n==0:
            gap_charge+=c

        short+=int(p*DT-y>TOL)

        minimum=min(minimum,e)
        maxerr=max(maxerr,err)

        if trace is not None:

            trace.writerow(dict(
                period=period,
                grid_kw=grid,
                floor_kwh=fl,
                rule=rule,
                timestamp=t,
                recorded_connectors=n,
                demand_kw=p,
                stored_start_kwh=before,
                stored_end_kwh=e,
                served_ac_kwh=y,
                readiness_count=ready
            ))

    # Full-horizon energy and storage checks.

    close(
        initial+imp,
        e+served+loss
    )

    close(
        e-initial,
        ETA*ch-dis/ETA
    )

    # Accounting-only restoration to a common
    # terminal energy of 100 kWh.
    # Does not modify simulated operating results.

    topup=max(0.,cap-e)/ETA

    # Illustrative degradation cost proxy,
    # per kWh withdrawn from internal storage.

    wear=.05*dis/ETA

    return dict(
        period=period,
        grid_kw=grid,
        floor_kwh=fl,
        rule=rule,

        hardware=(
            "BESS" if bess else "NO_BESS"
        ),

        demand_kwh=demand,
        served_kwh=served,

        unserved_kwh=max(
            0.,demand-served
        ),

        served_percent=100*served/demand,

        shortage_minutes=short,

        minimum_stored_kwh=minimum,
        final_stored_kwh=e,

        grid_import_kwh=imp,
        charge_ac_kwh=ch,
        discharge_ac_kwh=dis,

        conversion_loss_kwh=loss,

        charge_unobserved_kwh=gap_charge,

        readiness_percent=(
            100*ready_sum
            /(len(rows)*nreq)
        ),

        observed_minute_readiness_percent=(
            100*ready_obs
            /(observed*nreq)
        ),

        full_reference_readiness_minutes_percent=(
            100*full/len(rows)
        ),

        terminal_topup_ac_kwh=topup,

        flat_grid_cost=cost_flat,
        tou_grid_cost=cost_tou,

        wear_proxy_cost=wear,

        terminal_topup_cost=.25*topup,

        normalized_flat_cost=(
            cost_flat+wear+.25*topup
        ),

        normalized_tou_cost=(
            cost_tou+wear+.25*topup
        ),

        max_step_balance_error_kwh=maxerr,

        full_balance_error_kwh=abs(
            initial+imp-e-served-loss
        )
    )

# ==================================================
# 4. MAIN EXPERIMENT
# ==================================================

def main():

    D,F,O=map(Path,sys.argv[1:])

    selftest()

    previous=json.loads(
        (D/"summary.json").read_text()
    )

    assert previous["status"]==(
        "DYNAMIC_STORAGE_MODEL_COMPLETE"
    )

    # Load frozen Stage 03F reference requirements.
    # Only the 179 sessions that reached 20 kWh
    # under baseline observed conditions.

    req=[]

    for r in read(
        F/"session_energy_requirements.csv"
    ):

        if (
            r["model"]=="M1_AFFINE_LOSS"
            and float(r["target_dc_kwh"])==20
            and r["status"]=="SUPPORTED"
        ):

            v=float(r["required_ac_kwh"])

            assert 0<v<=120*.25+TOL

            req.append(v/ETA)

    req.sort()

    assert len(req)==179

    close(
        req[-1],
        31.09295670706477
    )

    print("REFERENCE REQUIREMENTS:",len(req))

    # Load the exact Stage 04 demand traces.

    groups=defaultdict(list)

    for r in read(
        D/"pilot_ac_demand.csv"
    ):

        t=r["timestamp_local"]

        p=float(
            r["recorded_ac_demand_kw"]
        )

        n=int(r["observed_connectors"])

        assert p>=0
        assert n in (0,1,2)

        assert n!=0 or p==0

        groups[r["period"]].append((
            t,p,n,
            datetime.fromisoformat(t).hour
        ))

    assert set(groups)=={
        "EARLY_7D","LATE_7D"
    }

    for rows in groups.values():

        rows.sort()

        assert len(rows)==10080

        assert all(
            (
                datetime.fromisoformat(b[0])
                -datetime.fromisoformat(a[0])
            ).total_seconds()==60

            for a,b in zip(
                rows,rows[1:]
            )
        )

    old=read(
        D/"dynamic_pilot_results.csv"
    )

    assert len(old)==12

    lookup={}
    results=[]

    # Preserve selected minute-level battery states
    # for subsequent outage injection experiments.

    with gzip.open(
        O/"selected_state_trace.csv.gz",
        "wt",
        newline="",
        encoding="utf-8"
    ) as f:

        writer=csv.DictWriter(
            f,
            fieldnames=[
                "period",
                "grid_kw",
                "floor_kwh",
                "rule",
                "timestamp",
                "recorded_connectors",
                "demand_kw",
                "stored_start_kwh",
                "stored_end_kwh",
                "served_ac_kwh",
                "readiness_count"
            ]
        )

        writer.writeheader()

        for period,rows in sorted(
            groups.items()
        ):

            for grid in (60,120):

                # No-storage reference.

                r=run(
                    period,rows,grid,
                    None,RULES[0],req
                )

                results.append(r)

                lookup[
                    period,grid,0,RULES[0]
                ]=r

                for floor in FLOORS:

                    for rule in RULES:

                        w=(
                            writer
                            if floor in (20,50)
                            and rule in (
                                RULES[0],RULES[2]
                            )
                            else None
                        )

                        r=run(
                            period,rows,grid,
                            floor,rule,req,w
                        )

                        results.append(r)

                        lookup[
                            period,grid,floor,rule
                        ]=r

                print(
                    "COMPLETED:",
                    period,grid,
                    flush=True
                )

    assert len(results)==116

    # ==================================================
    # 5. EXACT REGRESSION AGAINST STAGE 04
    # ==================================================

    regression=[]

    fields={
        "demand_kwh":"demand_kwh",
        "served_kwh":"served_ac_kwh",
        "unserved_kwh":"unserved_ac_kwh",

        "final_stored_kwh":
            "final_battery_kwh",

        "minimum_stored_kwh":
            "minimum_battery_kwh",

        "grid_import_kwh":
            "grid_import_kwh",

        "charge_ac_kwh":
            "battery_charge_ac_kwh",

        "discharge_ac_kwh":
            "battery_discharge_ac_kwh"
    }

    for r in old:

        k={
            "NO_BESS":0,
            "BESS_PHYSICAL_FLOOR":20,
            "BESS_PROTECTED_RESERVE":50
        }[r["policy"]]

        x=lookup[
            r["period"],
            float(r["grid_limit_kw"]),
            k,
            RULES[0]
        ]

        err=max(
            abs(x[a]-float(r[b]))
            for a,b in fields.items()
        )

        assert err<1e-6

        regression.append(dict(
            period=r["period"],
            grid_kw=r["grid_limit_kw"],
            policy=r["policy"],
            max_error_kwh=err,
            status="PASS"
        ))

    assert len(regression)==12

    print("STAGE 04 REGRESSION: 12/12 PASS")

    # ==================================================
    # 6. CONTROLLED POLICY COMPARISONS
    # ==================================================

    comparisons=[]
    monotone=0

    for period in groups:

        for grid in (60,120):

            baseline=lookup[
                period,grid,0,RULES[0]
            ]

            for rule in RULES:

                free=lookup[
                    period,grid,20,rule
                ]

                for floor in FLOORS:

                    r=lookup[
                        period,grid,floor,rule
                    ]

                    close(
                        r["demand_kwh"],
                        baseline["demand_kwh"]
                    )

                    assert (
                        r["served_kwh"]+TOL
                        >=baseline["served_kwh"]
                    )

                    comparisons.append(dict(
                        period=period,
                        grid_kw=grid,
                        rule=rule,
                        floor_kwh=floor,

                        protected_usable_kwh=(
                            floor-20
                        ),

                        extra_unserved_vs_free_kwh=(
                            r["unserved_kwh"]
                            -free["unserved_kwh"]
                        ),

                        served_percent=(
                            r["served_percent"]
                        ),

                        readiness_percent=(
                            r["readiness_percent"]
                        ),

                        observed_minute_readiness_percent=(
                            r["observed_minute_readiness_percent"]
                        ),

                        full_readiness_minutes_percent=(
                            r["full_reference_readiness_minutes_percent"]
                        ),

                        extra_normalized_tou_cost_vs_free=(
                            r["normalized_tou_cost"]
                            -free["normalized_tou_cost"]
                        )
                    ))

                for a,b in zip(
                    FLOORS,FLOORS[1:]
                ):

                    x=lookup[
                        period,grid,a,rule
                    ]

                    y=lookup[
                        period,grid,b,rule
                    ]

                    assert (
                        x["served_kwh"]+TOL
                        >=y["served_kwh"]
                    )

                    assert (
                        x["readiness_percent"]
                        <=y["readiness_percent"]+TOL
                    )

                    monotone+=2

            for floor in FLOORS:

                for a,b in zip(
                    RULES,RULES[1:]
                ):

                    x=lookup[
                        period,grid,floor,a
                    ]

                    y=lookup[
                        period,grid,floor,b
                    ]

                    assert (
                        x["served_kwh"]+TOL
                        >=y["served_kwh"]
                    )

                    assert (
                        x["readiness_percent"]+TOL
                        >=y["readiness_percent"]
                    )

                    monotone+=2

    assert len(comparisons)==112

    print("POLICY MONOTONICITY: PASS")

    # ==================================================
    # 7. SAVE ALL RESULTS
    # ==================================================

    write(
        O/"normal_operation_results.csv",
        results
    )

    write(
        O/"reserve_tradeoffs.csv",
        comparisons
    )

    write(
        O/"stage04_regression.csv",
        regression
    )

    config=dict(
        capacity_kwh=100,
        initial_energy_kwh=80,
        physical_floor_kwh=20,
        protected_total_floors_kwh=list(FLOORS),
        charge_ac_kw=60,
        discharge_ac_kw=120,
        eta_charge=ETA,
        eta_discharge=ETA,
        grid_levels_kw=[60,120],
        recharge_rules=list(RULES),
        time_step_seconds=60,

        flat_tariff_eur_per_kwh=.25,

        illustrative_tou_tariff={
            "00:00-07:00":.15,
            "07:00-17:00":.25,
            "17:00-22:00":.40,
            "22:00-24:00":.25
        },

        wear_proxy_eur_per_internal_kwh=.05,

        terminal_restoration_price=.25,

        actual_tariff_data_used=False,

        tariff_optimized_dispatch=False,

        readiness_scope=(
            "Separate hypothetical outage "
            "at each minute start"
        )
    )

    (O/"config.json").write_text(
        json.dumps(config,indent=2)
    )

    summary=dict(
        stage="STAGE_05",

        created_utc=datetime.now(
            timezone.utc
        ).isoformat(),

        status=(
            "NORMAL_OPERATION_SENSITIVITY_COMPLETE"
        ),

        regressions_passed=len(regression),

        runs=len(results),

        storage_runs=len(comparisons),

        simulation_steps=len(results)*10080,

        monotonicity_tests=monotone,

        max_step_balance_error_kwh=max(
            r["max_step_balance_error_kwh"]
            for r in results
        ),

        max_full_balance_error_kwh=max(
            r["full_balance_error_kwh"]
            for r in results
        ),

        reference_sessions=len(req),

        readiness_target_vehicle_kwh=20,

        readiness_duration_min=15,

        readiness_conditioned_on_reference_eligible_sessions=True,

        missing_load_imputed=False,

        unknown_headroom_sensitivity=True,

        tariffs="ILLUSTRATIVE_NOT_MARKET_DATA",

        actual_emergency_performance_validated=False
    )

    (O/"summary.json").write_text(
        json.dumps(summary,indent=2)
    )

    # ==================================================
    # 8. COPY-PASTE REPORT
    # ==================================================

    print()
    print("="*90)
    print("COPY-PASTE REPORT - STAGE 05")
    print("="*90)

    print()
    print("STAGE 04 REGRESSION:")

    for r in regression:
        print(json.dumps(r))

    print()
    print("FINAL VALIDATION SUMMARY:")

    print(
        json.dumps(summary,indent=2)
    )

    print()
    print("60 kW RESERVE TRADEOFFS")
    print("ALL VS NO UNOBSERVED RECHARGE")

    print(
        f"{'PERIOD':10s}"
        f" {'RULE':20s}"
        f"{'RESERVE':>9s}"
        f"{'SERVED%':>10s}"
        f"{'READY%':>10s}"
        f"{'EXTRA_LOST':>13s}"
    )

    for r in comparisons:

        if (
            r["grid_kw"]==60
            and r["rule"] in (
                RULES[0],RULES[2]
            )
        ):

            print(
                f"{r['period']:10s}"
                f" {r['rule']:20s}"
                f"{r['protected_usable_kwh']:9.0f}"
                f"{r['served_percent']:10.3f}"
                f"{r['readiness_percent']:10.3f}"
                f"{r['extra_unserved_vs_free_kwh']:13.3f}"
            )

    print()
    print("30 kWh PROTECTED RESERVE SENSITIVITY:")

    for r in results:

        if r["floor_kwh"]==50:

            print(json.dumps({
                k:r[k]
                for k in (
                    "period",
                    "grid_kw",
                    "rule",
                    "served_percent",
                    "unserved_kwh",
                    "readiness_percent",

                    "observed_minute_readiness_percent",

                    "full_reference_readiness_minutes_percent",

                    "minimum_stored_kwh",
                    "final_stored_kwh",
                    "charge_unobserved_kwh",
                    "normalized_flat_cost",
                    "normalized_tou_cost"
                )
            }))

    print()
    print("FULL SERVICE-READINESS TRADEOFF:")

    for period in sorted(groups):

        for grid in (60,120):

            print()
            print(period,"GRID:",grid)

            for floor in FLOORS:

                r=lookup[
                    period,grid,floor,RULES[0]
                ]

                print(
                    "RESERVE:",floor-20,
                    "SERVED%:",
                    round(r["served_percent"],4),
                    "READY%:",
                    round(r["readiness_percent"],4),
                    "UNSERVED:",
                    round(r["unserved_kwh"],4),
                    "COST_PROXY:",
                    round(r["normalized_tou_cost"],4)
                )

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
        "STAGE_05_STATUS:",
        summary["status"]
    )

    print("="*90)

if __name__=="__main__":
    main()
