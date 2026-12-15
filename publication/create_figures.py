"""
Community Charging Reserves.

Publication figures from frozen aggregate outputs.

No model fitting or scientific result modification.
Vector PDF and 600 dpi raster artwork.
"""

import csv
import sys
import json
import shutil

from pathlib import Path

import numpy as np

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt

from PIL import Image, ImageOps, ImageDraw


ROOT = Path(sys.argv[1]).resolve()
OUT = Path(sys.argv[2]).resolve()

A = ROOT / "stage14a/runs/run_Wm6TJUfd/results"
B = ROOT / "stage14b/runs/run_V2_Iz49Y2dO/results"
C = ROOT / "stage14c/runs/run_cZj9TP9T/results"
D = ROOT / "stage14d/runs/run_5N9HggyZ/results"

FIG = OUT / "figures"
TABLES = OUT / "tables"

for fmt in ("pdf", "png", "tiff"):
    (FIG / fmt).mkdir(parents=True, exist_ok=True)

TABLES.mkdir(parents=True, exist_ok=True)

NAVY = "#243C54"
TEAL = "#187F87"
BLUE = "#6686A4"
ORANGE = "#C88B39"
GRAY = "#A5ADB6"
RED = "#AF5753"

plt.rcParams.update({
    "font.family": "DejaVu Sans",
    "font.size": 9,
    "axes.labelsize": 9,
    "axes.titlesize": 10,
    "axes.titleweight": "bold",
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.edgecolor": "#718096",
    "axes.linewidth": 0.7,
    "axes.labelcolor": NAVY,
    "xtick.color": NAVY,
    "ytick.color": NAVY,
    "text.color": NAVY,
    "legend.fontsize": 8,
    "legend.frameon": False,
    "pdf.fonttype": 42,
    "ps.fonttype": 42,
    "figure.facecolor": "white",
    "savefig.facecolor": "white"
})

REGISTRY = []


def require(ok, message):
    if not ok:
        raise RuntimeError(str(message))


def read(path):
    with path.open(
        newline="",
        encoding="utf-8-sig"
    ) as f:
        return list(csv.DictReader(f))


def select(rows, **filters):

    return [
        r for r in rows
        if all(
            str(r[k]) == str(v)
            for k, v in filters.items()
        )
    ]


def one(rows, **filters):

    rr = select(rows, **filters)

    require(
        len(rr) == 1,
        ("Selection not unique", filters, len(rr))
    )

    return rr[0]


def write_table(name, rows):

    require(rows, "Empty table: " + name)

    with (TABLES / name).open(
        "w", newline="", encoding="utf-8"
    ) as f:

        w = csv.DictWriter(
            f,
            fieldnames=list(rows[0])
        )

        w.writeheader()
        w.writerows(rows)


def style(ax, axis="y"):

    ax.grid(
        axis=axis,
        color="#DCE3E9",
        linewidth=0.6
    )

    ax.set_axisbelow(True)


def panel(ax, label):

    ax.set_title(
        label,
        loc="left",
        pad=10
    )


def save(fig, name, caption, sources):

    for fmt in ("pdf", "png", "tiff"):

        path = FIG / fmt / f"{name}.{fmt}"

        kwargs = {}

        if fmt == "tiff":
            kwargs["pil_kwargs"] = {
                "compression": "tiff_lzw"
            }

        fig.savefig(
            path,
            dpi=600,
            **kwargs
        )

        require(
            path.stat().st_size > 1000,
            "Empty figure: " + str(path)
        )

    with Image.open(
        FIG / "png" / f"{name}.png"
    ) as im:

        width, height = im.size

        require(
            min(width, height) >= 1500,
            "Insufficient raster dimensions"
        )

        require(
            abs(im.info["dpi"][0] - 600) < 1,
            "Unexpected PNG resolution"
        )

    with Image.open(
        FIG / "tiff" / f"{name}.tiff"
    ) as im:

        require(
            abs(im.info["dpi"][0] - 600) < 1,
            "Unexpected TIFF resolution"
        )

    REGISTRY.append({
        "figure": name,
        "width_px": width,
        "height_px": height,
        "raster_dpi": 600,
        "caption": caption,
        "sources": "; ".join(sources)
    })

    plt.close(fig)

    print(
        "FIGURE CREATED:",
        name,
        f"{width} x {height}",
        flush=True
    )


# ================================================================
# FIGURE A: EMPIRICAL CHARACTERIZATION
# ================================================================

emp = read(A / "empirical_stratification.csv")

