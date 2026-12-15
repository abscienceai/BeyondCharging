import csv, json, hashlib, math, sys, types
from pathlib import Path
from collections import defaultdict, Counter
from datetime import datetime

ROOT, RUN = map(Path, sys.argv[1:3])
OUT = RUN/'results'
OUT.mkdir(exist_ok=True)
P = {
 'network': ('stage08/runs/run_V3nhRez9/network_ccr.py','e18fe7c2c2ef30ff7c7875bb143187e3abde0d6e6d501fb3e893c232c328aa55'),
 'trace': ('stage04/runs/run_m4CDNIg2/results/pilot_ac_demand.csv','d76e8252f703716c25bc74f8357aaac56587faba1ddf9913f2723e5d23e7babb'),
 'hardware': ('stage09/runs/run_94rp2F3E/results/hardware_branches.csv','c2483ff8cf1ad31c4860fa2a8fb9e3dca29f3e88493878540bdeb44a90c982de'),
 'fresh': ('stage10/runs/run_jTnQE58C/results/fresh_validation_branches.csv','e8fc178c2fbff1d9138a9981a8996d135420a231cdc2ce758fc1c2897388ea54'),
 'arrivals': ('stage10/runs/run_jTnQE58C/results/new_arrival_manifest.csv','7029d9b4192b31195e3279d61129d718080540951ddaecebb7aa0a2a6dbca2ce'),
 'ref': ('stage07c/runs/run_BzhZPLrM/results/empirical_service_references.csv','6a16852f466bea70ee3b5412f7c065053d036ac61b61eebfd5725e469293f9c0')}

def require(ok, msg):
    if not ok: raise RuntimeError(str(msg))
def near(a,b,tol=1e-6):
    require(abs(float(a)-float(b))<=tol,(a,b))
def read(p):
    with p.open(newline='',encoding='utf-8-sig') as f: return list(csv.DictReader(f))
def rows(k): return read(ROOT/P[k][0])
def write(name,rr):
    require(rr,'empty '+name)
    with (OUT/name).open('w',newline='',encoding='utf-8') as f:
        w=csv.DictWriter(f,fieldnames=list(dict.fromkeys(k for r in rr for k in r)))
        w.writeheader(); w.writerows(rr)
def dump(name,obj):
    (OUT/name).write_text(json.dumps(obj,indent=2,allow_nan=False)+'\n')
def ident(r): return (r['period'],float(r['grid_kw']),r['rule'],int(r['start_index']))
def ck(r): return ident(r)+(int(r['seed']),r['pattern'],r['fault'],int(r['deadline_min']))
def patch_once(s,a,b):
    require(s.count(a)==1,'Source pattern mismatch: '+a); return s.replace(a,b,1)

