import csv
import gzip
import io
import itertools
import json
import math
import re
import statistics
import sys
import zipfile
import xml.etree.ElementTree as ET

from collections import Counter, defaultdict
from pathlib import Path
from datetime import datetime, timedelta, timezone

ROOT = Path.cwd()
RAW = ROOT / "stage03a/raw"
OUT = Path(sys.argv[1]).resolve()
OUT.mkdir(parents=True, exist_ok=True)

NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"

def number(value):
    try:
        x = float(str(value).strip())
        return x if math.isfinite(x) else None
    except (ValueError, TypeError):
        return None

def session_id(value):
    x = number(value)
    if x is None or x != int(x):
        return None
    return str(int(x))

def excel_seconds(value):
    x = number(value)
    if x is None or not 44000 <= x <= 46000:
        return None
    return round(x * 86400)

def excel_iso(seconds):
    if seconds is None:
        return ""
    return (
        datetime(1899, 12, 30)
        + timedelta(seconds=seconds)
    ).isoformat()

def write_csv(name, rows, fields=None):
    if fields is None:
        fields = list(rows[0]) if rows else ["status"]

    with (OUT / name).open(
        "w", newline="", encoding="utf-8"
    ) as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)

def write_json(name, value):
    (OUT / name).write_text(
        json.dumps(
            value,
            indent=2,
            ensure_ascii=False,
            allow_nan=False
        ),
        encoding="utf-8"
    )

def csv_metadata(path):
    with path.open(
        encoding="utf-8-sig", newline=""
    ) as f:
        return list(csv.DictReader(f, delimiter=";"))

def quantiles(values):
    if not values:
        return {}

    x = sorted(values)

    def q(p):
        pos = (len(x) - 1) * p
        lo = int(pos)
        hi = min(lo + 1, len(x) - 1)
        return x[lo] + (x[hi] - x[lo]) * (pos - lo)

    return {
        "count": len(x),
        "min": x[0],
        "p05": q(.05),
        "p25": q(.25),
        "median": q(.50),
        "p75": q(.75),
        "p95": q(.95),
        "max": x[-1]
    }

# Excel parser preserving actual cell coordinates.
# Missing cells are NOT shifted into adjacent columns.
def xlsx_records(path):

    with zipfile.ZipFile(path) as z:

        shared = []

        if "xl/sharedStrings.xml" in z.namelist():

            tree = ET.fromstring(
                z.read("xl/sharedStrings.xml")
            )

            for si in tree.findall(NS + "si"):

                shared.append(
                    "".join(
                        t.text or ""
                        for t in si.iter(NS + "t")
                    )
                )

        names = sorted(
            x for x in z.namelist()
            if re.fullmatch(
                r"xl/worksheets/sheet[0-9]+\.xml", x
            )
        )

        for sheet in names:

            headers = None
            parent = None

            with z.open(sheet) as f:

                for event, elem in ET.iterparse(
                    f, events=("start", "end")
                ):

                    if event == "start":
                        if elem.tag == NS + "sheetData":
                            parent = elem
                        continue

                    if elem.tag != NS + "row":
                        continue

                    rownum = int(elem.get("r", "0"))
                    cells = {}

                    for cell in elem.findall(NS + "c"):

                        ref = cell.get("r", "")

                        m = re.match(r"([A-Z]+)", ref)
                        if not m:
                            continue

                        col = m.group(1)
                        kind = cell.get("t", "")
                        val = cell.findtext(NS + "v", "")

                        if kind == "s" and val:
                            val = shared[int(val)]

                        elif kind == "inlineStr":
                            val = "".join(
                                t.text or ""
                                for t in cell.iter(NS + "t")
                            )

                        cells[col] = val.strip()

                    if headers is None:

                        headers = {
                            col: val
                            for col, val in cells.items()
                            if val
                        }

                        assert headers, (
                            path.name, sheet,
                            "No header"
                        )

                        assert len(set(headers.values())) == len(headers), (
                            path.name, sheet,
                            "Duplicate headers"
                        )

                    else:

                        record = {
                            name: cells.get(col, "")
                            for col, name in headers.items()
                        }

                        yield sheet, rownum, record

                    elem.clear()

                    if parent is not None:
                        parent.remove(elem)


