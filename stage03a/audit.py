import csv
import hashlib
import io
import json
import re
import subprocess
import zipfile
import xml.etree.ElementTree as ET

from collections import Counter
from pathlib import Path
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parent
RAW = ROOT / "raw"
OUT = ROOT / "results"

OUT.mkdir(exist_ok=True)

NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def checksum(path, algorithm="sha256"):
    h = hashlib.new(algorithm)

    with path.open("rb") as f:
        while True:
            block = f.read(1024 * 1024)

            if not block:
                break

            h.update(block)

    return h.hexdigest()


def normalize(value):
    return re.sub(
        r"[^a-z0-9]",
        "",
        str(value).lower()
    )


def clean_text(value):
    if value is None:
        return ""

    return str(value).strip()


def xlsx_audit(path):
    sheets = []

    with zipfile.ZipFile(path) as z:

        shared = []

        if "xl/sharedStrings.xml" in z.namelist():

            root = ET.fromstring(
                z.read("xl/sharedStrings.xml")
            )

            for si in root.findall(NS + "si"):

                shared.append(
                    "".join(
                        t.text or ""
                        for t in si.iter(NS + "t")
                    )
                )

        names = sorted(
            n for n in z.namelist()
            if re.fullmatch(
                r"xl/worksheets/sheet[0-9]+\.xml",
                n
            )
        )

        assert names, f"No worksheets: {path}"

        for name in names:

            nonempty_rows = 0
            previews = []
            dimensions = None

            with z.open(name) as f:

                for event, element in ET.iterparse(
                    f,
                    events=("end",)
                ):

                    if element.tag == NS + "dimension":
                        dimensions = element.get("ref")

                    if element.tag != NS + "row":
                        continue

                    values = []

                    for cell in element.findall(NS + "c"):

                        kind = cell.get("t", "")
                        value = cell.findtext(NS + "v", "")

                        if kind == "s" and value:

                            value = shared[int(value)]

                        elif kind == "inlineStr":

                            value = "".join(
                                t.text or ""
                                for t in cell.iter(NS + "t")
                            )

                        values.append(clean_text(value))

                    if any(values):

                        nonempty_rows += 1

                        if len(previews) < 4:

                            previews.append({
                                "row_number":
                                    element.get("r"),
                                "values": values
                            })

                    element.clear()

            sheets.append({
                "worksheet": name,
                "dimension": dimensions,
                "nonempty_rows": nonempty_rows,
                "first_rows": previews
            })

    return {
        "filename": path.name,
        "bytes": path.stat().st_size,
        "sha256": checksum(path),
        "worksheets": sheets
    }


def csv_audit(path):

    with path.open(
        "r",
        encoding="utf-8-sig",
        errors="strict",
        newline=""
    ) as f:

        sample = f.read(16384)
        f.seek(0)

        try:

            dialect = csv.Sniffer().sniff(
                sample,
                delimiters=",;\t"
            )

        except csv.Error:

            dialect = csv.excel

        reader = csv.DictReader(
            f,
            dialect=dialect
        )

        rows = list(reader)

    assert reader.fieldnames
    assert rows

    return {
        "filename": path.name,
        "bytes": path.stat().st_size,
        "sha256": checksum(path),
        "delimiter": dialect.delimiter,
        "columns": reader.fieldnames,
        "rows": len(rows),
        "preview": rows[:2]
    }, rows


def distribution(rows, wanted):

    if not rows:
        return {}

    actual = {
        normalize(k): k
        for k in rows[0]
        if k is not None
    }

    result = {}

    for field in wanted:

        key = actual.get(normalize(field))

        if key is not None:

            result[field] = dict(
                Counter(
                    clean_text(row.get(key))
                    for row in rows
                )
            )

    return result


def archive_audit(path):

    with zipfile.ZipFile(path) as z:

        members = [
            x for x in z.infolist()
            if not x.is_dir()
        ]

        assert members

        csv_members = [
            x for x in members
            if x.filename.lower().endswith(".csv")
        ]

        assert csv_members, "No CSV members"

        examples = []

        for member in csv_members[:5]:

            with z.open(member) as raw:

                with io.TextIOWrapper(
                    raw,
                    encoding="utf-8-sig",
                    errors="replace"
                ) as f:

                    header = f.readline(65536).strip()
                    first = f.readline(65536).strip()

            examples.append({
                "member": member.filename,
                "uncompressed_bytes": member.file_size,
                "header": header,
                "first_data_row": first
            })

        listing = [
            {
                "member": x.filename,
                "compressed_bytes": x.compress_size,
                "uncompressed_bytes": x.file_size,
                "crc32": f"{x.CRC:08x}"
            }
            for x in members
        ]

        with (OUT / "dortmund_archive_members.csv").open(
            "w",
            newline="",
            encoding="utf-8"
        ) as f:

            writer = csv.DictWriter(
                f,
                fieldnames=list(listing[0])
            )

            writer.writeheader()
            writer.writerows(listing)

        print(
            "Checking archive CRC integrity...",
            flush=True
        )

        bad_member = z.testzip()

        assert bad_member is None, bad_member

    return {
        "filename": path.name,
        "bytes": path.stat().st_size,
        "sha256": checksum(path),
        "member_count": len(members),
        "csv_count": len(csv_members),
        "uncompressed_bytes": sum(
            x.file_size for x in members
        ),
        "crc_status": "PASS",
        "examples": examples
    }


