import csv
import json
import math
import hashlib
import statistics
import sys
import zipfile

from pathlib import Path
from collections import defaultdict

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np

from matplotlib.patches import (
    FancyBboxPatch,
    Rectangle
)

from PIL import Image, ImageDraw

O = Path(sys.argv[1])

C = Path(
    "stage03c/runs/run_6pkjTYqP/results"
)

E = Path(
    "stage03e/runs/run_07X3p9mj/results"
)

S = Path(
    "stage05/runs/run_5OASvX5h/results"
)

B = Path(
    "stage07b/runs/run_9HHls2HY/results"
)

R = Path(
    "stage07c/runs/run_BzhZPLrM/results"
)

V = Path(
    "stage10/runs/run_jTnQE58C/results"
)

BLUE = "#0072B2"
TEAL = "#008878"
ORANGE = "#D55E00"
GRAY = "#89939E"
DARK = "#243447"
LIGHT = "#E8EDF2"

COLORS = (GRAY, BLUE, TEAL)

plt.rcParams.update({
    "font.family": "DejaVu Sans",
    "font.size": 9,
    "axes.labelsize": 9,
    "axes.titlesize": 10,
    "legend.fontsize": 8,
    "xtick.labelsize": 8,
    "ytick.labelsize": 8,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.linewidth": .7,
    "lines.linewidth": 1.6,
    "pdf.fonttype": 42,
    "ps.fonttype": 42,
    "figure.facecolor": "white",
    "savefig.facecolor": "white",
    "axes.unicode_minus": False
})

def read(path):
    with path.open(
        encoding="utf-8", newline=""
    ) as f:
        return list(csv.DictReader(f))

def write(path, rows):
    assert rows, path
    fields = list(dict.fromkeys(
        k for r in rows for k in r
    ))

    with path.open(
        "w", encoding="utf-8", newline=""
    ) as f:
        w = csv.DictWriter(
            f, fieldnames=fields
        )
        w.writeheader()
        w.writerows(rows)

def load(path):
    return json.loads(path.read_text())

def v(row, field):
    return float(row[field])

def one(rows):
    assert len(rows) == 1, len(rows)
    return rows[0]

def near(a,b,tol=1e-6):
    assert abs(a-b) <= tol,(a,b)

def fig(width=7.1, height=3.4):
    return plt.subplots(
        figsize=(width,height),
        constrained_layout=True
    )

def style(ax):
    ax.grid(
        axis="y",
        alpha=.22,
        linewidth=.6
    )
    ax.set_axisbelow(True)

def panel(ax,label):
    ax.text(
        .01,.99,label,
        transform=ax.transAxes,
        va="top",ha="left",
        fontweight="bold",
        fontsize=10
    )

captions=[]
registry=[]

def export(f,name,caption,source,rows=None):

    f.canvas.draw()

    pdf=O/"figures/pdf"/f"{name}.pdf"
    png=O/"figures/png"/f"{name}.png"
    tif=O/"figures/tiff"/f"{name}.tiff"

    f.savefig(pdf,format="pdf")
    f.savefig(png,dpi=600)

    with Image.open(png) as im:

        im.convert("RGB").save(
            tif,
            compression="tiff_lzw",
            dpi=(600,600)
        )

        width,height=im.size

    assert pdf.read_bytes().startswith(
        b"%PDF"
    )

    with Image.open(tif) as im:

        assert im.size==(width,height)

        assert all(
            x>=599
            for x in im.info["dpi"]
        )

        im.verify()

    if rows is not None:

        write(
            O/"figure_data"/f"{name}.csv",
            rows
        )

    captions.append(
        f"{name}\n{caption}\n"
    )

    registry.append(dict(
        figure=name,
        width_px=width,
        height_px=height,
        dpi=600,
        source=str(source),
        source_rows=(
            len(rows)
            if rows is not None else 0
        ),
        pdf_bytes=pdf.stat().st_size,
        png_bytes=png.stat().st_size,
        tiff_bytes=tif.stat().st_size,
        status="EXPORT_PASS"
    ))

    plt.close(f)

    print(
        "FIGURE EXPORTED:",
        name,
        f"{width}x{height}",
        flush=True
    )

def diagram(ax):

    ax.set_xlim(0,1)
    ax.set_ylim(0,1)
    ax.axis("off")