# ==================================================
# EPFL SESSION METADATA
# ==================================================

print("EPFL: reading session metadata", flush=True)

ep = RAW / "epfl"

meta = {}
meta_duplicates = Counter()
meta_issues = Counter()
meta_rows = []

for sheet, rownum, r in xlsx_records(
    ep / "Session_data.xlsx"
):

    ccs = r.get("CCS", "")
    sid = session_id(r.get("Session"))

    if sid is None or ccs not in {"CCS1", "CCS2"}:
        meta_issues["invalid_session_key"] += 1
        continue

    key = (ccs, sid)

    arrival = excel_seconds(r.get("Arrival"))
    departure = excel_seconds(r.get("Departure"))

    flags = []

    if arrival is None or departure is None:
        flags.append("invalid_timestamp")

    elif departure <= arrival:
        flags.append("nonpositive_duration")

    stay = number(r.get("Stay (min)"))
    energy = number(r.get("Energy (Wh)"))
    soc_a = number(r.get("SOC arrival"))
    soc_d = number(r.get("SOC departure"))

    if stay is None or stay <= 0:
        flags.append("invalid_stay")

    if energy is None or energy < 0:
        flags.append("invalid_energy")

    for label, val in [
        ("arrival", soc_a),
        ("departure", soc_d)
    ]:
        if val is None or not 0 <= val <= 100:
            flags.append("invalid_soc_" + label)

    item = dict(
        ccs=ccs,
        session=sid,
        source_row=rownum,
        arrival_seconds=arrival,
        departure_seconds=departure,
        arrival_local=excel_iso(arrival),
        departure_local=excel_iso(departure),
        stay_min=stay,
        reported_energy_wh=energy,
        reported_pmax_w=number(r.get("Pmax (W)")),
        controlled=number(
            r.get("Controlled session (0=False, 1=True)")
        ),
        soc_arrival=soc_a,
        soc_departure=soc_d,
        estimated_capacity_wh=number(
            r.get("Energy capacity (Wh)")
        ),
        flags=";".join(flags)
    )

    meta_rows.append(item)

    if key in meta:
        meta_duplicates[key] += 1
    else:
        meta[key] = item

    meta_issues.update(flags)

write_csv("epfl_session_metadata.csv", meta_rows)

# ==================================================
# EPFL MEASUREMENT AUDIT
# ==================================================

print("EPFL: scanning both measurement sheets", flush=True)

measurement_counts = Counter()
field_issues = Counter()
groups = defaultdict(list)
unmatched = Counter()
sheet_counts = Counter()

numeric_fields = {
    "p_ac_w": "P (W)",
    "p_set_w": "Pset (W)",
    "p_requested_w": "Preq (W)",
    "cumulative_energy_wh": "Energy (Wh)",
    "soc_percent": "SOC (%)",
    "total_capacity_raw": "TotalCapacity",
    "remaining_capacity_raw": "RemainingCapacity",
    "bulk_capacity_raw": "BulkCapacity",
    "ctrl_t": "Ctrl_t (0 = False, 1 = True)",
    "ctrl_s": "Ctrl_s (0 = False, 1 = True)"
}

fields = [
    "sheet", "source_row",
    "ccs", "session",
    "excel_serial_raw",
    "excel_seconds",
    "timestamp_local",
    *numeric_fields,
    "flags"
]

