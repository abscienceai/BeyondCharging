import csv
import gzip
import json
import math
import statistics
import itertools
import sys
from collections import Counter, defaultdict
from pathlib import Path
from datetime import datetime, timezone

C = Path(sys.argv[1])
D = Path(sys.argv[2])
OUT = Path(sys.argv[3])

TOL = 1e-9
MODELS = {
    "M0_CONSTANT_EFFICIENCY": (1,),
    "M1_AFFINE_LOSS": (0, 1),
    "M2_QUADRATIC_LOSS": (0, 1, 2)
}

def read_csv(path):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))

def write_csv(name, rows):
    fields = list(dict.fromkeys(
        k for r in rows for k in r
    )) if rows else ["status"]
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

def mean(x):
    return statistics.fmean(x)

def qstats(values):
    if not values:
        return None
    x = sorted(values)
    def q(p):
        z = (len(x)-1)*p
        i = int(z)
        j = min(i+1, len(x)-1)
        return x[i]+(x[j]-x[i])*(z-i)
    return dict(
        n=len(x),
        minimum=x[0],
        p05=q(.05),
        median=q(.5),
        p95=q(.95),
        maximum=x[-1]
    )

# ==================================================
# 1. SMALL LINEAR SYSTEM SOLVER
# ==================================================

def solve(A, b):
    n = len(b)
    M = [list(row)+[v] for row,v in zip(A,b)]

    for k in range(n):
        pivot = max(
            range(k,n),
            key=lambda i:abs(M[i][k])
        )

        if abs(M[pivot][k]) < 1e-13:
            return None

        M[k],M[pivot] = M[pivot],M[k]

        div = M[k][k]
        M[k] = [v/div for v in M[k]]

        for i in range(n):
            if i == k:
                continue

            f = M[i][k]
            M[i] = [
                x-f*y
                for x,y in zip(M[i],M[k])
            ]

    return [M[i][-1] for i in range(n)]

# ==================================================
# 2. NONNEGATIVE LEAST-SQUARES CALIBRATION
# ==================================================

def fit_model(rows, powers):
    assert rows

    # Equal total weight per experiment/session.
    counts = Counter(r["group"] for r in rows)

    scale = max(r["pin"] for r in rows)
    assert scale > 0

    x = [r["pin"]/scale for r in rows]
    y = [
        (r["pin"]-r["pout"])/scale
        for r in rows
    ]

    w = [
        1/counts[r["group"]]/len(counts)
        for r in rows
    ]

    # Enumerate every possible active coefficient set.
    # For at most three coefficients this is an exact
    # active-set approach, apart from numerical tolerance.
    best = None

    for k in range(len(powers)+1):
        for subset in itertools.combinations(powers,k):

            coeff = [0.,0.,0.]

            if subset:
                A = [
                    [
                        math.fsum(
                            wi*xi**(i+j)
                            for wi,xi in zip(w,x)
                        )
                        for j in subset
                    ]
                    for i in subset
                ]

                b = [
                    math.fsum(
                        wi*yi*xi**i
                        for wi,xi,yi in zip(w,x,y)
                    )
                    for i in subset
                ]

                s = solve(A,b)

                if s is None or min(s)<-1e-10:
                    continue

                for i,v in zip(subset,s):
                    coeff[i] = max(0.,v)

            obj = math.fsum(
                wi*(
                    yi-sum(
                        coeff[j]*xi**j
                        for j in range(3)
                    )
                )**2
                for wi,xi,yi in zip(w,x,y)
            )

            if best is None or obj < best[0]:
                best = obj,coeff

    assert best is not None

    z = best[1]

    # Return coefficients in physical kW units.
    a = z[0]*scale
    b = z[1]
    c = z[2]/scale

    assert min(a,b,c)>=0

    return dict(
        a=a,b=b,c=c,
        train_min_kw=min(r["pin"] for r in rows),
        train_max_kw=scale,
        training_objective=best[0]
    )

def predict(pin, params):
    assert pin>=0

    if pin==0:
        return 0.

    loss = (
        params["a"]
        +params["b"]*pin
        +params["c"]*pin**2
    )

    result = max(0.,pin-loss)

    assert -TOL<=result<=pin+TOL
    return result

# ==================================================
# 3. ANALYTICAL MODEL TESTS
# ==================================================

synthetic = []