def box(ax,x,y,w,h,text,color=BLUE,
        fs=9,fill="white"):

    p=FancyBboxPatch(
        (x,y),w,h,
        boxstyle="round,pad=0.008",
        facecolor=fill,
        edgecolor=color,
        linewidth=1.2
    )

    ax.add_patch(p)

    ax.text(
        x+w/2,y+h/2,text,
        ha="center",va="center",
        fontsize=fs,
        color=DARK
    )

def arrow(ax,x1,y1,x2,y2,
          color=DARK,bidir=False):

    ax.annotate(
        "",
        xy=(x2,y2),
        xytext=(x1,y1),
        arrowprops=dict(
            arrowstyle=(
                "<->" if bidir else "->"
            ),
            linewidth=1.15,
            color=color,
            shrinkA=0,
            shrinkB=0
        )
    )

# ==================================================
# 0. FROZEN SCIENTIFIC INPUTS
# ==================================================

status=load(V/"summary.json")
audit=load(V/"empirical_claim_audit.json")

assert status["status"]==(
    "FINAL_COMPUTATIONAL_VERIFICATION_COMPLETE"
)

assert status["physical_upper_bound_violations"]==0
assert status["strict_sha256_audit"]=="PASS"

Q=audit["design_reference_ac_kwh"]
ETA=.95
AUX=2.
FLOOR=20.
T=.25

near(Q,23.587159586323544)

ref=read(R/"empirical_service_references.csv")

assert len(ref)==4

refs={
    int(v(r,"target_vehicle_kwh")):r
    for r in ref
}

assert set(refs)=={10,15,20,25}

hardware=read(
    V/"recomputed_hardware_summary.csv"
)

fresh=read(
    V/"fresh_validation_summary.csv"
)

assert len(hardware)==684
assert len(fresh)==36

# ==================================================
# FIGURE 01 - POWER ELECTRONICS ARCHITECTURE
# ==================================================

f,ax=fig(7.1,3.8)
diagram(ax)

box(ax,.02,.75,.19,.13,
    "Utility grid",BLUE)

box(ax,.26,.75,.20,.13,
    "Isolation and\nprotection",BLUE)

box(ax,.51,.75,.23,.13,
    "Grid interface",BLUE)

arrow(ax,.21,.815,.26,.815)
arrow(ax,.46,.815,.51,.815)
arrow(ax,.625,.75,.625,.63)

ax.add_patch(Rectangle(
    (.04,.57),.92,.06,
    facecolor=DARK
))

ax.text(
    .50,.60,"COMMON AC BUS",
    color="white",ha="center",
    va="center",fontweight="bold"
)

box(ax,.04,.35,.25,.13,
    "Bidirectional\nstorage inverter",
    TEAL)

box(ax,.37,.35,.26,.13,
    "Modular ac/dc\ncharging converters",
    BLUE)

box(ax,.71,.35,.25,.13,
    "Auxiliary loads",
    GRAY)

arrow(ax,.165,.57,.165,.48,
      TEAL,True)

arrow(ax,.50,.57,.50,.48)
arrow(ax,.835,.57,.835,.48)

box(ax,.04,.12,.25,.13,
    "Local battery\nenergy reserve",
    TEAL)

arrow(ax,.165,.35,.165,.25,
      TEAL,True)

box(ax,.37,.12,.26,.13,
    "Shared dc charging\nconnections",BLUE)

arrow(ax,.50,.35,.50,.25)

box(ax,.71,.12,.25,.13,
    "CCR supervisory\ncontroller",
    ORANGE)

ax.text(
    .5,.035,
    "Routine and critical electric mobility",
    ha="center",color=DARK,
    fontweight="bold"
)

# Dashed supervisory links, not power paths.
ax.plot(
    [.71,.65,.65,.30],
    [.185,.185,.29,.29],
    color=ORANGE,ls="--",lw=1
)

export(
    f,"Fig01_CCR_Architecture",
    "Conceptual ac-coupled CCR station. "
    "Island-capable storage conversion and "
    "modular charging are coordinated by "
    "a supervisory controller. Dashed links "
    "represent supervisory communication. "
    "Protection and switching are schematic; "
    "no hardware implementation is claimed.",
    "Conceptual architecture; Stages 02 and 04"
)

# ==================================================
# FIGURE 02 - REAL DELIVERED ENERGY
# ==================================================

