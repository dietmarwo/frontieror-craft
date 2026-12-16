"""Self-contained tests for handoff, screening and packaging using original fixtures."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'framework'))
import flow as f

CHECKER = """import json,argparse
a=argparse.ArgumentParser()
for k in ('instance_path','result_path','solution_path'): a.add_argument('--'+k)
r=a.parse_args()
x=json.load(open(r.instance_path))['profit']
s=json.load(open(r.solution_path))
v=max(x)
json.dump({'feasible':s['objective_value']==v and x[s['pick']]==v,'computed_objective_value':v},open(r.result_path,'w'))
"""
SOLVER = """import json,sys
p=json.load(open(sys.argv[sys.argv.index('--instance')+1]))['profit']
j=p.index(max(p))
json.dump(dict(pick=j,objective_value=p[j]),open(sys.argv[sys.argv.index('--output')+1],'w'))
"""
# Starts a sleeping child and writes its pid to the file named by the instance.
SPAWN = """import json,subprocess,sys
d=json.load(open(sys.argv[sys.argv.index('--instance')+1]))
c=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'])
open(d['pidfile'],'w').write(str(c.pid))
"""
# Request ids of the two fixtures under snapshot 03. They must not drift.
REQUEST_IDS = dict(alpha='613f0274607e99efd8c7b5ee27f3eab477bf4c587f7ad883590e299c08e0baea',
                   beta='a2ff5517dc0cde108fe72eeedfa90623a40f9bc481cb61f366f37cd43e3d8172')


def reject(call, reason):
    try:
        call()
    except ValueError as error:
        print('Rejected', reason, '|', str(error).splitlines()[0][:70])
        return str(error)
    raise AssertionError('accepted ' + reason)


def respond(root, slot, code):
    solver = root / 'exchange' / slot / 'solve.py'
    solver.write_text(code)
    f.record(root, slot, f.request(root, slot)[0])
    return solver


def gone(pid):
    """True once the process has stopped. A zombie counts as stopped."""
    for _ in range(100):
        try:
            state = Path('/proc', str(pid), 'stat').read_text().rsplit(')', 1)[1].split()[0]
        except OSError:
            return True
        if state == 'Z':
            return True
        time.sleep(.05)
    return False


def tree(root):
    return {name: f.inventory(root / name) for name in ('results',)} | {'zip': f.sha(root / 'candidate.zip')}


def run(root):
    # Exchange: prepare, record, and reject anything stale or edited.
    for slot, profits in [('alpha', [7, 12, 9]), ('beta', [15, 7, 9])]:
        d = root / 'inputs' / slot
        f.save(d / 'task.json', dict(slug=slot, instances=['same.json'], checker='checker.py', seconds=1))
        (d / 'checker.py').write_text(CHECKER)
        reject(lambda: f.prepare(root, slot), 'missing file')
        f.save(d / 'same.json', dict(profit=profits))
        f.prepare(root, slot)
        rid = f.request(root, slot)[0]
        assert rid == REQUEST_IDS[slot], 'request format changed'
        s = root / 'exchange' / slot / 'solve.py'
        reject(lambda: f.record(root, slot, rid), 'missing solver')
        s.write_text("if lib.__version__ == '0.37.0': pass")
        assert 'version gate' in reject(lambda: f.record(root, slot, rid), 'package gate')
        s.write_text('def broken(:')
        reject(lambda: f.record(root, slot, rid), 'solver that does not compile')
        s.write_text(SOLVER)
        reject(lambda: f.record(root, slot, 'wrong id'), 'stale response')
        f.record(root, slot, rid)
        reject(lambda: f.record(root, slot, rid), 'second record')
        s.write_text(SOLVER + '# edit')
        reject(lambda: f.approved(root, slot), 'changed code')
        s.write_text(SOLVER)
        (d / 'same.json').write_text('{}')
        reject(lambda: f.approved(root, slot), 'changed input')
        f.save(d / 'same.json', dict(profit=profits))

    # Malformed tasks never reach a request.
    for reason, task in [('task without instances', dict(instances=[])),
                         ('instance outside the task folder', dict(instances=['../alpha/same.json'])),
                         ('checker outside the task folder', dict(checker='../alpha/checker.py')),
                         ('instances sharing a result folder', dict(instances=['same.json', 'same.txt'])),
                         ('zero time limit', dict(seconds=0))]:
        d = root / 'inputs' / 'bad'
        f.save(d / 'task.json', dict(slug='bad', instances=['same.json'], checker='checker.py', seconds=1) | task)
        (d / 'checker.py').write_text(CHECKER)
        f.save(d / 'same.json', dict(profit=[1]))
        (d / 'same.txt').write_text('')
        reject(lambda: f.prepare(root, 'bad'), reason)
    shutil.rmtree(root / 'inputs' / 'bad')
    reject(lambda: f.prepare(root, '../alpha'), 'slug outside inputs')

    # A passing run writes the archive, the results and their record together.
    target = root / 'candidate.zip'
    runs = f.execute(root, target)
    assert [r['objective'] for r in runs] == [12, 15] and not any(r['stray_processes'] for r in runs)
    original = f.sha(target)
    record = f.read(root / 'results' / 'run.json')
    assert record['archive'] == original and record['contents'] == f.contents(target)
    with zipfile.ZipFile(target) as z:
        assert z.namelist() == ['alpha/solve.py', 'beta/solve.py']
        assert all(i.date_time == (1980, 1, 1, 0, 0, 0) and i.create_system == 3 for i in z.infolist())
    before = tree(root)

    # Failing candidates are rejected and leave the last passing state untouched.
    os.environ['FLOW_SMOKE_TOKEN'] = 'secret'
    failures = [('crash', 'import sys; sys.stderr.write("boom"); raise SystemExit(1)'),
                ('timeout', 'import time; time.sleep(2)'),
                ('bad objective', SOLVER.replace('objective_value=p[j]', 'objective_value=0')),
                ('non-numeric objective', SOLVER.replace('objective_value=p[j]', 'objective_value=True')),
                ('no output', 'pass'),
                ('solver that reads the operator environment',
                 SOLVER + 'import os\nassert "FLOW_SMOKE_TOKEN" in os.environ\n')]
    for name, body in failures:
        # beta is tested after alpha, so alpha has already passed when beta fails.
        f.revise(root, 'beta', 'synthetic test ' + name)
        respond(root, 'beta', body)
        message = reject(lambda: f.execute(root, target), name)
        assert message.startswith('beta/same.json'), 'a failure must name its task and instance'
        assert name != 'crash' or message.endswith('boom'), 'a crash must show the solver error output'
        assert tree(root) == before, 'a failed run changed results or the archive'
    del os.environ['FLOW_SMOKE_TOKEN']

    # The same solver can be recorded and revised again.
    f.revise(root, 'beta', 'restore passing response')
    respond(root, 'beta', SOLVER)
    f.revise(root, 'beta', 'no change')
    respond(root, 'beta', SOLVER)
    assert len(list((root / 'history' / 'beta').iterdir())) == len(failures) + 2
    f.execute(root, target)
    assert f.sha(target) == original

    # Restoring the approved responses elsewhere reproduces the exact ZIP.
    with tempfile.TemporaryDirectory() as tmp:
        new = Path(tmp)
        for name in ('inputs', 'exchange'):
            shutil.copytree(root / name, new / name)
        f.execute(new, new / 'restored.zip')
        assert f.sha(new / 'restored.zip') == original
    print('PASS synthetic clean restore')


def processes(root):
    """Workers must not outlive a test, whether the solver times out or exits early."""
    if not Path('/proc/self/stat').exists():
        print('SKIP process cleanup (needs /proc)')
        return
    d = root / 'inputs' / 'gamma'
    pidfile = root / 'child.pid'
    f.save(d / 'task.json', dict(slug='gamma', instances=['same.json'], checker='checker.py', seconds=1))
    (d / 'checker.py').write_text(CHECKER)
    f.save(d / 'same.json', dict(profit=[4, 6], pidfile=str(pidfile)))
    f.prepare(root, 'gamma')
    respond(root, 'gamma', SPAWN + 'import time; time.sleep(60)\n')
    start = time.monotonic()
    reject(lambda: f.execute(root, root / 'candidate.zip'), 'timeout with a running worker')
    assert time.monotonic() - start < 5 and gone(int(pidfile.read_text())), 'worker survived a timeout'
    f.revise(root, 'gamma', 'exit but leave a worker behind')
    respond(root, 'gamma', SPAWN + SOLVER)
    runs = f.execute(root, root / 'candidate.zip')
    assert runs[0]['objective'] == 6 and runs[0]['stray_processes'] == 1, runs
    assert gone(int(pidfile.read_text())), 'worker survived the solver'
    print('PASS process cleanup')


def checkpoint(root):
    """Manifest and verify through the command line, as an operator would."""
    def cli(*args, ok=True):
        p = subprocess.run([sys.executable, '-B', str(REPO / 'framework' / 'flow.py'), '--root', str(root), *args],
                           capture_output=True, text=True)
        assert (p.returncode == 0) == ok, (args, p.stdout, p.stderr)
        return p.stdout + p.stderr
    d = root / 'inputs' / 'alpha'
    f.save(d / 'task.json', dict(slug='alpha', instances=['same.json'], checker='checker.py', seconds=1))
    (d / 'checker.py').write_text(CHECKER)
    f.save(d / 'same.json', dict(profit=[7, 12, 9]))
    rid = cli('prepare', 'alpha').split()[1]
    assert rid == REQUEST_IDS['alpha']
    (root / 'exchange' / 'alpha' / 'solve.py').write_text(SOLVER)
    assert 'error: stale response' in cli('record', 'alpha', 'wrong', ok=False)
    cli('record', 'alpha', rid, 'example-model')
    assert f.read(root / 'exchange' / 'alpha' / 'response.json')['model'] == 'example-model'
    assert 'error: missing MANIFEST.json' in cli('verify', ok=False)
    cli('test')
    cli('manifest')
    assert 'reproduced ZIP' in cli('verify')
    # A zlib build that compresses differently still reproduces the contents.
    level, f.COMPRESS_LEVEL = f.COMPRESS_LEVEL, 0
    with contextlib.redirect_stdout(io.StringIO()) as said:
        assert f.verify(root) is False and 'reproduced the contents' in said.getvalue()
    f.COMPRESS_LEVEL = level
    run = root / 'results' / 'run.json'
    kept = run.read_text()
    f.save(run, f.read(run) | dict(contents='0' * 64, archive='0' * 64))
    cli('manifest')
    assert 'not the tested archive' in cli('verify', ok=False)
    run.write_text(kept)
    cli('manifest')
    (d / 'same.json').write_text(json.dumps(dict(profit=[7, 12, 10])))
    assert 'error: mismatch inputs/alpha/same.json' in cli('verify', ok=False)
    f.save(root / 'MANIFEST.json', {'../outside': '0' * 64})
    assert 'error: invalid manifest path' in cli('verify', ok=False)
    print('PASS manifest and verify')


if __name__ == '__main__':
    for part in (run, processes, checkpoint):
        with tempfile.TemporaryDirectory() as tmp:
            part(Path(tmp))
    print('PASS')
