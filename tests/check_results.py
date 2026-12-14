"""Check the published crew results against the generator, the enumeration and the README.

Needs only the standard library. It regenerates all 30 models, recomputes each
optimum without a solver and confirms that every recorded solve reached it.
It then recomputes each README table from the raw timings it links to.
"""
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path
from statistics import median

REPO = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('crew_compare', REPO / 'examples' / 'crew_compare.py')
crew = importlib.util.module_from_spec(spec)
spec.loader.exec_module(crew)
assert not {'numpy', 'scipy', 'highspy', 'lp_ip_craft'} & set(sys.modules), 'generator must not need a solver'


def check_file(path):
    data = json.loads(path.read_text())
    tests = data['tests']
    assert [(t['legs'], t['seed']) for t in tests] == [(n, s) for n in crew.SIZES for s in crew.SEEDS], path
    solves = 0
    for t in tests:
        tours, cost = crew.instance(t['legs'], t['seed'])
        assert len(tours) == t['rotations'] and crew.oracle(t['legs'], tours, cost) == t['optimum'], (path, t['seed'])
        assert set(t['runs']) == set(crew.SOLVERS)
        for name, rows in t['runs'].items():
            assert len(rows) == data['repeats']
            for r in rows:
                assert r['valid'] and r['matched'] and r['cost'] == t['optimum'], (path, t['seed'], name)
                assert r['status'].lower() == 'optimal' and 0 < r['seconds'] < data['limit_seconds']
            assert t['median_ms'][name] == round(1000 * median(r['seconds'] for r in rows), 3)
            solves += len(rows)
        assert t['median_ms']['LP-IP-craft'] < t['median_ms']['HiGHS'], 'README claims the lower median on every model'
    return solves, crew.summary(tests)


def readme_tables(text):
    """Each results table in the README, paired with the raw file linked after it."""
    tables = []
    for block in re.split(r'\n(?=\| Legs \|)', text)[1:]:
        table = block.split('\n\n')[0]
        rows = [[c.strip() for c in line.strip('|').split('|')] for line in table.splitlines()
                if re.match(r'\|\s*\d', line)]
        link = re.search(r'\]\((examples/crew-results[\w.-]*\.json)\)', block)
        assert rows and link, 'a results table needs a link to its raw timings'
        tables.append((link.group(1), [dict(zip(('legs', 'rotations', 'models'), map(int, r[:3])),
                                            **{'LP-IP-craft': float(r[3]), 'HiGHS': float(r[4])}) for r in rows]))
    return tables


def tracked_files():
    """Nothing from a local exchange, no archive and no credential file may be tracked."""
    try:
        names = subprocess.run(['git', '-C', str(REPO), 'ls-files'], capture_output=True, text=True,
                               check=True).stdout.split('\n')
    except (OSError, subprocess.CalledProcessError):
        print('SKIP tracked files (not a git checkout)')
        return
    banned = re.compile(r'^(inputs|exchange|results|history)/|(^|/)(MANIFEST\.json|\.env[^/]*)$|\.(zip|npz)$')
    bad = [n for n in names if n and (banned.search(n) or (REPO / n).stat().st_size > 1_000_000)]
    assert not bad, f'remove from the repository: {bad}'
    print('PASS no local exchange files, archives or credential files are tracked')


if __name__ == '__main__':
    tables = readme_tables((REPO / 'README.md').read_text())
    files = sorted(p.relative_to(REPO).as_posix() for p in (REPO / 'examples').glob('crew-results*.json'))
    assert sorted(name for name, _ in tables) == files, 'every raw results file needs one README table'
    for name, table in tables:
        solves, computed = check_file(REPO / name)
        assert table == computed, f'README table differs from {name}: {computed}'
        print(f'PASS {name}: {solves} solves match the enumeration and the README table matches the raw timings')
    tracked_files()
