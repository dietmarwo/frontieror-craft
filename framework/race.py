"""Offline, paired candidate selection. See CANDIDATES.md for the experiment contract."""
import importlib.metadata
import math
from pathlib import Path
import random
import re
import runpy
import secrets
import shutil
import sys

import flow
import round as workflow
from round import require, save
from race_portfolio import read_zip
from race_stats import gate, summarize
from race_workers import run_jobs

DEFAULTS = dict(threads=8, job_mib=1024, screen=8, select=12, blind=24, repeat=8,
                threshold=0.3, protect=None, seed=None)
REQUIRED = {'inputs', 'baseline', 'candidates', 'generator', 'slug'}
BASE = 'baseline'
FORMAT = 2


def number(x):
    return type(x) in (int, float) and math.isfinite(x)


def options(path):
    config = flow.read(path)
    require(isinstance(config, dict) and REQUIRED <= config.keys() <= REQUIRED | DEFAULTS.keys(),
            'Invalid configuration keys')
    c = {**DEFAULTS, **config}
    if c['seed'] is None:
        c['seed'] = secrets.randbits(128) + 1
    for k in ('seed', 'threads', 'job_mib', 'screen', 'select', 'blind', 'repeat'):
        require(type(c[k]) is int and c[k] > 0, f'Invalid positive integer {k}')
    require(2 <= c['threads'] <= 8 and c['repeat'] <= c['blind'] and c['blind'] >= 2,
            'Need 2 to 8 threads, at least two blind cases and repeat <= blind')
    require(number(c['threshold']) and c['threshold'] >= 0, 'Invalid threshold')
    require(isinstance(c['slug'], str) and c['slug'].isidentifier(), 'Invalid slug')
    require(isinstance(c['candidates'], dict) and c['candidates'], 'Missing challengers')
    for name in c['candidates']:
        require(name != BASE and re.fullmatch(r'[a-zA-Z][a-zA-Z0-9_-]{0,63}', name),
                'Invalid or reserved candidate name')
    require(c['protect'] is None or c['protect'] in c['candidates'], 'Unknown protected entry')
    return c


def environment():
    root = Path(__file__).parent
    modules = ['candidates', 'flow', 'round', 'assemble', 'race', 'race_workers', 'race_portfolio', 'race_stats']
    return dict(python=sys.version, packages=sorted((d.metadata['Name'] + '==' + d.version)
                for d in importlib.metadata.distributions() if d.metadata['Name']),
                code={m: flow.sha(root / (m + '.py')) for m in modules})


def snapshot(config, root):
    """Stage the entire inventory, even for tasks whose approved solver stays unchanged."""
    c = options(config)
    files = root / 'frozen'
    src = config.parent
    files.mkdir()
    save(files / 'config.json', c)
    shutil.copyfile(src / c['baseline'], files / 'base.zip')
    portfolio = read_zip(files / 'base.zip')
    require(c['slug'] in portfolio, 'Target missing from baseline')
    for slug in portfolio:
        origin = src / c['inputs'] / slug
        task = flow.read(origin / 'task.json')
        flow.validate_task(slug, task)
        names, checker = workflow.task_paths(task)
        require(not task.get('checker_assets'), 'Only standalone checkers are supported')
        require(task.get('objective') in ('minimize', 'maximize'), 'Missing objective direction')
        require(not set(names).intersection({'solution.json', 'check.json', 'floor', 'peak-kib'}),
                'Reserved public instance filename')
        require(isinstance(task.get('limits', {}), dict) and task.get('limits', {}).keys() <= set(names),
                'Invalid public limit keys')
        require(checker not in names and 'task.json' not in names and checker != 'task.json',
                'Colliding public files')
        for name in names:
            limit = task.get('limits', {}).get(name, task['seconds'])
            require(number(limit) and limit > 0, 'Invalid public time limit')
        dest = files / 'inputs' / slug
        dest.mkdir(parents=True)
        for name in ['task.json', checker, *names]:
            shutil.copyfile(origin / name, dest / name)
    expected = {p.parent.name for p in (src / c['inputs']).glob('*/task.json')}
    require(expected == set(portfolio), 'Incomplete baseline inventory')
    shutil.copyfile(src / c['generator'], files / 'generate.py')
    solvers = files / 'solvers'
    solvers.mkdir()
    (solvers / 'baseline.py').write_bytes(portfolio[c['slug']])
    for name, path in c['candidates'].items():
        code = (src / path).read_bytes()
        require(code.strip(), 'Empty candidate source')
        compile(code, name, 'exec')
        (solvers / (name + '.py')).write_bytes(code)
    hashes = list(flow.inventory(solvers).values())
    require(len(hashes) == len(set(hashes)), 'Duplicate candidate source')
    save(root / 'lock.json', dict(version=FORMAT, files=flow.inventory(files), environment=environment()))


