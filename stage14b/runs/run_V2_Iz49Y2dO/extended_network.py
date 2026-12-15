import csv, json, math, random, sys
from collections import defaultdict, Counter
from pathlib import Path
from datetime import datetime, timezone
ETA, FLOOR, CAP, AUX, EPS = (0.95, 20.0, 100.0, 2.0, 1e-08)
T = 180
TARGETS = (10, 15, 20, 25)
TRAVEL = ((0, 4, 8, 4), (4, 0, 4, 8), (8, 4, 0, 4), (4, 8, 4, 0))
POLICIES = ('LOCAL_ADMIT', 'NEAREST_ADMIT', 'NETWORK_ADMIT', 'LOCAL_GUARD', 'NETWORK_GUARD', 'NETWORK_ROBUST')
FAULTS = ('NOMINAL', 'PHASED_DERATE', 'ACCESS_LOSS')
DEADLINES = (15, 20, 30)
STARTS = tuple(range(0, 9181, 360))
assert len(STARTS) == 26

def read(p):
    with p.open(encoding='utf-8', newline='') as f:
        return list(csv.DictReader(f))

def write(p, rows):
    assert rows, p
    with p.open('w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

def near(a, b, tol=1e-06):
    assert abs(a - b) <= tol, (a, b)

def actual_power(fault, site, t):
    if fault in ('NOMINAL', 'ACCESS_LOSS'):
        return 120.0
    if fault == 'PHASED_DERATE':
        a = (5, 35, 65, 95)[site]
        b = (95, 125, 155, 125)[site]
        return 120.0 if t < a else 80.0 if t < b else 50.0
    if fault in ('DERATE_80', 'DERATE_50'):
        return 120.0 if t < 45 else 50.0 if fault == 'DERATE_50' and t >= 90 else 80.0
    raise ValueError(fault)

def simulate(loads, initials, jobs, policy, power_fn, access, travel, ports, deadline, guard_q):
    n = len(initials)
    e = list(initials)
    active = [[] for _ in e]
    assert len(loads) == len(access) == len(travel) == n
    assert all((len(x) == T for x in loads))
    assert all((FLOOR - EPS <= x <= CAP + EPS for x in e))
    assert all((0 <= t and t + deadline <= T for t, o, z, q in jobs))
    arrivals = defaultdict(list)
    for jid, (t, o, z, q) in enumerate(jobs):
        arrivals[t].append((jid, o, z, q))
    guard = policy.endswith('GUARD') or policy.endswith('ROBUST')
    robust = policy.endswith('ROBUST')
    counts = Counter()
    denied = Counter()
    by_target = Counter()
    requested = Counter((z for t, o, z, q in jobs))
    ledger = [Counter() for _ in e]
    maxerr = 0.0
    for t in range(T):
        power = [power_fn(i, t) for i in range(n)]
        avail = [min(power[i] / 60, max(0.0, e[i] - FLOOR) * ETA) for i in range(n)]
        aux = [min(AUX / 60, v) for v in avail]

        def check(i, o, q):
            q = q + TRAVEL_AC_PER_MIN * travel[o][i]
            delay = travel[o][i]
            start = t + delay
            finish = start + 15
            rate = q / 15
            if not access[i]:
                return ('ACCESS', None)
            if delay + 15 > deadline:
                return ('DEADLINE', None)
            if len(active[i]) >= ports:
                return ('PORT', None)
            bound = min(power[i], 80.0) if robust else power[i]
            rate_total = rate + sum((j['rate'] for j in active[i]))
            if rate > 120 / 60 + EPS or rate_total > (bound - AUX) / 60 + EPS:
                return ('POWER', None)
            remaining = sum((max(0.0, j['q'] - j['received']) for j in active[i]))
            last = max([finish] + [j['finish'] for j in active[i]])
            need = remaining + q + max(0, last - t - 1) * AUX / 60
            spare = max(0.0, e[i] - FLOOR) * ETA - aux[i] - need
            if spare < -EPS:
                return ('ENERGY', None)
            return (None, (delay, start, finish, rate, spare))
        for jid, o, z, q in sorted(arrivals.get(t, []), key=lambda j: (j[3], j[0])) if policy == 'NETWORK_SMALL_FIRST' else arrivals.get(t, []):
            if policy.startswith('LOCAL_'):
                candidates = [o]
            elif policy == 'NEAREST_ADMIT':
                reachable = [i for i in range(n) if access[i] and travel[o][i] + 15 <= deadline]
                candidates = sorted(reachable, key=lambda i: (travel[o][i], i))[:1]
            else:
                candidates = [o] + [i for i in range(n) if i != o]
            viable = []
            reasons = []
            for i in candidates:
                reason, x = check(i, o, q)
                if reason:
                    reasons.append(reason)
                else:
                    viable.append((i, x))
            if not viable:
                denied[reasons[0] if reasons else 'NO_REACHABLE_SITE'] += 1
                continue
            if policy == 'NETWORK_HEADROOM':
                i, x = min(viable, key=lambda v: (-v[1][4], v[1][0], v[0]))
            elif policy == 'NETWORK_POWER_MARGIN':
                i, x = min(viable, key=lambda v: (-(power[v[0]] - AUX - 60 * (v[1][3] + sum((j['rate'] for j in active[v[0]])))), -v[1][4], v[1][0], v[0]))
            else:
                i, x = min(viable, key=lambda v: (v[1][0], -v[1][4], v[0]))
            delay, start, finish, rate, _ = x
            assert finish <= t + deadline
            active[i].append(dict(id=jid, origin=o, target=z, q=q + TRAVEL_AC_PER_MIN * delay, rate=rate, start=start, finish=finish, received=0.0, delay=delay))
            counts['admitted'] += 1
            counts['redirected'] += int(i != o)
            counts['travel_assigned_min'] += delay
        for i in range(n):
            old = e[i]
            budget = avail[i] - aux[i]
            c = 0.0
            assert len(active[i]) <= ports
            active[i].sort(key=lambda j: (j['finish'], j['id']))
            for j in active[i]:
                if t < j['start']:
                    continue
                d = min(max(0.0, j['q'] - j['received']), j['rate'], 120 / 60, max(0.0, budget - c))
                j['received'] += d
                c += d
            held = sum((max(0.0, j['q'] - j['received']) for j in active[i]))
            if active[i]:
                held += max(0, max((j['finish'] for j in active[i])) - t - 1) * AUX / 60
            if guard:
                held += guard_q
            ordinary = sorted((p / 60 for p in loads[i][t]), reverse=True)
            demand = sum(ordinary)
            allowed = sum((min(p, 120 / 60) for p in ordinary[:max(0, ports - len(active[i]))])) if access[i] else 0.0
            r = min(allowed, max(0.0, budget - c), max(0.0, (e[i] - FLOOR) * ETA - aux[i] - c - held))
            d = aux[i] + c + r
            withdrawal = d / ETA
            loss = withdrawal - d
            e[i] -= withdrawal
            error = abs(old - e[i] - d - loss)
            maxerr = max(maxerr, error)
            assert error < EPS
            assert FLOOR - EPS <= e[i] <= CAP + EPS
            assert d <= avail[i] + EPS
            assert min(c, r, aux[i]) >= 0
            assert r <= demand + EPS
            L = ledger[i]
            L['critical'] += c
            L['routine'] += r
            L['demand'] += demand
            L['aux'] += aux[i]
            L['loss'] += loss
            L['port_limited'] += demand - allowed
            if not access[i]:
                assert c + r <= EPS
            pending = []
            for j in active[i]:
                if t + 1 == j['finish']:
                    if j['received'] >= j['q'] - EPS:
                        counts['completed'] += 1
                        by_target[j['target']] += 1
                        counts['completed_target_kwh'] += j['target']
                        counts['redirected_completed'] += int(j['origin'] != i)
                        counts['travel_completed_min'] += j['delay']
                    else:
                        L['partial'] += j['received']
                else:
                    pending.append(j)
            active[i] = pending
    assert not any(active)
    assert counts['admitted'] + sum(denied.values()) == len(jobs)
    assert counts['completed'] <= counts['admitted']
    assert counts['redirected_completed'] <= counts['redirected']
    for z in TARGETS:
        assert by_target[z] <= requested[z]
    balances = [abs(initials[i] - e[i] - sum((ledger[i][k] for k in ('critical', 'routine', 'aux', 'loss')))) for i in range(n)]
    assert max(balances) < 1e-06
    total = lambda k: math.fsum((L[k] for L in ledger))
    return dict(jobs=len(jobs), admitted=counts['admitted'], completed=counts['completed'], admitted_incomplete=counts['admitted'] - counts['completed'], denied=sum(denied.values()), denial_reasons=json.dumps(dict(denied), sort_keys=True), completed_target_kwh=counts['completed_target_kwh'], redirected=counts['redirected'], redirected_completed=counts['redirected_completed'], travel_assigned_min=counts['travel_assigned_min'], travel_completed_min=counts['travel_completed_min'], critical_ac_kwh=total('critical'), partial_ac_kwh=total('partial'), routine_demand_kwh=total('demand'), routine_served_kwh=total('routine'), routine_port_limited_kwh=total('port_limited'), aux_unserved_kwh=max(0.0, AUX * T / 60 * n - total('aux')), initial_kwh=sum(initials), final_kwh=sum(e), max_step_error_kwh=maxerr, max_site_balance_error_kwh=max(balances), **{f'completed_{z}': by_target[z] for z in TARGETS}, **{f'requested_{z}': requested[z] for z in TARGETS})

def tests(ref):
    z = [[(0.0, 0.0)] * T]
    q = ref[20]
    q15 = ref[15]

    def one(target, policy, fn):
        return simulate(z, [100.0], [(0, 0, target, ref[target])], policy, fn, [True], ((0,),), 1, 15, q)
    assert one(25, 'LOCAL_ADMIT', lambda i, t: 120.0)['completed'] == 1
    a = one(20, 'LOCAL_ADMIT', lambda i, t: 120.0 if t < 5 else 80.0)
    assert a['admitted'] == 1 and a['admitted_incomplete'] == 1
    a = one(20, 'LOCAL_ROBUST', lambda i, t: 120.0 if t < 5 else 80.0)
    assert a['admitted'] == 0
    assert one(15, 'LOCAL_ROBUST', lambda i, t: 120.0 if t < 5 else 80.0)['completed'] == 1
    a = one(15, 'LOCAL_ROBUST', lambda i, t: 120.0 if t < 5 else 50.0)
    assert a['admitted'] == 1 and a['admitted_incomplete'] == 1
    zz = z * 4
    for d in DEADLINES:
        a = simulate(zz, [20.0, 100.0, 20.0, 20.0], [(0, 0, 20, q)], 'NETWORK_ADMIT', lambda i, t: 120.0, [True] * 4, TRAVEL, 2, d, q)
        assert a['completed'] == int(d >= 19)
        assert a['redirected_completed'] == int(d >= 19)
    a = simulate(zz, [100.0] * 4, [(0, 0, 20, q)], 'LOCAL_ADMIT', lambda i, t: 120.0, [False, True, True, True], TRAVEL, 2, 30, q)
    assert a['completed'] == 0
    a = simulate(zz, [100.0] * 4, [(0, 0, 20, q)], 'NETWORK_ADMIT', lambda i, t: 120.0, [False, True, True, True], TRAVEL, 2, 30, q)
    assert a['completed'] == 1 and a['redirected_completed'] == 1
    print('TARGETED BOUNDARY TESTS: 10/10 PASS', flush=True)

def make_jobs(ref, start, pattern):
    rng = random.Random(20261214 + start)
    targets = list(TARGETS) * 6
    rng.shuffle(targets)
    origins = list(range(4)) * 6 if pattern == 'BALANCED' else [0] * 18 + [1, 2, 3] * 2
    rng.shuffle(origins)
    times = [t for t in (0, 8, 30, 38, 60, 68, 90, 98, 120, 128, 140, 148) for _ in range(2)]
    return [(t, o, z, ref[z]) for t, o, z in zip(times, origins, targets)]

def main(D, B, C, O):
    ref = {int(r['target_vehicle_kwh']): float(r['required_ac_kwh']) for r in read(C / 'empirical_service_references.csv')}
    assert set(ref) == set(TARGETS)
    q = ref[20]
    near(q, 23.587159586323544)
    prior = json.loads((C / 'summary.json').read_text())
    assert prior['status'] == 'CCR_DYNAMIC_STRESS_TEST_COMPLETE'
    tests(ref)
    traces = defaultdict(list)
    for r in read(D / 'pilot_ac_demand.csv'):
        p = (float(r['ccs1_observed_kw'] or 0), float(r['ccs2_observed_kw'] or 0))
        near(sum(p), float(r['recorded_ac_demand_kw']))
        traces[r['period']].append((r['timestamp_local'], p))
    for p, rows in traces.items():
        rows.sort()
        assert len(rows) == 10080
        assert all(((datetime.fromisoformat(b[0]) - datetime.fromisoformat(a[0])).total_seconds() == 60 for a, b in zip(rows, rows[1:])))
        traces[p] = [r[1] for r in rows]
    states = {}
    for r in read(B / 'integrated_outage_branches.csv'):
        if r['outage_policy'] != 'GREEDY' or int(r['duration_min']) != 180 or r['pattern'] != 'REPEAT_30':
            continue
        k = (r['period'], float(r['grid_kw']), r['rule'], r['normal_policy'], int(r['start_index']))
        assert k not in states
        states[k] = float(r['initial_kwh'])
    assert len(states) == 3080
    mapping = {'ADMIT_NOW': 'LOCAL_ADMIT', 'CCR_GUARD': 'LOCAL_GUARD', 'CCR_ROBUST': 'LOCAL_ROBUST'}
    bridge = []
    for r in read(C / 'stress_branches.csv'):
        st = int(r['start_index'])
        p = r['policy']
        if st not in (0, 1440, 4320, 8640) or p not in mapping:
            continue
        period = r['period']
        k = (period, float(r['grid_kw']), r['rule'], r['normal_policy'], st)
        times = (0, 30, 60, 90, 120, 150) if r['pattern'] == 'REGULAR' else (0, 8, 30, 38, 60, 90, 120, 150)
        jobs = [(t, 0, TARGETS[i % 4], ref[TARGETS[i % 4]]) for i, t in enumerate(times)]
        x = simulate([traces[period][st:st + T]], [states[k]], jobs, mapping[p], lambda i, t: actual_power(r['fault'], i, t), [True], ((0,),), int(r['ports']), 15, q)
        fields = {'admitted': 'admitted', 'completed': 'completed', 'completed_target_kwh': 'completed_vehicle_target_kwh', 'critical_ac_kwh': 'critical_ac_served_kwh', 'partial_ac_kwh': 'partial_job_ac_kwh', 'routine_served_kwh': 'routine_served_kwh', 'routine_port_limited_kwh': 'routine_port_limited_kwh', 'aux_unserved_kwh': 'auxiliary_unserved_kwh', 'final_kwh': 'final_kwh'}
        error = max((abs(x[a] - float(r[b])) for a, b in fields.items()))
        assert error < 1e-06, (k, p, error)
        bridge.append(dict(period=period, start_index=st, policy=p, fault=r['fault'], ports=r['ports'], max_error=error))
    assert len(bridge) == 4608
    write(O / 'bridge_regression.csv', bridge)
    print('SINGLE SITE REGRESSION:', len(bridge), 'PASS', flush=True)
    results = []
    paired = []
    scenarios = 0
    for period in sorted(traces):
        for grid in (60, 120):
            for rule in ('ALL_HEADROOM', 'NO_UNOBSERVED'):
                for st in STARTS:
                    offsets = [st + 180 * i for i in range(4)]
                    loads = [traces[period][i:i + T] for i in offsets]
                    initial = [states[period, grid, rule, 'FIXED_R30', i] for i in offsets]
                    for pattern in ('BALANCED', 'HOTSPOT'):
                        jobs = make_jobs(ref, st, pattern)
                        for fault in FAULTS:
                            access = [fault != 'ACCESS_LOSS', True, True, True]
                            for deadline in DEADLINES:
                                meta = dict(period=period, grid_kw=grid, rule=rule, start_index=st, pattern=pattern, fault=fault, deadline_min=deadline)
                                local = {}
                                for p in POLICIES:
                                    x = simulate(loads, initial, jobs, p, lambda i, t: actual_power(fault, i, t), access, TRAVEL, 2, deadline, q)
                                    if fault != 'PHASED_DERATE':
                                        assert x['admitted_incomplete'] == 0
                                    local[p] = x
                                    results.append(dict(**meta, policy=p, **x))
                                comparisons = (('NETWORK_ADMIT', 'LOCAL_ADMIT'), ('NETWORK_GUARD', 'LOCAL_GUARD'), ('NETWORK_ADMIT', 'NEAREST_ADMIT'), ('NETWORK_ROBUST', 'NETWORK_GUARD'))
                                for p, b in comparisons:
                                    x, y = (local[p], local[b])
                                    near(x['initial_kwh'], y['initial_kwh'])
                                    assert x['jobs'] == y['jobs'] and x['routine_demand_kwh'] == y['routine_demand_kwh']
                                    if deadline == 15 and b == 'LOCAL_ADMIT':
                                        assert x == y
                                    if deadline == 15 and b == 'LOCAL_GUARD':
                                        assert x == y
                                    paired.append(dict(**meta, policy=p, baseline=b, delta_completed=x['completed'] - y['completed'], delta_target_kwh=x['completed_target_kwh'] - y['completed_target_kwh'], delta_routine_kwh=x['routine_served_kwh'] - y['routine_served_kwh']))
                                scenarios += 1
                print('NETWORK BLOCK COMPLETE:', period, grid, rule, len(results), flush=True)
    assert scenarios == 3744
    assert len(results) == 22464
    assert len(paired) == 14976
    write(O / 'network_branches.csv', results)
    write(O / 'paired_network_effects.csv', paired)
    groups = defaultdict(list)
    for r in results:
        groups[tuple((r[k] for k in ('fault', 'deadline_min', 'pattern', 'policy')))].append(r)
    agg = []
    for k, rr in sorted(groups.items()):
        assert len(rr) == 208
        sums = {f: sum((r[f] for r in rr)) for f in ('jobs', 'admitted', 'completed', 'admitted_incomplete', 'completed_target_kwh', 'redirected_completed', 'travel_completed_min')}
        agg.append(dict(zip(('fault', 'deadline_min', 'pattern', 'policy'), k)) | dict(branches=len(rr), **sums, completion_pct=100 * sums['completed'] / sums['jobs'], admitted_completion_pct=100 * sums['completed'] / sums['admitted'] if sums['admitted'] else None, mean_routine_kwh=math.fsum((r['routine_served_kwh'] for r in rr)) / len(rr), mean_partial_kwh=math.fsum((r['partial_ac_kwh'] for r in rr)) / len(rr), mean_aux_unserved_kwh=math.fsum((r['aux_unserved_kwh'] for r in rr)) / len(rr), **{f'completion_{z}_pct': 100 * sum((r[f'completed_{z}'] for r in rr)) / sum((r[f'requested_{z}'] for r in rr)) for z in TARGETS}))
    write(O / 'network_summary.csv', agg)
    pairgroups = defaultdict(list)
    for r in paired:
        pairgroups[tuple((r[k] for k in ('fault', 'deadline_min', 'pattern', 'policy', 'baseline')))].append(r)
    effects = []
    for k, rr in sorted(pairgroups.items()):
        effects.append(dict(zip(('fault', 'deadline_min', 'pattern', 'policy', 'baseline'), k)) | dict(branches=len(rr), improved=sum((r['delta_completed'] > 0 for r in rr)), worsened=sum((r['delta_completed'] < 0 for r in rr)), equal=sum((r['delta_completed'] == 0 for r in rr)), net_completed=sum((r['delta_completed'] for r in rr)), net_target_kwh=sum((r['delta_target_kwh'] for r in rr)), mean_delta_routine_kwh=math.fsum((r['delta_routine_kwh'] for r in rr)) / len(rr)))
    write(O / 'paired_summary.csv', effects)
    summary = dict(stage='STAGE_08', status='NETWORK_PILOT_COMPLETE', targeted_tests=10, bridge_checks=len(bridge), max_bridge_error=max((r['max_error'] for r in bridge)), base_scenarios=scenarios, branches=len(results), paired_comparisons=len(paired), station_minute_steps=len(results) * 4 * T, max_step_balance_error_kwh=max((r['max_step_error_kwh'] for r in results)), max_site_balance_error_kwh=max((r['max_site_balance_error_kwh'] for r in results)), real_city_validation=False, travel_energy_modeled=False, independent_station_measurements=False, future_fault_schedule_used=False, deadline_15_network_local_equivalence='PASS')
    config = dict(stations=4, capacity_per_station_kwh=CAP, physical_floor_kwh=FLOOR, normal_policy='FIXED_R30', ports_per_station=2, port_cap_ac_kw=120, aux_kw_per_station=AUX, eta_discharge=ETA, travel_minutes=TRAVEL, site_profile_offsets_min=[0, 180, 360, 540], starts=STARTS, deadline_minutes=DEADLINES, service_minutes=15, service_ac_requirements=ref, policies=POLICIES, faults=FAULTS, synthetic=True, reservation='Port and constant-rate capacity held at dispatch including travel; no queue or reroute after assignment', routine_scope='Recorded demand only, optimistic port allocation', fault_schedule='Nominal all 120; phased 80 at 5/35/65/95 min, 50 at 95/125/155/125 min; access loss site 0 inaccessible all outage')
    for name, obj in (('summary.json', summary), ('config.json', config)):
        (O / name).write_text(json.dumps(obj, indent=2, allow_nan=False))
    print()
    print('=' * 90)
    print('COPY-PASTE REPORT - STAGE 08')
    print('=' * 90)
    print(json.dumps(summary, indent=2))
    print()
    print('SELECTED RESULTS: HOTSPOT, 30 MIN TOTAL DEADLINE')
    for r in agg:
        if r['pattern'] == 'HOTSPOT' and r['deadline_min'] == 30:
            print(json.dumps(r))
    print()
    print('PAIRED NETWORK EFFECTS:')
    for r in effects:
        if r['deadline_min'] in (20, 30) and r['policy'] in ('NETWORK_ADMIT', 'NETWORK_GUARD') and r['baseline'].startswith('LOCAL'):
            print(json.dumps(r))
    print()
    print('STAGE_08_STATUS:', summary['status'])
    print('=' * 90)
if __name__ == '__main__':
    main(*map(Path, sys.argv[1:]))