for i in range(1,51):
    p = float(i)

    loss = .2+.04*p+.001*p*p

    synthetic.append(dict(
        group=str(i),
        pin=p,
        pout=p-loss
    ))

test = fit_model(synthetic,(0,1,2))

assert abs(test["a"]-.2)<1e-7
assert abs(test["b"]-.04)<1e-7
assert abs(test["c"]-.001)<1e-7

assert predict(0.,test)==0

for p in range(1,151):
    assert 0<=predict(float(p),test)<=p

print("SYNTHETIC COEFFICIENT RECOVERY: PASS")
print("PHYSICAL PREDICTION BOUNDARIES: PASS")

# ==================================================
# 4. EPFL: COMMON-SUPPORT TIME-SCALE AUDIT
# ==================================================

print("EPFL: checking common time support",flush=True)

ep = read_csv(D/"epfl_multiscale_blocks.csv")

ep_by_window = defaultdict(dict)

for r in ep:
    k = (
        r["ccs"],
        r["session"],
        int(r["start_min"])
    )
    window = int(r["window_min"])

    assert k not in ep_by_window[window]

    ep_by_window[window][k] = r

assert len(ep_by_window[1])==59938
assert len(ep_by_window[5])==11241
assert len(ep_by_window[15])==3106

common_rows = []

for window in (1,5,15):

    selected = []

    for (ccs,sid,start),r15 in ep_by_window[15].items():

        local = [
            ep_by_window[window][
                (ccs,sid,start+i)
            ]
            for i in range(0,15,window)
        ]

        for field in ("ac_kwh","vehicle_kwh"):

            assert abs(
                math.fsum(
                    float(r[field]) for r in local
                )-float(r15[field])
            )<1e-8

        selected.extend(local)

    Ein = math.fsum(float(r["ac_kwh"]) for r in selected)
    Eout = math.fsum(float(r["vehicle_kwh"]) for r in selected)

    bad = sum(
        float(r["vehicle_kwh"]) >
        float(r["ac_kwh"])+TOL
        for r in selected
    )

    common_rows.append(dict(
        window_min=window,
        same_total_observed_minutes=len(selected)*window,
        blocks=len(selected),
        ac_kwh=Ein,
        vehicle_kwh=Eout,
        weighted_ratio=Eout/Ein,
        counter_above_ac_blocks=bad,
        counter_above_ac_percent=100*bad/len(selected)
    ))

assert len({
    r["same_total_observed_minutes"]
    for r in common_rows
})==1

assert max(
    r["weighted_ratio"] for r in common_rows
)-min(
    r["weighted_ratio"] for r in common_rows
)<1e-10

write_csv(
    "epfl_common_support_multiscale.csv",
    common_rows
)

print("EPFL COMMON SUPPORT CHECK: PASS")

# ==================================================
# 5. EPFL CHRONOLOGICAL DATA SPLIT
# ==================================================

print("EPFL: preparing chronological split",flush=True)

session_dates = {}

with gzip.open(
    C/"approved_empirical_profiles.csv.gz",
    "rt",encoding="utf-8",newline=""
) as f:

    for r in csv.DictReader(f):

        k = (r["ccs"],r["metadata_session"])
        day = r["timestamp_local"][:10]

        if k not in session_dates:
            session_dates[k] = [day,day]
        else:
            session_dates[k][0] = min(
                session_dates[k][0],day
            )
            session_dates[k][1] = max(
                session_dates[k][1],day
            )

assert len(session_dates)==1878

dates = sorted({
    v[0] for v in session_dates.values()
})

cutoff = dates[int(.7*len(dates))]

ep_train = []
ep_test = []
crossing = set()
ep_split_manifest = []

for (ccs,sid,start),r in ep_by_window[15].items():

    k = (ccs,sid)
    first,last = session_dates[k]

    Ein = float(r["ac_kwh"])
    Eout = float(r["vehicle_kwh"])

    assert Ein>0 and Eout>=0
    assert Eout<=Ein+TOL

    item = dict(
        id=f"{ccs}:{sid}:{start}",
        group=f"{ccs}:{sid}",
        vehicle="UNKNOWN",
        ccs=ccs,
        day=first,
        pin=Ein/.25,
        pout=Eout/.25,
        hours=.25
    )

    if last<cutoff:
        ep_train.append(item)
        split="TRAIN"

    elif first>=cutoff:
        ep_test.append(item)
        split="TEST"

    else:
        crossing.add(k)
        split="EXCLUDED_BOUNDARY_CROSSING"

    ep_split_manifest.append(dict(
        **item,split=split
    ))

