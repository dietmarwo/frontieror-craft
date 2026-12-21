"""Offline, paired candidate selection. See CANDIDATES.md for the experiment contract."""
from collections import Counter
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
from race_stats import by_stratum, gate, summarize, valid_label
from race_workers import run_jobs, runtime_error

DEFAULTS = dict(threads=8, job_mib=1024, screen=8, select=12, blind=24, repeat=8,
                threshold=0.3, protect=None, seed=None)
REQUIRED = {'inputs', 'baseline', 'candidates', 'generator', 'slug'}
BASE = 'baseline'
FORMAT = 4
RESOURCE_FORMAT = 3
UPLOAD_RUNS = 300
EXTRA = dict(stratum_floor=-0.2, min_stratum_cases=4, require_positive=[],
             memory_slack=0.10, memory_floor_mib=256,
             soak=0, screen_seconds=None)


def number(x):
    return type(x) in (int, float) and math.isfinite(x)


def options(path):
    return validate_options(flow.read(path), FORMAT)


def validate_options(config, version):
    require(version < FORMAT or not isinstance(config, dict) or 'time_slack_s' not in config,
            'time_slack_s was removed; campaigns use the absolute exit deadline')
    defaults = {**DEFAULTS, **EXTRA} if version >= RESOURCE_FORMAT else DEFAULTS
    if version == RESOURCE_FORMAT:
        defaults['time_slack_s'] = 0.5
    require(isinstance(config, dict) and REQUIRED <= config.keys() <= REQUIRED | defaults.keys(),
            'Invalid configuration keys')
    c = {**defaults, **config}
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
    if version >= RESOURCE_FORMAT:
        require(number(c['stratum_floor']), 'Invalid stratum_floor')
        require(type(c['min_stratum_cases']) is int and c['min_stratum_cases'] > 0,
                'Invalid min_stratum_cases')
        labels = c['require_positive']
        require(isinstance(labels, list) and all(map(valid_label, labels))
                and len(set(labels)) == len(labels), 'Invalid require_positive')
        for key in ('time_slack_s', 'memory_slack', 'memory_floor_mib'):
            if key not in defaults:
                continue
            require(number(c[key]) and c[key] >= 0, f'Invalid {key}')
        require(type(c['soak']) is int and c['soak'] >= 0, 'Invalid soak')
        seconds = c['screen_seconds']
        require(seconds is None or (number(seconds) and seconds > 0), 'Invalid screen_seconds')
    return c


def environment():
    root = Path(__file__).parent
    modules = ['candidates', 'flow', 'round', 'assemble', 'race', 'race_workers', 'race_portfolio', 'race_stats', 'supervisor']
    return dict(python=sys.version, packages=sorted((d.metadata['Name'] + '==' + d.version)
                for d in importlib.metadata.distributions() if d.metadata['Name']),
                code={m: flow.sha(root / (m + '.py')) for m in modules})


def snapshot(config, root):
    """Stage the entire inventory, even for tasks whose approved solver stays unchanged."""
    supplied = flow.read(config)
    c = validate_options(supplied, FORMAT)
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
        if slug == c['slug'] and c['screen_seconds'] is not None:
            require(c['screen_seconds'] <= task['seconds'], 'screen_seconds exceeds task limit')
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
    check_design(c, runpy.run_path(str(files / 'generate.py')))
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
    # Keep explicit use of a new option distinct from a synthesized default.
    requested = sorted(EXTRA.keys() & supplied.keys())
    save(root / 'lock.json', dict(version=FORMAT, files=flow.inventory(files),
                                  requested_options=requested, environment=environment()))


def check_design(c, module):
    """Refuse a design that could only fail later, before any trial is spent.

    Labels are not cases. Reading them here creates no blind input.
    """
    require(callable(module.get('generate')), 'Generator must define generate(stage, index, seed)')
    sizes = Counter({'all': c['blind']})
    if 'stratum' in module:
        label = module['stratum']
        require(callable(label), 'Invalid stratum function')
        for stage in ('screen', 'select', 'blind'):
            labels = [label(stage, i) for i in range(c[stage])]
            require(all(map(valid_label, labels)), f'Invalid stratum labels in {stage}')
        sizes = Counter(labels)
    minimum = c['min_stratum_cases']
    for k in c['require_positive']:
        require(k in sizes, f'Unknown require_positive stratum {k}')
        require(sizes[k] >= minimum, f'require_positive stratum {k} too small ({sizes[k]} < {minimum})')