require(len(emp) == 29, "Empirical row count")

anchor = one(emp, stratum="ALL")

require(
    int(anchor["observed_n"]) == 1620
    and int(anchor["all_session_n"]) == 1878,
    "Empirical anchors"
)

fig, axes = plt.subplots(
    1, 3,
    figsize=(7.1, 3.35),
    layout="constrained"
)


def empirical_panel(ax, stratum, order, labels, title):

    rr = [
        one(emp, stratum=stratum, level=k)
        for k in order
    ]

    med = np.array([
        float(r["median_kwh"]) for r in rr
    ])

    lo = np.array([
        float(r["p05_kwh"]) for r in rr
    ])

    hi = np.array([
        float(r["p95_kwh"]) for r in rr
    ])

    x = np.arange(len(rr))

    ax.bar(
        x, med,
        width=.64,
        color=TEAL,
        zorder=3
    )

    ax.errorbar(
        x, med,
        yerr=np.vstack([med-lo, hi-med]),
        fmt="none",
        color=NAVY,
        capsize=3,
        linewidth=1.1,
        zorder=4
    )

    ax.axhline(
        20,
        color=ORANGE,
        linestyle="--",
        linewidth=1
    )

    ax.set_xticks(
        x,
        [
            label + "\n"
            + f"n={r['observed_n']}"
            for label, r in zip(labels, rr)
        ],
        fontsize=7
    )

    ax.set_ylim(0, 39)

    for i, val in enumerate(med):

        ax.text(
            i, val/2,
            f"{val:.1f}",
            ha="center",
            va="center",
            fontsize=8,
            color="white",
            fontweight="bold"
        )

    panel(ax, title)
    style(ax)


empirical_panel(
    axes[0],
    "INITIAL_SOC",
    [
        "0_TO_LT20",
        "20_TO_LT50",
        "50_TO_LT80",
        "80_TO_100"
    ],
    ["0-20", "20-50", "50-80", "80-100"],
    "(a) Initial SOC"
)

axes[0].set_xlabel("SOC (%)")
axes[0].set_ylabel("Vehicle energy (kWh)")

empirical_panel(
    axes[1],
    "OTHER_CONNECTOR_OVERLAP",
    [
        "NO_OTHER_CONNECTOR_RECORD_OVERLAP",
        "OTHER_CONNECTOR_RECORD_OVERLAPS"
    ],
    ["No overlap", "Overlap"],
    "(b) Session overlap"
)

axes[1].set_xlabel("Other connector record")

empirical_panel(
    axes[2],
    "SESSION_PEAK_AC_KW",
    [
        "LT50",
        "50_TO_LT100",
        "100_TO_LT150",
        "GE150"
    ],
    ["<50", "50-100", "100-150", ">=150"],
    "(c) Observed peak"
)

axes[2].set_xlabel("Peak ac power (kW)")

save(
    fig,
    "FigA_Empirical_Characterization",
    (
        "Observed vehicle-delivered energy during the first "
        "15 minutes, stratified by initial SOC, overlap of "
        "recorded sessions on the other connector, and observed "
        "session peak ac power. Bars show medians and whiskers "
        "show the empirical 5th-95th percentiles. The dashed "
        "line denotes a 20-kWh illustrative target. "
        "The groups are descriptive and do not isolate causal "
        "effects or vehicle acceptance limits. "
        "The highest SOC group contains only 28 sessions."
    ),
    ["stage14a/empirical_stratification.csv"]
)


# ================================================================
# FIGURE B: NETWORK ASSIGNMENT AND OFFLINE BENCHMARK
# ================================================================

assign = read(
    D / "reconstructed_assignment_summary.csv"
)

offline = read(
    D / "offline_benchmark_audit.csv"
)

require(len(assign) == 72, "Assignment groups")
require(len(offline) == 12, "Offline groups")

policies = [
    "LOCAL_ADMIT",
    "NEAREST_ADMIT",
    "NETWORK_ADMIT",
    "NETWORK_HEADROOM",
    "NETWORK_POWER_MARGIN",
    "NETWORK_SMALL_FIRST"
]

short = [
    "Local",
    "Nearest",
    "Network",
    "Headroom",
    "Power margin",
    "Small first"
]

faults = [
    "NOMINAL",
    "PHASED_DERATE",
    "ACCESS_LOSS"
]

fault_labels = [
    "Nominal",
    "Phased derating",
    "Access loss"
]

colors = [
    GRAY, BLUE, TEAL,
    NAVY, ORANGE, "#7B8C76"
]