# Original engine is read-only; extensions preserve its minute-level ledger.
def engines(source):

    import ast

    old = types.ModuleType('frozen_network')

    exec(
        compile(
            source,
            'frozen_network.py',
            'exec'
        ),
        old.__dict__
    )

    tree = ast.parse(source)


    # ========================================================
    # STRUCTURAL SOURCE VALIDATION
    # ========================================================

    def one(items, label):

        items = list(items)

        require(
            len(items) == 1,

            f'AST pattern {label}: '
            f'expected 1, found {len(items)}'
        )

        return items[0]


    def expr(s):

        return ast.parse(
            s,
            mode='eval'
        ).body


    sim = one(

        (
            n for n in tree.body

            if isinstance(n, ast.FunctionDef)

            and n.name == 'simulate'
        ),

        'simulate'
    )


    # ========================================================
    # 1. TRAVEL ENERGY REQUIREMENT
    # ========================================================

    check = one(

        (
            n for n in ast.walk(sim)

            if isinstance(n, ast.FunctionDef)

            and n.name == 'check'
        ),

        'check'
    )

    require(

        [a.arg for a in check.args.args]
        == ['i', 'o', 'q'],

        'Check function signature changed'
    )

    adjustment = ast.parse(

        'q = q + '
        'TRAVEL_AC_PER_MIN * travel[o][i]'

    ).body[0]

    check.body.insert(
        0,
        adjustment
    )


    # ========================================================
    # 2. SIMULTANEOUS ARRIVAL ORDERING
    # ========================================================

    loop = one(

        (
            n for n in ast.walk(sim)

            if isinstance(n, ast.For)

            and ast.unparse(n.target)
            == '(jid, o, z, q)'

            and isinstance(n.iter, ast.Call)

            and ast.unparse(n.iter.func)
            == 'arrivals.get'
        ),

        'arrival loop'
    )

    original_iteration = loop.iter

    loop.iter = ast.IfExp(

        test=expr(
            "policy == 'NETWORK_SMALL_FIRST'"
        ),

        body=ast.Call(

            func=ast.Name(
                id='sorted',
                ctx=ast.Load()
            ),

            args=[
                original_iteration
            ],

            keywords=[

                ast.keyword(

                    arg='key',

                    value=expr(
                        'lambda j: (j[3], j[0])'
                    )
                )
            ]
        ),

        orelse=original_iteration
    )


    # ========================================================
    # 3. ADVANCED FEASIBLE SITE RANKING
    # ========================================================

    rank = one(

        (
            n for n in loop.body

            if isinstance(n, ast.Assign)

            and any(

                ast.unparse(t) == '(i, x)'

                for t in n.targets
            )

            and isinstance(n.value, ast.Call)

            and ast.unparse(n.value.func) == 'min'

            and n.value.args

            and ast.unparse(n.value.args[0])
            == 'viable'
        ),

        'viable site ranking'
    )

    ranking_source = """
if policy == 'NETWORK_HEADROOM':

    i, x = min(

        viable,

        key=lambda v: (
            -v[1][4],
            v[1][0],
            v[0]
        )
    )

elif policy == 'NETWORK_POWER_MARGIN':

    i, x = min(

        viable,

        key=lambda v: (

            -(
                power[v[0]]
                - AUX
                - 60 * (

                    v[1][3]

                    + sum(

                        j['rate']

                        for j in active[v[0]]
                    )
                )
            ),

            -v[1][4],

            v[1][0],

            v[0]
        )
    )

else:

    pass
"""

    ranking = ast.parse(
        ranking_source
    ).body[0]

    # Keep the original ranking unchanged
    # for the original network policies.

    ranking.orelse[0].orelse = [
        rank
    ]

    loop.body[
        loop.body.index(rank)
    ] = ranking


    # ========================================================
    # 4. CONSISTENT ENERGY RESERVATION
    # ========================================================

    app = one(

        (
            n for n in ast.walk(loop)

            if isinstance(n, ast.Call)

            and ast.unparse(n.func)
            == 'active[i].append'
        ),

        'active reservation'
    )

    require(

        len(app.args) == 1,

        'Unexpected reservation argument count'
    )

    record = app.args[0]

    energy_expression = (

        'q + TRAVEL_AC_PER_MIN * delay'
    )

    if (

        isinstance(record, ast.Call)

        and ast.unparse(record.func) == 'dict'
    ):

        kw = one(

            (
                k for k in record.keywords

                if k.arg == 'q'
            ),

            'reserved energy keyword'
        )

        require(

            ast.unparse(kw.value) == 'q',

            'Reserved energy expression changed'
        )

        kw.value = expr(
            energy_expression
        )

    elif isinstance(record, ast.Dict):

        ix = one(

            (
                i

                for i, k in enumerate(record.keys)

                if isinstance(k, ast.Constant)

                and k.value == 'q'
            ),

            'reserved energy key'
        )

        require(

            ast.unparse(record.values[ix]) == 'q',

            'Reserved energy expression changed'
        )

        record.values[ix] = expr(
            energy_expression
        )

    else:

        raise RuntimeError(

            'Unsupported reservation record: '

            + ast.unparse(record)
        )


    # ========================================================
    # 5. BUILD ISOLATED EXTENDED SIMULATOR
    # ========================================================

    ast.fix_missing_locations(tree)

    s = ast.unparse(tree) + '\n'

    new = types.ModuleType(
        'extended_network'
    )

    new.TRAVEL_AC_PER_MIN = 0.

    exec(

        compile(

            s,

            'extended_network.py',

            'exec'
        ),

        new.__dict__
    )

    print(

        'STRUCTURAL ENGINE EXTENSIONS: 4/4 PASS',

        flush=True
    )

    return old, new, s