def seal(path, record, verify):
    """Never overwrite previously recorded evidence."""
    if verify or path.exists():
        require(flow.read(path) == record, f'Changed evidence {path.name}')
    else:
        save(path, record)


def derived(c, *keys):
    return int(flow.digest([c['seed'], *keys])[:16], 16)


def cases(root, c, stage, known, verify, audit, stages, modern):
    """Return input/limit pairs and separate evidence that never enters checker input."""
    folder = root / 'frozen/inputs' / c['slug']
    task = flow.read(folder / 'task.json')
    seconds = task['seconds']
    evidence = {}
    if stage in ('repeat', 'soak'):
        rng = random.Random(derived(c, stage))
        if stage == 'repeat':
            indices = rng.sample(range(c['blind']), c['repeat'])
        else:
            order = list(range(c['blind']))
            rng.shuffle(order)
            indices = [order[i % len(order)] for i in range(c['soak'])]
        if modern:
            evidence.update(blind_indices=indices, strata=[stages['blind']['strata'][i] for i in indices])
        return [(root / 'cases/blind' / f'{i}.json', seconds) for i in indices], evidence
    if stage == 'public':
        batch = [(folder / n, task.get('limits', {}).get(n, seconds)) for n in task['instances']]
        if modern:
            evidence['strata'] = ['all'] * len(batch)
    else:
        if stage == 'screen':
            seconds = c.get('screen_seconds') or min(10, seconds)
            require(seconds <= task['seconds'], 'screen_seconds exceeds task limit')
        batch = [(root / 'cases' / stage / f'{i}.json', seconds) for i in range(c[stage])]
        if audit:
            if modern:
                saved = flow.read(root / (stage + '.json'))
                labels, stratified = saved['strata'], saved['stratified']
        else:
            module = runpy.run_path(str(root / 'frozen/generate.py'))
            stratified = 'stratum' in module
            label = module.get('stratum')
            require(not stratified or callable(label), 'Invalid stratum function')
            labels = []
            for i, (path, _) in enumerate(batch):
                labels.append(label(stage, i) if stratified else 'all')
                value = module['generate'](stage, i, derived(c, 'instance', stage, i))
                require(isinstance(value, dict), 'Generator must return a JSON object')
                seal(path, value, verify)
        if modern:
            require(type(stratified) is bool and isinstance(labels, list) and len(labels) == len(batch)
                    and all(map(valid_label, labels)) and (stratified or set(labels) == {'all'}),
                    f'Invalid stratum labels in {stage}')
            evidence.update(strata=labels, stratified=stratified)
            if stage == 'blind':
                sizes = Counter(labels)
                minimum = c['min_stratum_cases']
                evidence['too_small'] = sorted(k for k, n in sizes.items() if n < minimum)
                for k in c['require_positive']:
                    require(k in sizes, f'Unknown require_positive stratum {k}')
                    require(sizes[k] >= minimum,
                            f'require_positive stratum {k} too small ({sizes[k]} < {minimum})')
    for path, _ in batch:
        key = flow.digest(flow.read(path))
        require(key not in known, f'Duplicate case {path.name} in {stage}')
        known.add(key)
    return batch, evidence


def collect(root, c, stage, names, batch, verify, version):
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
    scores, errors, resources = {}, {}, {}
    for name in names:
        values, margins, times, peaks = [], [], [], []
        for i, (_, limit) in enumerate(batch):
            result = records[f'{stage}-{i}-{name}']['result']
            elapsed, peak = result.get('elapsed_s'), result.get('peak_process_kib')
            if number(elapsed) and elapsed >= 0:
                times.append(elapsed)
                margins.append(limit - elapsed)
            if number(peak) and peak >= 0:
                peaks.append(peak)
            timing_error = runtime_error(result, limit) if version >= FORMAT else None
            if (result.get('ok') is not True or result.get('independent_checker') is not True
                    or not number(result.get('objective')) or not number(result.get('elapsed_s'))
                    or not 0 <= result['elapsed_s'] < limit or timing_error):
                error = result.get('error', timing_error or 'Invalid evidence')
                errors.setdefault(name, []).append([i, error])
            else:
                values.append(result['objective'])
        if name not in errors:
            scores[name] = values
        resources[name] = dict(min_margin_s=min(margins, default=None),
                               max_elapsed_s=max(times, default=None),
                               max_peak_kib=max(peaks, default=None), clean_runs=len(values))
        if version == FORMAT:
            resources[name]['measured_peak_runs'] = len(peaks)
    row = dict(objectives=scores, failures=errors, trials={k: v['digest'] for k, v in records.items()})
    if version >= RESOURCE_FORMAT:
        row['resources'] = resources
    return row