def seal(path, record, verify):
    """Never overwrite previously recorded evidence."""
    if verify or path.exists():
        require(flow.read(path) == record, f'Changed evidence {path.name}')
    else:
        save(path, record)


def derived(c, *keys):
    return int(flow.digest([c['seed'], *keys])[:16], 16)


def cases(root, c, stage, known, verify, audit=False):
    folder = root / 'frozen/inputs' / c['slug']
    task = flow.read(folder / 'task.json')
    if stage == 'repeat':
        indices = random.Random(derived(c, 'repeat')).sample(range(c['blind']), c['repeat'])
        return [(root / 'cases/blind' / f'{i}.json', task['seconds']) for i in indices]
    if stage == 'public':
        batch = [(folder / n, task.get('limits', {}).get(n, task['seconds']))
                 for n in task['instances']]
    else:
        if not audit:
            generate = runpy.run_path(str(root / 'frozen/generate.py'))['generate']
        seconds = task['seconds']
        batch = []
        for i in range(c[stage]):
            path = root / 'cases' / stage / f'{i}.json'
            if not audit:
                value = generate(stage, i, derived(c, 'instance', stage, i))
                require(isinstance(value, dict), 'Generator must return a JSON object')
                seal(path, value, verify)
            batch.append((path, min(10, seconds) if stage == 'screen' else seconds))
    for path, _ in batch:
        key = flow.digest(flow.read(path))
        require(key not in known, f'Duplicate case {path.name} in {stage}')
        known.add(key)
    return batch


def collect(root, c, stage, names, batch, verify):
    folder = root / 'frozen'
    public = folder / 'inputs' / c['slug']
    checker = public / flow.read(public / 'task.json')['checker']
    pending, records = [], {}
    lock = flow.sha(root / 'lock.json')
    for i, (instance, limit) in enumerate(batch):
        order = names.copy()
        random.Random(derived(c, 'order', stage, i)).shuffle(order)
        for name in order:
            source = folder / 'solvers' / (name + '.py')
            identity = dict(lock=lock, stage=stage, index=i, name=name, limit=limit,
                            source=flow.sha(source), instance_sha=flow.sha(instance))
            key = f'{stage}-{i}-{name}'
            path = root / 'trials' / (key + '.json')
            if path.exists() or verify:
                row = flow.read(path)
                require(row['identity'] == identity and row['digest'] == flow.digest([identity, row['result']]),
                        f'Corrupt trial {key}')
                records[key] = row
            else:
                pending.append(dict(identity=identity, key=key, solver=str(source), instance=str(instance),
                                    checker=str(checker), slug=c['slug'], limit=limit))
    if pending:
        require(not verify, 'Read-only evaluation cannot run jobs')
        print(f'{stage}: {len(pending)} jobs', flush=True)
        for job, result in run_jobs(pending, threads=c['threads'], job_mib=c['job_mib']):
            identity, key = job['identity'], job['key']
            require(key not in records, 'Duplicate trial result')
            require(flow.sha(job['instance']) == identity['instance_sha'], 'Changed case during trial')
            row = dict(identity=identity, result=result, digest=flow.digest([identity, result]))
            seal(root / 'trials' / (key + '.json'), row, False)
            records[key] = row
            print(key, result.get('objective') if result.get('ok') else str(result.get('error'))[:150],
                  flush=True)
    require(len(records) == len(batch) * len(names), 'Incomplete trials')
    scores, errors = {}, {}
    for name in names:
        values = []
        for i, (_, limit) in enumerate(batch):
            result = records[f'{stage}-{i}-{name}']['result']
            if (result.get('ok') is not True or result.get('independent_checker') is not True
                    or not number(result.get('objective')) or not number(result.get('elapsed_s'))
                    or not 0 <= result['elapsed_s'] < limit):
                errors.setdefault(name, []).append([i, result.get('error', 'Invalid evidence')])
            else:
                values.append(result['objective'])
        if name not in errors:
            scores[name] = values
    return dict(objectives=scores, failures=errors,
                trials={k: v['digest'] for k, v in records.items()})


