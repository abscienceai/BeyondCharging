"""
Verify the extended distributed CCR research artifact.

Reconstruct the integrated analysis from archived,
derived simulation outputs in a temporary workspace.

No original datasets or external downloads are required.
This is not a raw-data-to-result reproduction.
"""

import csv
import gzip
import math
import sys
import json
import shutil
import hashlib
import tempfile
import subprocess

from pathlib import Path

ROOT = Path(__file__).resolve().parent

PATHS = {
    "stage14a": "stage14a/runs/run_Wm6TJUfd",
    "stage14b": "stage14b/runs/run_V2_Iz49Y2dO",
    "stage14c": "stage14c/runs/run_cZj9TP9T",
    "stage14d": "stage14d/runs/run_5N9HggyZ"
}


def require(ok, message):
    if not ok:
        raise RuntimeError(str(message))


def digest(path):
    h = hashlib.sha256()

    with path.open("rb") as f:
        for block in iter(
            lambda: f.read(1048576), b""
        ):
            h.update(block)

    return h.hexdigest()


def read_csv(path):
    with path.open(
        newline="", encoding="utf-8-sig"
    ) as f:
        return list(csv.DictReader(f))


def equivalent(a, b):

    if a == b:
        return True

    try:

        return math.isclose(
            float(a),
            float(b),
            rel_tol=1e-10,
            abs_tol=1e-7
        )

    except (ValueError, TypeError):
        return False


def main():

    if "--before-manifest" not in sys.argv:

        manifest = ROOT / "SHA256SUMS.txt"

        seen = set()

        for line in manifest.read_text().splitlines():

            expected, name = line.split("  ", 1)

            p = ROOT / name

            require(
                p.resolve().is_relative_to(ROOT),
                "Unsafe manifest path"
            )

            require(
                name not in seen,
                "Duplicate manifest entry"
            )

            require(
                digest(p) == expected,
                "Hash mismatch: " + name
            )

            seen.add(name)

        print(
            "EXTENDED RELEASE HASHES:",
            len(seen),
            "PASS"
        )

    original_d = (
        ROOT / PATHS["stage14d"] / "results"
    )

    source_summary = json.loads(
        (original_d / "summary.json").read_text()
    )

    require(
        source_summary["status"]
        == "INTEGRATED_VERIFICATION_COMPLETE",
        "Integrated analysis status"
    )

    with tempfile.TemporaryDirectory(
        prefix="ccr_verify_"
    ) as temp:

        t = Path(temp)

        for stage, relative in PATHS.items():

            shutil.copytree(
                ROOT / relative,
                t / relative
            )

        for stage in (
            "stage14a", "stage14b", "stage14c"
        ):

            historical = (
                ROOT / "provenance"
                / f"{stage}_SHA256SUMS.txt"
            )

            require(
                digest(historical)
                == source_summary[
                    "source_manifest_sha256"
                ][stage],
                "Historical manifest hash mismatch"
            )

            shutil.copyfile(
                historical,
                t / PATHS[stage] / "SHA256SUMS.txt"
            )

        source_gzip = (
            t / PATHS["stage14c"]
            / "results"
            / "power_electronics_branches.csv.gz"
        )

        restored = source_gzip.with_suffix("")

        with gzip.open(source_gzip, "rb") as src:
            with restored.open("wb") as dst:
                shutil.copyfileobj(src, dst)

        original_hashes = {}

        for line in (
            t / PATHS["stage14c"]
            / "SHA256SUMS.txt"
        ).read_text().splitlines():

            h, name = line.split(maxsplit=1)

            original_hashes[
                name.lstrip("*")
            ] = h

        require(
            digest(restored)
            == original_hashes[
                "results/power_electronics_branches.csv"
            ],
            "Compressed hardware file reconstruction"
        )

        work = t / "verification_run"

        work.mkdir()

        script = (
            t / PATHS["stage14d"]
            / "integrated_verification.py"
        )

        args = [
            sys.executable,
            str(script),
            str(t),
            str(work),
            str(t / PATHS["stage14a"]),
            str(t / PATHS["stage14b"]),
            str(t / PATHS["stage14c"])
        ]

        completed = subprocess.run(
            args,
            cwd=t,
            capture_output=True,
            text=True
        )

        if completed.returncode:

            print(completed.stdout)
            print(completed.stderr)

            raise RuntimeError(
                "Integrated reconstruction failed"
            )

        checked = 0

        for source in sorted(
            original_d.glob("*.csv")
        ):

            rebuilt = work / "results" / source.name

            aa = read_csv(source)
            bb = read_csv(rebuilt)

            require(
                len(aa) == len(bb),
                "Reconstructed row count: " + source.name
            )

            for i, (a, b) in enumerate(zip(aa, bb)):

                require(
                    list(a) == list(b),
                    "Reconstructed schema: " + source.name
                )

                for k in a:

                    require(
                        equivalent(a[k], b[k]),
                        (
                            "Reconstructed value mismatch",
                            source.name, i, k,
                            a[k], b[k]
                        )
                    )

                checked += 1

        rebuilt_summary = json.loads(
            (
                work / "results/summary.json"
            ).read_text()
        )

        for key in (
            "status",
            "audits",
            "publication_claim_records",
            "offline_optimal_cases",
            "offline_nonoptimal_cases",
            "hardware_failure_classification",
            "physical_constraint_violations"
        ):

            require(
                rebuilt_summary[key]
                == source_summary[key],
                "Reconstructed summary: " + key
            )

        print(
            "INTEGRATED CSV RECORDS RECONSTRUCTED:",
            checked,
            "PASS"
        )

    print(
        "EXTENDED_ARTIFACT_VERIFICATION: PASS"
    )

    print(
        "Scope: archived derived outputs and prescribed "
        "computational models; not raw-data reproduction "
        "or hardware field validation."
    )


if __name__ == "__main__":
    main()

