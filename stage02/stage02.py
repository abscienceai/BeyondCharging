import csv, json, math, random, hashlib
from pathlib import Path
from dataclasses import dataclass, replace, asdict

ROOT = Path(__file__).resolve().parent
OUT = ROOT / 'results'
OUT.mkdir(exist_ok=True)
TOL = 1e-8

@dataclass(frozen=True)
class Loss:
    idle_kw: float = 0.12
    a: float = 0.008
    b: float = 0.00024

@dataclass(frozen=True)
class Case:
    name: str
    grid_kw: float = 150
    pv_kw: float = 0
    connected: bool = True
    island: bool = False
    bus_ok: bool = True
    accessible: bool = True
    modules: int = 3
    derating: float = 1.0
    accept_kw: float = 120
    aux_kw: float = 2
    initial_kwh: float = 0
    floor_kwh: float = 0
    battery_kw: float = 0
    duration_min: int = 15
    need_kwh: float = 20

# Power at charger output; each active module shares equally.
def input_kw(p, k, loss):
    if p <= 0:
        return 0.0
    return p * (1 + loss.a) + k * loss.idle_kw + loss.b * p*p/k

# Solver A: bisection for each possible number of active modules.
def dispatch(budget, n, cap, target, loss, policy='optimal'):
    best = (0.0, 0.0, 0)
    if n == 0 or cap == 0 or target == 0 or budget <= 0:
        return best
    counts = range(1,n+1) if policy == 'optimal' else [n]
    for k in counts:
        if budget <= k*loss.idle_kw:
            continue
        hi = min(target,k*cap)
        if input_kw(hi,k,loss) <= budget:
            p = hi
        else:
            lo = 0.0
            for _ in range(55):
                mid = (lo+hi)/2
                if input_kw(mid,k,loss) <= budget:
                    lo = mid
                else:
                    hi = mid
            p = lo
        q = input_kw(p,k,loss)
        if p > best[0]+1e-10 or (abs(p-best[0]) <= 1e-10 and q < best[1]):
            best = (p,q,k)
    return best

# Solver B: algebraic inverse of quadratic loss equation.
def oracle(budget,n,cap,target,loss,policy='optimal'):
    options = [(0.,0.,0)]
    for k in (range(1,n+1) if policy == 'optimal' else [n]):
        if k == 0 or budget <= k*loss.idle_kw:
            continue
        d = budget-k*loss.idle_kw
        A = 1+loss.a
        B = loss.b/k
        p = 2*d/(A+math.sqrt(A*A+4*B*d))
        p = min(p,target,k*cap)
        if p > 0:
            q = p + k*loss.idle_kw + loss.a*p + loss.b*p*p/k
            options.append((p,q,k))
    maximum = max(x[0] for x in options)
    return min((x for x in options if abs(x[0]-maximum)<=1e-10),key=lambda x:x[1])