def rank_challengers(row, challengers, sense, modern):
    """Screen and select solely on pooled gains, even when groups disagree."""
    scores, summaries = row['objectives'], row['summaries']
    for name in challengers:
        if name not in scores:
            continue
        try:
            pairs = list(zip(scores[BASE], scores[name], strict=True))
            summary = summarize(pairs, sense)
            if modern:
                labels = row['strata']
                # A single group has exactly the pooled bootstrap and sign flips.
                groups = ({labels[0]: summary} if len(set(labels)) == 1
                          else by_stratum(pairs, labels, sense))
                row['by_stratum'][name] = groups
            else:
                summary.pop('sign_flip_p')
            summaries[name] = summary
        except ValueError as e:
            row['failures'][name] = [[None, str(e)]]
    return sorted(summaries, key=lambda n: (-summaries[n]['mean_pct'], -summaries[n]['median_pct'], n))


def stratum_reasons(c, blind, finalist):
    reasons = []
    floor = c['stratum_floor']
    for label, summary in sorted(blind['by_stratum'][finalist].items()):
        if label in blind['too_small']:
            continue
        mean = summary['mean_pct']
        if mean < floor:
            reasons.append(f'Blind stratum {label} mean {mean:g}% below floor {floor:g}%')
        if label in c['require_positive'] and mean <= 0:
            reasons.append(f'Blind stratum {label} mean {mean:g}% must exceed 0%')
    return reasons


def resource_reasons(c, stages, finalist):
    # Only the fixed finalist's runs contribute. A missing measurement is
    # distinct from zero, e.g. when setup failed before a process started.
    rows = [stages[k]['resources'] for k in ('blind', 'repeat', 'soak') if k in stages]

    def extreme(name, key, op):
        return op((r[name][key] for r in rows if name in r and r[name][key] is not None), default=None)

    reasons = []
    if 'time_slack_s' in c:
        margin, ref = (extreme(n, 'min_margin_s', min) for n in (finalist, BASE))
        slack = c['time_slack_s']
        if margin is not None and ref is not None and margin < ref - slack:
            reasons.append(f'Finalist margin {margin:.6g}s below reference {ref:.6g}s minus {slack:g}s')
    peak, ref = (extreme(n, 'max_peak_kib', max) for n in (finalist, BASE))
    if peak is not None:
        if peak > c['job_mib'] * 1024:
            reasons.append(f"Finalist peak {peak:g} KiB above job_mib {c['job_mib']} MiB")
        if (peak >= c['memory_floor_mib'] * 1024 and ref is not None
                and peak - ref > ref * c['memory_slack']):
            reasons.append(f"Finalist peak {peak:g} KiB above reference {ref:g} KiB "
                           f"plus {c['memory_slack']:.3%}")
    return reasons