with gzip.open(
    OUT / "epfl_session_measurements.csv.gz",
    "wt", encoding="utf-8", newline=""
) as f:

    writer = csv.DictWriter(f, fieldnames=fields)
    writer.writeheader()

    for sheet, rownum, r in xlsx_records(
        ep / "Measurement_data.xlsx"
    ):

        measurement_counts["all_data_rows"] += 1
        sheet_counts[sheet] += 1

        if measurement_counts["all_data_rows"] % 250000 == 0:
            print(
                "EPFL scanned:",
                measurement_counts["all_data_rows"],
                flush=True
            )

        ccs = r.get("CCS", "")
        raw_sid = r.get("Session", "")
        sid = session_id(raw_sid)

        if sid is None:

            if raw_sid.strip():

                measurement_counts[
                    "invalid_nonempty_session_id"
                ] += 1

            else:

                measurement_counts[
                    "rows_without_session_id"
                ] += 1

                if number(r.get("P (W)")) not in (None, 0):
                    measurement_counts[
                        "power_without_session_id"
                    ] += 1

            continue

        measurement_counts["session_tagged_rows"] += 1

        key = (ccs, sid)
        timestamp = excel_seconds(r.get("Date and time"))

        vals = {
            name: number(r.get(source))
            for name, source in numeric_fields.items()
        }

        flags = []

        if ccs not in {"CCS1", "CCS2"}:
            flags.append("invalid_ccs")

        if key not in meta:

            flags.append("unmatched_metadata")
            unmatched[key] += 1

        if timestamp is None:
            flags.append("invalid_timestamp")

        for label in (
            "p_ac_w", "p_set_w", "p_requested_w",
            "cumulative_energy_wh", "soc_percent"
        ):

            val = vals[label]

            if val is None:
                flags.append("missing_" + label)

            elif label == "soc_percent":

                if not 0 <= val <= 100:
                    flags.append("soc_out_of_range")

            elif val < 0:
                flags.append("negative_" + label)

        if vals["p_ac_w"] is not None:

            if vals["p_ac_w"] > 172500:
                flags.append("ac_power_above_nameplate")

            if vals["p_ac_w"] > 0:
                measurement_counts[
                    "positive_ac_power_rows"
                ] += 1

        if (
            vals["p_ac_w"] is not None
            and vals["p_ac_w"] >= 0
        ):
            measurement_counts[
                "finite_nonnegative_ac_power_rows"
            ] += 1

        for flagname in ("ctrl_t", "ctrl_s"):

            if vals[flagname] not in (0, 1, None):
                flags.append("invalid_" + flagname)

        field_issues.update(flags)

        writer.writerow(dict(
            sheet=sheet,
            source_row=rownum,
            ccs=ccs,
            session=sid,
            excel_serial_raw=r.get("Date and time"),
            excel_seconds=timestamp,
            timestamp_local=excel_iso(timestamp),
            **vals,
            flags=";".join(flags)
        ))

        groups[key].append((
            timestamp,
            vals["p_ac_w"],
            vals["p_set_w"],
            vals["p_requested_w"],
            vals["cumulative_energy_wh"],
            vals["soc_percent"]
        ))

# ==================================================
# EPFL PER-SESSION QUALITY
# ==================================================

print("EPFL: validating individual sessions", flush=True)

quality = []
session_issues = Counter()

