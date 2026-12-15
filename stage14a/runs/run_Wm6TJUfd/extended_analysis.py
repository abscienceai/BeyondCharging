"""
CCR Stage 14A

Empirical Characterization
Consistent Reserve Quantiles
Paired Statistical Uncertainty
Spatial Reserve Sensitivity

Uses frozen research outputs.
No external downloads.
No original-file modifications.
"""

import csv
import json
import math
import hashlib
import statistics as st
import random
import sys
import traceback
import importlib.util

from pathlib import Path
from collections import defaultdict, Counter
from datetime import datetime, timezone, timedelta

ROOT = Path(sys.argv[1]).resolve()
OUT = Path(sys.argv[2]).resolve()

NBOOT = 10000

FILES = {
    'windows': (
        'stage03c/runs/run_6pkjTYqP/results/energy_windows.csv',
        '739bacb7ba24aea7b981c38d4a2fbc9d375765e9543b66e26f7705660b1d1f68'
    ),
    'quality': (
        'stage03b/runs/run_kZ1dLADS/results/epfl_session_quality.csv',
        '5042ee86fd0f5de82b247c2d19024045bed2fb5f2fc48fdfdbdb3799528a20cc'
    ),
    'quantiles': (
        'stage03f/runs/run_NDzDLIqM/results/reserve_sizing_distributions.json',
        'c3255061ae03f58cbe9c80f7240d96bf5a513b905e03ab91bc9c9db73dd0bcc7'
    ),
    'cohort': (
        'stage03f/runs/run_NDzDLIqM/results/analysis_cohort.csv',
        '4669e1bc5b286a0c42bd0fdacc97afae0051fd52197839d9996f8758cb9d0fd3'
    ),
    'requirements': (
        'stage03f/runs/run_NDzDLIqM/results/session_energy_requirements.csv',
        'd7d1ab7dd41832ea98a5b7bb310371f66c74da154f96e785d95071cc55ead626'
    ),
    'fresh': (
        'stage10/runs/run_jTnQE58C/results/fresh_validation_branches.csv',
        'e8fc178c2fbff1d9138a9981a8996d135420a231cdc2ce758fc1c2897388ea54'
    ),
    'hardware': (
        'stage09/runs/run_94rp2F3E/results/hardware_branches.csv',
        'c2483ff8cf1ad31c4860fa2a8fb9e3dca29f3e88493878540bdeb44a90c982de'
    ),
    'network': (
        'stage08/runs/run_V3nhRez9/network_ccr.py',
        'e18fe7c2c2ef30ff7c7875bb143187e3abde0d6e6d501fb3e893c232c328aa55'
    ),
    'arrivals': (
        'stage10/runs/run_jTnQE58C/results/new_arrival_manifest.csv',
        '7029d9b4192b31195e3279d61129d718080540951ddaecebb7aa0a2a6dbca2ce'
    ),
    'ref': (
        'stage07c/runs/run_BzhZPLrM/results/empirical_service_references.csv',
        '6a16852f466bea70ee3b5412f7c065053d036ac61b61eebfd5725e469293f9c0'
    ),
}


# ============================================================
# 01. GENERAL UTILITIES
# ============================================================

def check(ok, msg):
    if not ok:
        raise RuntimeError(msg)


def digest(p):
    h = hashlib.sha256()

    with p.open('rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)

    return h.hexdigest()


def read(p):
    with p.open(newline='', encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))


def path(k):
    return ROOT / FILES[k][0]


def rows(k):
    return read(path(k))


def write(name, rr):
    check(bool(rr), 'Empty output ' + name)

    fields = list(dict.fromkeys(
        k for r in rr for k in r
    ))

    with (OUT / name).open(
        'w',
        newline='',
        encoding='utf-8'
    ) as f:

        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rr)


def dump(name, obj):
    (OUT / name).write_text(
        json.dumps(
            obj,
            indent=2,
            allow_nan=False
        ) + '\n',
        encoding='utf-8'
    )


def q(xs, p):
    a = sorted(xs)

    check(bool(a), 'Empty quantile')

    t = (len(a) - 1) * p
    i = int(t)

    return a[i] + (
        a[min(i + 1, len(a) - 1)] - a[i]
    ) * (t - i)


def near(x, y, tol=1e-6):
    check(
        abs(float(x) - float(y)) <= tol,
        f'Expected {y}, got {x}'
    )


def key(c, s):
    return (
        str(c).strip(),
        str(int(float(s)))
    )