assert ep_train and ep_test

assert not (
    {r["group"] for r in ep_train}
    &{r["group"] for r in ep_test}
)

assert max(
    r["day"] for r in ep_train
)<min(
    r["day"] for r in ep_test
)

write_csv(
    "epfl_chronological_split.csv",
    ep_split_manifest
)

# ==================================================
# 6. DORTMUND VEHICLE-GROUPED DATA
# ==================================================

print("DORTMUND: loading stable windows",flush=True)

d_raw = read_csv(
    D/"dortmund_stable_windows.csv"
)

d_data = defaultdict(list)

for r in d_raw:

    window = int(r["window_seconds"])

    hours = float(r["observed_seconds"])/3600

    Ein = float(r["ac_kwh"])
    Eout = float(r["dc_output_kwh"])

    assert hours>0
    assert Ein>0 and 0<=Eout<=Ein+TOL

    d_data[window].append(dict(
        id=(
            r["member"]+":"
            +str(window)+":"
            +r["block_index"]
        ),
        group=r["member"],
        vehicle=r["car_name"],
        ccs="",
        day="",
        pin=Ein/hours,
        pout=Eout/hours,
        hours=hours
    ))

assert len(d_data[30])==5504
assert len(d_data[60])==2510

vehicles = sorted({
    r["vehicle"] for r in d_data[30]
})

assert len(vehicles)==8

for window in (30,60):

    assert len({
        r["id"] for r in d_data[window]
    })==len(d_data[window])

# ==================================================
# 7. MODEL VALIDATION
# ==================================================

coefficients = []
predictions = []
fold_reports = []
split_reports = []

def evaluate_fold(dataset,fold,train,test):

    assert train and test

    train_groups = {r["group"] for r in train}
    test_groups = {r["group"] for r in test}

    assert not train_groups & test_groups

    lo = min(r["pin"] for r in train)
    hi = max(r["pin"] for r in train)

    supported = [
        r for r in test
        if lo-TOL<=r["pin"]<=hi+TOL
    ]

    unsupported = [
        r for r in test
        if not lo-TOL<=r["pin"]<=hi+TOL
    ]

    split_reports.append(dict(
        dataset=dataset,
        fold=fold,
        train_blocks=len(train),
        test_blocks=len(test),
        train_groups=len(train_groups),
        test_groups=len(test_groups),
        supported_test_blocks=len(supported),
        unsupported_test_blocks=len(unsupported),
        train_min_kw=lo,
        train_max_kw=hi,
        group_overlap=0
    ))

    for name,powers in MODELS.items():

        params = fit_model(train,powers)

        coefficients.append(dict(
            dataset=dataset,
            fold=fold,
            model=name,
            **params
        ))

        local = []

        for r in test:

            inside = (
                lo-TOL<=r["pin"]<=hi+TOL
            )

            # No prediction outside training power range.
            pred = predict(
                r["pin"],params
            ) if inside else None

            record = dict(
                dataset=dataset,
                fold=fold,
                model=name,
                sample_id=r["id"],
                group=r["group"],
                vehicle=r["vehicle"],
                input_kw=r["pin"],
                actual_output_kw=r["pout"],
                predicted_output_kw=pred,
                observed_hours=r["hours"],
                inside_training_power_support=inside,
                error_kw=(
                    pred-r["pout"]
                    if pred is not None else None
                ),
                error_kwh=(
                    (pred-r["pout"])*r["hours"]
                    if pred is not None else None
                )
            )

            predictions.append(record)

            if inside:
                local.append(record)

        fold_reports.append(dict(
            dataset=dataset,
            fold=fold,
            model=name,
            total_test_blocks=len(test),
            supported_test_blocks=len(local),
            support_percent=100*len(local)/len(test),
            **metrics(local)
        ))

