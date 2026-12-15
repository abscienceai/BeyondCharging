import csv
import gzip
import json
import math
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from datetime import datetime, timezone

ROOT = Path.cwd()
PREV = Path(sys.argv[1])
OUT = Path(sys.argv[2])

OUT.mkdir(parents=True, exist_ok=True)

TIME_TOL_SECONDS = 0
ENERGY_TOL_WH = 1.0
POWER_TOL_W = 1.0

def num(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except (ValueError, TypeError):
        return None

def close(a, b, tol):
    return (
        a is not None
        and b is not None
        and abs(a-b) <= tol
    )

def read_csv(path, delimiter=","):
    with path.open(
        encoding="utf-8-sig", newline=""
    ) as f:
        return list(
            csv.DictReader(
                f, delimiter=delimiter
            )
        )

def write_csv(name, rows, fields=None):
    if fields is None:
        fields = list(rows[0]) if rows else ["status"]

    with (OUT/name).open(
        "w", newline="", encoding="utf-8"
    ) as f:
        w = csv.DictWriter(
            f, fieldnames=fields
        )
        w.writeheader()
        w.writerows(rows)

def write_json(name, obj):
    (OUT/name).write_text(
        json.dumps(
            obj,
            indent=2,
            ensure_ascii=False,
            allow_nan=False
        ),
        encoding="utf-8"
    )

def key(r):
    return (r["ccs"], r["session"])

def qstats(values):
    if not values:
        return {}

    x = sorted(values)

    def q(p):
        z = (len(x)-1)*p
        i = int(z)
        j = min(i+1, len(x)-1)
        return x[i]+(x[j]-x[i])*(z-i)

    return dict(
        count=len(x),
        minimum=x[0],
        p05=q(.05),
        p25=q(.25),
        median=q(.5),
        p75=q(.75),
        p95=q(.95),
        maximum=x[-1]
    )

print("LOADING EPFL SESSION METADATA", flush=True)

meta = read_csv(
    PREV/"epfl_session_metadata.csv"
)

quality = read_csv(
    PREV/"epfl_session_quality.csv"
)

metadata = {key(m): m for m in meta}

assert len(metadata) == len(meta)
assert len(meta) == 1878

groups = defaultdict(list)

with gzip.open(
    PREV/"epfl_session_measurements.csv.gz",
    "rt",
    encoding="utf-8",
    newline=""
) as f:

    for r in csv.DictReader(f):
        groups[key(r)].append(r)

assert len(groups) == 1878
assert sum(map(len,groups.values())) == 61816

print("BUILDING INDEPENDENT IDENTITY INDICES", flush=True)

by_sid = defaultdict(list)
by_time = defaultdict(list)
by_ccs_time = defaultdict(list)
by_arrival = defaultdict(list)

for m in meta:

    a = num(m["arrival_seconds"])
    d = num(m["departure_seconds"])

    by_sid[m["session"]].append(m)
    by_time[(a,d)].append(m)
    by_ccs_time[(m["ccs"],a,d)].append(m)
    by_arrival[a].append(m)

def fingerprint(rows):

    rows = sorted(
        rows,
        key=lambda r: (
            num(r["excel_seconds"])
            if num(r["excel_seconds"]) is not None
            else float("inf")
        )
    )

    t = [
        num(r["excel_seconds"])
        for r in rows
    ]

    p = [
        num(r["p_ac_w"])
        for r in rows
    ]

    e = [
        num(r["cumulative_energy_wh"])
        for r in rows
    ]

    valid_t = all(v is not None for v in t)

    regular = bool(
        valid_t
        and len(t) >= 2
        and all(
            b-a == 60
            for a,b in zip(t,t[1:])
        )
    )

    valid_p = all(
        v is not None and v >= 0
        for v in p
    )

    valid_e = all(
        v is not None and v >= 0
        for v in e
    )

    monotonic_e = bool(
        valid_e
        and all(
            b >= a
            for a,b in zip(e,e[1:])
        )
    )

    return dict(
        first=t[0] if valid_t else None,
        last=t[-1] if valid_t else None,
        pmax=max(p) if valid_p else None,
        first_energy=e[0] if valid_e else None,
        last_energy=e[-1] if valid_e else None,
        n=len(rows),
        regular=regular,
        valid_p=valid_p,
        valid_e=valid_e,
        monotonic_e=monotonic_e
    )

def evidence(f,m):

    return dict(
        arrival_match=close(
            f["first"],
            num(m["arrival_seconds"]),
            TIME_TOL_SECONDS
        ),

        departure_match=close(
            f["last"],
            num(m["departure_seconds"]),
            TIME_TOL_SECONDS
        ),

        energy_match=close(
            f["last_energy"],
            num(m["reported_energy_wh"]),
            ENERGY_TOL_WH
        ),

        pmax_match=close(
            f["pmax"],
            num(m["reported_pmax_w"]),
            POWER_TOL_W
        ),

        sample_count_match=close(
            f["n"],
            num(m["stay_min"]),
            0
        )
    )

profiles = {}
audit = []
candidates = []
proposals = []

print("RECONCILING EPFL SESSION IDENTITIES", flush=True)

for k, rows in sorted(groups.items()):

    ccs, sid = k
    f = fingerprint(rows)
    profiles[k] = f

    exact = metadata.get(k)

    same_id = by_sid.get(sid, [])

    same_time = by_time.get(
        (f["first"],f["last"]), []
    )

    same_ccs_time = by_ccs_time.get(
        (ccs,f["first"],f["last"]), []
    )

    possible = {}

    for m in (
        ([exact] if exact is not None else [])
        + same_id
        + same_time
    ):
        possible[key(m)] = m

    strong = []

    for mk,m in possible.items():

        ev = evidence(f,m)

        full_match = all(ev.values())

        candidates.append(dict(
            measured_ccs=ccs,
            measured_session=sid,
            metadata_ccs=m["ccs"],
            metadata_session=m["session"],
            metadata_source_row=m["source_row"],
            same_connector=(ccs == m["ccs"]),
            same_session_id=(sid == m["session"]),
            **ev,
            full_fingerprint_match=full_match
        ))

        if full_match:
            strong.append(m)

    strong_same_ccs = [
        m for m in strong
        if m["ccs"] == ccs
    ]

    selected = None
    status = "UNRESOLVED"

    if not (
        f["regular"]
        and f["valid_p"]
        and f["valid_e"]
        and f["monotonic_e"]
    ):
        status = "PROFILE_QUALITY_FAILURE"

    elif (
        exact is not None
        and all(evidence(f,exact).values())
        and not exact["flags"]
    ):
        selected = exact
        status = "EXACT_KEY_VERIFIED"

    elif (
        len(strong_same_ccs) == 1
        and not strong_same_ccs[0]["flags"]
    ):
        selected = strong_same_ccs[0]
        status = "SAME_CONNECTOR_FINGERPRINT_CANDIDATE"

    elif len(strong) == 1:
        status = "CROSS_CONNECTOR_REVIEW_REQUIRED"

    elif len(strong) > 1:
        status = "AMBIGUOUS_FINGERPRINT"

    elif exact is not None:
        status = "EXACT_KEY_FINGERPRINT_CONFLICT"

    if selected is not None:
        proposals.append((k,key(selected),status))

    audit.append(dict(
        measured_ccs=ccs,
        measured_session=sid,
        measurement_rows=f["n"],
        exact_key_exists=exact is not None,
        same_session_id_candidates=len(same_id),
        same_start_end_candidates=len(same_time),
        same_connector_start_end_candidates=len(same_ccs_time),
        full_fingerprint_candidates=len(strong),
        full_same_connector_candidates=len(strong_same_ccs),
        first_timestamp=f["first"],
        last_timestamp=f["last"],
        measured_pmax_w=f["pmax"],
        measured_last_energy_wh=f["last_energy"],
        selected_metadata_ccs=(
            selected["ccs"]
            if selected else ""
        ),
        selected_metadata_session=(
            selected["session"]
            if selected else ""
        ),
        status=status
    ))

# Global one-to-one check.
# No metadata record can be assigned to two profiles.

assignment_counts = Counter(
    mk for k,mk,status in proposals
)

proposal_map = {
    k:(mk,status)
    for k,mk,status in proposals
}

approved = []
collisions = []

for r in audit:

    k = (
        r["measured_ccs"],
        r["measured_session"]
    )

    if k not in proposal_map:
        continue

    mk,status = proposal_map[k]

    if assignment_counts[mk] != 1:

        r["status"] = "GLOBAL_ASSIGNMENT_COLLISION"
        collisions.append(r)
        continue

    if status != "EXACT_KEY_VERIFIED":
        # Recovered identifiers remain review candidates.
        # No automatic rewriting of source identity.
        continue

    approved.append(dict(
        measured_ccs=k[0],
        measured_session=k[1],
        metadata_ccs=mk[0],
        metadata_session=mk[1],
        identity_status=status
    ))

assert len({
    (r["metadata_ccs"],r["metadata_session"])
    for r in approved
}) == len(approved)

write_csv("epfl_identity_audit.csv",audit)

write_csv(
    "epfl_identity_candidates.csv",
    candidates
)

write_csv(
    "epfl_approved_exact_mapping.csv",
    approved
)

review = [
    r for r in audit
    if r["status"] != "EXACT_KEY_VERIFIED"
]

write_csv(
    "epfl_identity_review_required.csv",
    review,
    fields=list(audit[0])
)

# Independent diagnostic counts.

epfl_status = Counter(
    r["status"] for r in audit
)

epfl_by_connector = defaultdict(Counter)

for r in audit:

    epfl_by_connector[
        r["measured_ccs"]
    ][r["status"]] += 1

# ==================================================
# ENERGY COUNTER AND AC POWER DIAGNOSTIC
# ==================================================

print("AUDITING ENERGY MEASUREMENT BOUNDARIES", flush=True)

energy_audit = []

for k,rows in sorted(groups.items()):

    f = profiles[k]

    if not (
        f["regular"]
        and f["valid_p"]
        and f["valid_e"]
        and f["monotonic_e"]
    ):
        continue

    rows = sorted(
        rows,
        key=lambda r: num(r["excel_seconds"])
    )

    p = [
        num(r["p_ac_w"])/1000
        for r in rows
    ]

    e = [
        num(r["cumulative_energy_wh"])/1000
        for r in rows
    ]

    # Three quadrature assumptions.
    # All refer to the same observed time interval.

    left = sum(p[:-1])/60
    right = sum(p[1:])/60
    trap = (left+right)/2

    counter_delta = e[-1]-e[0]

    energy_audit.append(dict(
        ccs=k[0],
        session=k[1],
        samples=len(rows),
        observed_span_min=len(rows)-1,
        ac_left_kwh=left,
        ac_right_kwh=right,
        ac_trapezoid_kwh=trap,
        counter_initial_kwh=e[0],
        counter_final_kwh=e[-1],
        counter_delta_kwh=counter_delta,
        counter_to_ac_ratio=(
            counter_delta/trap
            if trap > 0 else None
        ),
        nameplate_exceedance_rows=sum(
            x > 172.5 for x in p
        )
    ))

write_csv(
    "epfl_energy_boundary_diagnostic.csv",
    energy_audit
)

ratios = [
    r["counter_to_ac_ratio"]
    for r in energy_audit
    if r["counter_to_ac_ratio"] is not None
]

# Examine potential power sharing:
# both connectors at the same recorded timestamp.

at_time = defaultdict(dict)
timestamp_conflicts = set()

for k,rows in groups.items():

    for r in rows:

        t = num(r["excel_seconds"])
        p = num(r["p_ac_w"])

        if t is None or p is None:
            continue

        if k[0] in at_time[t]:
            timestamp_conflicts.add(t)

        at_time[t][k[0]] = p/1000

simultaneous = []

for t,powers in at_time.items():

    if t in timestamp_conflicts:
        continue

    if (
        powers.get("CCS1",0) > 0
        and powers.get("CCS2",0) > 0
    ):
        simultaneous.append(
            powers["CCS1"]+powers["CCS2"]
        )

# ==================================================
# DORTMUND FILENAME RECONCILIATION
# ==================================================

print("RECONCILING DORTMUND FILENAMES", flush=True)

dmeta = read_csv(
    ROOT/"stage03a/raw/dortmund/measurements.csv",
    delimiter=";"
)

dq = read_csv(
    PREV/"dortmund_file_quality.csv"
)

def normalized(s):
    return re.sub(
        r"[^a-z0-9]", "", s.lower()
    )

def filename_base(member):

    s = Path(member).stem

    if s.endswith("_e"):
        s = s[:-2]

    return s

def timestamp_tokens(s):
    return re.findall(
        r"(?<!\d)20\d{10}(?!\d)",s
    )

dm_by_normalized = defaultdict(list)
dm_by_timestamp = defaultdict(list)

for m in dmeta:

    dm_by_normalized[
        normalized(m["meas_name"])
    ].append(m)

    for t in timestamp_tokens(m["meas_name"]):

        dm_by_timestamp[t].append(m)

previously_matched = {
    r["meas_name"]
    for r in dq
    if r["metadata_status"] == "UNIQUE_MATCH"
}

dortmund_review = []

for r in dq:

    if r["metadata_status"] == "UNIQUE_MATCH":
        continue

    stem = filename_base(r["member"])

    normalized_matches = dm_by_normalized.get(
        normalized(stem), []
    )

    time_matches = {}

    for t in timestamp_tokens(stem):

        for m in dm_by_timestamp.get(t, []):

            time_matches[m["meas_name"]] = m

    dortmund_review.append(dict(
        member=r["member"],
        file_stem=stem,
        normalized_name_match_count=len(
            normalized_matches
        ),
        normalized_name_candidates=";".join(
            m["meas_name"]
            for m in normalized_matches
        ),
        timestamp_match_count=len(time_matches),
        timestamp_candidates=";".join(
            sorted(time_matches)
        ),
        normalized_candidates_already_matched=";".join(
            m["meas_name"]
            for m in normalized_matches
            if m["meas_name"] in previously_matched
        ),
        status="REVIEW_ONLY"
    ))

write_csv(
    "dortmund_filename_reconciliation.csv",
    dortmund_review
)

# Do not promote any unmatched file automatically.

strict_dc = [
    r for r in dq
    if r["strict_dc_schema_candidate"] == "True"
]

charging_candidates = [
    r for r in strict_dc
    if r["meas_type"] in (
        "charging",
        "ts_unidir_arbitrary_1"
    )
]

write_csv(
    "dortmund_unidirectional_dc_candidates.csv",
    charging_candidates,
    fields=list(dq[0])
)

# ==================================================
# FINAL SUMMARY
# ==================================================

summary = dict(
    stage="STAGE_03B2",
    created_utc=datetime.now(timezone.utc).isoformat(),

    epfl=dict(
        metadata_rows=len(meta),
        measurement_profiles=len(groups),

        metadata_by_connector=dict(Counter(
            m["ccs"] for m in meta
        )),

        measurement_profiles_by_connector=dict(
            Counter(k[0] for k in groups)
        ),

        documented_measurements=64277,
        observed_session_tagged_rows=61816,
        documented_minus_observed_rows=64277-61816,

        metadata_session_ids_shared_between_connectors=sum(
            len({m["ccs"] for m in v}) > 1
            for v in by_sid.values()
        ),

        identity_status_counts=dict(epfl_status),

        identity_status_by_connector={
            k:dict(v)
            for k,v in epfl_by_connector.items()
        },

        approved_exact_matches=len(approved),

        same_connector_recovery_candidates=epfl_status.get(
            "SAME_CONNECTOR_FINGERPRINT_CANDIDATE",0
        ),

        cross_connector_candidates=epfl_status.get(
            "CROSS_CONNECTOR_REVIEW_REQUIRED",0
        ),

        assignment_collisions=len(collisions),

        energy_diagnostic_profiles=len(energy_audit),

        counter_to_ac_ratio_distribution=qstats(ratios),

        counter_to_ac_ratio_above_one=sum(
            v > 1 for v in ratios
        ),

        simultaneous_positive_power_timestamps=len(
            simultaneous
        ),

        simultaneous_combined_ac_kw=qstats(simultaneous),

        combined_ac_above_172_5_kw=sum(
            p > 172.5 for p in simultaneous
        ),

        identity_recovery_automatically_applied=False
    ),

    dortmund=dict(
        metadata_rows=len(dmeta),
        archive_files=len(dq),
        existing_unique_matches=len(previously_matched),
        filename_review_count=len(dortmund_review),

        unique_normalized_name_candidates=sum(
            r["normalized_name_match_count"]==1
            for r in dortmund_review
        ),

        unique_timestamp_candidates=sum(
            r["timestamp_match_count"]==1
            for r in dortmund_review
        ),

        strict_dc_schema_candidates=len(strict_dc),

        unidirectional_dc_schema_candidates=len(
            charging_candidates
        ),

        unidirectional_dc_by_vehicle=dict(Counter(
            r["car_name"]
            for r in charging_candidates
        ))
    ),

    energy_counter_boundary_status="NOT_VERIFIED",
    converter_calibration_status="NOT_STARTED",
    status="IDENTITY_DIAGNOSTICS_COMPLETE"
)

write_json("summary.json",summary)

print()
print("="*80)
print("COPY-PASTE REPORT - STAGE 03B2")
print("="*80)

print(json.dumps(summary,indent=2))

print()
print("EPFL IDENTITY REVIEW EXAMPLES:")

for status in sorted(epfl_status):

    print()
    print("STATUS:",status)

    examples = [
        r for r in audit
        if r["status"]==status
    ]

    for r in examples[:3]:
        print(json.dumps(r))

print()
print("EPFL CCS2 FINGERPRINT EXAMPLES:")

ccs2 = [
    r for r in candidates
    if r["measured_ccs"]=="CCS2"
    and r["full_fingerprint_match"]
]

for r in ccs2[:10]:
    print(json.dumps(r))

print()
print("DORTMUND UNMATCHED FILE REVIEW:")

for r in dortmund_review:
    print(json.dumps(r))

print()
print("OUTPUT FILES:")

for p in sorted(OUT.iterdir()):

    print(
        p.name,
        p.stat().st_size,
        "bytes"
    )

print()
print("STAGE_03B2_STATUS:",summary["status"])
print("="*80)