def finite(x):
    try:
        y = float(x)
        return y if math.isfinite(y) else None

    except (ValueError, TypeError):
        return None


# ============================================================
# 02. EMPIRICAL CHARGING CHARACTERIZATION
# ============================================================

def empirical(windows, quality):

    m = {
        key(r['ccs'], r['session']): r
        for r in quality
    }

    check(
        len(m) == len(quality) == 1878,
        'Session quality identities'
    )

    rr = [
        r for r in windows
        if int(float(r['window_min'])) == 15
    ]

    check(
        len(rr) == 1620,
        '15-minute window count'
    )

    check(
        len({
            key(r['ccs'], r['measured_session'])
            for r in rr
        }) == 1620,
        'Duplicate window'
    )

    intervals = {}

    for k, r in m.items():

        a = datetime.fromisoformat(
            r['first_timestamp_local']
        )

        b = datetime.fromisoformat(
            r['last_timestamp_local']
        )

        check(b >= a, 'Reversed interval')

        intervals[k] = (a, b)

    groups = defaultdict(list)
    cover = defaultdict(Counter)

    def peak(k):

        v = finite(
            m[k]['measured_max_ac_power_w']
        )

        if v is None or v < 0:
            return 'UNKNOWN'

        v /= 1000

        if v < 50:
            return 'LT50'

        if v < 100:
            return '50_TO_LT100'

        if v < 150:
            return '100_TO_LT150'

        return 'GE150'

    def soc(x):

        v = finite(x)

        if v is None or not 0 <= v <= 100:
            return 'UNKNOWN'

        if v < 20:
            return '0_TO_LT20'

        if v < 50:
            return '20_TO_LT50'

        if v < 80:
            return '50_TO_LT80'

        return '80_TO_100'

    for k in m:

        for g in [
            ('ALL', 'ALL'),
            ('CONNECTOR', k[0]),
            ('SESSION_PEAK_AC_KW', peak(k))
        ]:

            cover[g]['all'] += 1

    for r in rr:

        k = key(
            r['ccs'],
            r['measured_session']
        )

        check(
            k in m,
            'Unmatched window ' + str(k)
        )

        a, b = intervals[k]

        end = a + timedelta(minutes=15)

        check(
            b >= end,
            'Window outside measured session ' + str(k)
        )

        # Recorded session overlap on the other connector.
        # This is not a physical occupancy measurement.

        overlap = any(
            kk[0] != k[0]
            and aa < end
            and bb >= a

            for kk, (aa, bb) in intervals.items()
        )

        if overlap:
            overlap_label = (
                'OTHER_CONNECTOR_RECORD_OVERLAPS'
            )
        else:
            overlap_label = (
                'NO_OTHER_CONNECTOR_RECORD_OVERLAP'
            )

        s = soc(r.get('initial_soc'))
        p = peak(k)

        e = float(
            r['vehicle_delivered_kwh']
        )

        check(
            e >= 0 and math.isfinite(e),
            'Invalid vehicle energy'
        )

        strata = [
            ('ALL', 'ALL'),
            ('CONNECTOR', k[0]),
            ('SESSION_PEAK_AC_KW', p),
            ('INITIAL_SOC', s),
            (
                'OTHER_CONNECTOR_OVERLAP',
                overlap_label
            ),
            (
                'PEAK_X_OVERLAP',
                p + ' | ' + overlap_label
            ),
            (
                'SOC_X_OVERLAP',
                s + ' | ' + overlap_label
            )
        ]

        for g in strata:

            groups[g].append(e)
            cover[g]['observed'] += 1

    result = []

    for g, a in sorted(groups.items()):

        n = len(a)

        total = cover[g].get('all')

        hits = sum(
            x >= 20 for x in a
        )

        result.append(dict(

            stratum=g[0],
            level=g[1],

            observed_n=n,
            all_session_n=total or '',

            coverage_pct=(
                100 * n / total
                if total else ''
            ),

            median_kwh=q(a, .5),
            p05_kwh=q(a, .05),
            p95_kwh=q(a, .95),

            mean_kwh=st.mean(a),

            target20_n=hits,

            target20_pct=100 * hits / n,

            target20_all_lower_pct=(
                100 * hits / total
                if total else ''
            ),

            target20_all_upper_pct=(
                100 * (hits + total - n) / total
                if total else ''
            ),

            small_group=n < 30
        ))

    allrow = next(
        r for r in result
        if r['stratum'] == 'ALL'
    )

    near(
        allrow['median_kwh'],
        17.5035
    )

    check(
        allrow['target20_n'] == 644,
        '20kWh anchor'
    )

    check(
        sum(
            r['observed_n']
            for r in result
            if r['stratum'] ==
            'OTHER_CONNECTOR_OVERLAP'
        ) == 1620,
        'Overlap coverage'
    )

    return result


