import csv
import json
import math
from dataclasses import dataclass, asdict, replace
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "results"
OUT.mkdir(exist_ok=True)

TOL = 1e-8


@dataclass(frozen=True)
class Scenario:
    name: str
    grid_kw: float = 150.0
    grid_connected: bool = True
    island_ready: bool = False

    pv_bus_kw: float = 0.0

    active_modules: int = 3
    module_kw: float = 50.0

    eta_grid: float = 0.97
    eta_battery: float = 0.95
    eta_output: float = 0.98

    auxiliary_kw: float = 2.0
    vehicle_accept_kw: float = 120.0

    battery_capacity_kwh: float = 0.0
    battery_initial_kwh: float = 0.0
    battery_floor_kwh: float = 0.0
    battery_discharge_kw: float = 0.0

    accessible: bool = True
    duration_min: int = 15
    required_kwh: float = 20.0


def simulate(s):
    # Parameter validation
    assert 0 <= s.active_modules <= 3
    assert s.duration_min > 0

    for value in (
        s.grid_kw, s.pv_bus_kw, s.module_kw,
        s.auxiliary_kw, s.vehicle_accept_kw,
        s.battery_discharge_kw, s.required_kwh
    ):
        assert value >= 0

    for eta in (
        s.eta_grid, s.eta_battery, s.eta_output
    ):
        assert 0 < eta <= 1

    assert (
        0 <= s.battery_floor_kwh
        <= s.battery_initial_kwh
        <= s.battery_capacity_kwh
    )

    dt = 1.0 / 60.0
    stored = s.battery_initial_kwh

    totals = {
        "grid_input_kwh": 0.0,
        "pv_bus_input_kwh": 0.0,
        "battery_withdrawn_kwh": 0.0,
        "vehicle_energy_kwh": 0.0,
        "auxiliary_energy_kwh": 0.0,
        "auxiliary_unserved_kwh": 0.0,
        "grid_loss_kwh": 0.0,
        "battery_loss_kwh": 0.0,
        "output_loss_kwh": 0.0
    }

    trace = []
    max_balance_error = 0.0

    for minute in range(s.duration_min):
        energized = (
            s.grid_connected or s.island_ready
        )

        converter_limit = (
            s.active_modules * s.module_kw
        )

        target_kw = (
            min(
                converter_limit,
                s.vehicle_accept_kw
            )
            if energized and s.accessible
            else 0.0
        )

        aux_request_kw = (
            s.auxiliary_kw if energized else 0.0
        )

        bus_demand_kw = (
            aux_request_kw
            + target_kw / s.eta_output
        )

        # Source dispatch:
        # PV first, grid second, battery third.
        pv_available = (
            s.pv_bus_kw if energized else 0.0
        )

        grid_available = (
            s.grid_kw * s.eta_grid
            if s.grid_connected else 0.0
        )

        pv_used = min(
            pv_available, bus_demand_kw
        )

        grid_bus_used = min(
            grid_available,
            max(0.0, bus_demand_kw - pv_used)
        )

        battery_available = max(
            0.0,
            stored - s.battery_floor_kwh
        )

        battery_internal_limit = min(
            s.battery_discharge_kw,
            battery_available / dt
        )

        battery_bus_limit = (
            battery_internal_limit
            * s.eta_battery
            if energized else 0.0
        )

        battery_bus_used = min(
            battery_bus_limit,
            max(
                0.0,
                bus_demand_kw
                - pv_used
                - grid_bus_used
            )
        )

        battery_internal_kw = (
            battery_bus_used / s.eta_battery
        )

        battery_withdrawn = (
            battery_internal_kw * dt
        )

        stored -= battery_withdrawn

        assert (
            stored >= s.battery_floor_kwh - TOL
        )

        bus_supply_kw = (
            pv_used
            + grid_bus_used
            + battery_bus_used
        )

        # Auxiliary services receive priority.
        aux_served_kw = min(
            aux_request_kw,
            bus_supply_kw
        )

        output_input_kw = max(
            0.0,
            bus_supply_kw - aux_served_kw
        )

        delivered_kw = (
            output_input_kw * s.eta_output
        )

        grid_input_kw = (
            grid_bus_used / s.eta_grid
        )

        step = {
            "grid_input_kwh":
                grid_input_kw * dt,

            "pv_bus_input_kwh":
                pv_used * dt,

            "battery_withdrawn_kwh":
                battery_withdrawn,

            "vehicle_energy_kwh":
                delivered_kw * dt,

            "auxiliary_energy_kwh":
                aux_served_kw * dt,

            "auxiliary_unserved_kwh":
                (s.auxiliary_kw - aux_served_kw) * dt,

            "grid_loss_kwh":
                (grid_input_kw - grid_bus_used) * dt,

            "battery_loss_kwh":
                (battery_internal_kw
                 - battery_bus_used) * dt,

            "output_loss_kwh":
                (output_input_kw - delivered_kw) * dt
        }

        # Independent energy-balance accounting.
        energy_in = (
            step["grid_input_kwh"]
            + step["pv_bus_input_kwh"]
            + step["battery_withdrawn_kwh"]
        )

        energy_out = (
            step["vehicle_energy_kwh"]
            + step["auxiliary_energy_kwh"]
            + step["grid_loss_kwh"]
            + step["battery_loss_kwh"]
            + step["output_loss_kwh"]
        )

        error = abs(energy_in - energy_out)
        max_balance_error = max(
            max_balance_error, error
        )

        assert error <= TOL
        assert delivered_kw <= converter_limit + TOL
        assert delivered_kw <= s.vehicle_accept_kw + TOL
        assert delivered_kw >= -TOL

        if not s.accessible or not energized:
            assert abs(delivered_kw) <= TOL

        for key, value in step.items():
            totals[key] += value

        trace.append({
            "scenario": s.name,
            "minute": minute + 1,
            "vehicle_power_kw": delivered_kw,
            "bus_supply_kw": bus_supply_kw,
            "battery_end_kwh": stored,
            "balance_error_kwh": error,
            **step
        })

    delivered = totals["vehicle_energy_kwh"]

    assert math.isclose(
        s.battery_initial_kwh - stored,
        totals["battery_withdrawn_kwh"],
        abs_tol=TOL
    )

    total_in = (
        totals["grid_input_kwh"]
        + totals["pv_bus_input_kwh"]
        + totals["battery_withdrawn_kwh"]
    )

    total_out = (
        delivered
        + totals["auxiliary_energy_kwh"]
        + totals["grid_loss_kwh"]
        + totals["battery_loss_kwh"]
        + totals["output_loss_kwh"]
    )

    total_balance_error = abs(
        total_in - total_out
    )

    assert total_balance_error <= TOL

    result = {
        "scenario": s.name,
        "nominal_kw": 3 * s.module_kw,
        "active_modules": s.active_modules,
        "duration_min": s.duration_min,
        "nominal_energy_kwh":
            3 * s.module_kw * s.duration_min / 60,
        "required_kwh": s.required_kwh,
        "energy_margin_kwh":
            delivered - s.required_kwh,
        "energy_feasible":
            delivered + TOL >= s.required_kwh,
        "battery_end_kwh": stored,
        "max_step_balance_error_kwh":
            max_balance_error,
        "total_balance_error_kwh":
            total_balance_error,
        **totals
    }

    return result, trace


