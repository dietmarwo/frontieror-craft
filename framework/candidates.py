"""Offline selection CLI and portfolio assembly. See CANDIDATES.md."""
import argparse
import contextlib
import fcntl
import json
from pathlib import Path

import flow
from race import (BASE, FORMAT, calibrated_replacement, compete, options, snapshot, upload_readiness,
                  validate_options)
from race_portfolio import build, PortfolioError
from round import digest, require, save


def portfolio(roots, destination, *, calibrations=None):
    """Consolidate one decision per problem against identical starting bytes."""
    replacements, seen, approvals = {}, {}, {}
    calibrations = {} if calibrations is None else calibrations
    for root in roots:
        decision = compete(root, verify=True)
        slug = decision['slug']
        require(decision['reference_valid'], f'{slug}: reference failed checks, cannot build')
        require(slug not in seen, f'Duplicate decision for {slug}')
        seen[slug] = flow.sha(root / 'decision.json')
        files = root / 'frozen'
        config = options(files / 'config.json')
        signature = (decision['base'], flow.inventory(files / 'inputs'))
        if len(seen) == 1:
            first, common, settings = files, signature, config
        require(signature == common, 'Different starting portfolios or input inventories')
        if decision['winner'] != BASE:
            approvals[slug] = calibrated_replacement(root, decision, calibrations.get(slug))
            source = (files / 'solvers' / (decision['winner'] + '.py')).read_bytes()
            require(digest(source) == decision['source'], 'Approved solver changed during assembly')
            replacements[slug] = source
    require(seen, 'At least one verified decision is required')
    require(set(calibrations) == approvals.keys(), 'Discovery evidence supplied for a solver without a replacement')
    destination.mkdir()
    try:
        data = build(first / 'base.zip', replacements, first / 'inputs', destination / 'candidate.zip',
                     settings['threads'], settings['job_mib'])
    except PortfolioError as exc:
        save(destination / 'failed.json', exc.evidence)
        raise
    data.update(decisions=seen, changed=sorted(replacements), distribution_calibration=approvals)
    save(destination / 'portfolio.json', data)
    return {'archive_sha256': data['archive_sha256'], 'changed': data['changed']}


@contextlib.contextmanager
def exclusive(root):
    with (root / '.running').open('a') as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def report_strata(rows):
    for stage, row in rows.items():
        if not row.get('by_stratum') and not row.get('too_small'):
            continue
        print(f'\n## {stage.capitalize()} by stratum\n')
        print('| Candidate | Stratum | Cases | Wins | Ties | Losses | Mean % | Median % | Worst % | Sign-flip p |')
        print('|---|---|---:|---:|---:|---:|---:|---:|---:|---:|')
        for name, groups in row['by_stratum'].items():
            for label, s in groups.items():
                print(f"| {name} | {label} | {len(s['gains_pct'])} | {s['wins']} | {s['ties']} | "
                      f"{s['losses']} | {s['mean_pct']:+.4f} | {s['median_pct']:+.4f} | "
                      f"{s['worst_pct']:+.4f} | {s['sign_flip_p']:.5f} |")
        if row.get('too_small'):
            print("\nBlind strata too small to gate: " + ', '.join(row['too_small']) + '.')


def report_resources(rows, finalist, requested, version):
    print('\n## Timing and memory\n')
    print('Peak memory is per process. Combined process-tree usage can be higher.\n')
    print('| Stage | Entrant | Clean runs | Minimum margin (s) | Maximum elapsed (s) | Peak (KiB) |')
    print('|---|---|---:|---:|---:|---:|')
    for stage, row in rows.items():
        for name, r in row['resources'].items():
            data = [r[k] for k in ('min_margin_s', 'max_elapsed_s', 'max_peak_kib')]
            cells = ['—' if x is None else f'{x:.6g}' for x in data]
            print(f"| {stage} | {name} | {r['clean_runs']} | " + ' | '.join(cells) + ' |')
    if 'blind' not in rows:
        return
    if version < FORMAT and not requested and not rows['blind']['stratified']:
        print('\nOriginal decision rules apply. Resource measurements are informational.')
    trials = [rows[k] for k in ('blind', 'repeat', 'soak') if k in rows]
    n = sum(row['resources'][finalist]['clean_runs'] for row in trials)
    print(f'\nClean full-limit finalist runs after selection (blind, repeat and soak): n = {n}.')
    if n:
        print(f'Rule of three: 3/n = {3/n:.4g} ({3/n:.2%}).')
    else:
        print('No clean runs. The 3/n bound is undefined.')
    if any(finalist in row['failures'] for row in trials):
        print('A failure was observed. The zero-failure bound does not apply.')
    elif n:
        print('This approximate 95% upper bound assumes independent trials. '
              'Reused cases make it a diagnostic only.')