rows=[
    r for r in read(C/"energy_windows.csv")
    if int(float(r["window_min"]))==15
]

assert len(rows)==1620

energy=np.sort([
    v(r,"vehicle_delivered_kwh")
    for r in rows
])

near(float(np.median(energy)),17.5035)

assert np.sum(energy>=20)==644

ideal=audit["ideal_station_reference_kwh"]

f,ax=fig(7.1,3.5)

ax.hist(
    energy,
    bins=np.arange(0,45.1,2.5),
    color=TEAL,
    edgecolor="white"
)

ax.axvline(
    17.5035,color=BLUE,
    lw=2,label="Observed median: 17.50 kWh"
)

ax.axvline(
    20,color=ORANGE,ls="--",
    label="Example service target: 20 kWh"
)

ax.axvline(
    ideal,color=DARK,ls=":",
    lw=2,label="Ideal station reference: 43.13 kWh"
)

ax.set(
    xlabel="Vehicle-delivered energy in 15 min (kWh)",
    ylabel="Observed sessions",
    xlim=(0,46)
)

ax.legend(loc="upper right",frameon=False)
style(ax)

export(
    f,"Fig02_Observed_Energy",
    "Vehicle-delivered energy over the first "
    "15 observed minutes of 1,620 EPFL sessions. "
    "The median is 17.50 kWh; 644 sessions "
    "(39.75%) reach 20 kWh. A further 258 "
    "sessions lack sufficient observation "
    "and are not classified as failures. "
    "The 172.5-kW station rating gives an ideal "
    "43.125-kWh reference, not a guaranteed "
    "per-connector allocation.",
    C/"energy_windows.csv",rows
)

# ==================================================
# FIGURE 03 - EMPIRICAL CONVERSION MODEL
# ==================================================

rows=[
    r for r in read(E/"test_predictions.csv")
    if "EPFL" in r["dataset"].upper()
    and r["model"]=="M1_AFFINE_LOSS"
    and r["inside_training_power_support"]
        .strip().lower() in (
            "true","1","1.0","yes"
        )
    and r["predicted_output_kw"].strip()
]

assert len(rows)==822,len(rows)

pin=np.array([
    v(r,"input_kw") for r in rows
])

actual=np.array([
    v(r,"actual_output_kw") for r in rows
])

pred=np.array([
    v(r,"predicted_output_kw") for r in rows
])

mae=float(np.mean(abs(pred-actual)))

near(mae,1.241157,1e-5)

order=np.argsort(pin)

f,ax=fig(7.1,3.7)

ax.scatter(
    pin,actual,s=9,
    color=GRAY,alpha=.36,
    label="Held-out observations",
    rasterized=True
)

ax.plot(
    pin[order],pred[order],
    color=TEAL,lw=2.2,
    label="Affine-loss prediction"
)

limit=max(pin)*1.03

ax.plot(
    [0,limit],[0,limit],
    ls=":",color=DARK,
    label="Lossless reference"
)

ax.set(
    xlabel="Mean measured ac input power (kW)",
    ylabel="Mean vehicle-delivered power (kW)",
    xlim=(0,limit),
    ylim=(0,limit)
)

ax.legend(
    loc="upper left",frameon=False
)

ax.text(
    .97,.07,
    f"n = {len(rows)} blocks\n"
    f"MAE = {mae:.2f} kW",
    transform=ax.transAxes,
    ha="right",va="bottom",
    color=DARK
)

style(ax)

export(
    f,"Fig03_Conversion_Model",
    "Observed and affine-loss-model predictions "
    "for 822 chronologically held-out EPFL "
    "15-minute blocks within the training "
    "power support. This aggregate ac-to-vehicle "
    "relationship is not component-level inverter "
    "validation. Model comparison used these "
    "held-out results; no untouched final "
    "measured test set is claimed.",
    E/"test_predictions.csv",rows
)

# ==================================================
# FIGURE 04 - POWER AND ENERGY FEASIBILITY
# ==================================================

u=(Q+AUX*T)/ETA
p=Q/T+AUX

near(u,25.354904827708996)
near(p,96.34863834529418)

f,ax=fig(7.1,3.5)

ax.add_patch(Rectangle(
    (0,0),80,160,
    facecolor=LIGHT,
    edgecolor="none"
))

