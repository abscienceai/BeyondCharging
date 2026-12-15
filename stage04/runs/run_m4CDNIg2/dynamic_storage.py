import csv
import gzip
import json
import math
import random
import sys

from collections import defaultdict
from dataclasses import dataclass, asdict, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

C = Path(sys.argv[1])
E = Path(sys.argv[2])
F = Path(sys.argv[3])
OUT = Path(sys.argv[4])

TOL = 1e-8

def write_csv(name, rows):
    fields = list(rows[0]) if rows else ["status"]

    with (OUT/name).open(
        "w", newline="", encoding="utf-8"
    ) as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)

def write_json(name, obj):
    (OUT/name).write_text(
        json.dumps(obj, indent=2, allow_nan=False),
        encoding="utf-8"
    )

def close(a,b,tol=TOL):
    assert abs(a-b)<=tol, (a,b)

# ==================================================
# 1. PREVIOUS STAGE VALIDATION
# ==================================================

previous = json.loads(
    (F/"summary.json").read_text()
)

assert previous["status"]=="RESERVE_STRESS_TEST_COMPLETE"
assert previous["supported_analysis_sessions"]==435
assert previous["individual_session_evaluations"]==843900

calibration = json.loads(
    (E/"summary.json").read_text()
)

assert calibration["status"]==(
    "CALIBRATION_AND_HELDOUT_EVALUATION_COMPLETE"
)

# ==================================================
# 2. PHYSICAL CONFIGURATION
# ==================================================

@dataclass(frozen=True)
class Storage:

    capacity_kwh: float = 100.
    physical_floor_kwh: float = 20.
    protected_floor_kwh: float = 50.
    initial_kwh: float = 80.

    charge_ac_kw: float = 60.
    discharge_ac_kw: float = 120.

    eta_charge: float = .95
    eta_discharge: float = .95

    island_capable: bool = True
    grid_charging_allowed: bool = True

def validate(s):

    assert (
        0<=s.physical_floor_kwh
        <=s.protected_floor_kwh
        <=s.capacity_kwh
    )

    assert (
        s.physical_floor_kwh
        <=s.initial_kwh
        <=s.capacity_kwh
    )

    assert s.charge_ac_kw>=0
    assert s.discharge_ac_kw>=0

    assert 0<s.eta_charge<=1
    assert 0<s.eta_discharge<=1

# ==================================================
# 3. DYNAMIC STORAGE DISPATCH
# ==================================================