fig, axes = plt.subplots(
    2, 1,
    figsize=(7.1, 5.0),
    layout="constrained",
    gridspec_kw={"height_ratios": [1.25, 1]}
)

x = np.arange(3)
width = .12

network_rows = []

for i, policy in enumerate(policies):

    rr = [
        one(
            assign,
            pattern="HOTSPOT",
            deadline_min=30,
            fault=fault,
            policy=policy
        )
        for fault in faults
    ]

    values = [
        float(r["completion_pct"])
        for r in rr
    ]

    axes[0].bar(
        x + (i-2.5)*width,
        values,
        width=width,
        color=colors[i],
        label=short[i]
    )

    network_rows += rr

axes[0].set_xticks(x, fault_labels)
axes[0].set_ylabel("Completed requests (%)")
axes[0].set_ylim(0, 53)

axes[0].legend(
    ncol=3,
    loc="upper center",
    bbox_to_anchor=(.5, 1.01)
)

panel(
    axes[0],
    "(a) Matched online policies"
)

style(axes[0])

rr = [
    one(
        offline,
        pattern="HOTSPOT",
        deadline_min=30,
        fault=fault
    )
    for fault in faults
]

series = [
    (
        "Network admission",
        "network_admit_completed",
        TEAL
    ),
    (
        "Best fixed policy",
        "best_fixed_completed",
        NAVY
    ),
    (
        "Relaxed offline bound",
        "offline_upper",
        GRAY
    )
]

for i, (label, field, color) in enumerate(series):

    values = [
        100*float(r[field])/float(r["jobs"])
        for r in rr
    ]

    axes[1].bar(
        x+(i-1)*.24,
        values,
        width=.22,
        color=color,
        label=label,
        hatch="///" if i == 2 else None
    )

    for j, value in enumerate(values):

        axes[1].text(
            x[j]+(i-1)*.24,
            value+0.8,
            f"{value:.1f}",
            ha="center",
            fontsize=8
        )

axes[1].set_xticks(x, fault_labels)
axes[1].set_ylim(0, 75)
axes[1].set_ylabel("Completed requests (%)")

axes[1].legend(
    ncol=3,
    loc="upper center",
    bbox_to_anchor=(.5, 1.01)
)

panel(
    axes[1],
    "(b) Relaxed offline comparison"
)

style(axes[1])

save(
    fig,
    "FigB_Network_Assignment",
    (
        "Matched comparison of six online admission and assignment "
        "rules under hotspot demand, with 30-minute total deadlines "
        "and 6,144 synthetic requests per fault-policy group. "
        "The best fixed policy is selected separately for each "
        "condition after observing the results. The offline bound "
        "uses future information and relaxes routine and failed-job "
        "energy use. It is not a deployable operational optimum. "
        "For the nominal group, the feasible offline count is "
        "3,635 and the summed reported upper bound is 3,703."
    ),
    [
        "stage14d/reconstructed_assignment_summary.csv",
        "stage14d/offline_benchmark_audit.csv"
    ]
)

write_table(
    "Network_Assignment.csv",
    network_rows
)

write_table(
    "Offline_Comparison.csv",
    rr
)


# ================================================================
# FIGURE C: SERVICE DISTRIBUTION AND PAIRED EFFECTS
# ================================================================

target = read(
    D / "service_target_distribution.csv"
)

paired = read(
    D / "network_policy_paired_uncertainty.csv"
)

mobility = read(
    D / "mobility_paired_uncertainty.csv"
)

require(len(target) == 288, "Target groups")
require(len(paired) == 1620, "Policy contrasts")
require(len(mobility) == 216, "Mobility contrasts")

fig, axes = plt.subplots(
    2, 2,
    figsize=(7.1, 5.4),
    layout="constrained"
)

z = [10, 15, 20, 25]
x = np.arange(len(z))

for i, (policy, label, color) in enumerate([
    ("NETWORK_ADMIT", "Network", BLUE),
    ("NETWORK_POWER_MARGIN", "Power margin", TEAL)
]):

    rr = [
        one(
            target,
            pattern="HOTSPOT",
            fault="PHASED_DERATE",
            deadline_min=30,
            policy=policy,
            target_kwh=v
        )
        for v in z
    ]

    axes[0, 0].bar(
        x+(i-.5)*.35,
        [float(r["completion_pct"]) for r in rr],
        width=.32,
        color=color,
        label=label
    )