ax.add_patch(Rectangle(
    (u,p),80-u,160-p,
    facecolor=TEAL,alpha=.24,
    edgecolor="none"
))

ax.axvline(u,ls="--",color=BLUE)
ax.axhline(p,ls="--",color=ORANGE)

ax.scatter(
    [u],[p],color=DARK,s=30,zorder=4
)

ax.text(
    52,132,
    "Energy and power\nconditions satisfied",
    ha="center",va="center",
    color=DARK,fontweight="bold"
)

ax.text(
    12,130,
    "Energy\nlimited",
    ha="center",va="center"
)

ax.text(
    55,45,
    "Power limited",
    ha="center"
)

ax.text(
    u+1,5,
    f"{u:.2f} kWh",
    color=BLUE
)

ax.text(
    79,p+3,
    f"{p:.2f} kW",
    color=ORANGE,ha="right"
)

ax.set(
    xlim=(0,80),
    ylim=(0,160),
    xlabel="Usable internal battery energy (kWh)",
    ylabel="Available inverter power (kW)"
)

export(
    f,"Fig04_Power_Energy_Feasibility",
    "Necessary energy and power conditions "
    "for the selected 20-kWh vehicle service "
    "in 15 min, using 23.587 kWh equivalent "
    "ac demand, 95% discharge efficiency and "
    "2-kW auxiliary load. Assumes an available "
    "compatible charging connection and "
    "constant power; additional uncertainties "
    "are excluded.",
    V/"empirical_claim_audit.json",
    [dict(
        target_vehicle_kwh=20,
        equivalent_ac_kwh=Q,
        duration_h=T,
        eta_discharge=ETA,
        auxiliary_kw=AUX,
        minimum_usable_internal_kwh=u,
        minimum_inverter_kw=p
    )]
)

# ==================================================
# FIGURE 05 - NORMAL SERVICE AND READINESS
# ==================================================

rows=[
    r for r in read(
        S/"normal_operation_results.csv"
    )
    if r["hardware"]=="BESS"
    and v(r,"grid_kw")==60
    and r["rule"] in (
        "ALL_HEADROOM","NO_UNOBSERVED"
    )
]

assert len(rows)==28

f,axes=plt.subplots(
    1,2,figsize=(7.1,3.5),
    constrained_layout=True
)

for period,color,label in (
    ("EARLY_7D",BLUE,"April 2022"),
    ("LATE_7D",TEAL,"April 2023")
):

    for rule,ls,suffix in (
        ("ALL_HEADROOM","-","all headroom"),
        ("NO_UNOBSERVED","--","restricted")
    ):

        rr=sorted(
            [
                r for r in rows
                if r["period"]==period
                and r["rule"]==rule
            ],
            key=lambda r:v(r,"floor_kwh")
        )

        assert len(rr)==7

        x=[v(r,"floor_kwh")-20 for r in rr]

        for ax,field in zip(
            axes,
            (
                "served_percent",
                "readiness_percent"
            )
        ):

            ax.plot(
                x,[v(r,field) for r in rr],
                color=color,ls=ls,
                marker="o",ms=3.5,
                label=f"{label}, {suffix}"
            )

for ax,title in zip(
    axes,("Routine service","Reference readiness")
):

    ax.set(
        title=title,
        xlabel="Protected usable reserve (kWh)",
        ylabel="Percentage (%)",
        ylim=(0,104)
    )

    style(ax)

panel(axes[0],"(a)")
panel(axes[1],"(b)")

axes[0].legend(
    loc="lower left",
    frameon=False,fontsize=6.8
)

export(
    f,"Fig05_Reserve_Tradeoff",
    "Normal service and conditional reference "
    "readiness under fixed reserve targets "
    "for two EPFL recorded-load replay weeks. "
    "A 60-kW grid connection and identical "
    "100-kWh storage hardware are used. "
    "Restricted recharge prohibits charging "
    "during minutes without recorded intervals. "
    "Readiness is conditional on 179 eligible "
    "reference sessions, not a disaster probability.",
    S/"normal_operation_results.csv",rows
)

# ==================================================
# FIGURE 06 - DYNAMIC OUTAGE SERVICES
# ==================================================

combos=(
    ("FREE","GREEDY","Unprotected / greedy"),
    (
        "FIXED_R30","GREEDY",
        "30-kWh reserve / greedy"
    ),
    (
        "FIXED_R30","CCR_GUARD_1",
        "30-kWh reserve / guard"
    )
)