for key, rows in sorted(groups.items()):

    ccs, sid = key
    m = meta.get(key)
    flags = []

    valid_time = [
        r[0] for r in rows
        if r[0] is not None
    ]

    duplicates = (
        len(valid_time) - len(set(valid_time))
    )

    backwards = sum(
        b < a
        for a, b in zip(valid_time, valid_time[1:])
    )

    times_sorted = sorted(set(valid_time))

    gaps = [
        b - a
        for a, b in zip(
            times_sorted,
            times_sorted[1:]
        )
    ]

    missing_p = sum(
        r[1] is None for r in rows
    )

    negative_p = sum(
        r[1] is not None and r[1] < 0
        for r in rows
    )

    missing_req = sum(
        r[3] is None for r in rows
    )

    missing_set = sum(
        r[2] is None for r in rows
    )

    missing_energy = sum(
        r[4] is None for r in rows
    )

    bad_soc = sum(
        r[5] is None or not 0 <= r[5] <= 100
        for r in rows
    )

    ordered = sorted(
        (r for r in rows if r[0] is not None),
        key=lambda r: r[0]
    )

    energy_backsteps = sum(
        a[4] is not None
        and b[4] is not None
        and b[4] < a[4]
        for a, b in zip(ordered, ordered[1:])
    )

    # No integration across missing samples or gaps.
    energy_trap = 0.0
    covered_seconds = 0

    for a, b in zip(ordered, ordered[1:]):

        dt = b[0] - a[0]

        if (
            dt == 60
            and a[1] is not None
            and b[1] is not None
            and min(a[1], b[1]) >= 0
        ):

            energy_trap += (
                (a[1] + b[1]) / 2
                * dt / 3600 / 1000
            )

            covered_seconds += dt

    if m is None:
        flags.append("metadata_unmatched")

    if key in meta_duplicates:
        flags.append("metadata_duplicate")

    if m is not None and m["flags"]:
        flags.append("metadata_quality_issue")

    if len(valid_time) != len(rows):
        flags.append("missing_timestamp")

    if duplicates:
        flags.append("duplicate_timestamp")

    if backwards:
        flags.append("backwards_timestamp")

    if any(g != 60 for g in gaps):
        flags.append("irregular_time_interval")

    if missing_p:
        flags.append("missing_ac_power")

    if negative_p:
        flags.append("negative_ac_power")

    if len(rows) < 2:
        flags.append("insufficient_rows")

    # Strict profile candidate, not yet a validated
    # charging-energy or battery-acceptance profile.
    strict = not flags

    power_values = [
        r[1] for r in rows
        if r[1] is not None
    ]

    last_e = ordered[-1][4] if ordered else None
    first_e = ordered[0][4] if ordered else None

    item = dict(
        ccs=ccs,
        session=sid,
        rows=len(rows),
        metadata_matched=m is not None,
        valid_time_rows=len(valid_time),
        duplicate_timestamps=duplicates,
        backwards_timestamps=backwards,
        non60s_intervals=sum(g != 60 for g in gaps),
        max_gap_seconds=max(gaps, default=0),
        missing_ac_power=missing_p,
        negative_ac_power=negative_p,
        missing_requested_power=missing_req,
        missing_set_power=missing_set,
        missing_cumulative_energy=missing_energy,
        missing_or_invalid_soc=bad_soc,
        cumulative_energy_backsteps=energy_backsteps,
        first_timestamp_local=excel_iso(
            times_sorted[0] if times_sorted else None
        ),
        last_timestamp_local=excel_iso(
            times_sorted[-1] if times_sorted else None
        ),
        profile_span_min=(
            (times_sorted[-1] - times_sorted[0]) / 60
            if times_sorted else 0
        ),
        first_cumulative_energy_wh=first_e,
        last_cumulative_energy_wh=last_e,
        measured_max_ac_power_w=max(
            power_values, default=None
        ),
        ac_trapezoidal_kwh_observed_intervals=energy_trap,
        integrated_coverage_seconds=covered_seconds,
        reported_energy_wh=(
            m["reported_energy_wh"] if m else None
        ),
        reported_stay_min=(
            m["stay_min"] if m else None
        ),
        first_minus_arrival_seconds=(
            times_sorted[0] - m["arrival_seconds"]
            if m and times_sorted
            and m["arrival_seconds"] is not None
            else None
        ),
        last_minus_departure_seconds=(
            times_sorted[-1] - m["departure_seconds"]
            if m and times_sorted
            and m["departure_seconds"] is not None
            else None
        ),
        strict_ac_profile_candidate=strict,
        flags=";".join(flags)
    )

    quality.append(item)
    session_issues.update(flags)

write_csv("epfl_session_quality.csv", quality)

strict_epfl = [
    r for r in quality
    if r["strict_ac_profile_candidate"]
]

write_csv(
    "epfl_strict_ac_candidates.csv",
    strict_epfl,
    fields=list(quality[0]) if quality else None
)

write_csv(
    "epfl_metadata_without_measurements.csv",
    [
        m for k, m in meta.items()
        if k not in groups
    ],
    fields=list(meta_rows[0]) if meta_rows else None
)

