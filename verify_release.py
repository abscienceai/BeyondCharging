"""Verify the distributed CCR artifact; no raw measurements are required."""
from pathlib import Path
from collections import defaultdict
import csv, hashlib, importlib.util, json, math, sys

ROOT=Path(__file__).resolve().parent
H=ROOT/'stage09/runs/run_94rp2F3E/results'
V=ROOT/'stage10/runs/run_jTnQE58C/results'
N=ROOT/'stage08/runs/run_V3nhRez9'
G=ROOT/'stage11/runs/run_WqyWFNNW'


def check(c,m):
    if not c: raise RuntimeError(m)


def near(a,b,m):
    check(math.isclose(float(a),float(b),rel_tol=0,abs_tol=1e-6),m)


def read(p):
    with p.open(newline='',encoding='utf-8-sig') as f: return list(csv.DictReader(f))


def load(p): return json.loads(p.read_text())


def sums(rr,k): return math.fsum(float(r[k]) for r in rr)


def group(rows,fields):
    g=defaultdict(list)
    for r in rows: g[tuple(r[k] for k in fields)].append(r)
    return g


def main():
    if '--before-manifest' not in sys.argv:
        count=0
        for line in (ROOT/'SHA256SUMS.txt').read_text().splitlines():
            h,name=line.split('  ',1)
            p=ROOT/name
            check(p.resolve().is_relative_to(ROOT),'Unsafe manifest path')
            check(hashlib.sha256(p.read_bytes()).hexdigest()==h,f'Hash mismatch: {name}')
            count+=1
        print('RELEASE HASHES:',count,'PASS')
    s=load(V/'summary.json')
    check(s['status']=='FINAL_COMPUTATIONAL_VERIFICATION_COMPLETE','Stage 10 status')
    check(s['physical_upper_bound_violations']==0,'Stage 10 bounds')
    ref={int(k):float(v) for k,v in load(N/'results/config.json')['service_ac_requirements'].items()}
    fields=('capacity_kwh','inverter_kw','mobility','pattern','fault','distribution','policy')
    branches=read(H/'hardware_branches.csv')
    groups=group(branches,fields)
    check(len(branches)==43776 and len(groups)==684,'Stage 09 counts')
    maxerr=0.0
    for r in branches:
        initial=math.fsum(float(r[f'initial_site_{i}_kwh']) for i in 'abcd')
        near(initial,r['initial_kwh'],'Initial site energy')
        floor=.2*float(r['capacity_kwh'])
        check(4*floor-1e-6<=float(r['final_kwh'])<=initial+1e-6,'Storage bounds')
        done=sum(int(r[f'completed_{i}']) for i in ref)
        check(done==int(r['completed'])<=int(r['admitted'])<=int(r['jobs']),'Completion ledger')
        near(sum(i*int(r[f'completed_{i}']) for i in ref),r['completed_target_kwh'],'Completed energy target')
        near(sum(ref[i]*int(r[f'completed_{i}']) for i in ref)+float(r['partial_ac_kwh']),r['critical_ac_kwh'],'Critical AC energy')
        error=abs((initial-float(r['final_kwh']))*.95-float(r['critical_ac_kwh'])-float(r['routine_served_kwh'])-(24-float(r['aux_unserved_kwh'])))
        check(error<1e-6,'Energy balance')
        maxerr=max(maxerr,error)
    print('STAGE 09 ENERGY LEDGERS: 43776 PASS; max error =',maxerr)
    summary=read(V/'recomputed_hardware_summary.csv')
    check(len(summary)==684 and len(group(summary,fields))==684,'Hardware summary uniqueness')
    for r in summary:
        rr=groups[tuple(r[k] for k in fields)]
        check(len(rr)==64,'Hardware group size')
        for k in ('jobs','completed','admitted','completed_target_kwh'):
            near(sums(rr,k),r[k],k)
        near(100*sums(rr,'completed')/sums(rr,'jobs'),r['completion_pct'],'Completion pct')
        for dest,src in [('mean_routine_kwh','routine_served_kwh'),('mean_aux_unserved_kwh','aux_unserved_kwh')]:
            near(sums(rr,src)/len(rr),r[dest],dest)
    print('STAGE 09 RECONSTRUCTED GROUPS: 684 PASS')
    ff=('pattern','fault','deadline_min','policy')
    fresh=read(V/'fresh_validation_branches.csv')
    fg=group(fresh,ff)
    check(len(fresh)==9216 and len(fg)==36,'Fresh counts')
    fs=read(V/'fresh_validation_summary.csv')
    check(len(fs)==36 and len(group(fs,ff))==36,'Fresh summary uniqueness')
    for r in fs:
        rr=fg[tuple(r[k] for k in ff)]
        check(len(rr)==256,'Fresh group size')
        near(sums(rr,'completed'),r['completed'],'Fresh completion')
        near(100*sums(rr,'completed')/sums(rr,'jobs'),r['completion_pct'],'Fresh pct')
        near(sums(rr,'completed_target_kwh'),r['completed_target_kwh'],'Fresh energy target')
        near(sums(rr,'routine_served_kwh')/len(rr),r['mean_routine_kwh'],'Fresh routine')
        near(sums(rr,'aux_unserved_kwh')/len(rr),r['mean_aux_unserved_kwh'],'Fresh auxiliary')
    seeds=read(V/'seed_specific_effects.csv')
    check(len(seeds)==96 and all(float(r['net_completed'])>0 for r in seeds),'Seed groups')
    print('FRESH RECONSTRUCTED GROUPS: 36 PASS; positive seed groups: 96/96')
    # Execute the original Stage 08 analytic boundary tests on synthetic inputs only.
    sys.dont_write_bytecode=True
    spec=importlib.util.spec_from_file_location('network_ccr',N/'network_ccr.py')
    net=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(net)
    net.tests(ref)
    check(len(read(V/'verified_manuscript_claims.csv'))==95,'Claim registry')
    for ext in ('pdf','png','tiff'):
        check(len(list((G/'figures'/ext).glob('*.'+ext)))==10,'Missing figure '+ext)
    check(len(list((G/'tables').glob('Table_*.csv')))==2,'Missing tables')
    print('PUBLIC_ARTIFACT_VERIFICATION: PASS')
    print('Scope: distributed files, numerical ledgers, aggregate reconstruction and synthetic boundary tests; not a raw-data rerun or field validation.')

if __name__=='__main__': main()