def decode(value,ref):
    v=json.loads(value)
    if isinstance(v,dict): v=v['jobs']
    def get(d,*names):
        for n in names:
            if n in d:return d[n]
        raise RuntimeError('Unrecognized job fields: '+str(d))
    out=[]
    for j in v:
        if isinstance(j,dict):
            t=get(j,'t','time','arrival','arrival_min','arrival_t','time_min','request_min','request_time_min','minute')
            o=get(j,'o','origin','site','origin_site','origin_site_index','origin_index')
            z=get(j,'z','target','target_kwh','target_vehicle_kwh','target_dc_kwh')
            q=next((j[k] for k in ('q','required_ac_kwh','ac_kwh','q_ac_kwh','required_ac','required_ac_energy_kwh') if k in j),None)
        else:
            require(len(j) in (3,4),j); t,o,z=j[:3]; q=j[3] if len(j)==4 else None
        if isinstance(o,str) and o in 'ABCD' and len(o)==1:o='ABCD'.index(o)
        t,o,z=int(float(t)),int(float(o)),int(float(z))
        require(z in ref and 0<=o<4 and 0<=t<=150,j)
        if q is not None:near(q,ref[z])
        out.append((t,o,z,ref[z]))
    require(len(out)==24 and Counter(z for t,o,z,q in out)=={10:6,15:6,20:6,25:6},'Job manifest target counts')
    return out

# Offline optimum of a relaxation: no routine or failed-job energy;
# future faults known, no charging-rate flexibility. The last-service
# auxiliary constraint follows from a non-recharging, always-on AC bus.
def offline(jobs,initial,access,travel,deadline,ports,power,eta=.95,floor=20.,aux=2.):
    import numpy as np
    from scipy.optimize import milp, Bounds, LinearConstraint
    from scipy.sparse import coo_matrix
    opt=[]
    for jid,(t,o,z,q) in enumerate(jobs):
        for i in range(4):
            a=t+travel[o][i]; b=a+15
            if access[i] and b<=t+deadline and q*4<=120+1e-8 and all(q*4+aux<=power(i,m)+1e-8 for m in range(a,b)):
                opt.append((jid,i,t,a,b,q))
    if not opt: return dict(offline_feasible=0,offline_upper=0,solver_status=0,optimal=True,options=0,assignment_json='[]')
    n=len(opt); ri=[]; ci=[]; vals=[]; ub=[]
    def row(entries,b):
        for j,v in entries: ri.append(len(ub)); ci.append(j); vals.append(v)
        ub.append(b)
    for j in range(len(jobs)):
        row([(k,1) for k,x in enumerate(opt) if x[0]==j],1)
    for i in range(4):
        oo=[(k,x) for k,x in enumerate(opt) if x[1]==i]
        row([(k,x[5]) for k,x in oo]+[(n+i,aux/60)],max(0.,initial[i]-floor)*eta)
        for k,x in oo:row([(k,x[4]),(n+i,-1)],0)
        for t in range(180):
            a=[(k,1) for k,x in oo if x[2]<=t<x[4]]
            b=[(k,4*x[5]) for k,x in oo if x[3]<=t<x[4]]
            if a:row(a,ports)
            if b:row(b,max(0.,power(i,t)-aux))
    A=coo_matrix((vals,(ri,ci)),shape=(len(ub),n+4)).tocsc()
    res=milp(c=np.r_[-np.ones(n),np.zeros(4)],integrality=np.r_[np.ones(n),np.zeros(4)],
      bounds=Bounds(np.zeros(n+4),np.r_[np.ones(n),np.full(4,180.)]),
      constraints=LinearConstraint(A,-np.inf,np.array(ub)),options={'time_limit':3.,'mip_rel_gap':0.})
    require(res.status in (0,1),'MILP status: '+str(res.message))
    count=0; chosen=[]
    if res.x is not None:
        x=res.x.copy(); x[:n]=np.rint(x[:n]);
        require(np.max(np.abs(x[:n]-res.x[:n]))<1e-5,'Nonintegral incumbent')
        chosen=[opt[k] for k in range(n) if x[k]>.5]; count=len(chosen)
        # Independently audit assignment, port, actual power and energy.
        require(len({v[0] for v in chosen})==count,'Duplicate job')
        for i in range(4):
            cs=[v for v in chosen if v[1]==i]
            use=sum(v[5] for v in cs)+aux/60*max([0]+[v[4] for v in cs])
            require(use<=max(0.,initial[i]-floor)*eta+1e-5,'Offline energy')
            for t in range(180):
                require(sum(v[2]<=t<v[4] for v in cs)<=ports,'Offline ports')
                require(sum(4*v[5] for v in cs if v[3]<=t<v[4])<=max(0.,power(i,t)-aux)+1e-5,'Offline power')
    dual=getattr(res,'mip_dual_bound',None)
    # Conservative integer upper bound (ceil tolerates numerical noise).
    upper=min(len(jobs),math.ceil(-dual+1e-7)) if dual is not None and math.isfinite(dual) else len(jobs)
    if res.status==0: upper=count
    require(count<=upper,'Invalid solver bound')
    return dict(offline_feasible=count,offline_upper=upper,solver_status=int(res.status),optimal=bool(res.status==0),options=n,assignment_json=json.dumps(chosen))

