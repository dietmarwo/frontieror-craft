"""Offline selection CLI and portfolio assembly. See CANDIDATES.md."""
import argparse
import contextlib
import fcntl
import json
from pathlib import Path

import flow
from race import BASE, compete, options, snapshot
from race_portfolio import build, PortfolioError
from round import require, save


def portfolio(roots, destination):
    """Consolidate one decision per problem against identical starting bytes."""
    replacements, seen = {}, {}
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
            replacements[slug] = (files / 'solvers' / (decision['winner'] + '.py')).read_bytes()
    require(seen, 'At least one verified decision is required')
    destination.mkdir()
    try:
        data = build(first / 'base.zip', replacements, first / 'inputs', destination / 'candidate.zip',
                     settings['threads'], settings['job_mib'])
    except PortfolioError as exc:
        save(destination / 'failed.json', exc.evidence)
        raise
    data.update(decisions=seen, changed=sorted(replacements))
    save(destination / 'portfolio.json', data)
    return {'archive_sha256': data['archive_sha256'], 'changed': data['changed']}


@contextlib.contextmanager
def exclusive(root):
    with (root / '.running').open('a') as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def report(root):
    """Render a verified campaign as Markdown. Do not launch any solvers."""
    decision = compete(root, verify=True)
    config = options(root / 'frozen/config.json')
    print(f"# {decision['slug']} candidate evaluation\n")
    print(f"Selected **{decision['winner']}**. The mean improvement threshold was "
          f"{config['threshold']:g}%. Positive changes favor the challenger.\n")
    for reason in decision['reasons']:
        print(f'- {reason}')
    print('\n| Stage | Candidate | W / T / L | Mean % | Median % | Worst % | Without best % | 95% interval |')
    print('|---|---|---:|---:|---:|---:|---:|---:|')
    notes = []
    for stage in decision['stages']:
        row = flow.read(root / (stage + '.json'))
        for name, errors in row['failures'].items():
            notes.append(f"- {stage} / {name} had {len(errors)} failure(s). See {stage}.json.")
        for name, s in row['summaries'].items():
            counts = ' / '.join(str(s[k]) for k in ['wins', 'ties', 'losses'])
            fields = ['mean_pct', 'median_pct', 'worst_pct', 'without_best_pct']
            values = ['—' if s[k] is None else f'{s[k]:+.4f}' for k in fields]
            interval = ', '.join(f'{value:+.4f}' for value in s['ci95_pct'])
            print('| ' + ' | '.join([stage, name, counts, *values, interval]) + ' |')
    print('\nRepeats reuse blind cases. Only the blind estimate is held out from selection.\n')
    public = flow.read(root / 'public.json')
    print('## Public objectives\n')
    for name, objectives in public['objectives'].items():
        print(f"- {name} returned " + ', '.join(map(str, objectives)))
    if notes:
        print('\n## Failed comparisons\n')
        print('\n'.join(notes))
    print(f"\nDecision SHA-256 `{flow.sha(root / 'decision.json')}`")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    for action in ('run', 'resume', 'verify', 'audit', 'report', 'build'):
        p = commands.add_parser(action)
        if action == 'run':
            p.add_argument('config', type=Path)
        p.add_argument('directory', type=Path)
        if action == 'build':
            p.add_argument('campaigns', nargs='+', type=Path)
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
        elif args.action == 'report':
            report(root)
            return
        elif args.action == 'build':
            result = portfolio([path.resolve() for path in args.campaigns], root)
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