axes[0, 0].set_xticks(x, z)
axes[0, 0].set_ylim(0, 85)
axes[0, 0].set_xlabel("Vehicle energy target (kWh)")
axes[0, 0].set_ylabel("Completed requests (%)")
axes[0, 0].legend(loc="upper right")

panel(
    axes[0, 0],
    "(a) Service distribution"
)

style(axes[0, 0])

effects = []

for metric in (
    "completed",
    "completed_target_kwh",
    "routine_served_kwh",
    "aux_unserved_kwh",
    "partial_ac_kwh"
):

    effects.append(
        one(
            paired,
            pattern="HOTSPOT",
            fault="PHASED_DERATE",
            deadline_min=30,
            control="NETWORK_ADMIT",
            treatment="NETWORK_POWER_MARGIN",
            metric=metric
        )
    )


def forest(ax, rows, labels, xlabel):

    y = np.arange(len(rows))

    p = np.array([
        float(r["point_delta"]) for r in rows
    ])

    lo = np.array([
        float(r["conditional_p025"]) for r in rows
    ])

    hi = np.array([
        float(r["conditional_p975"]) for r in rows
    ])

    require(
        np.all(lo <= p) and np.all(p <= hi),
        "Invalid plotted interval"
    )

    ax.axvline(
        0,
        color=GRAY,
        linestyle="--",
        linewidth=1
    )

    ax.errorbar(
        p, y,
        xerr=np.vstack([p-lo, hi-p]),
        fmt="o",
        markersize=5,
        color=TEAL,
        ecolor=NAVY,
        capsize=3,
        linewidth=1.2
    )

    ax.set_yticks(y, labels)
    ax.invert_yaxis()
    ax.set_xlabel(xlabel)
    style(ax, "x")


forest(
    axes[0, 1],
    effects[1:],
    [
        "Completed target",
        "Routine served",
        "Aux. unserved",
        "Partial service"
    ],
    "Change (kWh per branch)"
)

panel(
    axes[0, 1],
    "(b) Energy tradeoffs"
)

comp = []

for fault in faults:

    comp.append(
        one(
            paired,
            pattern="HOTSPOT",
            fault=fault,
            deadline_min=30,
            control="NETWORK_ADMIT",
            treatment="NETWORK_POWER_MARGIN",
            metric="completed"
        )
    )

forest(
    axes[1, 0],
    comp,
    fault_labels,
    "Completion change (percentage points)"
)

panel(
    axes[1, 0],
    "(c) Power-margin effect"
)

mob = [
    one(
        mobility,
        pattern="HOTSPOT",
        fault="PHASED_DERATE",
        deadline_min=30,
        treatment=v,
        metric="completed"
    )
    for v in (
        "DOUBLE_TRAVEL",
        "ONE_PORT",
        "TRAVEL_010",
        "TRAVEL_030"
    )
]

forest(
    axes[1, 1],
    mob,
    [
        "Double travel",
        "One port",
        "0.10 kWh/min",
        "0.30 kWh/min"
    ],
    "Completion change (percentage points)"
)

panel(
    axes[1, 1],
    "(d) Mobility sensitivity"
)

save(
    fig,
    "FigC_Service_Tradeoffs",
    (
        "Service-specific completion and conditional paired effects. "
        "Panels (a) and (b) compare power-margin assignment with "
        "network admission under phased derating. Panel (c) shows "
        "the corresponding completion effect across three fault "
        "conditions. Panel (d) shows sensitivity of network admission "
        "to altered mobility and port assumptions under phased "
        "derating. Whiskers are percentile intervals from 10,000 "
        "paired resamples of 12 starting-day blocks. They describe "
        "conditional uncertainty on reused traces, not population "
        "confidence intervals or independent station inference."
    ),
    [
        "stage14d/service_target_distribution.csv",
        "stage14d/network_policy_paired_uncertainty.csv",
        "stage14d/mobility_paired_uncertainty.csv"
    ]
)

write_table(
    "Power_Margin_Effects.csv",
    effects
)


# ================================================================
# FIGURE D: POWER ELECTRONICS DESIGN
# ================================================================

design = read(
    C / "design_examples.csv"
)

module = read(
    C / "modular_n_minus_one_design.csv"
)

threshold = read(
    D / "service_threshold_sensitivity.csv"
)

require(len(design) == 16, "Design example count")
require(len(module) == 45, "Module example count")
require(len(threshold) == 10, "Threshold count")

fig, axes = plt.subplots(
    2, 2,
    figsize=(7.1, 5.35),
    layout="constrained"
)