def compete(root, verify=False, *, audit=False):
    # A portable audit never executes a solver, checker or generator. Only strict
    # verification is allowed for portfolio assembly and for resumed computation.
    verify = verify or audit
    root = root.resolve()
    files = root / 'frozen'
    lock = flow.read(root / 'lock.json')
    # The first local pilot used the same trial and gate schema but its last
    # advance list included the reference. It is readable only in audit mode.
    version = lock['version']
    require(type(version) is int and (version == FORMAT or (audit and version in (1, 2, 3))),
            'Unsupported campaign format for this operation')
    modern = version >= RESOURCE_FORMAT
    require(lock['files'] == flow.inventory(files), 'Frozen files changed')
    if not audit:
        require(lock['environment'] == environment(), 'Framework or environment changed')
    frozen = flow.read(files / 'config.json')
    c = validate_options(frozen, version)
    require(c == frozen, 'Incomplete frozen configuration')
    sense = flow.read(files / 'inputs' / c['slug'] / 'task.json')['objective']
    # Completed stages are immutable, including on resume. A missing trial in
    # a sealed stage is evidence loss, never a reason to sample the case again.
    verify = verify or (root / 'decision.json').exists()
    known, stages, reasons = set(), {}, []
    names = [BASE, *sorted(c['candidates'])]
    finalist = None
    schedule = ['public', 'screen', 'select', 'blind', 'repeat']
    if c.get('soak'):
        schedule.append('soak')
    for stage in schedule:
        sealed = verify or (root / (stage + '.json')).exists()
        batch, evidence = cases(root, c, stage, known, sealed, audit, stages, modern)
        result = collect(root, c, stage, names, batch, sealed, version)
        result.update(evidence)
        stages[stage] = result
        scores = result['objectives']
        summaries = result['summaries'] = {}
        if modern:
            result['by_stratum'] = {}
        if stage == 'soak':
            if finalist not in scores:
                reasons.append(f"Finalist failed {len(result['failures'][finalist])} soak trial(s)")
        elif BASE not in scores:
            reasons.append(f'Reference failed {stage}')
        elif stage == 'public':
            names = [n for n in names if n in scores]
            if len(names) == 1:
                reasons.append('No eligible challenger after public checks')
        else:
            ranked = rank_challengers(result, names[1:], sense, modern)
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
        # The gain rules need no soak data. Apply them after the repeat stage so
        # that a finalist that already lost never costs a soak. The resource
        # rules wait for the last stage and so include every requested trial.
        compared = 'repeat' in stages and finalist in stages['repeat']['summaries']
        extra = modern and compared and (version == FORMAT or bool(
            lock['requested_options'] or stages['blind']['stratified']))
        if stage == 'repeat':
            if version != 1:
                names = [finalist]
            if compared:
                reasons.extend(gate(stages['blind']['summaries'][finalist], summaries[finalist],
                                    c['threshold']))
                if extra:
                    reasons.extend(stratum_reasons(c, stages['blind'], finalist))
        if stage == schedule[-1] and extra:
            reasons.extend(resource_reasons(c, stages, finalist))
        result['advance'] = [BASE] if reasons else names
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
    if version == 1:
        decision.pop('reference_valid')
    seal(root / 'decision.json', decision, verify)
    return decision


def calibrated_replacement(root, decision, directory):
    """Verify that independent calibrated discovery approved these exact solver bytes."""
    from discovery import verify_promotion

    require(directory is not None, f"{decision['slug']}: changed solver needs calibrated discovery evidence")
    files = root / 'frozen'
    slug = decision['slug']
    inputs = files / 'inputs' / slug
    task = flow.read(inputs / 'task.json')
    return verify_promotion(directory, slug=slug, base_sha256=flow.sha(files / 'solvers/baseline.py'),
                            trial_sha256=decision['source'], checker_sha256=flow.sha(inputs / task['checker']),
                            sense=task['objective'])


def upload_readiness(root, *, discovery_campaign=None):
    """Check the run-count requirement for a timing- or memory-changing upload."""
    decision = compete(root, audit=True)
    require(flow.read(root / 'lock.json')['version'] == FORMAT,
            'Upload readiness requires a campaign with absolute deadline checks')
    finalist = decision['finalist']
    rows = [flow.read(root / f'{stage}.json')['resources']
            for stage in ('blind', 'repeat', 'soak')
            if stage in decision['stages']]
    clean_runs = sum(row[finalist]['clean_runs'] for row in rows if finalist in row)
    peaks = {name: max((row[name]['max_peak_kib'] for row in rows if name in row
                        and row[name]['max_peak_kib'] is not None), default=None)
             for name in (BASE, finalist)}
    reference, challenger = peaks[BASE], peaks[finalist]
    complete_peaks = all(row[name]['measured_peak_runs'] == row[name]['clean_runs']
                         for row in rows for name in (BASE, finalist) if name in row)
    memory_passed = (complete_peaks and reference is not None and challenger is not None
                     and challenger <= reference)
    count_passed = decision['winner'] != BASE and clean_runs >= UPLOAD_RUNS
    calibration = (calibrated_replacement(root, decision, discovery_campaign)
                   if decision['winner'] != BASE and discovery_campaign is not None else None)
    return dict(winner=decision['winner'], clean_full_limit_runs=clean_runs,
                required_clean_full_limit_runs=UPLOAD_RUNS, run_count_gate_passed=count_passed,
                reference_peak_kib=reference, finalist_peak_kib=challenger,
                memory_gate_passed=memory_passed, distribution_calibration_passed=calibration is not None,
                discovery_manifest_sha256=calibration,
                evidence_gates_passed=count_passed and memory_passed and calibration is not None)