def step(
    s,
    stored,
    demand_kw,
    grid_limit_kw,
    pv_available_kw,
    dt,
    connected=True,
    release_reserve=False
):

    assert dt>0

    assert all(
        math.isfinite(x) and x>=0
        for x in (
            demand_kw,
            grid_limit_kw,
            pv_available_kw
        )
    )

    assert (
        s.physical_floor_kwh-TOL
        <=stored
        <=s.capacity_kwh+TOL
    )

    # All dispatch quantities below are kWh
    # during the current time interval.

    demand = demand_kw*dt

    live = connected or s.island_capable

    grid_available = (
        grid_limit_kw*dt
        if connected else 0.
    )

    pv_potential = pv_available_kw*dt

    pv = pv_potential if live else 0.

    floor = (
        s.physical_floor_kwh
        if release_reserve
        else s.protected_floor_kwh
    )

    # Priority 1: direct PV supply.

    pv_to_load = min(pv,demand)

    remaining = demand-pv_to_load

    # Priority 2: grid supply.

    grid_to_load = min(
        grid_available,remaining
    )

    remaining -= grid_to_load

    # Priority 3: discharge BESS.

    available_internal = max(
        0.,stored-floor
    )

    discharge = (
        min(
            remaining,
            s.discharge_ac_kw*dt,
            available_internal*s.eta_discharge
        )
        if live else 0.
    )

    withdrawn = discharge/s.eta_discharge

    # Battery charging is allowed only when
    # there is no simultaneous discharging.

    pv_to_charge = 0.
    grid_to_charge = 0.

    if live and discharge<=0.:

        charge_limit = min(
            s.charge_ac_kw*dt,
            max(
                0.,
                (s.capacity_kwh-stored)
                /s.eta_charge
            )
        )

        # Surplus renewable energy first.

        pv_to_charge = min(
            max(0.,pv-pv_to_load),
            charge_limit
        )

        remaining_charge = (
            charge_limit-pv_to_charge
        )

        # Then available grid headroom.

        if s.grid_charging_allowed:

            grid_to_charge = min(
                max(
                    0.,
                    grid_available-grid_to_load
                ),
                remaining_charge
            )

    charge = pv_to_charge+grid_to_charge

    deposited = charge*s.eta_charge

    new_stored = stored+deposited-withdrawn

    served = (
        pv_to_load+grid_to_load+discharge
    )

    unserved = max(0.,demand-served)

    grid_import = grid_to_load+grid_to_charge

    pv_used = pv_to_load+pv_to_charge

    pv_curtailed = pv_potential-pv_used

    charge_loss = charge-deposited

    discharge_loss = withdrawn-discharge

    # Independent AC-bus ledger.

    ac_in = (
        grid_import+pv_used+discharge
    )

    ac_out = served+charge

    ac_error = abs(ac_in-ac_out)

    # Storage-side ledger.

    storage_error = abs(
        new_stored-stored-deposited+withdrawn
    )

    # Combined source-to-load energy ledger.

    total_in = (
        grid_import+pv_potential+stored
    )

    total_out = (
        served+pv_curtailed+new_stored
        +charge_loss+discharge_loss
    )

    total_error = abs(total_in-total_out)

    assert ac_error<TOL
    assert storage_error<TOL
    assert total_error<TOL

    assert (
        s.physical_floor_kwh-TOL
        <=new_stored
        <=s.capacity_kwh+TOL
    )

    if stored>=floor-TOL:
        assert new_stored>=floor-TOL

    if stored<floor-TOL:
        assert discharge<=TOL

    assert charge<=s.charge_ac_kw*dt+TOL
    assert discharge<=s.discharge_ac_kw*dt+TOL

    assert grid_import<=grid_available+TOL

    assert not (
        charge>TOL and discharge>TOL
    )

    assert served<=demand+TOL

    close(served+unserved,demand)

    if not live:

        close(served,0.)
        close(discharge,0.)
        close(charge,0.)

    if not connected:
        close(grid_import,0.)

    return dict(
        demand_kwh=demand,
        served_ac_kwh=served,
        unserved_ac_kwh=unserved,

        grid_import_kwh=grid_import,
        grid_to_load_kwh=grid_to_load,
        grid_to_charge_kwh=grid_to_charge,

        pv_potential_kwh=pv_potential,
        pv_used_kwh=pv_used,
        pv_curtailed_kwh=pv_curtailed,

        battery_charge_ac_kwh=charge,
        battery_discharge_ac_kwh=discharge,

        battery_deposited_kwh=deposited,
        battery_withdrawn_kwh=withdrawn,

        charge_loss_kwh=charge_loss,
        discharge_loss_kwh=discharge_loss,

        battery_start_kwh=stored,
        battery_end_kwh=new_stored,

        active_floor_kwh=floor,

        ac_balance_error_kwh=ac_error,
        storage_balance_error_kwh=storage_error,
        total_balance_error_kwh=total_error
    )

# ==================================================
# 4. ANALYTICAL BOUNDARY TESTS
# ==================================================

base = Storage()
validate(base)

tests = []

def record(name):
    tests.append(dict(test=name,status="PASS"))

# Test 01: grid supplies entire load.

r = step(base,80,40,40,0,.25)

close(r["served_ac_kwh"],10.)
close(r["battery_end_kwh"],80.)

record("DIRECT_GRID_SUPPLY")

# Test 02: charging with grid headroom.

r = step(base,80,0,40,0,.25)

close(r["battery_charge_ac_kwh"],10.)
close(r["battery_end_kwh"],89.5)

record("GRID_CHARGING_EFFICIENCY")

# Test 03: charge saturation.

r = step(base,99,0,120,0,.25)

close(r["battery_end_kwh"],100.)
close(r["battery_charge_ac_kwh"],1/.95)

record("BATTERY_UPPER_BOUND")

# Test 04: discharge conversion loss.

r = step(
    base,80,80,0,0,.25,
    connected=False,
    release_reserve=True
)

close(r["served_ac_kwh"],20.)
close(r["battery_end_kwh"],80-20/.95)

record("DISCHARGING_EFFICIENCY")

# Test 05: protected reserve blocks discharge.

r = step(base,50,80,0,0,.25)

close(r["served_ac_kwh"],0.)
close(r["battery_end_kwh"],50.)

record("PROTECTED_RESERVE")