cases = [
    "20KWH_P95_NOMINAL",
    "20KWH_P95_INVERTER_DERATING",
    "20KWH_P95_VOLTAGE_AND_PF",
    "20KWH_P95_COMBINED_LIMITS",
    "20KWH_P95_HIGHER_RATING"
]

labels = [
    "120 kVA nominal",
    "Thermal derating",
    "Voltage and PF",
    "Combined limits",
    "160 kVA combined"
]

rr = [
    one(design, design_case=k)
    for k in cases
]

values = [
    float(r["min_inverter_cap_kw"])
    for r in rr
]

y = np.arange(len(values))

axes[0, 0].barh(
    y,
    values,
    color=[
        TEAL if v >= 96.268615
        else ORANGE
        for v in values
    ]
)

axes[0, 0].axvline(
    96.26861545456165,
    color=RED,
    linestyle="--",
    linewidth=1.2,
    label="Required: 96.27 kW"
)

axes[0, 0].set_yticks(y, labels)
axes[0, 0].invert_yaxis()
axes[0, 0].set_xlim(0, 142)
axes[0, 0].set_xlabel("Available active power (kW)")
axes[0, 0].legend(loc="lower right")

panel(
    axes[0, 0],
    "(a) Inverter operating limits"
)

style(axes[0, 0], "x")

values = [
    float(r["delivered_dc_kwh"])
    for r in rr
]

axes[0, 1].barh(
    y,
    values,
    color=[
        TEAL if v >= 20-1e-8
        else ORANGE
        for v in values
    ]
)

axes[0, 1].axvline(
    20,
    color=RED,
    linestyle="--",
    linewidth=1.2
)

axes[0, 1].set_yticks(y, labels)
axes[0, 1].invert_yaxis()
axes[0, 1].set_xlim(0, 23)
axes[0, 1].set_xlabel("Delivered energy (kWh)")

for i, value in enumerate(values):

    axes[0, 1].text(
        value+.25, i,
        f"{value:.2f}",
        va="center",
        fontsize=8
    )

panel(
    axes[0, 1],
    "(b) 20-kWh service"
)

style(axes[0, 1], "x")

architectures = [
    (3, 50),
    (6, 25),
    (4, 50)
]

x = np.arange(3)

for i, (factor, label, color) in enumerate([
    (1.0, "Nominal", TEAL),
    (.8, "20% derating", ORANGE)
]):

    vals = []

    for n, m in architectures:

        matches = [
            r for r in module
            if int(r["target_kwh"]) == 30
            and int(r["modules"]) == n
            and float(r["module_kw"]) == m
            and abs(
                float(r["thermal_factor"])-factor
            ) < 1e-9
        ]

        require(len(matches) == 1, "Module selection")

        vals.append(
            float(
                matches[0]["available_n_minus_one_dc_kw"]
            )
        )

    axes[1, 0].bar(
        x+(i-.5)*.34,
        vals,
        width=.31,
        color=color,
        label=label
    )

axes[1, 0].axhline(
    120,
    color=RED,
    linestyle="--",
    linewidth=1.2
)

axes[1, 0].set_xticks(
    x,
    ["3 x 50", "6 x 25", "4 x 50"]
)

axes[1, 0].set_xlabel("Module architecture (kW)")
axes[1, 0].set_ylabel("Remaining dc power (kW)")
axes[1, 0].set_ylim(0, 180)
axes[1, 0].legend(loc="upper left")

panel(
    axes[1, 0],
    "(c) Single-module loss"
)

style(axes[1, 0])

targets = [10, 15, 20, 25, 30]

rr = [
    one(
        threshold,
        target_kwh=z,
        quantile="P95"
    )
    for z in targets
]

for field, label, color, marker in [
    ("exact_pct", "Exact target", NAVY, "o"),
    ("tolerance_0p1_pct", "0.1 kWh shortfall", TEAL, "s"),
    ("tolerance_1_pct", "1 kWh shortfall", ORANGE, "^")
]:

    axes[1, 1].plot(
        targets,
        [float(r[field]) for r in rr],
        marker=marker,
        color=color,
        linewidth=1.4,
        label=label
    )

axes[1, 1].set_xticks(targets)
axes[1, 1].set_ylim(0, 108)
axes[1, 1].set_xlabel("Vehicle energy target (kWh)")
axes[1, 1].set_ylabel("Feasible configurations (%)")
axes[1, 1].legend(loc="upper right")

panel(
    axes[1, 1],
    "(d) Completion threshold"
)

style(axes[1, 1])