def simulate(c, loss=Loss(), dt_seconds=60, policy='optimal', eta_grid=.97, eta_bat=.95, module_kw=50):
    assert c.duration_min*60 % dt_seconds == 0
    assert 0 <= c.floor_kwh <= c.initial_kwh
    assert 0 <= c.modules <= 3 and 0 <= c.derating <= 1
    dt = dt_seconds/3600
    stored = c.initial_kwh
    sums = dict(grid_kwh=0.,pv_bus_kwh=0.,battery_kwh=0.,vehicle_kwh=0.,aux_kwh=0.,unserved_aux_kwh=0.,grid_loss_kwh=0.,battery_loss_kwh=0.,module_loss_kwh=0.)
    rows=[]
    maxerr=0.
    for step in range(c.duration_min*60//dt_seconds):
        live = c.bus_ok and (c.connected or c.island)
        grid = c.grid_kw*eta_grid if live and c.connected else 0.
        pv = c.pv_kw if live else 0.
        bat = min(c.battery_kw,max(0.,stored-c.floor_kwh)/dt)*eta_bat if live else 0.
        supply = grid+pv+bat
        aux = min(c.aux_kw,supply) if live else 0.
        budget = max(0.,supply-aux)
        target = c.accept_kw if live and c.accessible and aux >= c.aux_kw-TOL else 0.
        p,q,k = dispatch(budget,c.modules,module_kw*c.derating,target,loss,policy)
        want = aux+q
        used_pv=min(pv,want)
        used_grid=min(grid,max(0.,want-used_pv))
        used_bat=min(bat,max(0.,want-used_pv-used_grid))
        withdrawn=used_bat/eta_bat*dt
        stored-=withdrawn
        inc=dict(grid_kwh=used_grid/eta_grid*dt,pv_bus_kwh=used_pv*dt,battery_kwh=withdrawn,vehicle_kwh=p*dt,aux_kwh=aux*dt,unserved_aux_kwh=(c.aux_kw-aux)*dt,grid_loss_kwh=(used_grid/eta_grid-used_grid)*dt,battery_loss_kwh=(used_bat/eta_bat-used_bat)*dt,module_loss_kwh=(q-p)*dt)
        ein=inc['grid_kwh']+inc['pv_bus_kwh']+inc['battery_kwh']
        eout=sum(inc[x] for x in ('vehicle_kwh','aux_kwh','grid_loss_kwh','battery_loss_kwh','module_loss_kwh'))
        err=abs(ein-eout);maxerr=max(maxerr,err)
        assert err<TOL and stored>=c.floor_kwh-TOL
        assert p<=min(k*module_kw*c.derating,c.accept_kw)+TOL and k<=c.modules
        assert q<=budget+TOL and min(inc.values())>=-TOL
        if not live or not c.accessible: assert p==0
        for key,v in inc.items(): sums[key]+=v
        rows.append(dict(case=c.name,policy=policy,step=step+1,active_modules=k,output_kw=p,module_input_kw=q,battery_end_kwh=stored,balance_error_kwh=err,**inc))
    ein=sums['grid_kwh']+sums['pv_bus_kwh']+sums['battery_kwh']
    eout=sum(sums[x] for x in ('vehicle_kwh','aux_kwh','grid_loss_kwh','battery_loss_kwh','module_loss_kwh'))
    assert abs(ein-eout)<TOL
    assert abs(c.initial_kwh-stored-sums['battery_kwh'])<TOL
    return dict(case=c.name,policy=policy,nominal_kw=3*module_kw,margin_kwh=sums['vehicle_kwh']-c.need_kwh,feasible=sums['vehicle_kwh']+TOL>=c.need_kwh,battery_end_kwh=stored,max_balance_error_kwh=maxerr,**sums),rows

def write_csv(name,rows):
    with (OUT/name).open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)

# Deterministic cross-checks between two numerical implementations.
rng=random.Random(42)
max_oracle_err=0.
for i in range(2000):
    budget=rng.uniform(0,220);n=rng.randrange(4);cap=rng.uniform(0,50);target=rng.uniform(0,180)
    loss=Loss(rng.uniform(0,.4),rng.uniform(0,.03),rng.uniform(0,.001))
    for policy in ('optimal','all_on'):
        p,q,k=dispatch(budget,n,cap,target,loss,policy)
        po,qo,ko=oracle(budget,n,cap,target,loss,policy)
        err=max(abs(p-po),abs(q-qo));max_oracle_err=max(max_oracle_err,err)
        assert err<TOL,(i,p,po,q,qo)

# Independent simple boundary expectations.
assert dispatch(0,3,50,120,Loss())==(0.,0.,0)
assert dispatch(.12,3,50,120,Loss())==(0.,0.,0)
assert dispatch(200,0,50,120,Loss())==(0.,0.,0)
assert abs(dispatch(200,2,50,120,Loss())[0]-100)<TOL
assert abs(dispatch(200,3,25,120,Loss())[0]-75)<TOL
assert abs(dispatch(200,3,50,60,Loss())[0]-60)<TOL

# Stage 01 regression with the same loss model and time step.
prev=ROOT.parent/'stage01'/'results'
with (prev/'scenario_config.json').open() as f: old=json.load(f)
with (prev/'scenario_results.csv').open() as f: prior={r['scenario']:float(r['vehicle_energy_kwh']) for r in csv.DictReader(f)}
reg=[]
for s in old:
    c=Case(s['name'],grid_kw=s['grid_kw'],pv_kw=s['pv_bus_kw'],connected=s['grid_connected'],island=s['island_ready'],accessible=s['accessible'],modules=s['active_modules'],accept_kw=s['vehicle_accept_kw'],aux_kw=s['auxiliary_kw'],initial_kwh=s['battery_initial_kwh'],floor_kwh=s['battery_floor_kwh'],battery_kw=s['battery_discharge_kw'],duration_min=s['duration_min'],need_kwh=s['required_kwh'])
    r,_=simulate(c,Loss(0,1/s['eta_output']-1,0),eta_grid=s['eta_grid'],eta_bat=s['eta_battery'],module_kw=s['module_kw'])
    err=abs(r['vehicle_kwh']-prior[c.name]);assert err<TOL,(c.name,err)
    reg.append(dict(case=c.name,stage01_kwh=prior[c.name],stage02_fixed_efficiency_kwh=r['vehicle_kwh'],error_kwh=err))