def report(root):
    """Render a verified campaign as Markdown. Do not launch any solvers."""
    lock = flow.read(root / 'lock.json')
    version = lock['version']
    decision = compete(root, verify=True, audit=version < FORMAT)
    config = validate_options(flow.read(root / 'frozen/config.json'), version)
    print(f"# {decision['slug']} candidate evaluation\n")
    print(f"Race winner **{decision['winner']}**. The mean improvement threshold was "
          f"{config['threshold']:g}%. Positive changes favor the challenger.\n")
    for reason in decision['reasons']:
        print(f'- {reason}')
    print('\n| Stage | Candidate | W / T / L | Mean % | Median % | Worst % | Without best % | 95% interval | Sign-flip p |')
    print('|---|---|---:|---:|---:|---:|---:|---:|---:|')
    notes = []
    rows = {stage: flow.read(root / (stage + '.json')) for stage in decision['stages']}
    for stage, row in rows.items():
        for name, errors in row['failures'].items():
            notes.append(f"- {stage} / {name} had {len(errors)} failure(s). See {stage}.json.")
        for name, s in row['summaries'].items():
            counts = ' / '.join(str(s[k]) for k in ['wins', 'ties', 'losses'])
            fields = ['mean_pct', 'median_pct', 'worst_pct', 'without_best_pct']
            values = ['—' if s[k] is None else f'{s[k]:+.4f}' for k in fields]
            interval = ', '.join(f'{value:+.4f}' for value in s['ci95_pct'])
            sign_flip = f"{s['sign_flip_p']:.5f}" if 'sign_flip_p' in s else '—'
            print('| ' + ' | '.join([stage, name, counts, *values, interval, sign_flip]) + ' |')
    print('\nOnly blind gains estimate held-out improvement. Repeats and soak reuse blind cases. '
          'Sign-flip p-values are informational.')
    report_strata(rows)
    if 'resources' in rows['public']:
        report_resources(rows, decision['finalist'], lock.get('requested_options', []), version)
    if version == FORMAT:
        readiness = upload_readiness(root)
        count = readiness['clean_full_limit_runs']
        required = readiness['required_clean_full_limit_runs']
        status = 'passed' if readiness['run_count_gate_passed'] else 'pending'
        print(f'\nTiming or memory change upload run-count gate {status} ({count}/{required}).')
        memory_status = 'passed' if readiness['memory_gate_passed'] else 'pending'
        print(f'Upload reference peak memory gate {memory_status}.')
    public = rows['public']
    print('\n## Public objectives\n')
    for name, objectives in public['objectives'].items():
        print(f"- {name} returned " + ', '.join(map(str, objectives)))
    if notes:
        print('\n## Failed comparisons\n')
        print('\n'.join(notes))
    print(f"\nDecision SHA-256 `{flow.sha(root / 'decision.json')}`")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    for action in ('run', 'resume', 'verify', 'audit', 'report', 'build', 'upload-readiness'):
        p = commands.add_parser(action)
        if action == 'run':
            p.add_argument('config', type=Path)
        p.add_argument('directory', type=Path)
        if action == 'build':
            p.add_argument('campaigns', nargs='+', type=Path)
            p.add_argument('--discovery', action='append', default=[], metavar='SLUG=DIRECTORY',
                           help='verified calibrated discovery approval for a changed solver')
        if action == 'upload-readiness':
            p.add_argument('--discovery', type=Path, help='verified calibrated discovery approval')
    args = parser.parse_args()
    root = args.directory.resolve()
    try:
        if args.action == 'run':
            root.mkdir()
            with exclusive(root):
                snapshot(args.config.resolve(), root)
                result = compete(root)
        elif args.action == 'audit':
            result = dict(mode='evidence only', decision=compete(root, audit=True))
        elif args.action == 'upload-readiness':
            result = upload_readiness(root, discovery_campaign=args.discovery)
            print(json.dumps(result, sort_keys=True, indent=2))
            if not result['evidence_gates_passed']:
                raise SystemExit(1)
            return
        elif args.action == 'report':
            report(root)
            return
        elif args.action == 'build':
            approvals = {}
            for value in args.discovery:
                slug, equal, directory = value.partition('=')
                require(equal and slug.isidentifier() and directory and slug not in approvals,
                        'Use one --discovery SLUG=DIRECTORY per changed solver')
                approvals[slug] = Path(directory).resolve()
            result = portfolio([path.resolve() for path in args.campaigns], root, calibrations=approvals)
        elif args.action == 'resume':
            with exclusive(root):
                result = compete(root)
        else:
            result = compete(root, verify=True)
        print(json.dumps(result, sort_keys=True, indent=2))
    except (ValueError, OSError, KeyError, TypeError, SyntaxError, OverflowError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