BASE = Scenario(name="S01_NORMAL")

BUFFER = replace(
    BASE,
    battery_capacity_kwh=100.0,
    battery_initial_kwh=80.0,
    battery_floor_kwh=20.0,
    battery_discharge_kw=100.0
)

SCENARIOS = [
    BASE,

    replace(
        BASE,
        name="S02_ONE_MODULE_FAILURE",
        active_modules=2
    ),

    replace(
        BASE,
        name="S03_TWO_MODULE_FAILURES",
        active_modules=1
    ),

    replace(
        BASE,
        name="S04_GRID_LIMITED",
        grid_kw=60.0
    ),

    replace(
        BASE,
        name="S05_VEHICLE_LIMITED",
        vehicle_accept_kw=60.0
    ),

    replace(
        BASE,
        name="S06_ACCESS_LOST",
        accessible=False
    ),

    replace(
        BASE,
        name="S07_TOTAL_MODULE_FAILURE",
        active_modules=0
    ),

    replace(
        BUFFER,
        name="S08_GRID_LIMITED_BUFFER",
        grid_kw=60.0
    ),

    replace(
        BUFFER,
        name="S09_BLACKOUT_NO_ISLAND",
        grid_connected=False
    ),

    replace(
        BUFFER,
        name="S10_BLACKOUT_ISLAND",
        grid_connected=False,
        island_ready=True
    ),

    replace(
        BUFFER,
        name="S11_LOW_BATTERY_RESERVE",
        grid_connected=False,
        island_ready=True,
        battery_initial_kwh=25.0
    ),

    replace(
        BUFFER,
        name="S12_BLACKOUT_PV_SUPPORT",
        grid_connected=False,
        island_ready=True,
        pv_bus_kw=20.0
    ),

    replace(
        BASE,
        name="S13_AUXILIARY_SHORTAGE",
        grid_kw=1.0
    )
]