write_csv(
    "epfl_unmatched_measurements.csv",
    [
        dict(ccs=k[0], session=k[1], rows=v)
        for k, v in sorted(unmatched.items())
    ],
    fields=["ccs", "session", "rows"]
)

# ================================================
# DORTMUND METADATA AND ARCHIVE MATCHING
# ================================================

print("DORTMUND: matching metadata", flush=True)

do = RAW / "dortmund"

dmeta = csv_metadata(do / "measurements.csv")
pmeta = csv_metadata(do / "parameters.csv")

by_name = defaultdict(list)

for r in dmeta:
    by_name[r["meas_name"]].append(r)

parameter_units = defaultdict(set)

for r in pmeta:
    parameter_units[r["Parameter"]].add(
        r["Unit"].strip()
    )

def normalize_unit(x):
    return str(x).strip().lower().replace(" ", "")

def fresh_stats():
    return dict(
        valid=0, missing=0,
        positive=0, negative=0, zero=0,
        min=None, max=None
    )

def update_stats(s, x):

    if x is None:
        s["missing"] += 1
        return

    s["valid"] += 1
    s["positive"] += int(x > 0)
    s["negative"] += int(x < 0)
    s["zero"] += int(x == 0)

    s["min"] = (
        x if s["min"] is None
        else min(s["min"], x)
    )

    s["max"] = (
        x if s["max"] is None
        else max(s["max"], x)
    )

dquality = []
channel_rows = []
matched_names = set()

