import csv
import gzip
import hashlib
import json
import math
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

B = Path(sys.argv[1])
B2 = Path(sys.argv[2])
OUT = Path(sys.argv[3])
OUT.mkdir(parents=True, exist_ok=True)

WINDOWS = (5, 10, 15, 20, 30)
THRESHOLDS = (10, 15, 20, 25, 30)

# Station-level idealized reference, not a vehicle
# acceptance limit or verified DC output rating.
REFERENCE_KW = 172.5

def num(x):
    v = float(x)
    assert math.isfinite(v), x
    return v

def optional_num(x):
    try:
        return num(x)
    except (ValueError, TypeError, AssertionError):
        return None

def read_csv(path, delimiter=","):
    with path.open(
        encoding="utf-8-sig", newline=""
    ) as f:
        return list(csv.DictReader(
            f, delimiter=delimiter
        ))

def write_csv(name, rows, fields=None):
    if fields is None:
        fields = list(rows[0]) if rows else ["status"]

    with (OUT/name).open(
        "w", encoding="utf-8", newline=""
    ) as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)

def qstats(values):
    if not values:
        return None

    x = sorted(values)

    def q(p):
        pos = (len(x)-1)*p
        i = int(pos)
        j = min(i+1,len(x)-1)
        return x[i]+(x[j]-x[i])*(pos-i)

    return dict(
        n=len(x),
        minimum=x[0],
        p05=q(.05),
        p25=q(.25),
        median=q(.5),
        mean=sum(x)/len(x),
        p75=q(.75),
        p95=q(.95),
        maximum=x[-1]
    )

def key(r):
    return r["ccs"],r["session"]

# ==================================================
# 1. LOAD INPUTS AND VERIFY IDENTITY
# ==================================================

print("LOADING VERIFIED INPUTS", flush=True)

metadata_rows = read_csv(
    B/"epfl_session_metadata.csv"
)

metadata = {
    key(r):r for r in metadata_rows
}

assert len(metadata_rows) == len(metadata) == 1878

groups = defaultdict(list)

with gzip.open(
    B/"epfl_session_measurements.csv.gz",
    "rt", encoding="utf-8", newline=""
) as f:

    for r in csv.DictReader(f):
        groups[key(r)].append(r)

assert len(groups) == 1878
assert sum(map(len,groups.values())) == 61816

identity_rows = read_csv(
    B2/"epfl_identity_audit.csv"
)

identity = {
    (
        r["measured_ccs"],
        r["measured_session"]
    ):r
    for r in identity_rows
}

assert len(identity_rows) == len(identity) == 1878
assert set(identity) == set(groups)

approved = []
mapping = {}
used_metadata = set()

offsets = Counter()

print("VERIFYING ALL 1878 SESSION IDENTITIES", flush=True)

for k,rows in sorted(groups.items()):

    ccs,sid = k
    audit = identity[k]

    assert audit["status"] in (
        "EXACT_KEY_VERIFIED",
        "SAME_CONNECTOR_FINGERPRINT_CANDIDATE"
    )

    expected_id = (
        int(sid)
        if ccs == "CCS1"
        else int(sid)+1129
    )

    mk = (ccs,str(expected_id))

    assert audit["selected_metadata_ccs"] == ccs
    assert audit["selected_metadata_session"] == str(expected_id)
    assert audit["full_same_connector_candidates"] == "1"

    assert mk in metadata
    assert mk not in used_metadata

    m = metadata[mk]

    assert not m["flags"]

    rows.sort(
        key=lambda r:num(r["excel_seconds"])
    )

    t = [num(r["excel_seconds"]) for r in rows]
    p = [num(r["p_ac_w"]) for r in rows]
    e = [num(r["cumulative_energy_wh"]) for r in rows]

    assert len(rows) >= 2
    assert all(
        b-a == 60 for a,b in zip(t,t[1:])
    )

    assert min(p) >= 0
    assert min(e) >= 0

    assert all(
        b >= a for a,b in zip(e,e[1:])
    )

    assert t[0] == num(m["arrival_seconds"])
    assert t[-1] == num(m["departure_seconds"])

    assert len(rows) == num(m["stay_min"])

    assert abs(
        max(p)-num(m["reported_pmax_w"])
    ) <= 1.0

    assert abs(
        e[-1]-num(m["reported_energy_wh"])
    ) <= 1.0

    used_metadata.add(mk)
    mapping[k] = mk

    offset = expected_id-int(sid)
    offsets[(ccs,offset)] += 1

    approved.append(dict(
        measured_ccs=ccs,
        measured_session=sid,
        metadata_ccs=ccs,
        metadata_session=expected_id,
        session_id_offset=offset,
        measurement_rows=len(rows),
        arrival_verified=True,
        departure_verified=True,
        energy_verified=True,
        pmax_verified=True,
        sample_count_verified=True,
        source_identity_preserved=True
    ))

