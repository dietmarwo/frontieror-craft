"""Portable, offline model exchange and reproducible Python submission builder."""
import argparse, hashlib, json, os, shutil, subprocess, sys, tempfile, time, zipfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
def sha(f):
    return hashlib.sha256(f.read_bytes()).hexdigest()
def save(f,obj):
    f.parent.mkdir(exist_ok=True,parents=True)
    f.write_text(json.dumps(obj,indent=2,sort_keys=True)+'\n')
def read(f):
    return json.loads(f.read_bytes())
def check(ok, reason):
    if not ok: raise ValueError(reason)
def inventory(base):
    return {p.relative_to(base).as_posix():sha(p) for p in sorted(base.rglob('*')) if p.is_file() and '__pycache__' not in p.parts}
def prepare(root,slot):
    src=root/'inputs'/slot
    task=read(src/'task.json')
    check(slot==task['slug'] and slot.isidentifier(), 'invalid slug')
    for item in task['instances']+[task['checker']]:
        check((src/item).is_file(), 'missing '+item)
    payload=dict(version=1,task=task,files=inventory(src),prompt_version='practice-1',
        prompt='Generate a complete Python solve.py using only the listed environment. Respect the supplied contracts and limit, include all I/O, and derive every decision from the input. Prefer a verified incumbent. No network, embedded answers or checker calls.',
        runtime='python-3.12, numpy and scipy, no extra packages')
    payload['request_id']=hashlib.sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest()
    folder=root/'exchange'/slot
    check(not (folder/'request.json').exists(),'use a fresh run directory')
    save(folder/'request.json',payload)
def revise(root,slot,feedback,runtime=None):
    old,_=approved(root,slot)
    folder=old.parent
    log=root/'history'/slot/sha(old)
    log.parent.mkdir(parents=True,exist_ok=True)
    shutil.copytree(folder,log)
    q=read(folder/'request.json')
    q['previous_request']=q.pop('request_id')
    q['previous_solver']=sha(old)
    q['feedback']=feedback
    if runtime is not None: q['runtime']=runtime
    q['request_id']=hashlib.sha256(json.dumps(q,sort_keys=True).encode()).hexdigest()
    (folder/'response.json').unlink()
    old.unlink()
    save(folder/'request.json',q)
    print(q['request_id'])
def request(root,slot):
    q=read(root/'exchange'/slot/'request.json')
    token=q.pop('request_id')
    check(token==hashlib.sha256(json.dumps(q,sort_keys=True).encode()).hexdigest(),'modified request')
    check(q['files']==inventory(root/'inputs'/slot),'changed inputs')
    return token,q['task']
def record(root,slot,token):
    d=root/'exchange'/slot
    check(not (d/'response.json').exists(),'already recorded')
    check(token==request(root,slot)[0],'stale response')
    f=d/'solve.py'
    compile(f.read_bytes(),str(f),'exec')
    save(d/'response.json',dict(request_id=token,sha256=sha(f),model='ChatGPT Work Mode',source='solve.py'))
def approved(root,slot):
    token,task=request(root,slot)
    d=root/'exchange'/slot
    res=read(d/'response.json')
    check(token==res['request_id'] and sha(d/'solve.py')==res['sha256'],'stale or edited solver')
    return d/'solve.py',task
def bundle(root,target):
    slots=sorted(f.name for f in (root/'inputs').iterdir() if f.is_dir())
    check(bool(slots),'no tasks')
    files={s:approved(root,s)[0].read_bytes() for s in slots}
    check(sum(map(len,files.values()))<256000000 and len(files)<=10000,'too many entries or too large')
    with zipfile.ZipFile(target,'w') as z:
        for s,data in files.items():
            info=zipfile.ZipInfo(s+'/solve.py')
            info.external_attr=0o100644 << 16
            z.writestr(info,data,compress_type=zipfile.ZIP_DEFLATED,compresslevel=9)
    check(target.stat().st_size<=3800000,'upload size')
    return slots
def execute(root,target):
    runs=[]
    with tempfile.TemporaryDirectory() as temp:
        zpath=Path(temp)/'candidate.zip'
        slots=bundle(root,zpath)
        with zipfile.ZipFile(zpath) as z:
            check(z.namelist()==[s+'/solve.py' for s in slots], 'layout')
            z.extractall(temp)
        for s in slots:
            f,task=approved(root,s)
            work=Path(temp)/s
            check(sha(work/'solve.py')==sha(f),'unpacked hash')
            (work/'solve.py').chmod(0o444)
            work.chmod(0o555)
            base=root/'inputs'/s
            for name in task['instances']:
                with tempfile.TemporaryDirectory() as td:
                    tmp=Path(td)
                    inp=tmp/'instance.json'
                    shutil.copyfile(base/name,inp)
                    inp.chmod(0o444)
                    out=tmp/'solution.json'
                    report=tmp/'check.json'
                    limit=task['seconds']
                    start=time.monotonic()
                    p=subprocess.run([sys.executable,'solve.py','--problem',s,'--instance',inp,'--output',out,'--time-limit',str(limit)],
                        cwd=work,env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1'),timeout=limit,capture_output=True,text=True,check=True)
                    runtime=time.monotonic()-start
                    check(runtime<limit and out.stat().st_size<=16000000,'late or oversized')
                    check(sha(inp)==sha(base/name),'mutated input')
                    subprocess.run([sys.executable,base/task['checker'],'--instance_path',inp,'--solution_path',out,'--result_path',report],cwd=tmp,timeout=60,check=True,capture_output=True)
                    r=read(report)
                    check(r['feasible'] is True,str(r))
                    obj=read(out)['objective_value']
                    check(obj==r['computed_objective_value'],'objective mismatch')
                    dest=root/'results'/s/Path(name).stem
                    dest.mkdir(parents=True,exist_ok=True)
                    for file in (out,report): shutil.copyfile(file,dest/file.name)
                    runs.append(dict(slug=s,instance=name,objective=obj,seconds=round(runtime,4),feasible=True,diagnostics=p.stderr.strip()))
                    print(runs[-1],flush=True)
        save(root/'results'/'run.json',dict(archive=sha(zpath),results=runs))
        target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(zpath,target)
def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('command',choices=['prepare','revise','record','pack','test','verify'])
    parser.add_argument('values',nargs='*')
    args=parser.parse_args()
    if args.command=='prepare':
        for s in args.values:
            prepare(ROOT,s)
            print(s,request(ROOT,s)[0])
    elif args.command=='revise': revise(ROOT,*args.values)
    elif args.command=='record': record(ROOT,*args.values)
    elif args.command=='test': execute(ROOT,ROOT/'candidate.zip')
    elif args.command=='pack': bundle(ROOT,ROOT/'candidate.zip')
    else:
        hashes=read(ROOT/'MANIFEST.json')
        for path,digest in hashes.items(): check(sha(ROOT/path)==digest,'mismatch '+path)
        with tempfile.TemporaryDirectory() as td:
            f=Path(td)/'rebuilt.zip'
            bundle(ROOT,f)
            check(sha(f)==read(ROOT/'results'/'run.json')['archive'],'rebuild mismatch')
            print('Verified',len(hashes),'files and reproduced ZIP',sha(f))
if __name__=='__main__': main()