with zipfile.ZipFile(
    do / "dataset_merged.zip"
) as z:

    members = [
        x for x in z.namelist()
        if x.lower().endswith(".csv")
    ]

    member_candidates = defaultdict(list)

    for member in members:

        stem = Path(member).stem

        alternatives = [stem]

        if stem.endswith("_e"):
            alternatives.append(stem[:-2])

        for a in set(alternatives):

            if a in by_name:
                member_candidates[a].append(member)

    for index, member in enumerate(members, 1):

        if index % 10 == 0:

            print(
                f"DORTMUND: {index}/{len(members)}",
                flush=True
            )

        stem = Path(member).stem

        names = [
            n for n in {
                stem,
                stem[:-2] if stem.endswith("_e") else stem
            }
            if n in by_name
        ]

        md = None
        metadata_status = "UNMATCHED"

        if len(names) == 1:

            name = names[0]

            if (
                len(by_name[name]) == 1
                and len(member_candidates[name]) == 1
            ):
                md = by_name[name][0]
                metadata_status = "UNIQUE_MATCH"
                matched_names.add(name)
            else:
                metadata_status = "AMBIGUOUS_MATCH"

        elif len(names) > 1:
            metadata_status = "AMBIGUOUS_MATCH"

        with z.open(member) as raw:

            with io.TextIOWrapper(
                raw,
                encoding="utf-8-sig",
                errors="strict",
                newline=""
            ) as f:

                reader = csv.reader(f, delimiter=";")

                header = next(reader, [])
                header = [h.strip() for h in header]

                if not header:

                    dquality.append(dict(
                        member=member,
                        metadata_status=metadata_status,
                        meas_name=md["meas_name"] if md else "",
                        car_name=md["car_name"] if md else "",
                        charger=md["charger"] if md else "",
                        meas_type=md["meas_type"] if md else "",
                        rows=0,
                        valid_epoch_rows=0,
                        epoch_units="UNKNOWN",
                        duplicate_epochs=0,
                        backwards_epochs=0,
                        median_positive_step_raw=None,
                        max_positive_step_raw=None,
                        grid_columns="",
                        output_columns="",
                        soc_columns="",
                        unit_row_present=False,
                        power_units_ok=False,
                        paired_power_rows=0,
                        multi_output_active_rows=0,
                        invalid_soc_values=0,
                        malformed_rows=0,
                        strict_dc_schema_candidate=False,
                        flags="empty_header"
                    ))

                    continue

                duplicates_header = (
                    len(set(header)) != len(header)
                )

                lookup = {
                    h: i for i, h in enumerate(header)
                }

                grid_cols = [
                    h for h in header
                    if re.fullmatch(
                        r"P_kocos_[0-9]+", h
                    )
                ]

                out_cols = [
                    h for h in header
                    if re.fullmatch(
                        r"Output_Power_ID[0-9]+", h
                    )
                ]

                soc_cols = [
                    h for h in header
                    if re.fullmatch(
                        r"SoC_ID[0-9]+", h
                    )
                ]

                relevant = list(dict.fromkeys(
                    grid_cols + out_cols + soc_cols
                ))

                def get(row, col):

                    i = lookup.get(col)

                    return (
                        row[i]
                        if i is not None and i < len(row)
                        else ""
                    )

                first = next(reader, None)

                has_unit_row = bool(
                    first is not None
                    and number(get(first, "epoch")) is None
                    and any(
                        normalize_unit(get(first, h)) == "kw"
                        for h in grid_cols + out_cols
                    )
                )

                units = {
                    h: (
                        get(first, h)
                        if has_unit_row else ""
                    )
                    for h in relevant
                }

                power_units_ok = bool(
                    len(grid_cols) == 1
                    and out_cols
                    and has_unit_row
                    and all(
                        normalize_unit(units[h]) == "kw"
                        for h in grid_cols + out_cols
                    )
                )

                stats = {
                    h: fresh_stats()
                    for h in relevant
                }

                rows = 0
                malformed = 0
                seen_epochs = set()
                epoch_classes = Counter()
                epoch_valid = 0
                duplicate_epochs = 0
                backwards_epochs = 0
                previous = None
                diffs = []
                paired = 0
                multi_active = 0
                bad_soc = 0

                data = (
                    reader
                    if has_unit_row or first is None
                    else itertools.chain([first], reader)
                )

                for row in data:

                    if not row or not any(row):
                        continue

                    rows += 1

                    if len(row) != len(header):
                        malformed += 1

                    t = number(get(row, "epoch"))

                    if t is not None:

                        epoch_valid += 1

                        if 1e9 <= t < 2e9:
                            epoch_classes["unix_seconds"] += 1

                        elif 1e12 <= t < 2e12:
                            epoch_classes["unix_milliseconds"] += 1

                        elif 1e15 <= t < 2e15:
                            epoch_classes["unix_microseconds"] += 1

                        else:
                            epoch_classes["unknown"] += 1

                        if t in seen_epochs:
                            duplicate_epochs += 1

                        seen_epochs.add(t)

                        if previous is not None:

                            dt = t - previous

                            if dt < 0:
                                backwards_epochs += 1

                            elif dt > 0:
                                diffs.append(dt)

                        previous = t

                    vals = {
                        h: number(get(row, h))
                        for h in relevant
                    }

                    for h, x in vals.items():
                        update_stats(stats[h], x)

                    if (
                        t is not None
                        and len(grid_cols) == 1
                        and vals[grid_cols[0]] is not None
                        and any(
                            vals[h] is not None
                            for h in out_cols
                        )
                    ):
                        paired += 1

                    # Diagnostic threshold only.
                    # No connector is selected here.
                    active_outputs = sum(
                        vals[h] is not None
                        and abs(vals[h]) > .1
                        for h in out_cols
                    )

                    if active_outputs > 1:
                        multi_active += 1

                    bad_soc += sum(
                        vals[h] is not None
                        and not 0 <= vals[h] <= 100
                        for h in soc_cols
                    )

                flags = []

                if metadata_status != "UNIQUE_MATCH":
                    flags.append(metadata_status)

                if duplicates_header:
                    flags.append("duplicate_header")

                if malformed:
                    flags.append("malformed_rows")

                if len(grid_cols) != 1:
                    flags.append("grid_channel_not_unique")

                if not out_cols:
                    flags.append("no_output_power_channel")

                if not power_units_ok:
                    flags.append("power_units_not_verified")

                if "epoch" not in lookup:
                    flags.append("epoch_column_missing")

                if epoch_valid != rows:
                    flags.append("missing_epochs")

                if duplicate_epochs:
                    flags.append("duplicate_epochs")

                if backwards_epochs:
                    flags.append("backwards_epochs")

                if (
                    len(epoch_classes) != 1
                    or "unknown" in epoch_classes
                ):
                    flags.append("ambiguous_epoch_units")

                if multi_active:
                    flags.append("multiple_active_outputs")

                if not paired:
                    flags.append("no_paired_power")

                if bad_soc:
                    flags.append("invalid_soc_observed")

                strict_dc = bool(
                    md
                    and md["charger"].strip().upper() == "DC"
                    and not flags
                )

                item = dict(
                    member=member,
                    metadata_status=metadata_status,
                    meas_name=md["meas_name"] if md else "",
                    car_name=md["car_name"] if md else "",
                    charger=md["charger"] if md else "",
                    meas_type=md["meas_type"] if md else "",
                    rows=rows,
                    valid_epoch_rows=epoch_valid,
                    epoch_units=";".join(
                        sorted(epoch_classes)
                    ),
                    duplicate_epochs=duplicate_epochs,
                    backwards_epochs=backwards_epochs,
                    median_positive_step_raw=(
                        statistics.median(diffs)
                        if diffs else None
                    ),
                    max_positive_step_raw=max(
                        diffs, default=None
                    ),
                    grid_columns=";".join(grid_cols),
                    output_columns=";".join(out_cols),
                    soc_columns=";".join(soc_cols),
                    unit_row_present=has_unit_row,
                    power_units_ok=power_units_ok,
                    paired_power_rows=paired,
                    multi_output_active_rows=multi_active,
                    invalid_soc_values=bad_soc,
                    malformed_rows=malformed,
                    strict_dc_schema_candidate=strict_dc,
                    flags=";".join(flags)
                )

                dquality.append(item)

                for h, s in stats.items():

                    channel_rows.append(dict(
                        member=member,
                        meas_name=item["meas_name"],
                        car_name=item["car_name"],
                        charger=item["charger"],
                        meas_type=item["meas_type"],
                        channel=h,
                        csv_unit=units[h],
                        documented_units=";".join(
                            sorted(parameter_units.get(h, set()))
                        ),
                        **s
                    ))