# Test 06: emergency release of reserve.

r = step(
    base,50,80,0,0,.25,
    connected=False,
    release_reserve=True
)

close(r["served_ac_kwh"],20.)
close(r["battery_end_kwh"],50-20/.95)

record("EMERGENCY_RESERVE_RELEASE")

# Test 07: physical minimum remains binding.

r = step(
    base,25,120,0,0,.25,
    connected=False,
    release_reserve=True
)

close(r["battery_end_kwh"],20.)
close(r["served_ac_kwh"],4.75)

record("PHYSICAL_SOC_FLOOR")

# Test 08: inverter power limit.

r = step(
    replace(base,discharge_ac_kw=40),
    80,120,0,0,.25,
    connected=False,
    release_reserve=True
)

close(r["served_ac_kwh"],10.)

record("INVERTER_POWER_LIMIT")

# Test 09: outage without islanding.

r = step(
    replace(base,island_capable=False),
    80,80,0,20,.25,
    connected=False,
    release_reserve=True
)

close(r["served_ac_kwh"],0.)
close(r["battery_end_kwh"],80.)
close(r["pv_curtailed_kwh"],5.)

record("BLACKOUT_NO_ISLAND")

# Test 10: surplus PV charges battery.

r = step(base,80,10,0,30,.25)

close(r["served_ac_kwh"],2.5)
close(r["battery_charge_ac_kwh"],5.)
close(r["battery_end_kwh"],84.75)

record("PV_SURPLUS_CHARGING")

# Test 11: full battery causes PV curtailment.

r = step(base,100,10,0,30,.25)

close(r["pv_curtailed_kwh"],5.)
close(r["battery_end_kwh"],100.)

record("PV_CURTAILMENT")

# Test 12: no grid charging when disabled.

r = step(
    replace(base,grid_charging_allowed=False),
    80,0,120,0,.25
)

close(r["grid_import_kwh"],0.)
close(r["battery_end_kwh"],80.)

record("GRID_CHARGING_DISABLED")

# Test 13: discharge followed by recharge.

r = step(
    base,80,38,0,0,.5,
    connected=False,
    release_reserve=True
)

close(r["battery_end_kwh"],60.)

r = step(
    base,r["battery_end_kwh"],
    0,40,0,20/(40*.95)
)

close(r["battery_end_kwh"],80.)

record("DISCHARGE_RECHARGE_CYCLE")

# Test 14: recharge from below protected reserve.

r = step(base,30,0,40,0,.25)

close(r["battery_end_kwh"],39.5)

record("RECOVERY_BELOW_PROTECTED_FLOOR")

# Test 15: no storage hardware.

empty = Storage(
    capacity_kwh=0.,
    physical_floor_kwh=0.,
    protected_floor_kwh=0.,
    initial_kwh=0.,
    charge_ac_kw=0.,
    discharge_ac_kw=0.,
    island_capable=False
)

validate(empty)

r = step(empty,0,100,60,0,.25)

close(r["served_ac_kwh"],15.)
close(r["unserved_ac_kwh"],10.)

record("NO_STORAGE_BASELINE")

assert len(tests)==15

write_csv("analytical_tests.csv",tests)

print("ANALYTICAL TESTS: 15/15 PASS",flush=True)

# ==================================================
# 5. TIME RESOLUTION CHECK
# ==================================================

def resolution_run(dt):

    stored=80.
    ledger=defaultdict(float)

    # Each segment lasts exactly 15 minutes.

    schedule=[
        (20,60,0,True,False),
        (130,60,0,True,False),
        (90,0,0,False,True),
        (80,0,0,False,True),
        (0,100,0,True,False),
        (20,100,30,True,False)
    ]

    for demand,grid,pv,connected,release in schedule:

        n=round(.25/dt)

        close(n*dt,.25)

        for _ in range(n):

            r=step(
                base,stored,demand,grid,pv,dt,
                connected,release
            )

            stored=r["battery_end_kwh"]

            for key in (
                "served_ac_kwh",
                "grid_import_kwh",
                "battery_charge_ac_kwh",
                "battery_discharge_ac_kwh"
            ):
                ledger[key]+=r[key]

    return dict(
        step_seconds=dt*3600,
        final_battery_kwh=stored,
        **ledger
    )

resolutions=[
    resolution_run(1/4),
    resolution_run(1/60),
    resolution_run(1/360)
]