save(
    fig,
    "FigD_Converter_Design",
    (
        "Deterministic power-electronics design examples. "
        "Panels (a) and (b) show available continuous active "
        "power and delivered vehicle energy for the 20-kWh "
        "linear-interpolated p95 reference, with 40 kWh usable "
        "storage. Panel (c) compares remaining module dc power "
        "after one module is lost. The 120-kW line denotes a "
        "30-kWh, 15-minute vehicle-side target. Panel (d) "
        "illustrates the sensitivity of deterministic configuration "
        "fractions to allowable energy shortfalls. These fractions "
        "are not empirical success probabilities. The operating "
        "envelopes are illustrative and not hardware measurements "
        "or transient stability tests."
    ),
    [
        "stage14c/design_examples.csv",
        "stage14c/modular_n_minus_one_design.csv",
        "stage14d/service_threshold_sensitivity.csv"
    ]
)


# ================================================================
# 02. CONSISTENT RESERVE SIZING TABLE
# ================================================================

quantiles = read(
    A / "consistent_reserve_quantiles.csv"
)

table = []

for target_kwh in (10, 15, 20, 25, 30):

    p50 = one(
        quantiles,
        target_vehicle_kwh=target_kwh,
        quantile="P50"
    )

    p95 = one(
        quantiles,
        target_vehicle_kwh=target_kwh,
        quantile="P95"
    )

    table.append({
        "vehicle_target_kwh": target_kwh,
        "eligible_sessions": p50["eligible_n"],
        "supported_sessions": 435,
        "usable_storage_p50_kwh":
            p50["usable_battery_kwh_with_2kw_aux"],
        "usable_storage_p95_kwh":
            p95["usable_battery_kwh_with_2kw_aux"],
        "inverter_p50_kw":
            p50["inverter_kw_with_2kw_aux"],
        "inverter_p95_kw":
            p95["inverter_kw_with_2kw_aux"]
    })

write_table(
    "Service_Reference_Requirements.csv",
    table
)

shutil.copyfile(
    D / "service_threshold_sensitivity.csv",
    TABLES / "Service_Threshold_Sensitivity.csv"
)

shutil.copyfile(
    A / "spatial_paired_uncertainty.csv",
    TABLES / "Spatial_Reserve_Uncertainty.csv"
)


# ================================================================
# 03. FIGURE CAPTIONS AND CONTACT SHEET
# ================================================================

require(len(REGISTRY) == 4, "Figure count")

captions = [
    "# Publication figure captions\n",
    (
        "Provisional figure identifiers; final article numbering "
        "will be assigned during manuscript composition.\n"
    )
]

for r in REGISTRY:

    captions.append(
        "## " + r["figure"] + "\n\n"
        + r["caption"] + "\n"
    )

(OUT / "Figure_Captions.md").write_text(
    "\n".join(captions),
    encoding="utf-8"
)

with (OUT / "figure_registry.csv").open(
    "w", newline="", encoding="utf-8"
) as f:

    w = csv.DictWriter(
        f,
        fieldnames=list(REGISTRY[0])
    )

    w.writeheader()
    w.writerows(REGISTRY)

cell_w = 1200
cell_h = 900

sheet = Image.new(
    "RGB",
    (2*cell_w, 2*cell_h),
    "white"
)

draw = ImageDraw.Draw(sheet)

for i, r in enumerate(REGISTRY):

    with Image.open(
        FIG/"png"/f"{r['figure']}.png"
    ) as im:

        preview = ImageOps.contain(
            im.convert("RGB"),
            (cell_w-40, cell_h-60)
        )

        ox = (i % 2)*cell_w
        oy = (i // 2)*cell_h

        sheet.paste(
            preview,
            (
                ox+(cell_w-preview.width)//2,
                oy+30
            )
        )

        draw.text(
            (ox+20, oy+10),
            r["figure"],
            fill=NAVY
        )

sheet.save(
    OUT / "Figure_Contact_Sheet.png",
    optimize=True
)

summary = {
    "status": "PUBLICATION_ASSETS_CREATED",
    "figures": len(REGISTRY),
    "figure_format_files": 12,
    "tables": len(list(TABLES.glob("*.csv"))),
    "raster_dpi": 600,
    "manual_visual_inspection": "PENDING",
    "final_article_numbering": "PENDING"
}

(OUT / "figure_summary.json").write_text(
    json.dumps(summary, indent=2)+"\n",
    encoding="utf-8"
)

print(
    "PUBLICATION ASSETS:",
    json.dumps(summary),
    flush=True
)