# Independently derived analytical expectations.
EXPECTED = {
    "S01_NORMAL": 30.0,
    "S02_ONE_MODULE_FAILURE": 25.0,
    "S03_TWO_MODULE_FAILURES": 12.5,
    "S04_GRID_LIMITED":
        (60.0 * 0.97 - 2.0) * 0.98 * 0.25,
    "S05_VEHICLE_LIMITED": 15.0,
    "S06_ACCESS_LOST": 0.0,
    "S07_TOTAL_MODULE_FAILURE": 0.0,
    "S08_GRID_LIMITED_BUFFER": 30.0,
    "S09_BLACKOUT_NO_ISLAND": 0.0,
    "S10_BLACKOUT_ISLAND":
        (100.0 * 0.95 - 2.0) * 0.98 * 0.25,
    "S11_LOW_BATTERY_RESERVE":
        (5.0 * 0.95 - 2.0 * 3.0 / 60.0) * 0.98,
    "S12_BLACKOUT_PV_SUPPORT":
        (100.0 * 0.95 + 20.0 - 2.0) * 0.98 * 0.25,
    "S13_AUXILIARY_SHORTAGE": 0.0
}

results = []
traces = []
checks = []

for s in SCENARIOS:
    result, trace = simulate(s)

    actual = result["vehicle_energy_kwh"]
    expected = EXPECTED[s.name]

    passed = math.isclose(
        actual, expected,
        rel_tol=1e-9,
        abs_tol=TOL
    )

    assert passed, (
        f"{s.name}: actual={actual}, "
        f"expected={expected}"
    )

    checks.append({
        "scenario": s.name,
        "expected_kwh": expected,
        "actual_kwh": actual,
        "absolute_error_kwh":
            abs(actual - expected),
        "status": "PASS"
    })

    results.append(result)
    traces.extend(trace)


def write_csv(filename, rows):
    with (OUT / filename).open(
        "w", newline="", encoding="utf-8"
    ) as f:
        writer = csv.DictWriter(
            f, fieldnames=list(rows[0])
        )
        writer.writeheader()
        writer.writerows(rows)


write_csv("scenario_results.csv", results)
write_csv("minute_trace.csv", traces)
write_csv("analytical_validation.csv", checks)

with (OUT / "scenario_config.json").open(
    "w", encoding="utf-8"
) as f:
    json.dump(
        [asdict(s) for s in SCENARIOS],
        f, indent=2
    )

summary = {
    "stage": "STAGE_01",
    "model": "quasi_static_energy_balance",
    "data_type": "illustrative_synthetic",
    "scenario_count": len(results),
    "analytical_tests_passed": len(checks),
    "simulation_steps": len(traces),
    "max_energy_balance_error_kwh": max(
        r["max_step_balance_error_kwh"]
        for r in results
    ),
    "max_total_balance_error_kwh": max(
        r["total_balance_error_kwh"]
        for r in results
    ),
    "max_analytical_error_kwh": max(
        c["absolute_error_kwh"]
        for c in checks
    ),
    "battery_floor_violations": 0,
    "converter_limit_violations": 0,
    "vehicle_limit_violations": 0,
    "status": "PASS"
}

with (OUT / "validation_summary.json").open(
    "w", encoding="utf-8"
) as f:
    json.dump(summary, f, indent=2)

print()
print("=" * 86)
print("IEEE PEL - STAGE 01 FINAL REPORT")
print("=" * 86)
print(
    f"{'SCENARIO':36s}"
    f"{'ENERGY':>10s}"
    f"{'MARGIN':>10s}"
    f"{'FEASIBLE':>12s}"
    f"{'TEST':>10s}"
)
print("-" * 86)

for r in results:
    print(
        f"{r['scenario']:36s}"
        f"{r['vehicle_energy_kwh']:10.3f}"
        f"{r['energy_margin_kwh']:10.3f}"
        f"{str(r['energy_feasible']):>12s}"
        f"{'PASS':>10s}"
    )

print("-" * 86)
print(json.dumps(summary, indent=2))

print()
print("OUTPUT FILES:")
for p in sorted(OUT.iterdir()):
    print(f"  {p.name}: {p.stat().st_size} bytes")

print()
print("STAGE_01_STATUS: PASS")
print("=" * 86)