# ============================================================
# 03. CONSISTENT RESERVE QUANTILES
# ============================================================

def dictionaries(x):

    if isinstance(x, dict):

        yield x

        for v in x.values():
            yield from dictionaries(v)

    elif isinstance(x, list):

        for v in x:
            yield from dictionaries(v)


def reserve_quantiles(obj):

    # Consistent linear percentile convention.
    # Re-use frozen reserve-sizing distributions.

    found = {}

    for r in dictionaries(obj):

        if (
            r.get('model') != 'M1_AFFINE_LOSS'
            or finite(r.get('grid_kw')) != 0
            or 'minimum_usable_battery_kwh' not in r
        ):
            continue

        z = int(float(r['target_dc_kwh']))

        check(
            z not in found,
            'Duplicate distribution target'
        )

        found[z] = r

    expected = {
        10: 387,
        15: 270,
        20: 179,
        25: 93,
        30: 47
    }

    check(
        set(expected) == set(found),
        'Missing target quantiles: ' +
        str(sorted(found))
    )

    result = []

    for z, n in expected.items():

        r = found[z]

        check(
            int(r['observed_baseline_eligible']) == n,
            'Eligibility count'
        )

        b = r['minimum_usable_battery_kwh']
        p = r['minimum_inverter_ac_kw']

        check(
            int(b['n']) == int(p['n']) == n,
            'Quantile count'
        )

        for name, k in [
            ('P50', 'median'),
            ('P95', 'p95')
        ]:

            e = float(b[k])
            power = float(p[k])

            near(
                e * .95 * 4,
                power
            )

            # 15-minute service.
            # No grid input.
            # Fixed 2 kW AC auxiliary load.

            result.append(dict(

                target_vehicle_kwh=z,

                eligible_n=n,

                supported_n=435,

                eligible_pct=100 * n / 435,

                quantile=name,

                quantile_method=(
                    'linear_interpolation_original_distribution'
                ),

                required_charger_ac_kwh=e * .95,

                usable_battery_kwh_no_aux=e,

                inverter_kw_no_aux=power,

                usable_battery_kwh_with_2kw_aux=(
                    e + .5 / .95
                ),

                inverter_kw_with_2kw_aux=(
                    power + 2
                )
            ))

    near(
        next(
            r['usable_battery_kwh_no_aux']
            for r in result
            if r['target_vehicle_kwh'] == 20
            and r['quantile'] == 'P50'
        ),
        23.962683633796765
    )

    return result


# ============================================================
# 04. MATCHED EXPERIMENT IDENTITIES
# ============================================================

def resolve(headers, label, aliases):

    a = [
        x for x in aliases
        if x in headers
    ]

    check(
        bool(a),
        f'Missing {label}; '
        f'available fields: {sorted(headers)}'
    )

    return a[0]


def identity_cols(rr, seed=False):

    h = set(rr[0])

    cols = {

        'period': resolve(
            h,
            'period',
            [
                'period',
                'load_period',
                'trace_period',
                'base_period'
            ]
        ),

        'grid': resolve(
            h,
            'grid',
            [
                'grid_kw',
                'normal_grid_kw',
                'grid_limit_kw',
                'base_grid_kw'
            ]
        ),

        'rule': resolve(
            h,
            'rule',
            [
                'rule',
                'recharge_rule',
                'normal_rule',
                'base_rule'
            ]
        ),

        'start': resolve(
            h,
            'start',
            [
                'start_index',
                'base_start_index',
                'start_min',
                'start',
                'base_start',
                'start_minute',
                'start_idx',
                'base_start_min'
            ]
        )
    }

    if seed:

        cols['seed'] = resolve(
            h,
            'seed',
            [
                'seed',
                'arrival_seed',
                'random_seed'
            ]
        )

    return cols


# ============================================================
# 05. PAIRED BLOCK BOOTSTRAP
# ============================================================