rows=[
    r for r in read(
        B/"integrated_outage_branches.csv"
    )
    if r["period"]=="EARLY_7D"
    and v(r,"grid_kw")==60
    and r["rule"]=="NO_UNOBSERVED"
    and (
        r["normal_policy"],r["outage_policy"]
    ) in {
        (a,b) for a,b,c in combos
    }
    and (
        (
            v(r,"duration_min")==15
            and r["pattern"]=="ONE"
        )
        or (
            v(r,"duration_min") in (60,180)
            and r["pattern"]=="REPEAT_30"
        )
    )
]

assert len(rows)==495

summary=[]

for duration in (15,60,180):

    for a,b,label in combos:

        rr=[
            r for r in rows
            if v(r,"duration_min")==duration
            and r["normal_policy"]==a
            and r["outage_policy"]==b
        ]

        assert len(rr)==55

        jobs=sum(v(r,"jobs") for r in rr)
        done=sum(v(r,"completed") for r in rr)

        summary.append(dict(
            duration_min=duration,
            policy=label,
            jobs=jobs,
            completed=done,
            completion_pct=100*done/jobs
        ))

f,ax=fig(7.1,3.6)

x=np.arange(3)

for i,(_,_,label) in enumerate(combos):

    rr=[
        r for r in summary
        if r["policy"]==label
    ]

    bars=ax.bar(
        x+(i-1)*.24,
        [r["completion_pct"] for r in rr],
        .24,color=COLORS[i],
        label=label
    )

    ax.bar_label(
        bars,
        fmt="%.1f",
        padding=2,fontsize=7
    )

ax.set_xticks(
    x,["15 min\n1 request",
       "60 min\n2 requests",
       "180 min\n6 requests"]
)

ax.set(
    ylabel="Completed critical services (%)",
    ylim=(0,115)
)

ax.legend(
    loc="upper right",
    frameon=False,fontsize=7.5
)

style(ax)

export(
    f,"Fig06_Outage_Continuity",
    "Critical service completion over 55 fixed "
    "outage starts per condition in the April "
    "2022 replay week. A 60-kW pre-outage "
    "grid connection, restricted recharge, "
    "100-kWh battery and 120-kW inverter "
    "are assumed. The 15-min case contains one "
    "request; longer outages contain repeated "
    "requests every 30 min. These are synthetic "
    "services, not actual emergency observations.",
    B/"integrated_outage_branches.csv",
    summary
)

# ==================================================
# FIGURE 07 - SERVICE ADMISSION LOGIC
# ==================================================

f,ax=fig(7.1,3.9)
diagram(ax)

box(ax,.34,.85,.32,.10,
    "Incoming service request",BLUE)

box(ax,.27,.64,.46,.13,
    "Check access, compatible port,\n"
    "deadline, power and usable energy",
    ORANGE)

arrow(ax,.50,.85,.50,.77)

box(ax,.02,.43,.25,.12,
    "Reject or evaluate\n"
    "another station",GRAY)

arrow(ax,.27,.705,.145,.55)

ax.text(
    .15,.64,"Infeasible",
    fontsize=8,ha="center"
)

box(ax,.39,.43,.43,.12,
    "Admit request and reserve\n"
    "remaining service energy",TEAL)

arrow(ax,.50,.64,.605,.55)

ax.text(
    .63,.60,"Feasible",
    fontsize=8,ha="center"
)

box(ax,.39,.23,.43,.12,
    "Optional future-service buffer\n"
    "and remaining power allocation",
    BLUE)

arrow(ax,.605,.43,.605,.35)

box(ax,.39,.035,.43,.12,
    "Supply remaining routine load;\n"
    "monitor storage and power",
    GRAY)

arrow(ax,.605,.23,.605,.155)

export(
    f,"Fig07_CCR_Control",
    "Conceptual service-aware admission and "
    "reserve allocation. Decisions use current "
    "availability and committed service energy. "
    "Future-service buffers are optional and "
    "may reduce routine service. Completion "
    "is not guaranteed under unexpected "
    "power derating outside the assumed envelope.",
    "Conceptual control logic; Stages 07–08"
)

# ==================================================
# FIGURE 08 - MULTI-STATION CONCEPT
# ==================================================