max_resolution_error=0.

for r in resolutions[1:]:

    for key in resolutions[0]:

        if key=="step_seconds":
            continue

        error=abs(r[key]-resolutions[0][key])

        max_resolution_error=max(
            max_resolution_error,error
        )

        assert error<TOL

write_csv("resolution_tests.csv",resolutions)

print(
    "CONSTANT-SEGMENT RESOLUTION TEST: PASS",
    max_resolution_error,
    flush=True
)

# ==================================================
# 6. RANDOMIZED PHYSICAL INVARIANTS
# ==================================================

rng=random.Random(20261214)

random_checks=2000
max_random_error=0.

for _ in range(random_checks):

    stored=rng.uniform(20,100)
    demand=rng.uniform(0,250)
    grid=rng.uniform(0,180)
    pv=rng.uniform(0,100)

    connected=rng.choice([True,False])
    release=rng.choice([True,False])

    s=replace(
        base,
        island_capable=rng.choice([True,False]),
        grid_charging_allowed=rng.choice([True,False])
    )

    dt=rng.choice([1/60,1/12,1/4])

    r=step(
        s,stored,demand,grid,pv,dt,
        connected,release
    )

    # Independently calculated upper bound
    # on service from available energy.

    floor=(
        s.physical_floor_kwh
        if release else s.protected_floor_kwh
    )

    if connected or s.island_capable:

        maximum=min(
            demand*dt,
            (grid*dt if connected else 0.)
            +pv*dt
            +min(
                s.discharge_ac_kw*dt,
                max(0.,stored-floor)
                *s.eta_discharge
            )
        )

    else:

        maximum=0.

    close(r["served_ac_kwh"],maximum)

    max_random_error=max(
        max_random_error,
        r["total_balance_error_kwh"]
    )

print(
    "RANDOMIZED PHYSICAL CHECKS:",
    random_checks,
    "PASS",
    flush=True
)

# ==================================================
# 7. BUILD EMPIRICAL AC DEMAND TRACE
# ==================================================

print("LOADING EPFL AC PROFILES",flush=True)

groups=defaultdict(list)

with gzip.open(
    C/"approved_empirical_profiles.csv.gz",
    "rt",encoding="utf-8",newline=""
) as f:

    for r in csv.DictReader(f):

        groups[
            (r["ccs"],r["metadata_session"])
        ].append((
            int(r["minute_from_first_sample"]),
            datetime.fromisoformat(
                r["timestamp_local"]
            ),
            float(r["measured_ac_kw"])
        ))

assert len(groups)==1878
assert sum(map(len,groups.values()))==61816

# Aggregate only observed within-session intervals.
# Missing intervals are NOT inferred idle periods.

intervals=defaultdict(dict)

for (ccs,sid),rows in groups.items():

    rows.sort()

    for a,b in zip(rows,rows[1:]):

        assert b[0]-a[0]==1

        assert (
            b[1]-a[1]
        ).total_seconds()==60

        assert min(a[2],b[2])>=0

        t=a[1]

        assert ccs not in intervals[t]

        intervals[t][ccs]=(a[2]+b[2])/2

assert sum(
    len(v) for v in intervals.values()
)==59938

all_ac_kwh=math.fsum(
    p/60
    for powers in intervals.values()
    for p in powers.values()
)

close(
    all_ac_kwh,
    69555.236675,
    1e-6
)

# Fixed pilot periods selected chronologically.
# No selection based on simulation outcome.
# Source local timestamps are treated as a
# naive minute index; no timezone reconstruction.

first_day=min(intervals).replace(
    hour=0,minute=0,second=0,microsecond=0
)+timedelta(days=1)

cutoff=datetime.fromisoformat(
    calibration["epfl"]["chronological_cutoff"]
)

periods=[
    ("EARLY_7D",first_day),
    ("LATE_7D",cutoff)
]

assert first_day+timedelta(days=7)<=cutoff

period_traces={}
coverage_rows=[]