OLD=('LOCAL_ADMIT','NEAREST_ADMIT','NETWORK_ADMIT')
NEW=('NETWORK_HEADROOM','NETWORK_POWER_MARGIN','NETWORK_SMALL_FIRST')
METRICS=('jobs','admitted','completed','admitted_incomplete','denied','completed_target_kwh','redirected','redirected_completed','travel_assigned_min','travel_completed_min','critical_ac_kwh','partial_ac_kwh','routine_demand_kwh','routine_served_kwh','routine_port_limited_kwh','aux_unserved_kwh','initial_kwh','final_kwh')

def main():
    for p,h in P.values():
        require(hashlib.sha256((ROOT/p).read_bytes()).hexdigest()==h,'SHA mismatch '+p)
    print('FROZEN INPUT HASHES: 6/6 PASS',flush=True)
    old,new,src=engines((ROOT/P['network'][0]).read_text())
    (RUN/'extended_network.py').write_text(src)
    ref={int(r['target_vehicle_kwh']):float(r['required_ac_kwh']) for r in rows('ref')}
    near(ref[20],23.587159586323544); old.tests(ref); new.tests(ref)
    traces=defaultdict(list)
    for r in rows('trace'):
        a=(float(r['ccs1_observed_kw'] or 0),float(r['ccs2_observed_kw'] or 0)); near(sum(a),r['recorded_ac_demand_kw'])
        traces[r['period']].append((r['timestamp_local'],a))
    for k,v in traces.items():
        v.sort(); require(len(v)==10080,'Trace length')
        require(all((datetime.fromisoformat(b[0])-datetime.fromisoformat(a[0])).total_seconds()==60 for a,b in zip(v,v[1:])),'Trace clock')
        traces[k]=[a for t,a in v]
    states={}
    for r in rows('hardware'):
        if float(r['capacity_kwh'])!=100 or float(r['inverter_kw'])!=120 or r['mobility']!='BASE_30' or r['distribution']!='ORIGINAL':continue
        k=ident(r); v=tuple(float(r[f'initial_site_{i}_kwh']) for i in 'abcd')
        if k in states:
            for a,b in zip(v,states[k]):near(a,b)
        states[k]=v
    require(len(states)==64,('Starting states',len(states)))
    manifest={}
    for r in rows('arrivals'):
        k=ident(r)+(int(r['seed']),r['pattern']); require(k not in manifest,'Duplicate arrivals'); manifest[k]=decode(r['jobs_json'],ref)
    require(len(manifest)==512,'Manifest size')
    frozen={}
    for r in rows('fresh'):
        k=ck(r)+(r['policy'],); require(k not in frozen,'Duplicate frozen branch'); frozen[k]=r
    require(len(frozen)==9216,'Frozen branch count')
    def inputs(k):
        a=k[:4]; p,g,r,st=a; f,d=k[-2:]
        return [traces[p][st+180*i:st+180*i+180] for i in range(4)], states[a],manifest[k[:6]],lambda i,t:old.actual_power(f,i,t),[f!='ACCESS_LOSS',True,True,True],d
    def meta(k):return dict(zip(('period','grid_kw','rule','start_index','seed','pattern','fault','deadline_min'),k))
    cases=sorted({k[:-1] for k in frozen}); require(len(cases)==3072,'Case count')
    # Phase 1: full regression before running new scientific experiments.
    regress=[]; error=0.
    for k in cases:
        loads,initial,jobs,power,access,d=inputs(k)
        for p in OLD:
            x=old.simulate(loads,initial,jobs,p,power,access,old.TRAVEL,2,d,ref[20]); y=frozen[k+(p,)]
            z=new.simulate(loads,initial,jobs,p,power,access,old.TRAVEL,2,d,ref[20])
            require(x==z,('Extended-engine regression',k,p))
            e=max(abs(float(x[f])-float(y[f])) for f in METRICS); require(e<1e-6,('Frozen regression',k,p,e)); error=max(error,e)
            regress.append(dict(**meta(k),policy=p,max_error=e))
    write('frozen_regression.csv',regress); print('FROZEN REGRESSION:',len(regress),'PASS; max error:',error,flush=True)
    result=[]; bounds=[]; sens=[]
    for ix,k in enumerate(cases,1):
        loads,initial,jobs,power,access,d=inputs(k); m=meta(k); best=0
        for p in OLD+NEW:
            x=new.simulate(loads,initial,jobs,p,power,access,old.TRAVEL,2,d,ref[20]); best=max(best,x['completed'])
            result.append(dict(**m,policy=p,**x))
        b=offline(jobs,initial,access,old.TRAVEL,d,2,power)
        require(best<=b['offline_upper'],('Upper bound violated',k,b,best))
        bounds.append(dict(**m,**b,best_online_completed=best,gap_to_upper=b['offline_upper']-best))
        if d==30:
            variants=[('BASE',2,old.TRAVEL,0.),('ONE_PORT',1,old.TRAVEL,0.),('DOUBLE_TRAVEL',2,tuple(tuple(2*x for x in a) for a in old.TRAVEL),0.),('TRAVEL_010',2,old.TRAVEL,.10/.88),('TRAVEL_030',2,old.TRAVEL,.30/.88)]
            for label,ports,travel,extra in variants:
                new.TRAVEL_AC_PER_MIN=extra
                x=new.simulate(loads,initial,jobs,'NETWORK_ADMIT',power,access,travel,ports,d,ref[20])
                sens.append(dict(**m,variant=label,travel_ac_kwh_per_min=extra,**x))
            new.TRAVEL_AC_PER_MIN=0.
        if ix%64==0: print('EXPERIMENT CASES:',ix,'/',len(cases),flush=True)
    write('assignment_branches.csv',result); write('offline_bounds.csv',bounds); write('mobility_sensitivity_branches.csv',sens)
    def aggregate(rr,fields):
        gg=defaultdict(list)
        for r in rr:gg[tuple(r[k] for k in fields)].append(r)
        out=[]
        for k,g in sorted(gg.items()):
            n=len(g); jobs=sum(r['jobs'] for r in g); c=sum(r['completed'] for r in g)
            out.append(dict(zip(fields,k),branches=n,jobs=jobs,completed=c,completion_pct=100*c/jobs,mean_routine_kwh=sum(r['routine_served_kwh'] for r in g)/n,mean_aux_unserved_kwh=sum(r['aux_unserved_kwh'] for r in g)/n,mean_partial_kwh=sum(r['partial_ac_kwh'] for r in g)/n))
        return out
    agg=aggregate(result,('pattern','fault','deadline_min','policy')); sa=aggregate(sens,('pattern','fault','variant'))
    write('assignment_summary.csv',agg); write('mobility_sensitivity_summary.csv',sa)
    bg=defaultdict(list)
    for r in bounds:bg[(r['pattern'],r['fault'],r['deadline_min'])].append(r)
    ba=[dict(pattern=k[0],fault=k[1],deadline_min=k[2],cases=len(g),offline_feasible=sum(r['offline_feasible'] for r in g),offline_upper=sum(r['offline_upper'] for r in g),optimal_cases=sum(r['optimal'] for r in g),best_online_completed=sum(r['best_online_completed'] for r in g)) for k,g in sorted(bg.items())]
    write('offline_summary.csv',ba)
    import scipy, numpy
    summary=dict(status='EXTENDED_ASSIGNMENT_COMPLETE',cases=len(cases),frozen_regressions=len(regress),regression_max_error=error,assignment_runs=len(result),offline_runs=len(bounds),offline_optimal=sum(r['optimal'] for r in bounds),sensitivity_runs=len(sens),max_site_balance_error=max(r['max_site_balance_error_kwh'] for r in result+sens),scipy=scipy.__version__,numpy=numpy.__version__,scope='Synthetic arrivals on reused observed traces; offline upper bound relaxes routine and failed-job energy; travel consumption sensitivity uses illustrative rates, not measured vehicle telemetry.')
    dump('summary.json',summary)
    print('\nCOPY-PASTE REPORT - STAGE 14B\n'+json.dumps(summary,indent=2))
    for name,rr in [('ASSIGNMENT',agg),('OFFLINE',ba),('SENSITIVITY',sa)]:
        print('\n'+name)
        for r in rr:
            if r['pattern']=='HOTSPOT' and r.get('deadline_min',30)==30: print(json.dumps(r))
    print('OUTPUT DIRECTORY:',OUT)

if __name__=='__main__':main()