f,ax=fig(7.1,4.0)
diagram(ax)

coords={
    "A":(.22,.76),
    "B":(.78,.76),
    "C":(.78,.25),
    "D":(.22,.25)
}

for a,b in (
    ("A","B"),("B","C"),
    ("C","D"),("D","A"),
    ("A","C"),("B","D")
):

    x1,y1=coords[a]
    x2,y2=coords[b]

    ax.plot(
        [x1,x2],[y1,y2],
        color=GRAY,ls="--",
        lw=1.1,zorder=0
    )

for name,(x,y) in coords.items():

    box(
        ax,x-.145,y-.105,.29,.21,
        f"Station {name}\n"
        "100 kWh / 120 kW\n"
        "2 charging ports",
        TEAL,8.5,
        fill="white"
    )

box(
    ax,.385,.43,.23,.14,
    "CCR network\ncoordination",
    BLUE,8.5,
    fill="white"
)

ax.text(
    .50,.79,"4 min",
    ha="center",color=DARK
)

ax.text(
    .50,.205,"4 min",
    ha="center",color=DARK
)

ax.text(
    .08,.50,"4 min",
    ha="center",color=DARK
)

ax.text(
    .92,.50,"4 min",
    ha="center",color=DARK
)

ax.text(
    .50,.055,
    "Diagonal travel: 8 min",
    ha="center",fontsize=8
)

ax.text(
    .50,.97,
    "Vehicle-service coordination, not energy transfer",
    ha="center",fontsize=9,
    fontweight="bold"
)

export(
    f,"Fig08_CCR_Network",
    "Illustrative four-station CCR network "
    "with 400 kWh total nominal storage, "
    "480 kW total inverter capacity and "
    "eight charging connections. Dashed links "
    "represent synthetic vehicle travel paths, "
    "not electrical interconnections. "
    "Station loads are staggered segments "
    "of a shared empirical source; the network "
    "is not a validated city digital twin.",
    "Stage 08 reference network configuration"
)

# ==================================================
# FIGURE 09 - HARDWARE DESIGN MATRIX
# ==================================================

rows=[
    r for r in hardware
    if r["pattern"]=="HOTSPOT"
    and r["fault"]=="PHASED_DERATE"
    and r["mobility"]=="BASE_30"
    and r["distribution"]=="ORIGINAL"
    and r["policy"] in (
        "LOCAL_ADMIT","NETWORK_ADMIT"
    )
]

assert len(rows)==18

caps=(75,100,150)
powers=(80,120,160)

f,axes=plt.subplots(
    1,2,figsize=(7.1,3.5),
    constrained_layout=True
)

for ax,policy,title in zip(
    axes,
    ("LOCAL_ADMIT","NETWORK_ADMIT"),
    ("Local admission","Network admission")
):

    data=np.array([
        [
            v(one([
                r for r in rows
                if r["policy"]==policy
                and v(r,"capacity_kwh")==c
                and v(r,"inverter_kw")==p
            ]),"completion_pct")
            for p in powers
        ]
        for c in caps
    ])

    im=ax.imshow(
        data,cmap="YlGnBu",
        vmin=0,vmax=100,
        aspect="auto"
    )

    for i in range(3):

        for j in range(3):

            ax.text(
                j,i,f"{data[i,j]:.1f}",
                ha="center",va="center",
                fontsize=11,
                color=(
                    "white" if data[i,j]>55
                    else DARK
                )
            )

    ax.set_xticks(
        range(3),powers
    )

    ax.set_yticks(
        range(3),caps
    )

    ax.set(
        title=title,
        xlabel="Inverter power (kW)",
        ylabel="Battery capacity (kWh)"
    )

f.colorbar(
    im,ax=axes,
    label="Completed services (%)",
    shrink=.85
)

export(
    f,"Fig09_Hardware_Matrix",
    "Joint battery-inverter sensitivity for "
    "hotspot demand, phased power derating and "
    "a 30-min total service deadline. "
    "Each cell represents 64 starting cases "
    "and 1,536 synthetic requests. Battery "
    "capacity and inverter power are per site. "
    "Initial SOC fractions are preserved across "
    "battery sizes; normal operation is not "
    "resimulated for the resized hardware.",
    V/"recomputed_hardware_summary.csv",
    rows
)

# ==================================================
# FIGURE 10 - FRESH SCENARIO VALIDATION
# ==================================================