for name,start in periods:

    end=start+timedelta(days=7)

    assert end<=max(intervals)+timedelta(minutes=1)

    rows=[]

    for i in range(7*24*60):

        t=start+timedelta(minutes=i)

        powers=intervals.get(t,{})

        demand=math.fsum(powers.values())

        rows.append(dict(
            period=name,
            timestamp_local=t.isoformat(),
            recorded_ac_demand_kw=demand,
            observed_connectors=len(powers),
            has_recorded_interval=bool(powers),
            ccs1_observed_kw=powers.get("CCS1"),
            ccs2_observed_kw=powers.get("CCS2")
        ))

    observed=sum(
        r["has_recorded_interval"]
        for r in rows
    )

    assert observed>0

    period_traces[name]=rows

    coverage_rows.append(dict(
        period=name,
        start_local=start.isoformat(),
        end_local_exclusive=end.isoformat(),
        total_minutes=len(rows),
        minutes_with_recorded_intervals=observed,
        minutes_without_recorded_intervals=(
            len(rows)-observed
        ),
        simultaneous_observed_connector_minutes=sum(
            r["observed_connectors"]==2
            for r in rows
        ),
        recorded_ac_energy_kwh=math.fsum(
            r["recorded_ac_demand_kw"]/60
            for r in rows
        ),
        peak_recorded_ac_kw=max(
            r["recorded_ac_demand_kw"]
            for r in rows
        )
    ))

write_csv("pilot_data_coverage.csv",coverage_rows)

write_csv(
    "pilot_ac_demand.csv",
    [
        r
        for rows in period_traces.values()
        for r in rows
    ]
)

# ==================================================
# 8. NORMAL OPERATION PILOT
# ==================================================

print("RUNNING DYNAMIC STORAGE PILOTS",flush=True)

# Same storage hardware and initial state for
# unrestricted and protected-reserve policies.
#
# No PV is injected into this empirical pilot.
# No simulated outage is introduced yet.
# Unobserved demand is set to zero solely as
# a replay convention, not measured inactivity.

policies={
    "NO_BESS":empty,

    "BESS_PHYSICAL_FLOOR":replace(
        base,protected_floor_kwh=20.
    ),

    "BESS_PROTECTED_RESERVE":base
}

SUM_FIELDS=(
    "demand_kwh",
    "served_ac_kwh",
    "unserved_ac_kwh",
    "grid_import_kwh",
    "grid_to_load_kwh",
    "grid_to_charge_kwh",
    "pv_potential_kwh",
    "pv_used_kwh",
    "pv_curtailed_kwh",
    "battery_charge_ac_kwh",
    "battery_discharge_ac_kwh",
    "battery_deposited_kwh",
    "battery_withdrawn_kwh",
    "charge_loss_kwh",
    "discharge_loss_kwh"
)

results=[]
all_steps=0
max_pilot_error=0.
max_aggregate_error=0.