def compete(root, verify=False, *, audit=False):
    # A portable audit never executes a solver, checker or generator. Only strict
    # verification is allowed for portfolio assembly and for resumed computation.
    verify = verify or audit
    root = root.resolve()
    files = root / 'frozen'
    lock = flow.read(root / 'lock.json')
    # The first local pilot used the same trial and gate schema but its last
    # advance list included the reference. It is readable only in audit mode.
    legacy = audit and lock['version'] == 1
    require((legacy or lock['version'] == FORMAT) and lock['files'] == flow.inventory(files),
            'Frozen files changed')
    if not audit:
        require(lock['environment'] == environment(), 'Framework or environment changed')
    c = options(files / 'config.json')
    require(c == flow.read(files / 'config.json'), 'Incomplete frozen configuration')
    sense = flow.read(files / 'inputs' / c['slug'] / 'task.json')['objective']
    # Completed stages are immutable, including on resume. A missing trial in
    # a sealed stage is evidence loss, never a reason to sample the case again.
    verify = verify or (root / 'decision.json').exists()
    known, stages, reasons = set(), {}, []
    names = [BASE, *sorted(c['candidates'])]
    finalist = None
    for stage in ['public', 'screen', 'select', 'blind', 'repeat']:
        sealed = verify or (root / (stage + '.json')).exists()
        batch = cases(root, c, stage, known, sealed, audit)
        result = collect(root, c, stage, names, batch, sealed)
        scores = result['objectives']
        summaries = result['summaries'] = {}
        if BASE not in scores:
            reasons.append(f'Reference failed {stage}')
        elif stage == 'public':
            names = [n for n in names if n in scores]
            if len(names) == 1:
                reasons.append('No eligible challenger after public checks')
        else:
            for n in names[1:]:
                if n in scores:
                    try:
                        summaries[n] = summarize(list(zip(scores[BASE], scores[n], strict=True)), sense)
                    except ValueError as e:
                        result['failures'][n] = [[None, str(e)]]
            ranked = sorted(summaries, key=lambda n: (-summaries[n]['mean_pct'],
                                                     -summaries[n]['median_pct'], n))
            if not ranked:
                reasons.append(f'No eligible challenger after {stage}')
            elif stage == 'screen':
                keep = ranked[:2]
                if c['protect'] in ranked and c['protect'] not in keep:
                    keep[-1] = c['protect']
                names = [BASE, *keep]
            elif stage == 'select':
                finalist = ranked[0]
                names = [BASE, finalist]
            elif stage == 'repeat':
                reasons.extend(gate(stages['blind']['summaries'][finalist], summaries[finalist],
                                    c['threshold']))
        if stage == 'repeat' and not reasons and not legacy:
            result['advance'] = [finalist]
        else:
            result['advance'] = names if not reasons else [BASE]
        stages[stage] = result
        seal(root / (stage + '.json'), result, verify)
        if not verify:
            print(stage, 'advance', result['advance'], 'reasons', reasons, flush=True)
        if reasons:
            break
    require(flow.inventory(files) == lock['files'], 'Frozen inputs changed during evaluation')
    expected = {key + '.json' for result in stages.values() for key in result['trials']}
    require(set(flow.inventory(root / 'trials')) == expected, 'Unexpected trial evidence')
    winner = BASE if reasons else finalist
    decision = dict(slug=c['slug'], reference_valid=all(BASE not in s['failures'] for s in stages.values()),
                    winner=winner, finalist=finalist, reasons=reasons,
                    base=flow.sha(files / 'base.zip'), lock=flow.sha(root / 'lock.json'),
                    source=flow.sha(files / 'solvers' / (winner + '.py')),
                    stages={s: flow.digest(row) for s, row in stages.items()})
    if legacy:
        decision.pop('reference_valid')
    seal(root / 'decision.json', decision, verify)
    return decision