write_csv(
    "dortmund_file_quality.csv",
    dquality
)

write_csv(
    "dortmund_channel_quality.csv",
    channel_rows
)

unmatched_meta = [
    r for r in dmeta
    if r["meas_name"] not in matched_names
]

write_csv(
    "dortmund_metadata_without_unique_match.csv",
    unmatched_meta,
    fields=list(dmeta[0])
)

dc_candidates = [
    r for r in dquality
    if r["strict_dc_schema_candidate"]
]

write_csv(
    "dortmund_strict_dc_candidates.csv",
    dc_candidates,
    fields=list(dquality[0])
)

# ==================================================
# FINAL AUDIT
# ==================================================

assert measurement_counts["all_data_rows"] == (
    measurement_counts["session_tagged_rows"]
    + measurement_counts["rows_without_session_id"]
    + measurement_counts["invalid_nonempty_session_id"]
)

assert sum(
    len(v) for v in groups.values()
) == measurement_counts["session_tagged_rows"]

assert len(quality) == len(groups)
assert len(dquality) == len(members)

assert len(strict_epfl) <= len(quality)
assert len(dc_candidates) <= len(dquality)

epfl_summary = dict(
    documented_sessions=1878,
    documented_measurements=64277,
    metadata_valid_key_rows=len(meta_rows),
    metadata_unique_keys=len(meta),
    metadata_duplicate_keys=len(meta_duplicates),
    metadata_quality_issues=dict(meta_issues),
    measurement_counts=dict(measurement_counts),
    sheet_counts=dict(sheet_counts),
    unique_measurement_session_keys=len(groups),
    matched_session_keys=sum(
        k in meta for k in groups
    ),
    unmatched_session_keys=len(unmatched),
    metadata_without_measurements=sum(
        k not in groups for k in meta
    ),
    strict_ac_profile_candidates=len(strict_epfl),
    strict_candidates_by_ccs=dict(Counter(
        r["ccs"] for r in strict_epfl
    )),
    strict_candidates_with_15min_span=sum(
        r["profile_span_min"] >= 15
        for r in strict_epfl
    ),
    measurement_field_issues=dict(field_issues),
    session_quality_issues=dict(session_issues),
    profile_span_min_distribution=quantiles([
        r["profile_span_min"]
        for r in strict_epfl
    ]),
    strict_candidate_max_ac_kw_distribution=quantiles([
        r["measured_max_ac_power_w"] / 1000
        for r in strict_epfl
        if r["measured_max_ac_power_w"] is not None
    ])
)