write_csv('stage01_regression.csv',reg)

base=Case('NORMAL')
buf=replace(base,initial_kwh=80,floor_kwh=20,battery_kw=100)
cases=[base,replace(base,name='LOW_LOAD',accept_kw=10),replace(base,name='MEDIUM_LOAD',accept_kw=35),replace(base,name='ONE_MODULE_LOST',modules=2),replace(base,name='TWO_MODULES_LOST',modules=1),replace(base,name='DERATE_70_PERCENT',derating=.7),replace(base,name='DERATE_40_PERCENT',derating=.4),replace(base,name='GRID_60',grid_kw=60),replace(buf,name='GRID_60_BUFFER',grid_kw=60),replace(buf,name='BLACKOUT_NO_ISLAND',connected=False),replace(buf,name='BLACKOUT_ISLAND',connected=False,island=True),replace(buf,name='BLACKOUT_PV',connected=False,island=True,pv_kw=20),replace(buf,name='LOW_RESERVE',connected=False,island=True,initial_kwh=25),replace(buf,name='COMMON_BUS_FAULT',bus_ok=False),replace(buf,name='ACCESS_LOST',accessible=False),replace(buf,name='COMBINED_STRESS',grid_kw=60,modules=2,derating=.7),replace(base,name='AUX_SHORTAGE',grid_kw=1)]
results=[];traces=[];resolution=[]
for c in cases:
    for policy in ('optimal','all_on'):
        r,trace=simulate(c,policy=policy);results.append(r);traces.extend(trace)
    r60=results[-2]
    r10,_=simulate(c,dt_seconds=10)
    r1,_=simulate(c,dt_seconds=1)
    resolution.append(dict(case=c.name,kwh_60s=r60['vehicle_kwh'],kwh_10s=r10['vehicle_kwh'],kwh_1s=r1['vehicle_kwh'],delta_60s_vs_1s=abs(r60['vehicle_kwh']-r1['vehicle_kwh'])))
write_csv('scenarios.csv',results);write_csv('trace.csv',traces);write_csv('resolution.csv',resolution)
curve=[]
for p in range(1,151):
    for policy in ('optimal','all_on'):
        out,q,k=dispatch(1000,3,50,p,Loss(),policy)
        assert abs(out-p)<TOL
        curve.append(dict(output_kw=out,policy=policy,modules=k,input_kw=q,loss_kw=q-out,efficiency=out/q))
write_csv('efficiency_curve.csv',curve)
(OUT/'config.json').write_text(json.dumps(dict(loss=asdict(Loss()),cases=[asdict(c) for c in cases],source_efficiencies={'grid':.97,'battery':.95},module_kw=50,parameter_status='synthetic_not_calibrated'),indent=2))
summary=dict(status='PASS',stage01_regression_passed=len(reg),oracle_comparisons=4000,max_oracle_error_kw=max_oracle_err,scenario_count=len(cases),policy_runs=len(results),max_energy_balance_error_kwh=max(x['max_balance_error_kwh'] for x in results),max_resolution_difference_kwh=max(x['delta_60s_vs_1s'] for x in resolution),parameter_status='synthetic_not_calibrated')
(OUT/'summary.json').write_text(json.dumps(summary,indent=2))
print('STAGE 02 FINAL REPORT')
print(f"{'CASE':27s} {'OPT_kWh':>10s} {'ALL_kWh':>10s} {'OPT_LOSS':>10s} {'ALL_LOSS':>10s} {'FEASIBLE':>9s}")
for a,b in zip(results[::2],results[1::2]):
    print(f"{a['case']:27s} {a['vehicle_kwh']:10.4f} {b['vehicle_kwh']:10.4f} {a['module_loss_kwh']:10.5f} {b['module_loss_kwh']:10.5f} {str(a['feasible']):>9s}")
print('TIME RESOLUTION:',json.dumps(resolution,indent=2))
print(json.dumps(summary,indent=2))
print('SOURCE SHA256:',hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
print('STAGE_02_STATUS: PASS')