def paired_effects(
    rr,
    group_fields,
    treatment_field,
    control,
    treatments,
    seed,
    expected_n,
    expected_jobs,
    tag
):

    cols = identity_cols(rr, seed)

    out = []

    by = defaultdict(dict)

    for r in rr:

        if r[treatment_field] not in (
            [control] + list(treatments)
        ):
            continue

        group = tuple(
            r[f] for f in group_fields
        )

        ident = tuple(
            r[c] for c in cols.values()
        )

        tr = r[treatment_field]

        check(
            tr not in by[(group, ident)],
            'Duplicate paired row: ' +
            str((group, ident, tr))
        )

        by[(group, ident)][tr] = r

    groups = defaultdict(list)

    for (g, k), d in by.items():

        check(
            set(d) == set(
                [control] + list(treatments)
            ),
            'Incomplete pairing ' + str((g, k))
        )

        groups[g].append((k, d))

    check(bool(groups), 'No paired groups')

    for g, pairs in sorted(groups.items()):

        check(
            len(pairs) == expected_n,
            'Unexpected paired group size ' +
            str((g, len(pairs)))
        )

        for treatment in treatments:

            for metric in (
                'completed',
                'routine_served_kwh',
                'aux_unserved_kwh'
            ):

                # Retain seeds and operating conditions
                # together within each starting-day block.
                # Periods are fixed resampling strata.

                day = defaultdict(
                    lambda: [0., 0., 0., 0.]
                )

                seed_totals = defaultdict(
                    lambda: [0., 0.]
                )

                for ident, d in pairs:

                    a = d[treatment]
                    b = d[control]

                    check(
                        int(a['jobs'])
                        == int(b['jobs'])
                        == expected_jobs,
                        'Job count mismatch'
                    )

                    near(
                        a['initial_kwh'],
                        b['initial_kwh']
                    )

                    near(
                        a['routine_demand_kwh'],
                        b['routine_demand_kwh']
                    )

                    x = float(a[metric])
                    y = float(b[metric])

                    den = (
                        float(a['jobs'])
                        if metric == 'completed'
                        else 1.
                    )

                    fac = (
                        100.
                        if metric == 'completed'
                        else 1.
                    )

                    block = (
                        ident[0],
                        int(float(ident[3])) // 1440
                    )

                    z = day[block]

                    z[0] += fac * (x - y)
                    z[1] += den
                    z[2] += 1
                    z[3] += fac * y

                    if seed:

                        z2 = seed_totals[ident[4]]

                        z2[0] += fac * (x - y)
                        z2[1] += den

                periods = defaultdict(list)

                for (p, d), v in sorted(day.items()):
                    periods[p].append(v)

                check(
                    len(periods) == 2
                    and min(
                        map(len, periods.values())
                    ) >= 2,

                    'Insufficient daily blocks '
                    'for resampling'
                )

                point = (
                    sum(v[0] for v in day.values())
                    /
                    sum(v[1] for v in day.values())
                )

                rng = random.Random(20261214)

                samples = []

                for i in range(NBOOT):

                    draw = [

                        rng.choice(vs)

                        for vs in periods.values()
                        for _ in vs
                    ]

                    samples.append(

                        sum(v[0] for v in draw)
                        /
                        sum(v[1] for v in draw)
                    )

                leave = []

                for k in day:

                    rem = [
                        v for kk, v in day.items()
                        if kk != k
                    ]

                    leave.append(

                        sum(v[0] for v in rem)
                        /
                        sum(v[1] for v in rem)
                    )

                sr = [

                    v[0] / v[1]

                    for v in seed_totals.values()
                ]

                out.append(dict(

                    experiment=tag,

                    **dict(zip(group_fields, g)),

                    contrast=(
                        treatment + ' minus ' + control
                    ),

                    metric=metric,

                    unit=(
                        'percentage_points'
                        if metric == 'completed'
                        else 'kWh_per_branch'
                    ),

                    paired_cases=len(pairs),

                    day_blocks=len(day),

                    period_blocks=json.dumps({
                        p: len(v)
                        for p, v in periods.items()
                    }),

                    point_delta=point,

                    conditional_bootstrap_p025=q(
                        samples, .025
                    ),

                    conditional_bootstrap_p975=q(
                        samples, .975
                    ),

                    leave_one_day_min=min(leave),

                    leave_one_day_max=max(leave),

                    seed_delta_min=(
                        min(sr) if sr else ''
                    ),

                    seed_delta_max=(
                        max(sr) if sr else ''
                    ),

                    resamples=NBOOT,

                    scope=(
                        'Conditional block resampling '
                        'on reused traces; '
                        'not population confidence intervals'
                    )
                ))

    return out, cols