def metrics(rows):

    if not rows:
        return dict(
            mae_kw=None,
            rmse_kw=None,
            mean_bias_kw=None,
            mae_kwh=None,
            group_balanced_mae_kw=None,
            group_balanced_mae_kwh=None,
            relative_absolute_energy_error_percent=None
        )

    by_group=defaultdict(list)

    for r in rows:
        by_group[r["group"]].append(r)

    actual_energy = math.fsum(
        r["actual_output_kw"]*r["observed_hours"]
        for r in rows
    )

    return dict(
        mae_kw=mean([
            abs(r["error_kw"]) for r in rows
        ]),

        rmse_kw=math.sqrt(mean([
            r["error_kw"]**2 for r in rows
        ])),

        mean_bias_kw=mean([
            r["error_kw"] for r in rows
        ]),

        mae_kwh=mean([
            abs(r["error_kwh"]) for r in rows
        ]),

        group_balanced_mae_kw=mean([
            mean([
                abs(r["error_kw"]) for r in x
            ])
            for x in by_group.values()
        ]),

        group_balanced_mae_kwh=mean([
            mean([
                abs(r["error_kwh"]) for r in x
            ])
            for x in by_group.values()
        ]),

        relative_absolute_energy_error_percent=(
            100*math.fsum(
                abs(r["error_kwh"]) for r in rows
            )/actual_energy
            if actual_energy>0 else None
        )
    )

print("FITTING EPFL MODELS",flush=True)

evaluate_fold(
    "EPFL_15MIN",
    "CHRONOLOGICAL_HOLDOUT",
    ep_train,ep_test
)

for window in (30,60):

    data = d_data[window]

    for vehicle in vehicles:

        train = [
            r for r in data
            if r["vehicle"]!=vehicle
        ]

        test = [
            r for r in data
            if r["vehicle"]==vehicle
        ]

        if not test:
            continue

        assert not any(
            r["vehicle"]==vehicle
            for r in train
        )

        print(
            f"DORTMUND {window}s HOLDOUT:",
            vehicle,
            flush=True
        )

        evaluate_fold(
            f"DORTMUND_{window}S",
            vehicle,
            train,test
        )

write_csv("model_coefficients.csv",coefficients)
write_csv("test_predictions.csv",predictions)
write_csv("fold_metrics.csv",fold_reports)
write_csv("split_audit.csv",split_reports)

# ==================================================
# 8. AGGREGATE HELD-OUT PERFORMANCE
# ==================================================

aggregate = []

for dataset in (
    "EPFL_15MIN",
    "DORTMUND_30S",
    "DORTMUND_60S"
):

    model_support = []

    for model in MODELS:

        rows = [
            r for r in predictions
            if r["dataset"]==dataset
            and r["model"]==model
        ]

        supported = [
            r for r in rows
            if r["inside_training_power_support"]
        ]

        model_support.append({
            r["sample_id"] for r in supported
        })

        assert len({
            r["sample_id"] for r in rows
        })==len(rows)

        aggregate.append(dict(
            dataset=dataset,
            model=model,
            test_blocks=len(rows),
            supported_test_blocks=len(supported),
            unsupported_test_blocks=len(rows)-len(supported),
            support_percent=100*len(supported)/len(rows),
            **metrics(supported)
        ))

    assert all(
        x==model_support[0]
        for x in model_support
    )

write_csv(
    "aggregate_heldout_metrics.csv",
    aggregate
)

# ==================================================
# 9. EPFL 15-MINUTE SUFFICIENCY CHECK
# ==================================================

# This is conditional on observed AC input.
# It is not a prospective charging forecast.

threshold_rows = []

for model in MODELS:

    rows = [
        r for r in predictions
        if r["dataset"]=="EPFL_15MIN"
        and r["model"]==model
        and r["inside_training_power_support"]
    ]

    for threshold in (10,15,20,25,30):

        tp=tn=fp=fn=0

        for r in rows:

            actual = (
                r["actual_output_kw"]
                *r["observed_hours"]
                >=threshold
            )

            predicted = (
                r["predicted_output_kw"]
                *r["observed_hours"]
                >=threshold
            )

            tp+=int(actual and predicted)
            tn+=int(not actual and not predicted)
            fp+=int(not actual and predicted)
            fn+=int(actual and not predicted)

        assert tp+tn+fp+fn==len(rows)

        threshold_rows.append(dict(
            model=model,
            threshold_kwh=threshold,
            test_blocks=len(rows),
            true_positive=tp,
            true_negative=tn,
            false_positive=fp,
            false_negative=fn,
            accuracy_percent=(
                100*(tp+tn)/len(rows)
                if rows else None
            ),
            false_sufficiency_percent=(
                100*fp/(fp+tn)
                if fp+tn else None
            )
        ))