dortmund_summary = dict(
    metadata_rows=len(dmeta),
    unique_metadata_names=len(by_name),
    archive_csv_files=len(dquality),
    unique_matched_metadata=len(matched_names),
    metadata_without_unique_match=len(unmatched_meta),
    match_status_counts=dict(Counter(
        r["metadata_status"] for r in dquality
    )),
    total_scanned_data_rows=sum(
        r["rows"] for r in dquality
    ),
    strict_dc_schema_candidates=len(dc_candidates),
    strict_dc_by_vehicle=dict(Counter(
        r["car_name"] for r in dc_candidates
    )),
    strict_dc_by_experiment_type=dict(Counter(
        r["meas_type"] for r in dc_candidates
    )),
    strict_dc_paired_power_rows=sum(
        r["paired_power_rows"] for r in dc_candidates
    ),
    files_with_multiple_active_outputs=sum(
        r["multi_output_active_rows"] > 0
        for r in dquality
    ),
    epoch_class_by_file=dict(Counter(
        r["epoch_units"] for r in dquality
    )),
    file_quality_issues=dict(Counter(
        flag
        for r in dquality
        for flag in r["flags"].split(";")
        if flag
    ))
)

summary = dict(
    stage="STAGE_03B",
    created_utc=datetime.now(timezone.utc).isoformat(),
    epfl=epfl_summary,
    dortmund=dortmund_summary,
    quality_audit_status="PASS",
    epfl_analysis_ready=bool(strict_epfl),
    dortmund_schema_candidates_available=bool(dc_candidates),
    energy_window_validation="NOT_STARTED",
    connector_identity_validation="NOT_STARTED",
    converter_calibration="NOT_STARTED",
    empirical_simulation="NOT_STARTED",
    status="QUALITY_AUDIT_COMPLETE"
)

write_json("summary.json", summary)

print()
print("=" * 80)
print("COPY-PASTE REPORT - STAGE 03B")
print("=" * 80)

print()
print("EPFL QUALITY SUMMARY:")
print(json.dumps(epfl_summary, indent=2))

print()
print("DORTMUND QUALITY SUMMARY:")
print(json.dumps(dortmund_summary, indent=2))

print()
print("DORTMUND UNMATCHED METADATA:")

for r in unmatched_meta:
    print(
        r["meas_name"],
        r["charger"],
        r["meas_type"],
        sep=" | "
    )

print()
print("DORTMUND STRICT DC CANDIDATE EXAMPLES:")

for r in dc_candidates[:15]:

    print(json.dumps(
        r,
        ensure_ascii=False
    ))

print()
print("EPFL STRICT CANDIDATE EXAMPLES:")

for r in strict_epfl[:5]:

    print(json.dumps(
        r,
        ensure_ascii=False
    ))

print()
print("FINAL STATUS:")
print("QUALITY_AUDIT_STATUS: PASS")
print("EPFL_STRICT_CANDIDATES:", len(strict_epfl))
print("DORTMUND_STRICT_DC_CANDIDATES:", len(dc_candidates))
print("STAGE_03B_STATUS:", summary["status"])

print()
print("OUTPUT DIRECTORY:", OUT)

for p in sorted(OUT.iterdir()):
    print(p.name, p.stat().st_size, "bytes")

print("=" * 80)