print("AUDITING EPFL WORKBOOKS", flush=True)

epfl_path = RAW / "epfl"

commit = subprocess.check_output(
    ["git", "-C", str(epfl_path), "rev-parse", "HEAD"],
    text=True
).strip()

dirty = subprocess.check_output(
    [
        "git", "-C", str(epfl_path),
        "status", "--porcelain",
        "--untracked-files=no"
    ],
    text=True
).strip()

assert not dirty, "EPFL tracked files modified"

epfl_measurements = xlsx_audit(
    epfl_path / "Measurement_data.xlsx"
)

epfl_sessions = xlsx_audit(
    epfl_path / "Session_data.xlsx"
)

assert any(
    s["nonempty_rows"] > 1000
    for s in epfl_measurements["worksheets"]
)

assert any(
    s["nonempty_rows"] > 1000
    for s in epfl_sessions["worksheets"]
)

print("AUDITING DORTMUND METADATA", flush=True)

dortmund_path = RAW / "dortmund"

measurements, measurement_rows = csv_audit(
    dortmund_path / "measurements.csv"
)

parameters, parameter_rows = csv_audit(
    dortmund_path / "parameters.csv"
)

assert measurements["rows"] > 0
assert parameters["rows"] > 0

metadata_distributions = distribution(
    measurement_rows,
    [
        "car_name",
        "charger",
        "plug_type",
        "meas_type",
        "meas_soc",
        "charging_station"
    ]
)

print("AUDITING DORTMUND ARCHIVE", flush=True)

archive = archive_audit(
    dortmund_path / "dataset_merged.zip"
)

source_manifest = {
    "retrieved_utc":
        datetime.now(timezone.utc).isoformat(),

    "epfl": {
        "repository":
            "https://github.com/DESL-EPFL/Level-3-EV-charging-dataset",

        "commit": commit,
        "documented_measurements": 64277,
        "documented_sessions": 1878,
        "sampling_seconds": 60,
        "station_capacity_kw": 172.5,

        "measurement_workbook":
            epfl_measurements,

        "session_workbook":
            epfl_sessions
    },

    "dortmund": {
        "record": "14065331",
        "doi": "10.5281/zenodo.14065331",
        "license": "CC-BY-4.0",
        "measurements": measurements,
        "parameters": parameters,
        "archive": archive,
        "metadata_distributions":
            metadata_distributions
    }
}

(OUT / "source_manifest.json").write_text(
    json.dumps(
        source_manifest,
        indent=2,
        ensure_ascii=False
    ),
    encoding="utf-8"
)

summary = {
    "stage": "STAGE_03A",

    "epfl_download_status": "PASS",
    "epfl_commit": commit,

    "epfl_measurement_nonempty_rows": [
        s["nonempty_rows"]
        for s in epfl_measurements["worksheets"]
    ],

    "epfl_session_nonempty_rows": [
        s["nonempty_rows"]
        for s in epfl_sessions["worksheets"]
    ],

    "dortmund_download_status": "PASS",

    "dortmund_metadata_rows":
        measurements["rows"],

    "dortmund_parameter_rows":
        parameters["rows"],

    "dortmund_csv_archive_members":
        archive["csv_count"],

    "dortmund_archive_crc":
        archive["crc_status"],

    "total_primary_data_bytes": sum([
        epfl_measurements["bytes"],
        epfl_sessions["bytes"],
        measurements["bytes"],
        parameters["bytes"],
        archive["bytes"]
    ]),

    "measurement_quality_status":
        "NOT_YET_VALIDATED",

    "converter_calibration_status":
        "NOT_STARTED",

    "simulation_status":
        "NOT_STARTED",

    "status":
        "ACQUISITION_AND_STRUCTURAL_AUDIT_PASS"
}

(OUT / "summary.json").write_text(
    json.dumps(summary, indent=2),
    encoding="utf-8"
)

print()
print("=" * 80)
print("COPY-PASTE REPORT - STAGE 03A")
print("=" * 80)

print()
print("EPFL MEASUREMENT WORKBOOK:")
print(json.dumps(
    epfl_measurements,
    indent=2,
    ensure_ascii=False
))

print()
print("EPFL SESSION WORKBOOK:")
print(json.dumps(
    epfl_sessions,
    indent=2,
    ensure_ascii=False
))

print()
print("DORTMUND MEASUREMENT METADATA:")
print(json.dumps(
    measurements,
    indent=2,
    ensure_ascii=False
))

print()
print("DORTMUND PARAMETER METADATA:")
print(json.dumps(
    parameters,
    indent=2,
    ensure_ascii=False
))

print()
print("DORTMUND METADATA DISTRIBUTIONS:")
print(json.dumps(
    metadata_distributions,
    indent=2,
    ensure_ascii=False
))

print()
print("DORTMUND ARCHIVE SUMMARY:")
print(json.dumps(
    {
        k: v for k, v in archive.items()
        if k != "examples"
    },
    indent=2
))

print()
print("DORTMUND ARCHIVE SCHEMA EXAMPLES:")

for example in archive["examples"]:

    print("MEMBER:", example["member"])
    print("HEADER:", example["header"][:3000])
    print("FIRST DATA ROW:",
          example["first_data_row"][:1000])
    print()

print("FINAL VALIDATION SUMMARY:")
print(json.dumps(summary, indent=2))

print()
print("STAGE_03A_STATUS:",
      summary["status"])

print("=" * 80)