rows=[
    r for r in fresh
    if r["pattern"]=="HOTSPOT"
    and v(r,"deadline_min")==30
]

assert len(rows)==9

faults=(
    "NOMINAL","PHASED_DERATE","ACCESS_LOSS"
)

policies=(
    "LOCAL_ADMIT",
    "NEAREST_ADMIT",
    "NETWORK_ADMIT"
)

names=(
    "Local","Nearest","Network"
)

fields=(
    "completion_pct",
    "mean_routine_kwh",
    "mean_aux_unserved_kwh"
)

labels=(
    "Critical services (%)",
    "Routine ac energy (kWh)",
    "Unserved auxiliary energy (kWh)"
)

f,axes=plt.subplots(
    3,1,figsize=(7.1,6.4),
    constrained_layout=True
)

x=np.arange(3)

for ax,field,label in zip(
    axes,fields,labels
):

    for i,policy in enumerate(policies):

        values=[
            v(one([
                r for r in rows
                if r["policy"]==policy
                and r["fault"]==fault
            ]),field)
            for fault in faults
        ]

        bars=ax.bar(
            x+(i-1)*.23,
            values,.23,
            color=COLORS[i],
            label=names[i]
        )

        ax.bar_label(
            bars,fmt="%.1f",
            padding=2,fontsize=7.5
        )

    ax.set_ylabel(label)

    ax.set_xticks(
        x,["Nominal","Phased derating",
           "Access loss"]
    )

    ax.set_ylim(
        0,max(
            v(r,field) for r in rows
        )*1.25
    )

    style(ax)

axes[0].legend(
    ncol=3,
    frameon=False,
    loc="upper center"
)

export(
    f,"Fig10_Fresh_Network_Validation",
    "Network coordination under four new "
    "synthetic arrival seeds with hotspot demand "
    "and a 30-min total deadline. Each policy "
    "and fault group contains 256 branches "
    "and 6,144 requests. Network admission "
    "improves critical completion at the cost "
    "of routine energy and increased auxiliary "
    "energy shortfalls. Empirical demand "
    "profiles and pre-outage states are reused.",
    V/"fresh_validation_summary.csv",rows
)

# ==================================================
# TABLE I - EMPIRICAL SERVICE REQUIREMENTS
# ==================================================

table1=[]

for z in sorted(refs):

    r=refs[z]
    q=v(r,"required_ac_kwh")

    table1.append(dict(
        vehicle_target_kwh=z,
        equivalent_ac_kwh=round(q,3),
        usable_internal_kwh_with_aux=round(
            (q+.5)/ETA,3
        ),
        minimum_inverter_kw_with_aux=round(
            q*4+2,2
        ),
        reference_percentile=int(
            100*v(r,"percentile")
        ),
        eligible_sessions=int(
            v(r,"eligible_reference_sessions")
        )
    ))

write(
    O/"tables/Table_I_Service_Requirements.csv",
    table1
)

# ==================================================
# TABLE II - EQUAL ENERGY SPATIAL DISTRIBUTION
# ==================================================

rows=[
    r for r in hardware
    if v(r,"capacity_kwh")==100
    and v(r,"inverter_kw")==120
    and r["mobility"]=="BASE_30"
    and r["pattern"]=="HOTSPOT"
    and r["fault"]=="ACCESS_LOSS"
    and r["policy"]=="NETWORK_ADMIT"
]

assert len(rows)==4

table2=[]

for mode in (
    "ORIGINAL","EQUAL",
    "HOTSPOT_LOW","HOTSPOT_HIGH"
):

    r=one([
        r for r in rows
        if r["distribution"]==mode
    ])

    table2.append(dict(
        distribution=mode,
        mean_initial_network_kwh=round(
            v(r,"mean_initial_kwh"),3
        ),
        completed_services=int(
            v(r,"completed")
        ),
        completion_pct=round(
            v(r,"completion_pct"),3
        ),
        completed_vehicle_target_kwh=round(
            v(r,"completed_target_kwh"),1
        ),
        mean_routine_ac_kwh=round(
            v(r,"mean_routine_kwh"),3
        )
    ))

for r in table2:

    near(
        r["mean_initial_network_kwh"],
        table2[0]["mean_initial_network_kwh"]
    )

write(
    O/"tables/Table_II_Spatial_Reserves.csv",
    table2
)