assert len(used_metadata) == 1878
assert used_metadata == set(metadata)
assert offsets[("CCS1",0)] == 1129
assert offsets[("CCS2",1129)] == 749

write_csv(
    "approved_session_mapping.csv",approved
)

# ==================================================
# 2. INDEPENDENT WINDOW INTEGRATION
# ==================================================

def window_energy(rows,T):

    # T-minute observed interval requires T+1
    # consecutive one-minute measurements.

    assert len(rows) >= T+1

    w = rows[:T+1]

    t = [
        num(r["excel_seconds"])
        for r in w
    ]

    p = [
        num(r["p_ac_w"])/1000
        for r in w
    ]

    e = [
        num(r["cumulative_energy_wh"])/1000
        for r in w
    ]

    assert t[-1]-t[0] == T*60
    assert min(p) >= 0

    # Measured vehicle-delivered energy counter.
    delivered = e[-1]-e[0]

    # Independent AC power quadratures.
    left = sum(p[:-1])/60
    right = sum(p[1:])/60

    trap = sum(
        (a+b)/2/60
        for a,b in zip(p,p[1:])
    )

    oracle = (left+right)/2

    assert abs(trap-oracle) < 1e-8
    assert delivered >= 0

    return delivered,left,right,trap

# Analytical unit tests.

synthetic = [
    dict(
        excel_seconds=i*60,
        p_ac_w=100000,
        cumulative_energy_wh=500+80000*i/60
    )
    for i in range(31)
]

for T in WINDOWS:
    e,l,r,a = window_energy(synthetic,T)

    assert math.isclose(
        e,80*T/60,abs_tol=1e-10
    )

    assert math.isclose(
        a,100*T/60,abs_tol=1e-10
    )

    assert math.isclose(
        e/a,.8,abs_tol=1e-10
    )

print("ANALYTICAL WINDOW TESTS: PASS", flush=True)

# ==================================================
# 3. EXTRACT EMPIRICAL PROFILES
# ==================================================

profile_rows = []
session_results = []
window_results = []

eff_intervals = []
power_bins = defaultdict(
    lambda: [0,0.0,0.0,0]
)

connector_totals = defaultdict(
    lambda: [0.0,0.0,0]
)

timestamp_powers = defaultdict(dict)

print("EXTRACTING MEASURED ENERGY WINDOWS", flush=True)

