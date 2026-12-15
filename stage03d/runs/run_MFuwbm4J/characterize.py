import csv
import gzip
import io
import json
import math
import statistics
import sys
import zipfile

from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

C = Path(sys.argv[1])
OUT = Path(sys.argv[2])
RAW = Path("stage03a/raw/dortmund")

OUT.mkdir(parents=True, exist_ok=True)

TOL = 1e-9

def num(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except (ValueError, TypeError):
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
        k = (len(x)-1)*p
        i = int(k)
        j = min(i+1,len(x)-1)
        return x[i]+(x[j]-x[i])*(k-i)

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

def ratio(out_energy,in_energy):
    return (
        out_energy/in_energy
        if in_energy>0 else None
    )

def trapz(t,p):

    assert len(t)==len(p)
    assert len(t)>=2

    assert all(
        b>a for a,b in zip(t,t[1:])
    )

    return math.fsum(
        (a+b)/2*(tb-ta)/3600
        for ta,tb,a,b in zip(
            t,t[1:],p,p[1:]
        )
    )

# Analytic integration checks.

assert abs(
    trapz([0,30,60],[60,60,60])-1
)<TOL

assert abs(
    trapz([0,30,60],[0,60,120])-1
)<TOL

assert abs(
    trapz([0,60],[100,100])*0.9
    -trapz([0,60],[90,90])
)<TOL

print("ANALYTIC INTEGRATION TESTS: PASS",flush=True)

# ==================================================
# 1. EPFL MULTISCALE ENERGY AUDIT
# ==================================================

print("EPFL: loading verified profiles",flush=True)

groups=defaultdict(list)

with gzip.open(
    C/"approved_empirical_profiles.csv.gz",
    "rt",encoding="utf-8",newline=""
) as f:

    for r in csv.DictReader(f):
        groups[
            (r["ccs"],r["metadata_session"])
        ].append(r)

assert len(groups)==1878
assert sum(map(len,groups.values()))==61816

ep_blocks=[]
lag_rows=[]

for (ccs,sid),rows in sorted(groups.items()):

    rows.sort(
        key=lambda r:int(r["minute_from_first_sample"])
    )

    assert [
        int(r["minute_from_first_sample"])
        for r in rows
    ]==list(range(len(rows)))

    p=[
        num(r["measured_ac_kw"])
        for r in rows
    ]

    e=[
        num(r["measured_vehicle_counter_kwh"])
        for r in rows
    ]

    assert all(
        x is not None and x>=0
        for x in p+e
    )

    ac=[
        (a+b)/2/60
        for a,b in zip(p,p[1:])
    ]

    dc=[
        b-a
        for a,b in zip(e,e[1:])
    ]

    assert min(dc)>=-TOL

    # Non-overlapping windows, starting at the
    # first observed sample. No extrapolation.

    for window in (1,5,15):

        for i in range(
            0,len(ac)-window+1,window
        ):

            Ein=math.fsum(
                ac[i:i+window]
            )

            Eout=math.fsum(
                dc[i:i+window]
            )

            ep_blocks.append(dict(
                ccs=ccs,
                session=sid,
                window_min=window,
                start_min=i,
                ac_kwh=Ein,
                vehicle_kwh=Eout,
                energy_ratio=ratio(Eout,Ein),
                counter_above_ac=(
                    Eout>Ein+TOL
                )
            ))

    # Time alignment diagnostic.
    # All three offsets use the same valid support.
    # No automatic correction or lag optimization.

    common=range(1,len(ac)-1)

    for lag in (-1,0,1):

        for i in common:

            Ein=ac[i+lag]
            Eout=dc[i]

            lag_rows.append(dict(
                ccs=ccs,
                session=sid,
                interval_index=i,
                ac_offset_min=lag,
                ac_kwh=Ein,
                vehicle_kwh=Eout,
                counter_above_ac=(
                    Eout>Ein+TOL
                )
            ))

assert sum(
    r["window_min"]==1
    for r in ep_blocks
)==59938

write_csv(
    "epfl_multiscale_blocks.csv",
    ep_blocks
)

write_csv(
    "epfl_time_alignment_diagnostic.csv",
    lag_rows
)

ep_summary=[]

for ccs in ("ALL","CCS1","CCS2"):

    for window in (1,5,15):

        x=[
            r for r in ep_blocks
            if r["window_min"]==window
            and (
                ccs=="ALL"
                or r["ccs"]==ccs
            )
        ]

        if not x:
            continue

        anomalies=sum(
            r["counter_above_ac"]
            for r in x
        )

        Ein=math.fsum(
            r["ac_kwh"] for r in x
        )

        Eout=math.fsum(
            r["vehicle_kwh"] for r in x
        )

        ep_summary.append(dict(
            ccs=ccs,
            window_min=window,
            blocks=len(x),
            unique_sessions=len({
                (r["ccs"],r["session"])
                for r in x
            }),
            ac_kwh=Ein,
            vehicle_kwh=Eout,
            energy_weighted_ratio=ratio(
                Eout,Ein
            ),
            anomalous_blocks=anomalies,
            anomalous_percent=(
                100*anomalies/len(x)
            )
        ))

write_csv(
    "epfl_multiscale_summary.csv",
    ep_summary
)

lag_summary=[]

for lag in (-1,0,1):

    x=[
        r for r in lag_rows
        if r["ac_offset_min"]==lag
    ]

    Ein=math.fsum(
        r["ac_kwh"] for r in x
    )

    Eout=math.fsum(
        r["vehicle_kwh"] for r in x
    )

    lag_summary.append(dict(
        ac_offset_min=lag,
        intervals=len(x),
        energy_weighted_ratio=ratio(
            Eout,Ein
        ),
        counter_above_ac_percent=(
            100*sum(
                r["counter_above_ac"]
                for r in x
            )/len(x)
        )
    ))

assert len({
    r["intervals"] for r in lag_summary
})==1

write_csv(
    "epfl_alignment_summary.csv",
    lag_summary
)

# ==================================================
# 2. DORTMUND CHANNEL IDENTITY AND SIGN AUDIT
# ==================================================

print("DORTMUND: loading experiment metadata",flush=True)

candidates=read_csv(
    C/"dortmund_unidirectional_dc_candidates.csv"
)

meta={
    r["meas_name"]:r
    for r in read_csv(
        RAW/"measurements.csv",
        delimiter=";"
    )
}

assert len(candidates)==33
assert len({
    r["member"] for r in candidates
})==33

channel_audit=[]
experiments={}

with zipfile.ZipFile(
    RAW/"dataset_merged.zip"
) as z:

    for c in candidates:

        member=c["member"]
        m=meta[c["meas_name"]]

        grid=c["grid_columns"]
        outputs=c["output_columns"].split(";")

        assert ";" not in grid

        with z.open(member) as raw:

            with io.TextIOWrapper(
                raw,
                encoding="utf-8-sig",
                newline=""
            ) as f:

                reader=csv.reader(
                    f,delimiter=";"
                )

                header=[
                    h.strip()
                    for h in next(reader)
                ]

                unit_row=next(reader)

                assert len(header)==len(
                    set(header)
                )

                idx={
                    h:i for i,h
                    in enumerate(header)
                }

                for h in [
                    grid,*outputs
                ]:

                    assert h in idx
                    assert (
                        unit_row[idx[h]]
                        .strip().lower()=="kw"
                    )

                assert "epoch" in idx

                def get(row,h):

                    i=idx.get(h)

                    if i is None or i>=len(row):
                        return None

                    return num(row[i])

                rows=[]

                for row in reader:

                    if not row or not any(row):
                        continue

                    timestamp=get(row,"epoch")

                    assert timestamp is not None

                    rows.append(dict(
                        t=timestamp/1000,
                        grid=get(row,grid),
                        outputs={
                            h:get(row,h)
                            for h in outputs
                        },
                        soc={
                            h:get(
                                row,
                                "SoC_ID"+
                                h.split("ID")[-1]
                            )
                            for h in outputs
                        }
                    ))

        assert len(rows)>=2

        steps=[
            b["t"]-a["t"]
            for a,b in zip(rows,rows[1:])
        ]

        assert min(steps)>0

        median_dt=statistics.median(steps)

        active_counts={
            h:sum(
                r["outputs"][h] is not None
                and abs(r["outputs"][h])>.1
                for r in rows
            )
            for h in outputs
        }

        active=[
            h for h,n in active_counts.items()
            if n>0
        ]

        channel=(
            active[0]
            if len(active)==1 else None
        )

        positive_grid_output=[]
        observed_soc=[]

        if channel:

            for r in rows:

                g=r["grid"]
                p=r["outputs"][channel]
                soc=r["soc"][channel]

                if soc is not None:
                    observed_soc.append(soc)

                if (
                    g is not None
                    and g>1
                    and p is not None
                    and abs(p)>.1
                ):
                    positive_grid_output.append(p)

        pos=sum(
            p>0 for p in positive_grid_output
        )

        neg=sum(
            p<0 for p in positive_grid_output
        )

        n=pos+neg

        sign=0

        if n>=30:

            if pos/n>=.99:
                sign=1

            elif neg/n>=.99:
                sign=-1

        start_soc=num(m["start_soc_percent"])
        end_soc=num(m["end_soc_percent"])

        metadata_soc_increases=(
            start_soc is not None
            and end_soc is not None
            and end_soc>start_soc
        )

        observed_soc_delta=(
            observed_soc[-1]-observed_soc[0]
            if len(observed_soc)>=2
            else None
        )

        # Infer measurement orientation only from
        # identified static charging experiments.
        # Never select the sign by forcing eta <= 1.

        static_sign_evidence=bool(
            c["meas_type"]=="charging"
            and channel
            and sign!=0
            and metadata_soc_increases
            and (
                observed_soc_delta is None
                or observed_soc_delta>=0
            )
        )

        audit=dict(
            member=member,
            meas_name=c["meas_name"],
            car_name=c["car_name"],
            meas_type=c["meas_type"],
            rows=len(rows),
            median_step_seconds=median_dt,
            maximum_step_seconds=max(steps),
            active_channel_count=len(active),
            active_channel=channel or "",
            channel_activity_json=json.dumps(
                active_counts
            ),
            positive_raw_output_rows=pos,
            negative_raw_output_rows=neg,
            raw_dominant_sign=sign,
            metadata_soc_increases=metadata_soc_increases,
            observed_soc_delta=observed_soc_delta,
            static_sign_evidence=static_sign_evidence
        )

        channel_audit.append(audit)

        experiments[member]=dict(
            candidate=c,
            audit=audit,
            rows=rows
        )

        print(
            "CHANNEL AUDIT:",
            c["car_name"],
            c["meas_type"],
            channel,
            "raw sign:",sign,
            flush=True
        )

write_csv(
    "dortmund_channel_identity_audit.csv",
    channel_audit
)

sign_votes=defaultdict(set)

for r in channel_audit:

    if r["static_sign_evidence"]:

        sign_votes[
            r["active_channel"]
        ].add(r["raw_dominant_sign"])

verified_sign={
    h:next(iter(v))
    for h,v in sign_votes.items()
    if len(v)==1
}

conflicting_sign_channels=[
    h for h,v in sign_votes.items()
    if len(v)>1
]

# ==================================================
# 3. STABLE OPERATING WINDOWS
# ==================================================

print("DORTMUND: extracting stable windows",flush=True)

def evaluate_block(rows,window,max_gap):

    if len(rows)<3:
        return None,"too_few_samples"

    t=[r[0] for r in rows]
    g=[r[1] for r in rows]
    p=[r[2] for r in rows]

    span=t[-1]-t[0]

    if span<.9*window:
        return None,"insufficient_coverage"

    if max(
        b-a for a,b in zip(t,t[1:])
    )>max_gap:
        return None,"internal_time_gap"

    if any(
        x is None for x in g+p
    ):
        return None,"missing_power"

    if min(g)<1 or min(p)<=.1:
        return None,"not_positive_charging"

    mg=statistics.fmean(g)
    mp=statistics.fmean(p)

    # Stable operating point criteria.
    # Thresholds are declared, not data-optimized.

    if max(g)-min(g)>max(.25,.05*mg):
        return None,"unstable_grid_power"

    if max(p)-min(p)>max(.25,.05*mp):
        return None,"unstable_output_power"

    Ein=trapz(t,g)
    Eout=trapz(t,p)

    assert Ein>0 and Eout>0

    return dict(
        samples=len(rows),
        observed_seconds=span,
        mean_grid_kw=Ein*3600/span,
        mean_output_kw=Eout*3600/span,
        ac_kwh=Ein,
        dc_output_kwh=Eout,
        loss_kwh=Ein-Eout,
        efficiency=Eout/Ein,
        ratio_above_one=Eout>Ein+TOL
    ),"ACCEPTED"

# Independent analytic window tests.

test_rows=[
    (i,10.,9.)
    for i in range(30)
]

r,status=evaluate_block(
    test_rows,30,2.5
)

assert status=="ACCEPTED"
assert abs(r["efficiency"]-.9)<TOL

# Nonphysical ratios are flagged, not hidden.

r,status=evaluate_block(
    [(i,10.,11.) for i in range(30)],
    30,2.5
)

assert status=="ACCEPTED"
assert r["ratio_above_one"]

r,status=evaluate_block(
    [(i,10.,9.) for i in range(10)],
    30,2.5
)

assert status=="insufficient_coverage"

blocks=[]
file_reports=[]

for member,exp in experiments.items():

    a=exp["audit"]
    c=exp["candidate"]
    rows=exp["rows"]

    channel=a["active_channel"]

    sign=verified_sign.get(channel)

    if not channel:

        exclusion="no_unique_active_channel"

    elif sign is None:

        exclusion="output_orientation_unverified"

    elif (
        a["raw_dominant_sign"]!=0
        and a["raw_dominant_sign"]!=sign
    ):

        exclusion="output_orientation_conflict"

    else:

        exclusion=""

    if exclusion:

        file_reports.append(dict(
            member=member,
            car_name=c["car_name"],
            meas_type=c["meas_type"],
            window_seconds=0,
            accepted_blocks=0,
            above_one_blocks=0,
            observed_seconds=0,
            ac_kwh=0,
            dc_kwh=0,
            energy_weighted_efficiency=None,
            rejected_blocks_json="{}",
            status=exclusion
        ))

        continue

    # Gap limit: 2.5 times typical sampling period,
    # with an absolute maximum of 3 seconds.

    max_gap=min(
        3.,
        2.5*a["median_step_seconds"]
    )

    for window in (30,60):

        chunks=defaultdict(list)

        t0=rows[0]["t"]

        for r in rows:

            bucket=int(
                (r["t"]-t0)/window
            )

            p=r["outputs"][channel]

            chunks[bucket].append((
                r["t"],
                r["grid"],
                p*sign
                if p is not None else None
            ))

        local=[]
        reasons=Counter()

        for bucket,chunk in sorted(
            chunks.items()
        ):

            result,status=evaluate_block(
                chunk,window,max_gap
            )

            if result is None:

                reasons[status]+=1
                continue

            entry=dict(
                member=member,
                meas_name=c["meas_name"],
                car_name=c["car_name"],
                meas_type=c["meas_type"],
                active_channel=channel,
                output_sign=sign,
                window_seconds=window,
                block_index=bucket,
                **result
            )

            local.append(entry)
            blocks.append(entry)

        Ein=math.fsum(
            r["ac_kwh"] for r in local
        )

        Eout=math.fsum(
            r["dc_output_kwh"] for r in local
        )

        file_reports.append(dict(
            member=member,
            car_name=c["car_name"],
            meas_type=c["meas_type"],
            window_seconds=window,
            accepted_blocks=len(local),
            above_one_blocks=sum(
                r["ratio_above_one"]
                for r in local
            ),
            observed_seconds=math.fsum(
                r["observed_seconds"]
                for r in local
            ),
            ac_kwh=Ein,
            dc_kwh=Eout,
            energy_weighted_efficiency=ratio(
                Eout,Ein
            ),
            rejected_blocks_json=json.dumps(
                dict(reasons),sort_keys=True
            ),
            status=(
                "CHARACTERIZED"
                if local
                else "NO_STABLE_WINDOWS"
            )
        ))

write_csv(
    "dortmund_stable_windows.csv",
    blocks
)

write_csv(
    "dortmund_experiment_summary.csv",
    file_reports
)

# ==================================================
# 4. POWER-DEPENDENT EFFICIENCY
# ==================================================

bins=defaultdict(list)

for r in blocks:

    # 1 kW bins, based on measured mean AC input.
    # These are not nominal setpoint bins.

    lo=int(
        r["mean_grid_kw"]//1
    )

    bins[
        (r["window_seconds"],lo)
    ].append(r)

bin_results=[]

for (window,lo),x in sorted(
    bins.items()
):

    Ein=math.fsum(
        r["ac_kwh"] for r in x
    )

    Eout=math.fsum(
        r["dc_output_kwh"] for r in x
    )

    bin_results.append(dict(
        window_seconds=window,
        ac_bin_lower_kw=lo,
        ac_bin_upper_kw=lo+1,
        blocks=len(x),
        experiments=len({
            r["member"] for r in x
        }),
        vehicle_models=len({
            r["car_name"] for r in x
        }),
        mean_ac_kw=statistics.fmean([
            r["mean_grid_kw"] for r in x
        ]),
        energy_weighted_efficiency=ratio(
            Eout,Ein
        ),
        median_block_efficiency=statistics.median([
            r["efficiency"] for r in x
        ]),
        above_one_blocks=sum(
            r["ratio_above_one"]
            for r in x
        ),
        support_status=(
            "MULTI_EXPERIMENT"
            if len({
                r["member"] for r in x
            })>=3
            else "LIMITED_SUPPORT"
        )
    ))

write_csv(
    "dortmund_efficiency_power_bins.csv",
    bin_results
)

# ==================================================
# 5. WINDOW-LENGTH SENSITIVITY
# ==================================================

window_summary=[]

for window in (30,60):

    x=[
        r for r in blocks
        if r["window_seconds"]==window
    ]

    Ein=math.fsum(
        r["ac_kwh"] for r in x
    )

    Eout=math.fsum(
        r["dc_output_kwh"] for r in x
    )

    window_summary.append(dict(
        window_seconds=window,
        accepted_blocks=len(x),
        experiments=len({
            r["member"] for r in x
        }),
        vehicle_models=len({
            r["car_name"] for r in x
        }),
        ac_kwh=Ein,
        dc_output_kwh=Eout,
        energy_weighted_efficiency=ratio(
            Eout,Ein
        ),
        above_one_blocks=sum(
            r["ratio_above_one"]
            for r in x
        ),
        block_efficiency_distribution=qstats([
            r["efficiency"] for r in x
        ]),
        measured_ac_kw_distribution=qstats([
            r["mean_grid_kw"] for r in x
        ])
    ))

# ==================================================
# 6. REPRODUCIBLE CONFIGURATION
# ==================================================

config=dict(
    epfl_windows_min=[1,5,15],
    epfl_alignment_offsets_min=[-1,0,1],
    dortmund_windows_seconds=[30,60],
    minimum_window_coverage=.9,
    minimum_grid_kw=1.,
    minimum_output_kw=.1,
    stability_absolute_range_kw=.25,
    stability_relative_range=.05,
    minimum_sign_evidence_samples=30,
    minimum_sign_agreement=.99,
    max_gap_multiplier=2.5,
    absolute_max_gap_seconds=3.,
    ratio_above_one_retained=True,
    hardware_parameter_fitting_performed=False
)

(OUT/"analysis_config.json").write_text(
    json.dumps(config,indent=2)
)

summary=dict(
    stage="STAGE_03D",

    created_utc=datetime.now(
        timezone.utc
    ).isoformat(),

    analytical_tests_passed=6,

    epfl=dict(
        sessions=len(groups),
        measurements=sum(
            map(len,groups.values())
        ),
        multiscale_summary=ep_summary,
        time_alignment_summary=lag_summary,
        time_alignment_correction_applied=False
    ),

    dortmund=dict(
        input_candidate_experiments=len(
            candidates
        ),

        unique_active_channel_experiments=sum(
            bool(r["active_channel"])
            for r in channel_audit
        ),

        static_sign_evidence_experiments=sum(
            r["static_sign_evidence"]
            for r in channel_audit
        ),

        verified_output_sign_by_channel=verified_sign,

        conflicting_sign_channels=conflicting_sign_channels,

        window_summary=window_summary,

        experiment_status_counts=dict(Counter(
            r["status"]
            for r in file_reports
        ))
    ),

    converter_component_calibration="NOT_STARTED",
    high_power_extrapolation_performed=False,

    status=(
        "CHARACTERIZATION_COMPLETE"
        if blocks
        else "CHARACTERIZATION_REVIEW_REQUIRED"
    )
)

(OUT/"summary.json").write_text(
    json.dumps(
        summary,
        indent=2,
        allow_nan=False
    )
)

# ==================================================
# 7. COPY-PASTE REPORT
# ==================================================

print()
print("="*90)
print("COPY-PASTE REPORT - STAGE 03D")
print("="*90)

print()
print("EPFL MULTISCALE ENERGY AUDIT:")

for r in ep_summary:

    if r["ccs"]=="ALL":
        print(json.dumps(r))

print()
print("EPFL TIME ALIGNMENT DIAGNOSTIC:")

for r in lag_summary:
    print(json.dumps(r))

print()
print("DORTMUND CHANNEL AND SIGN AUDIT:")

for r in channel_audit:

    print(
        r["car_name"],
        r["meas_type"],
        r["active_channel"],
        "POS:",r["positive_raw_output_rows"],
        "NEG:",r["negative_raw_output_rows"],
        "SOC_DELTA:",r["observed_soc_delta"],
        "STATIC_EVIDENCE:",r["static_sign_evidence"]
    )

print()
print("VERIFIED OUTPUT SIGNS:")
print(json.dumps(verified_sign,indent=2))

print()
print("DORTMUND EFFICIENCY CURVE - 30 SECOND WINDOWS:")

print(
    f"{'AC BIN kW':>12s}"
    f"{'BLOCKS':>9s}"
    f"{'FILES':>8s}"
    f"{'VEHICLES':>10s}"
    f"{'ETA%':>10s}"
    f"{'ETA>1':>8s}"
)

for r in bin_results:

    if r["window_seconds"]!=30:
        continue

    label=(
        f"{r['ac_bin_lower_kw']}-"
        f"{r['ac_bin_upper_kw']}"
    )

    print(
        f"{label:>12s}"
        f"{r['blocks']:9d}"
        f"{r['experiments']:8d}"
        f"{r['vehicle_models']:10d}"
        f"{100*r['energy_weighted_efficiency']:10.3f}"
        f"{r['above_one_blocks']:8d}"
    )

print()
print("WINDOW LENGTH SENSITIVITY:")

for r in window_summary:

    print(json.dumps(r,indent=2))

print()
print("EXPERIMENT REVIEW:")

for r in file_reports:

    if (
        r["status"]!="CHARACTERIZED"
        or r["above_one_blocks"]>0
    ):

        print(json.dumps(r))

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
print("STAGE_03D_STATUS:",summary["status"])
print("="*90)