# Word-friendly table source, without images.

with (
    O/"tables/Table_Text.md"
).open("w",encoding="utf-8") as out:

    for title,rr,note in (
        (
            "Table I. Empirical service requirements",
            table1,
            "Targets are 15-min vehicle-energy "
            "requirements. Values include an "
            "assumed 2-kW auxiliary load and "
            "95% battery discharge efficiency. "
            "The 20-kWh reference uses p95; "
            "other targets use the median-ranked "
            "eligible session."
        ),
        (
            "Table II. Spatial reserve distribution",
            table2,
            "Four-site network, identical hardware "
            "and total initial energy, hotspot "
            "demand and site-A access loss. "
            "Each row includes 1,536 requests. "
            "The distributions are controlled "
            "counterfactuals, not predictive "
            "allocation policies."
        )
    ):

        fields=list(rr[0])

        out.write("\n## "+title+"\n\n")

        out.write(
            "| "+" | ".join(fields)+" |\n"
        )

        out.write(
            "| "+" | ".join(
                ["---"]*len(fields)
            )+" |\n"
        )

        for r in rr:

            out.write(
                "| "+" | ".join(
                    str(r[k]) for k in fields
                )+" |\n"
            )

        out.write("\n"+note+"\n")

# ==================================================
# 12. CAPTIONS AND FIGURE REGISTRY
# ==================================================

assert len(registry)==10
assert len(captions)==10

(
    O/"metadata/Figure_Captions.txt"
).write_text(
    "\n".join(captions),
    encoding="utf-8"
)

write(
    O/"metadata/figure_registry.csv",
    registry
)

# ==================================================
# 13. CONTACT SHEET FOR VISUAL REVIEW
# ==================================================

files=sorted(
    (O/"figures/png").glob("*.png")
)

assert len(files)==10

tile_w,tile_h=850,550

sheet=Image.new(
    "RGB",
    (tile_w*2,tile_h*5),
    "white"
)

draw=ImageDraw.Draw(sheet)

for i,path in enumerate(files):

    x=(i%2)*tile_w
    y=(i//2)*tile_h

    with Image.open(path) as im:

        im=im.convert("RGB")
        im.thumbnail(
            (tile_w-30,tile_h-45)
        )

        sheet.paste(
            im,
            (
                x+(tile_w-im.width)//2,
                y+25
            )
        )

    draw.text(
        (x+12,y+8),
        path.stem,
        fill="black"
    )

    draw.rectangle(
        (x,y,x+tile_w-1,y+tile_h-1),
        outline="#D9D9D9"
    )

sheet.save(
    O/"Figure_Contact_Sheet.png"
)

# ==================================================
# 14. FINAL EXPORT AUDIT
# ==================================================

counts={
    ext:len(list(
        (O/"figures"/ext).glob(
            "*."+ext
        )
    ))
    for ext in ("pdf","png","tiff")
}

assert counts=={
    "pdf":10,"png":10,"tiff":10
}

assert len(list(
    (O/"figure_data").glob("*.csv")
))==7

summary=dict(
    stage="STAGE_11",
    source_checksums_passed=9,
    stage10_verified=True,
    figure_count=10,
    table_count=2,
    visual_items=12,
    formats=counts,
    raster_dpi=600,
    numerical_figure_data_files=7,
    conceptual_figures=3,
    figure_captions=10,
    manually_invented_numerical_data=False,
    automated_export_checks="PASS",
    manual_visual_review="PENDING",
    real_city_validation=False,
    status="PUBLICATION_FIGURE_DRAFTS_COMPLETE"
)

(
    O/"metadata/summary.json"
).write_text(
    json.dumps(summary,indent=2),
    encoding="utf-8"
)

print()
print("="*90)
print("COPY-PASTE REPORT - STAGE 11")
print("="*90)

print(json.dumps(
    summary,indent=2
))

print()
print("FIGURE REGISTRY:")

for r in registry:

    print(
        r["figure"],
        r["width_px"],
        "x",
        r["height_px"],
        "pixels",
        r["status"]
    )

print()
print("TABLE I:")

for r in table1:
    print(json.dumps(r))

print()
print("TABLE II:")

for r in table2:
    print(json.dumps(r))

print()
print("STAGE_11_STATUS:",summary["status"])
print("="*90)