with gzip.open(
    OUT/"dynamic_trace.csv.gz",
    "wt",encoding="utf-8",newline=""
) as f:

    writer=None

    for period,rows in period_traces.items():

        for grid_kw in (60.,120.):

            for policy,s in policies.items():

                validate(s)

                stored=s.initial_kwh
                totals=defaultdict(float)

                min_stored=stored
                max_stored=stored

                peak_grid_kw=0.
                shortage_minutes=0
                at_floor_minutes=0
                missing_interval_grid_charge=0.

                for item in rows:

                    r=step(
                        s,stored,
                        item["recorded_ac_demand_kw"],
                        grid_kw,0.,1/60,
                        connected=True,
                        release_reserve=False
                    )

                    stored=r["battery_end_kwh"]

                    all_steps+=1

                    min_stored=min(
                        min_stored,stored
                    )

                    max_stored=max(
                        max_stored,stored
                    )

                    peak_grid_kw=max(
                        peak_grid_kw,
                        r["grid_import_kwh"]*60
                    )

                    shortage_minutes+=int(
                        r["unserved_ac_kwh"]>TOL
                    )

                    at_floor_minutes+=int(
                        stored<=s.protected_floor_kwh+TOL
                    )

                    if not item["has_recorded_interval"]:

                        missing_interval_grid_charge+=(
                            r["grid_to_charge_kwh"]
                        )

                    for key in SUM_FIELDS:

                        totals[key]+=r[key]

                    max_pilot_error=max(
                        max_pilot_error,
                        r["total_balance_error_kwh"]
                    )

                    entry=dict(
                        period=period,
                        timestamp_local=item["timestamp_local"],
                        grid_limit_kw=grid_kw,
                        policy=policy,
                        recorded_interval=item[
                            "has_recorded_interval"
                        ],
                        **r
                    )

                    if writer is None:

                        writer=csv.DictWriter(
                            f,fieldnames=list(entry)
                        )

                        writer.writeheader()

                    writer.writerow(entry)

                # Full-horizon energy conservation.

                energy_in=(
                    s.initial_kwh
                    +totals["grid_import_kwh"]
                    +totals["pv_potential_kwh"]
                )

                energy_out=(
                    stored
                    +totals["served_ac_kwh"]
                    +totals["pv_curtailed_kwh"]
                    +totals["charge_loss_kwh"]
                    +totals["discharge_loss_kwh"]
                )

                aggregate_error=abs(
                    energy_in-energy_out
                )

                assert aggregate_error<1e-6

                max_aggregate_error=max(
                    max_aggregate_error,
                    aggregate_error
                )

                close(
                    totals["demand_kwh"],
                    totals["served_ac_kwh"]
                    +totals["unserved_ac_kwh"],
                    1e-6
                )

                close(
                    stored-s.initial_kwh,
                    totals["battery_deposited_kwh"]
                    -totals["battery_withdrawn_kwh"],
                    1e-6
                )

                if policy=="NO_BESS":

                    expected=math.fsum(
                        min(
                            r["recorded_ac_demand_kw"],
                            grid_kw
                        )/60
                        for r in rows
                    )

                    close(
                        totals["served_ac_kwh"],
                        expected,
                        1e-6
                    )

                result=dict(
                    period=period,
                    grid_limit_kw=grid_kw,
                    policy=policy,

                    initial_battery_kwh=s.initial_kwh,
                    final_battery_kwh=stored,
                    minimum_battery_kwh=min_stored,
                    maximum_battery_kwh=max_stored,

                    protected_floor_kwh=(
                        s.protected_floor_kwh
                    ),

                    shortage_minutes=shortage_minutes,
                    at_floor_minutes=at_floor_minutes,
                    peak_grid_import_kw=peak_grid_kw,

                    grid_charge_in_unobserved_minutes_kwh=(
                        missing_interval_grid_charge
                    ),

                    ac_demand_served_percent=(
                        100*totals["served_ac_kwh"]
                        /totals["demand_kwh"]
                    ),

                    battery_discharge_equivalent_cycles=(
                        totals["battery_withdrawn_kwh"]
                        /(
                            s.capacity_kwh
                            -s.physical_floor_kwh
                        )
                        if s.capacity_kwh
                        >s.physical_floor_kwh
                        else 0.
                    ),

                    aggregate_balance_error_kwh=(
                        aggregate_error
                    ),

                    **dict(totals)
                )

                results.append(result)

assert len(results)==12
assert all_steps==120960

write_csv("dynamic_pilot_results.csv",results)

# ==================================================
# 9. CONTROLLED COMPARISONS
# ==================================================

comparisons=[]

lookup={
    (r["period"],r["grid_limit_kw"],r["policy"]):r
    for r in results
}

for period,_ in periods:

    for grid in (60.,120.):

        no_bess=lookup[(period,grid,"NO_BESS")]

        free=lookup[
            (period,grid,"BESS_PHYSICAL_FLOOR")
        ]

        protected=lookup[
            (period,grid,"BESS_PROTECTED_RESERVE")
        ]

        for r in (free,protected):

            close(
                r["demand_kwh"],
                no_bess["demand_kwh"],
                1e-6
            )

        assert free["served_ac_kwh"]+TOL>=(
            no_bess["served_ac_kwh"]
        )

        assert protected["served_ac_kwh"]+TOL>=(
            no_bess["served_ac_kwh"]
        )

        comparisons.append(dict(
            period=period,
            grid_limit_kw=grid,

            no_bess_served_kwh=(
                no_bess["served_ac_kwh"]
            ),

            unrestricted_bess_served_kwh=(
                free["served_ac_kwh"]
            ),

            protected_bess_served_kwh=(
                protected["served_ac_kwh"]
            ),

            service_cost_of_protection_kwh=(
                free["served_ac_kwh"]
                -protected["served_ac_kwh"]
            ),

            unrestricted_minimum_soc_kwh=(
                free["minimum_battery_kwh"]
            ),

            protected_minimum_soc_kwh=(
                protected["minimum_battery_kwh"]
            ),

            unrestricted_final_kwh=(
                free["final_battery_kwh"]
            ),

            protected_final_kwh=(
                protected["final_battery_kwh"]
            )
        ))

write_csv(
    "controlled_policy_comparisons.csv",
    comparisons
)