# ============================================================
# 06. MAIN ANALYSIS
# ============================================================

def main():

    OUT.mkdir(
        parents=True,
        exist_ok=True
    )

    print(
        'STAGE 14A | EMPIRICAL CHARACTERIZATION '
        'AND PAIRED UNCERTAINTY',
        flush=True
    )

    print(
        'Checking frozen research inputs...',
        flush=True
    )

    for k, (p, h) in FILES.items():

        check(
            len(h) == 64,
            'Malformed expected hash ' + k
        )

        check(
            digest(ROOT / p) == h,
            'Input hash mismatch: ' + p
        )

    print(
        'FROZEN INPUT HASHES:',
        len(FILES),
        'PASS',
        flush=True
    )

    schema = {}

    for k in (
        'windows',
        'quality',
        'cohort',
        'requirements',
        'fresh',
        'hardware',
        'arrivals',
        'ref'
    ):

        with path(k).open(
            newline='',
            encoding='utf-8-sig'
        ) as f:

            schema[k] = next(csv.reader(f))

    dump('input_schema.json', schema)

    results = {}
    errors = {}

    def task(name, fn):

        try:

            v = fn()

            results[name] = v

            print(
                name,
                'PASS',
                flush=True
            )

        except Exception as e:

            errors[name] = str(e)

            print(
                name,
                'INCOMPLETE:',
                e,
                flush=True
            )

            traceback.print_exc()


    # --------------------------------------------------------
    # A. Empirical stratification
    # --------------------------------------------------------

    def emp():

        r = empirical(
            rows('windows'),
            rows('quality')
        )

        write(
            'empirical_stratification.csv',
            r
        )

        return len(r)


    # --------------------------------------------------------
    # B. Consistent reserve quantiles
    # --------------------------------------------------------

    def quant():

        r = reserve_quantiles(
            json.loads(
                path('quantiles').read_text()
            )
        )

        write(
            'consistent_reserve_quantiles.csv',
            r
        )

        return len(r)


    # --------------------------------------------------------
    # C. Fresh network uncertainty
    # --------------------------------------------------------

    def fresh():

        rr = rows('fresh')

        check(
            len(rr) == 9216,
            'Fresh branch count'
        )

        anchor = {

            (r['fault'], r['policy']): 0

            for r in rr

            if r['pattern'] == 'HOTSPOT'
            and int(float(r['deadline_min'])) == 30
        }

        for r in rr:

            if (
                r['pattern'] == 'HOTSPOT'
                and int(float(r['deadline_min'])) == 30
            ):

                anchor[
                    r['fault'],
                    r['policy']
                ] += int(r['completed'])

        expected = {

            ('NOMINAL', 'LOCAL_ADMIT'): 1828,

            ('NOMINAL', 'NETWORK_ADMIT'): 2733,

            ('PHASED_DERATE', 'LOCAL_ADMIT'): 1487,

            ('PHASED_DERATE', 'NETWORK_ADMIT'): 2384,

            ('ACCESS_LOSS', 'LOCAL_ADMIT'): 1051,

            ('ACCESS_LOSS', 'NEAREST_ADMIT'): 1447,

            ('ACCESS_LOSS', 'NETWORK_ADMIT'): 2127
        }

        for k, v in expected.items():

            check(
                anchor.get(k) == v,
                'Fresh numerical anchor ' + str(k)
            )

        out = []

        for base in (
            'LOCAL_ADMIT',
            'NEAREST_ADMIT'
        ):

            x, c = paired_effects(

                rr,

                (
                    'pattern',
                    'fault',
                    'deadline_min'
                ),

                'policy',

                base,

                ['NETWORK_ADMIT'],

                True,

                256,

                24,

                'FRESH_NETWORK'
            )

            out += x

        check(
            len(out) == 72,
            'Fresh contrast count'
        )

        write(
            'fresh_paired_uncertainty.csv',
            out
        )

        dump(
            'fresh_pairing_fields.json',
            c
        )

        return len(out)


    # --------------------------------------------------------
    # D. Spatial reserve sensitivity
    # --------------------------------------------------------

    def spatial():

        rr = rows('hardware')

        check(
            len(rr) == 43776,
            'Hardware branch count'
        )

        rr = [

            r for r in rr

            if float(r['capacity_kwh']) == 100

            and float(r['inverter_kw']) == 120

            and r['mobility'] == 'BASE_30'

            and r['pattern'] == 'HOTSPOT'

            and r['fault'] == 'ACCESS_LOSS'

            and r['policy'] == 'NETWORK_ADMIT'
        ]

        check(
            len(rr) == 256,
            'Spatial branch count ' + str(len(rr))
        )

        ds = Counter(
            r['distribution'] for r in rr
        )

        control = [

            k for k in ds

            if k not in (
                'EQUAL',
                'HOTSPOT_LOW',
                'HOTSPOT_HIGH'
            )
        ]

        check(

            len(control) == 1

            and set(ds) == set(
                control + [
                    'EQUAL',
                    'HOTSPOT_LOW',
                    'HOTSPOT_HIGH'
                ]
            ),

            'Distribution labels ' + str(ds)
        )

        for label, expected in [

            (control[0], 518),

            ('EQUAL', 520),

            ('HOTSPOT_LOW', 559),

            ('HOTSPOT_HIGH', 498)
        ]:

            check(

                sum(
                    int(r['completed'])
                    for r in rr
                    if r['distribution'] == label
                ) == expected,

                'Spatial numerical anchor ' + label
            )

        x, c = paired_effects(

            rr,

            (
                'fault',
                'mobility',
                'pattern'
            ),

            'distribution',

            control[0],

            [
                'EQUAL',
                'HOTSPOT_LOW',
                'HOTSPOT_HIGH'
            ],

            False,

            64,

            24,

            'SPATIAL_RESERVES'
        )

        check(
            len(x) == 9,
            'Spatial contrast count'
        )

        write(
            'spatial_paired_uncertainty.csv',
            x
        )

        dump(
            'spatial_pairing_fields.json',
            c
        )

        return len(x)


    # ========================================================
    # 07. EXECUTE ALL ANALYSES
    # ========================================================

    task(
        'EMPIRICAL_STRATIFICATION',
        emp
    )

    task(
        'CONSISTENT_RESERVE_QUANTILES',
        quant
    )

    task(
        'FRESH_PAIRED_UNCERTAINTY',
        fresh
    )

    task(
        'SPATIAL_PAIRED_UNCERTAINTY',
        spatial
    )

    if not errors:

        status = 'EXTENDED_ANALYSIS_COMPLETE'

    else:

        status = 'PARTIAL_ANALYSIS_CHECK_INPUT_SCHEMA'

    dump(

        'summary.json',

        dict(

            stage='14A',

            status=status,

            completed=results,

            errors=errors,

            bootstrap_resamples=NBOOT,

            scope=(
                'One observed station; '
                'conditional uncertainty, '
                'no field validation; '
                'no model refitting'
            ),

            new_network_optimizer_experiments=False
        )
    )


    # ========================================================
    # 08. FINAL COMPACT SCIENTIFIC REPORT
    # ========================================================

    print('\n' + '=' * 78)

    print('COPY-PASTE REPORT - STAGE 14A')

    print('=' * 78)

    print('STATUS:', status)

    print(
        'TASKS:',
        json.dumps(results)
    )

    print(
        'ERRORS:',
        json.dumps(errors)
    )

    report_files = [

        'empirical_stratification.csv',

        'consistent_reserve_quantiles.csv',

        'fresh_paired_uncertainty.csv',

        'spatial_paired_uncertainty.csv'
    ]

    for name in report_files:

        if not (OUT / name).is_file():
            continue

        print('\n' + name)

        for r in read(OUT / name):

            if (
                name == 'empirical_stratification.csv'
                and '_X_' in r['stratum']
            ):
                continue

            if (
                name == 'fresh_paired_uncertainty.csv'
                and (
                    r['deadline_min'] != '30'
                    or r['metric'] != 'completed'
                )
            ):
                continue

            if (
                name == 'spatial_paired_uncertainty.csv'
                and r['metric'] != 'completed'
            ):
                continue

            print(
                json.dumps(
                    r,
                    ensure_ascii=True
                )
            )

    print(
        '\nINPUT SCHEMAS:',
        json.dumps(schema)
    )

    print(
        'SCIPY AVAILABLE:',
        importlib.util.find_spec('scipy')
        is not None
    )

    print(
        'OUTPUT DIRECTORY:',
        OUT
    )

    print(
        'SCOPE: Conditional resampling of reused '
        'empirical traces; no independent '
        'population inference.'
    )

    print(
        'STAGE 14B: Network assignment and '
        'constrained offline benchmark '
        'not yet executed.'
    )

    print('=' * 78)

    return int(bool(errors))


if __name__ == '__main__':
    sys.exit(main())

