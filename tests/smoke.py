"""Self-contained tests for handoff, screening and packaging using original fixtures."""
import tempfile,sys,zipfile,subprocess,shutil
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'framework'))
import flow as f
CHECKER="""import json,argparse
a=argparse.ArgumentParser()
for k in ('instance_path','result_path','solution_path'): a.add_argument('--'+k)
r=a.parse_args()
x=json.load(open(r.instance_path))['profit']
s=json.load(open(r.solution_path))
v=max(x)
json.dump({'feasible':s['objective_value']==v and x[s['pick']]==v,'computed_objective_value':v},open(r.result_path,'w'))
"""
SOLVER="""import json,sys
p=json.load(open(sys.argv[sys.argv.index('--instance')+1]))['profit']
j=p.index(max(p))
json.dump(dict(pick=j,objective_value=p[j]),open(sys.argv[sys.argv.index('--output')+1],'w'))
"""
def reject(call,reason):
    try: call()
    except (ValueError,subprocess.CalledProcessError,subprocess.TimeoutExpired):
        print('Rejected',reason)
        return
    raise AssertionError('accepted '+reason)
def run(root):
    for slot,profits in [('alpha',[7,12,9]),('beta',[15,7,9])]:
        d=root/'inputs'/slot
        f.save(d/'task.json',dict(slug=slot,instances=['same.json'],checker='checker.py',seconds=1))
        (d/'checker.py').write_text(CHECKER)
        reject(lambda:f.prepare(root,slot),'missing file')
        f.save(d/'same.json',dict(profit=profits))
        f.prepare(root,slot)
        rid=f.request(root,slot)[0]
        s=root/'exchange'/slot/'solve.py'
        s.write_text(SOLVER)
        reject(lambda:f.record(root,slot,'wrong id'),'stale response')
        f.record(root,slot,rid)
        s.write_text(SOLVER+'# edit')
        reject(lambda:f.approved(root,slot),'changed code')
        s.write_text(SOLVER)
        (d/'same.json').write_text('{}')
        reject(lambda:f.approved(root,slot),'changed input')
        f.save(d/'same.json',dict(profit=profits))
    target=root/'candidate.zip'
    f.execute(root,target)
    original=f.sha(target)
    for name,body in [('crash','raise SystemExit(1)'),('timeout','import time; time.sleep(2)'),('bad objective',SOLVER.replace('objective_value=p[j]','objective_value=0'))]:
        f.revise(root,'alpha','synthetic test '+name)
        code=root/'exchange'/'alpha'/'solve.py'
        code.write_text(body)
        f.record(root,'alpha',f.request(root,'alpha')[0])
        reject(lambda:f.execute(root,target),name)
        assert original==f.sha(target)
    f.revise(root,'alpha','restore passing response')
    code.write_text(SOLVER)
    f.record(root,'alpha',f.request(root,'alpha')[0])
    with tempfile.TemporaryDirectory() as tmp:
        new=Path(tmp)
        for name in ('inputs','exchange'): shutil.copytree(root/name,new/name)
        f.execute(new,new/'restored.zip')
        assert f.sha(new/'restored.zip')==original
    print('PASS synthetic clean restore')
if __name__=='__main__':
    with tempfile.TemporaryDirectory() as tmp: run(Path(tmp))