for k,rows in sorted(groups.items()):

    ccs,sid = k
    mk = mapping[k]
    m = metadata[mk]

    n = len(rows)
    span = n-1

    e,left,right,ac = window_energy(
        rows,span
    )

    initial_counter = num(
        rows[0]["cumulative_energy_wh"]
    )/1000

    final_counter = num(
        rows[-1]["cumulative_energy_wh"]
    )/1000

    control = m["controlled"]

    assert num(control) in (0,1)

    session_results.append(dict(
        ccs=ccs,
        measured_session=sid,
        metadata_session=mk[1],
        sample_count=n,
        observed_span_min=span,
        initial_counter_kwh=initial_counter,
        final_counter_kwh=final_counter,
        measured_vehicle_interval_kwh=e,
        ac_left_kwh=left,
        ac_right_kwh=right,
        ac_trapezoid_kwh=ac,
        aggregate_efficiency=(
            e/ac if ac>0 else None
        ),
        controlled_session=control,
        arrival_soc=m["soc_arrival"],
        departure_soc=m["soc_departure"]
    ))

    connector_totals[ccs][0] += e
    connector_totals[ccs][1] += ac
    connector_totals[ccs][2] += 1

    # Preserve measured profiles, without
    # interpreting observed power as inherent
    # vehicle acceptance capability.

    for i,r in enumerate(rows):

        p = num(r["p_ac_w"])/1000
        t = int(num(r["excel_seconds"]))

        assert ccs not in timestamp_powers[t]

        timestamp_powers[t][ccs] = p

        profile_rows.append(dict(
            ccs=ccs,
            measured_session=sid,
            metadata_session=mk[1],
            minute_from_first_sample=i,
            timestamp_local=r["timestamp_local"],
            measured_ac_kw=p,
            measured_vehicle_counter_kwh=(
                num(r["cumulative_energy_wh"])/1000
            ),
            measured_vehicle_increment_from_start_kwh=(
                num(r["cumulative_energy_wh"])/1000
                -initial_counter
            ),
            requested_power_w=r["p_requested_w"],
            set_power_w=r["p_set_w"],
            soc_percent=r["soc_percent"],
            ctrl_t=r["ctrl_t"]
        ))

    # Window eligibility is determined exclusively
    # by the observed time coverage.

    for T in WINDOWS:

        if span<T:
            continue

        delivered,L,R,A = window_energy(rows,T)

        ref = REFERENCE_KW*T/60

        observed = rows[:T+1]

        reqset = [
            (
                optional_num(r["p_requested_w"]),
                optional_num(r["p_set_w"])
            )
            for r in observed
        ]

        if any(
            x is None or y is None
            for x,y in reqset
        ):
            window_control = "UNKNOWN"

        elif any(x>y for x,y in reqset):
            window_control = "CONTROL_OBSERVED"

        else:
            window_control = "NO_CONTROL_OBSERVED"

        window_results.append(dict(
            ccs=ccs,
            measured_session=sid,
            metadata_session=mk[1],
            window_min=T,
            window_sample_count=T+1,
            session_span_min=span,
            vehicle_delivered_kwh=delivered,
            ac_left_kwh=L,
            ac_right_kwh=R,
            ac_trapezoid_kwh=A,
            ideal_station_reference_kwh=ref,
            vehicle_to_ideal_reference_ratio=(
                delivered/ref
            ),
            energy_counter_start_kwh=initial_counter,
            observed_window_efficiency=(
                delivered/A if A>0 else None
            ),
            window_control_status=window_control,
            initial_soc=m["soc_arrival"]
        ))

    # Source-paper efficiency methodology:
    # within-session consecutive sample intervals.

    for a,b in zip(rows,rows[1:]):

        pa=num(a["p_ac_w"])/1000
        pb=num(b["p_ac_w"])/1000

        power=(pa+pb)/2
        Ein=power/60

        Eout=(
            num(b["cumulative_energy_wh"])
            -num(a["cumulative_energy_wh"])
        )/1000

        assert Eout>=0

        lo=int(power//10)*10

        bin_key=(ccs,lo)

        item=power_bins[bin_key]

        item[0]+=1
        item[1]+=Ein
        item[2]+=Eout
        item[3]+=int(
            Eout>Ein+1e-9
        )

        eff_intervals.append(dict(
            ccs=ccs,
            metadata_session=mk[1],
            interval_start=a["timestamp_local"],
            average_ac_kw=power,
            ac_energy_kwh=Ein,
            vehicle_counter_delta_kwh=Eout,
            interval_counter_exceeds_ac=(
                Eout>Ein+1e-9
            )
        ))

assert len(profile_rows)==61816
assert len(session_results)==1878

assert len(eff_intervals)==61816-1878

write_csv("session_energy_results.csv",session_results)
write_csv("energy_windows.csv",window_results)
write_csv("efficiency_intervals.csv",eff_intervals)

with gzip.open(
    OUT/"approved_empirical_profiles.csv.gz",
    "wt",encoding="utf-8",newline=""
) as f:

    w=csv.DictWriter(
        f,fieldnames=list(profile_rows[0])
    )

    w.writeheader()
    w.writerows(profile_rows)

# ==================================================
# 4. DISTRIBUTIONS AND ENERGY SUFFICIENCY
# ==================================================

distribution_rows=[]
threshold_rows=[]
control_rows=[]

print("CALCULATING ENERGY DISTRIBUTIONS", flush=True)

for ccs_filter in ("ALL","CCS1","CCS2"):

    cohort=[
        r for r in session_results
        if ccs_filter=="ALL"
        or r["ccs"]==ccs_filter
    ]

    total=len(cohort)

    for T in WINDOWS:

        subset=[
            r for r in window_results
            if r["window_min"]==T
            and (
                ccs_filter=="ALL"
                or r["ccs"]==ccs_filter
            )
        ]

        expected=sum(
            r["observed_span_min"]>=T
            for r in cohort
        )

        assert len(subset)==expected
        assert subset

        delivered=[
            r["vehicle_delivered_kwh"]
            for r in subset
        ]

        ac=[
            r["ac_trapezoid_kwh"]
            for r in subset
        ]

        ratios=[
            r["vehicle_to_ideal_reference_ratio"]
            for r in subset
        ]

        # Sessions with inadequate observation
        # are unknown, not zero-energy failures.

        distribution_rows.append(dict(
            cohort=ccs_filter,
            window_min=T,
            total_sessions=total,
            observed_sessions=len(subset),
            insufficient_observation=total-len(subset),
            coverage_percent=100*len(subset)/total,
            ideal_station_reference_kwh=REFERENCE_KW*T/60,
            **{
                "vehicle_"+k:v
                for k,v in qstats(delivered).items()
            },
            ac_median_kwh=qstats(ac)["median"],
            median_reference_ratio=qstats(ratios)["median"],
            observed_energy_weighted_efficiency=(
                sum(delivered)/sum(ac)
                if sum(ac)>0 else None
            )
        ))

        for need in THRESHOLDS:

            met=sum(
                e>=need for e in delivered
            )

            ideal_sufficient=(
                REFERENCE_KW*T/60>=need
            )

            threshold_rows.append(dict(
                cohort=ccs_filter,
                window_min=T,
                required_vehicle_energy_kwh=need,
                observed_sessions=len(subset),
                unobserved_sessions=total-len(subset),
                measured_sufficient=met,
                measured_insufficient=len(subset)-met,
                sufficiency_percent_observed=100*met/len(subset),
                all_session_lower_bound_percent=100*met/total,
                all_session_upper_bound_percent=(
                    100*(met+total-len(subset))/total
                ),
                ideal_reference_sufficient=ideal_sufficient,
                ideal_yes_measured_no_count=(
                    len(subset)-met
                    if ideal_sufficient else 0
                )
            ))

        for status in (
            "CONTROL_OBSERVED",
            "NO_CONTROL_OBSERVED",
            "UNKNOWN"
        ):

            x=[
                r["vehicle_delivered_kwh"]
                for r in subset
                if r["window_control_status"]==status
            ]

            if not x:
                continue

            control_rows.append(dict(
                cohort=ccs_filter,
                window_min=T,
                window_control_status=status,
                **qstats(x)
            ))

write_csv("energy_distributions.csv",distribution_rows)
write_csv("energy_sufficiency.csv",threshold_rows)
write_csv("control_stratified_distributions.csv",control_rows)

# ==================================================
# 5. ENERGY CONVERSION EFFICIENCY
# ==================================================

efficiency_summary=[]

for ccs in ("CCS1","CCS2","ALL"):

    if ccs=="ALL":
        Eout=sum(
            v[0] for v in connector_totals.values()
        )
        Ein=sum(
            v[1] for v in connector_totals.values()
        )
        count=sum(
            v[2] for v in connector_totals.values()
        )

    else:
        Eout,Ein,count=connector_totals[ccs]

    assert Ein>0

    efficiency_summary.append(dict(
        ccs=ccs,
        sessions=count,
        ac_energy_kwh=Ein,
        measured_vehicle_energy_kwh=Eout,
        energy_weighted_efficiency=Eout/Ein,
        scope="observed_within_session_intervals"
    ))

write_csv(
    "efficiency_by_connector.csv",
    efficiency_summary
)

eff_bins=[]

for ccs,lo in sorted(power_bins):

    n,Ein,Eout,anomalies=power_bins[(ccs,lo)]

    eff_bins.append(dict(
        ccs=ccs,
        power_bin_lower_kw=lo,
        power_bin_upper_kw=lo+10,
        interval_count=n,
        ac_energy_kwh=Ein,
        vehicle_energy_kwh=Eout,
        weighted_efficiency=(
            Eout/Ein if Ein>0 else None
        ),
        counter_exceeds_ac_intervals=anomalies
    ))

write_csv(
    "efficiency_by_power_bin.csv",eff_bins
)

ccs1_eff=next(
    r["energy_weighted_efficiency"]
    for r in efficiency_summary
    if r["ccs"]=="CCS1"
)

# ==================================================
# 6. SIMULTANEOUS CONNECTOR OPERATION
# ==================================================

simultaneous=[]
single=[]

for t,p in sorted(timestamp_powers.items()):

    p1=p.get("CCS1",0)
    p2=p.get("CCS2",0)

    if p1>0 and p2>0:

        simultaneous.append(dict(
            excel_seconds=t,
            ccs1_ac_kw=p1,
            ccs2_ac_kw=p2,
            combined_observed_ac_kw=p1+p2,
            above_station_reference=(
                p1+p2>REFERENCE_KW
            )
        ))

    elif p1>0 or p2>0:

        single.append(p1+p2)

assert len(simultaneous)==6813

write_csv(
    "simultaneous_connector_power.csv",
    simultaneous
)

simultaneous_summary=dict(
    simultaneous_positive_timestamps=len(simultaneous),
    single_positive_timestamp_count=len(single),
    simultaneous_combined_ac_kw=qstats([
        r["combined_observed_ac_kw"]
        for r in simultaneous
    ]),
    above_station_reference_count=sum(
        r["above_station_reference"]
        for r in simultaneous
    ),
    note=(
        "AC measurements are retained without clipping. "
        "Reference comparison is diagnostic, not a verified "
        "physical nameplate violation."
    )
)

# ==================================================
# 7. DORTMUND IDENTITY RECOVERY
# ==================================================

print("REVIEWING DORTMUND IDENTITIES", flush=True)

dmeta=read_csv(
    Path("stage03a/raw/dortmund/measurements.csv"),
    delimiter=";"
)

dq=read_csv(
    B/"dortmund_file_quality.csv"
)

review=read_csv(
    B2/"dortmund_filename_reconciliation.csv"
)

metadata_names={
    r["meas_name"]:r for r in dmeta
}

used={
    r["meas_name"]
    for r in dq
    if r["metadata_status"]=="UNIQUE_MATCH"
}

assert len(used)==118

recovery={}
unresolved=[]

for r in review:

    normalized=r["normalized_name_candidates"]
    timestamp=r["timestamp_candidates"]

    valid=(
        r["normalized_name_match_count"]=="1"
        and r["timestamp_match_count"]=="1"
        and normalized==timestamp
        and normalized in metadata_names
        and normalized not in used
        and r["file_stem"].casefold()==normalized.casefold()
    )

    if valid:

        recovery[r["member"]]=normalized
        used.add(normalized)

    else:

        unresolved.append(r)

assert len(recovery)==9
assert len(unresolved)==1

dortmund_identity=[]
dortmund_unidir=[]

for r in dq:

    member=r["member"]

    if r["metadata_status"]=="UNIQUE_MATCH":

        name=r["meas_name"]
        status="EXACT"

    elif member in recovery:

        name=recovery[member]
        status="CASEFOLD_IDENTITY_VERIFIED"

    else:

        continue

    m=metadata_names[name]

    flags=[
        x for x in r["flags"].split(";")
        if x and x!="UNMATCHED"
    ]

    schema_ok=(
        not flags
        and m["charger"].upper()=="DC"
        and r["power_units_ok"]=="True"
        and int(r["paired_power_rows"])>0
    )

    entry=dict(
        member=member,
        meas_name=name,
        car_name=m["car_name"],
        charger=m["charger"],
        meas_type=m["meas_type"],
        identity_status=status,
        dc_schema_candidate=schema_ok,
        remaining_flags=";".join(flags),
        grid_columns=r["grid_columns"],
        output_columns=r["output_columns"],
        epoch_units=r["epoch_units"],
        paired_power_rows=r["paired_power_rows"]
    )

    dortmund_identity.append(entry)

    if (
        schema_ok
        and m["meas_type"] in (
            "charging",
            "ts_unidir_arbitrary_1"
        )
    ):
        dortmund_unidir.append(entry)

assert len(dortmund_identity)==127

assert len({
    r["meas_name"] for r in dortmund_identity
})==127

write_csv(
    "dortmund_verified_identity_mapping.csv",
    dortmund_identity
)

write_csv(
    "dortmund_unidirectional_dc_candidates.csv",
    dortmund_unidir
)

write_csv(
    "dortmund_unresolved_identity.csv",
    unresolved
)

# ==================================================
# 8. FINAL REPORT
# ==================================================

summary=dict(
    stage="STAGE_03C",

    created_utc=datetime.now(
        timezone.utc
    ).isoformat(),

    epfl=dict(
        verified_sessions=len(approved),
        verified_ccs1_sessions=1129,
        verified_ccs2_sessions=749,
        verified_ccs2_id_offset=1129,
        metadata_assignment_collisions=0,
        measurement_rows=len(profile_rows),
        published_preprocessed_measurements=61816,
        published_preprocessed_count_matches=True,
        within_session_intervals=len(eff_intervals),
        empirical_windows=len(window_results),
        efficiency_by_connector=efficiency_summary,

        source_paper_ccs1_efficiency_approx=.86,

        absolute_difference_from_published_approx=(
            abs(ccs1_eff-.86)
        ),

        intervals_counter_above_ac=sum(
            r["interval_counter_exceeds_ac"]
            for r in eff_intervals
        ),

        simultaneous_operation=simultaneous_summary
    ),

    dortmund=dict(
        verified_file_identities=len(dortmund_identity),
        recovered_casefold_identities=len(recovery),
        unresolved_files=len(unresolved),
        metadata_without_verified_merged_file=(
            len(dmeta)-len(used)
        ),
        strict_unidirectional_dc_candidates=(
            len(dortmund_unidir)
        ),
        unidirectional_candidates_by_vehicle=dict(
            Counter(
                r["car_name"]
                for r in dortmund_unidir
            )
        )
    ),

    analytical_window_tests=5,
    analytical_window_test_status="PASS",
    station_reference_kw=REFERENCE_KW,

    source_doi="10.1016/j.treng.2025.100350",

    empirical_counter_boundary=(
        "vehicle_delivered_energy_as_documented"
    ),

    actual_battery_stored_energy_claimed=False,
    converter_component_calibration="NOT_STARTED",
    causal_emergency_performance_claimed=False,
    status="EMPIRICAL_ENERGY_BENCHMARK_COMPLETE"
)

(OUT/"summary.json").write_text(
    json.dumps(summary,indent=2,allow_nan=False),
    encoding="utf-8"
)

print()
print("="*90)
print("COPY-PASTE REPORT - STAGE 03C")
print("="*90)

print()
print("IDENTITY VERIFICATION:")
print("CCS1 EXACT VERIFIED:",1129)
print("CCS2 OFFSET VERIFIED:",749)
print("TOTAL APPROVED SESSIONS:",len(approved))
print("TOTAL MEASUREMENT ROWS:",len(profile_rows))
print("PUBLISHED COUNT MATCH: PASS")
print("ASSIGNMENT COLLISIONS: 0")

print()
print("MEASURED VEHICLE ENERGY DISTRIBUTIONS - ALL SESSIONS")
print(
    f"{'MIN':>5} {'N':>6} {'COVERAGE%':>10}"
    f" {'REF_kWh':>10} {'P05':>10} {'MEDIAN':>10}"
    f" {'MEAN':>10} {'P95':>10}"
)

for r in distribution_rows:

    if r["cohort"]!="ALL":
        continue

    print(
        f"{r['window_min']:5d}"
        f" {r['observed_sessions']:6d}"
        f" {r['coverage_percent']:10.2f}"
        f" {r['ideal_station_reference_kwh']:10.3f}"
        f" {r['vehicle_p05']:10.3f}"
        f" {r['vehicle_median']:10.3f}"
        f" {r['vehicle_mean']:10.3f}"
        f" {r['vehicle_p95']:10.3f}"
    )

print()
print("15-MINUTE ENERGY SUFFICIENCY:")

for r in threshold_rows:

    if r["window_min"]==15 and r["cohort"]=="ALL":

        print(json.dumps(r))

print()
print("15-MINUTE CONNECTOR COMPARISON:")

for r in distribution_rows:

    if r["window_min"]==15:

        print(json.dumps(r))

print()
print("15-MINUTE CONTROL STRATIFICATION:")

for r in control_rows:

    if (
        r["window_min"]==15
        and r["cohort"]=="ALL"
    ):

        print(json.dumps(r))

print()
print("ENERGY WEIGHTED EFFICIENCY:")

for r in efficiency_summary:
    print(json.dumps(r))

print()
print("CCS1 EFFICIENCY BY POWER BIN:")

for r in eff_bins:

    if r["ccs"]=="CCS1":
        print(json.dumps(r))

print()
print("DORTMUND RECOVERED IDENTITIES:")

for member,name in sorted(recovery.items()):
    print(member,"->",name)

print()
print("SUMMARY:")
print(json.dumps(summary,indent=2))

print()
print("OUTPUT DIRECTORY:",OUT)

for p in sorted(OUT.iterdir()):
    print(p.name,p.stat().st_size,"bytes")

print()
print("STAGE_03C_STATUS:",summary["status"])
print("="*90)