write_csv(
    "epfl_conditional_sufficiency_metrics.csv",
    threshold_rows
)

# ==================================================
# 10. FINAL QUALITY CHECKS AND REPORT
# ==================================================

assert all(
    r["group_overlap"]==0
    for r in split_reports
)

assert all(
    min(r["a"],r["b"],r["c"])>=0
    for r in coefficients
)

assert all(
    r["predicted_output_kw"] is None
    or 0<=r["predicted_output_kw"]
       <=r["input_kw"]+TOL
    for r in predictions
)

assert all(
    r["inside_training_power_support"]
    or r["predicted_output_kw"] is None
    for r in predictions
)

summary=dict(
    stage="STAGE_03E",
    created_utc=datetime.now(timezone.utc).isoformat(),

    synthetic_coefficient_recovery="PASS",
    physical_prediction_boundaries="PASS",
    common_support_energy_conservation="PASS",
    train_test_group_overlap=0,
    cross_model_test_support="IDENTICAL",

    epfl=dict(
        chronological_cutoff=cutoff,
        training_blocks=len(ep_train),
        test_blocks=len(ep_test),
        training_sessions=len({
            r["group"] for r in ep_train
        }),
        test_sessions=len({
            r["group"] for r in ep_test
        }),
        boundary_crossing_sessions_excluded=len(crossing),
        common_support_multiscale=common_rows
    ),

    dortmund=dict(
        vehicle_models=vehicles,
        blocks_30s=len(d_data[30]),
        blocks_60s=len(d_data[60]),
        folds_30s=sum(
            r["dataset"]=="DORTMUND_30S"
            for r in split_reports
        ),
        folds_60s=sum(
            r["dataset"]=="DORTMUND_60S"
            for r in split_reports
        )
    ),

    fitted_models=len(coefficients),
    heldout_predictions=len(predictions),
    aggregate_metrics=aggregate,

    model_scope="system_level_ac_to_dc",
    observed_ac_input_required=True,
    external_hardware_validation=False,
    component_level_calibration=False,
    out_of_support_predictions=0,
    high_power_extrapolation=False,
    final_model_selected=False,
    status="CALIBRATION_AND_HELDOUT_EVALUATION_COMPLETE"
)

write_json("summary.json",summary)

print()
print("="*90)
print("COPY-PASTE REPORT - STAGE 03E")
print("="*90)

print()
print("EPFL COMMON-SUPPORT MULTISCALE AUDIT:")

for r in common_rows:
    print(json.dumps(r))

print()
print("TRAIN-TEST SPLIT AUDIT:")

for r in split_reports:
    print(json.dumps(r))

print()
print("EPFL MODEL COEFFICIENTS:")

for r in coefficients:

    if r["dataset"]=="EPFL_15MIN":
        print(json.dumps(r))

print()
print("AGGREGATE HELD-OUT MODEL PERFORMANCE:")

print(
    f"{'DATASET':19s}"
    f"{'MODEL':26s}"
    f"{'N':>7s}"
    f"{'SUPPORT%':>10s}"
    f"{'MAE_kW':>11s}"
    f"{'GROUP_MAE':>11s}"
    f"{'MAE_kWh':>11s}"
)

for r in aggregate:

    print(
        f"{r['dataset']:19s}"
        f"{r['model']:26s}"
        f"{r['supported_test_blocks']:7d}"
        f"{r['support_percent']:10.3f}"
        f"{r['mae_kw']:11.6f}"
        f"{r['group_balanced_mae_kw']:11.6f}"
        f"{r['mae_kwh']:11.6f}"
    )

print()
print("DORTMUND VEHICLE HOLDOUT RESULTS:")

for r in fold_reports:

    if r["dataset"]=="DORTMUND_30S":
        print(json.dumps(r))

print()
print("EPFL 20 kWh CONDITIONAL SUFFICIENCY:")

for r in threshold_rows:

    if r["threshold_kwh"]==20:
        print(json.dumps(r))

print()
print("FINAL SUMMARY:")
print(json.dumps(summary,indent=2))

print()
print("OUTPUT FILES:")

for p in sorted(OUT.iterdir()):
    print(p.name,p.stat().st_size,"bytes")

print()
print("STAGE_03E_STATUS:",summary["status"])
print("="*90)