# ==================================================
# 10. FINAL SUMMARY
# ==================================================

config=dict(
    battery=asdict(base),
    grid_limits_kw=[60,120],
    replay_periods=coverage_rows,
    step_seconds=60,
    policy_configs={
        name:asdict(s)
        for name,s in policies.items()
    },
    unknown_demand_convention=(
        "No additional load beyond observed "
        "within-session AC intervals"
    ),
    pv_used_in_empirical_pilot=False,
    outage_used_in_empirical_pilot=False
)

write_json("config.json",config)

summary=dict(
    stage="STAGE_04",
    created_utc=datetime.now(
        timezone.utc
    ).isoformat(),

    analytical_tests_passed=len(tests),
    randomized_checks_passed=random_checks,

    resolution_checks_seconds=[900,60,10],
    max_resolution_error_kwh=max_resolution_error,

    max_random_energy_balance_error_kwh=(
        max_random_error
    ),

    epfl_sessions=len(groups),
    source_measurement_rows=61816,

    reconstructed_ac_intervals=59938,
    reconstructed_ac_energy_kwh=all_ac_kwh,

    stage03c_ac_energy_regression="PASS",

    pilot_period_count=len(periods),
    pilot_days_per_period=7,
    pilot_scenario_runs=len(results),
    simulation_steps=all_steps,

    max_step_energy_balance_error_kwh=(
        max_pilot_error
    ),

    max_full_horizon_balance_error_kwh=(
        max_aggregate_error
    ),

    same_demand_across_policies="PASS",
    no_storage_analytical_baseline="PASS",

    storage_parameters="ILLUSTRATIVE",

    missing_interval_treatment=(
        "Recorded-load-only replay; "
        "unobserved site demand remains unknown"
    ),

    real_battery_telemetry_used=False,
    actual_emergency_measurements_used=False,
    vehicle_energy_prediction_performed=False,
    external_hardware_validation=False,

    status="DYNAMIC_STORAGE_MODEL_COMPLETE"
)

write_json("summary.json",summary)

print()
print("="*90)
print("COPY-PASTE REPORT - STAGE 04")
print("="*90)

print()
print("ANALYTICAL BOUNDARY TESTS:")
for t in tests:
    print(t["test"],t["status"])

print()
print("TIME RESOLUTION CHECK:")
for r in resolutions:
    print(json.dumps(r))

print()
print("EMPIRICAL PILOT COVERAGE:")
for r in coverage_rows:
    print(json.dumps(r,indent=2))

print()
print("DYNAMIC STORAGE RESULTS:")
print(
    f"{'PERIOD':10s}"
    f"{'GRID':>7s}"
    f" {'POLICY':24s}"
    f"{'DEMAND':>10s}"
    f"{'SERVED':>10s}"
    f"{'UNSERVED':>10s}"
    f"{'MIN_SOC':>10s}"
    f"{'END_SOC':>10s}"
)

for r in results:

    print(
        f"{r['period']:10s}"
        f"{r['grid_limit_kw']:7.0f}"
        f" {r['policy']:24s}"
        f"{r['demand_kwh']:10.2f}"
        f"{r['served_ac_kwh']:10.2f}"
        f"{r['unserved_ac_kwh']:10.2f}"
        f"{r['minimum_battery_kwh']:10.2f}"
        f"{r['final_battery_kwh']:10.2f}"
    )

print()
print("CONTROLLED POLICY COMPARISONS:")
for r in comparisons:
    print(json.dumps(r,indent=2))

print()
print("CHARGING AND DISCHARGING LEDGER:")

for r in results:

    print(json.dumps({
        k:r[k]
        for k in (
            "period",
            "grid_limit_kw",
            "policy",
            "grid_import_kwh",
            "grid_to_charge_kwh",
            "battery_charge_ac_kwh",
            "battery_discharge_ac_kwh",
            "charge_loss_kwh",
            "discharge_loss_kwh",
            "battery_discharge_equivalent_cycles",
            "grid_charge_in_unobserved_minutes_kwh",
            "aggregate_balance_error_kwh"
        )
    }))

print()
print("FINAL SUMMARY:")
print(json.dumps(summary,indent=2))

print()
print("OUTPUT FILES:")

for p in sorted(OUT.iterdir()):

    print(
        p.name,
        p.stat().st_size,
        "bytes"
    )

print()
print("STAGE_04_STATUS:",summary["status"])
print("="*90)
