"""Compare LP-IP-craft and HiGHS on original exact-cover crew models.

Prints the raw results as JSON on standard output and a summary table on
standard error. Exits with status 1 if any solve misses the independent
optimum. The generator and the enumeration need only the standard library.
"""
import argparse
import json
import math
import os
import platform
import random
import sys
import time
from datetime import datetime, timezone
from functools import lru_cache
from statistics import median

# Before NumPy loads, so that no numerical library starts its own threads.
for key in ('OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'OPENBLAS_NUM_THREADS'):
    os.environ[key] = '1'

SIZES = (12, 18, 24)
SEEDS = range(4100, 4110)
SOLVERS = ('LP-IP-craft', 'HiGHS')


def instance(legs, seed):
    """A rotation serves three legs. One complete cover ensures feasibility."""
    if legs < 9 or legs % 3:
        raise ValueError('legs must be a multiple of three, at least nine')
    rng = random.Random(seed)
    order = list(range(legs))
    rng.shuffle(order)
    pool = {tuple(sorted(order[j:j + 3])) for j in range(0, legs, 3)}
    while len(pool) < 4 * legs:
        pool.add(tuple(sorted(rng.sample(range(legs), 3))))
    tours = sorted(pool)
    rng.shuffle(tours)
    cost = [rng.randint(12, 95) for _ in tours]
    return tours, cost


def oracle(legs, tours, cost):
    """The minimum cover cost, by enumeration on the first uncovered leg. Uses no solver."""
    by_leg = [[] for _ in range(legs)]
    for trip, price in zip(tours, cost):
        mask = sum(1 << i for i in trip)
        for i in trip:
            by_leg[i].append((mask, price))

    @lru_cache(None)
    def rec(left):
        if not left:
            return 0
        row = (left & -left).bit_length() - 1
        return min((p + rec(left ^ t) for t, p in by_leg[row] if left & t == t), default=math.inf)
    return rec((1 << legs) - 1)


def verify(x, legs, tours, cost):
    """The cost of a solver's answer, or None if it returned none. Raises on an invalid cover."""
    if x is None:
        return None
    if len(x) != len(tours) or any(not math.isfinite(v) or min(abs(v), abs(v - 1)) > 1e-6 for v in x):
        raise ValueError('Invalid binary vector')
    selected = [i for i, v in enumerate(x) if v > .5]
    if sorted(j for i in selected for j in tours[i]) != list(range(legs)):
        raise ValueError('Some legs are uncovered or duplicated')
    return sum(cost[i] for i in selected)


def compare(legs, seed, limit, repeats):
    import highspy as hs
    import lp_ip_craft as lp
    import numpy as np
    from scipy.sparse import csr_matrix

    tours, cost = instance(legs, seed)
    optimum = oracle(legs, tours, cost)
    n = len(tours)
    A = csr_matrix((np.ones(3 * n), ([i for t in tours for i in t], np.repeat(np.arange(n), 3))), shape=(legs, n))
    A.sort_indices()
    model = lp.Model(objective=cost, sense='minimize', lower=[0] * n, upper=[1] * n,
                     row_lower=[1] * legs, row_upper=[1] * legs, kinds=['binary'] * n,
                     indptr=A.indptr.tolist(), indices=A.indices.tolist(), values=A.data.tolist())

    def native():
        """LP-IP-craft receives the prepared model. The timed call includes its handover to Rust."""
        def solve():
            r = lp.solve(model, backend='native', options=lp.Options(threads=1),
                         backend_options=lp.NativeOptions(time_limit_seconds=limit, mip_relative_gap=0.))
            return r.status, r.candidate
        return solve

    def highs():
        """A fresh HiGHS instance per trial, loaded with the same rows before the timed call."""
        h = hs.Highs()

        def ok(status):
            if status != hs.HighsStatus.kOk:
                raise ValueError(str(status))
        for key, value in [('output_flag', False), ('threads', 1), ('time_limit', limit), ('mip_rel_gap', 0.)]:
            ok(h.setOptionValue(key, value))
        ok(h.addCols(n, cost, np.zeros(n), np.ones(n), 0, [0], [], []))
        ok(h.changeColsIntegrality(n, np.arange(n, dtype=np.int32), np.ones(n, dtype=np.uint8)))
        ok(h.addRows(legs, np.ones(legs), np.ones(legs), A.nnz, A.indptr, A.indices, A.data))

        def solve():
            h.run()
            sol = h.getSolution()
            return h.modelStatusToString(h.getModelStatus()), sol.col_value if sol.value_valid else None
        return solve

    methods = [('LP-IP-craft', native), ('HiGHS', highs)]
    runs = {name: [] for name, _ in methods}
    for k in range(repeats):
        for name, setup in (methods if k % 2 == 0 else methods[::-1]):
            solve = setup()
            start = time.perf_counter()
            status, x = solve()
            elapsed = time.perf_counter() - start
            obj = verify(x, legs, tours, cost)
            runs[name].append(dict(seconds=elapsed, cost=obj, valid=obj is not None, matched=obj == optimum,
                                   status=status))
    return dict(legs=legs, rotations=n, seed=seed, optimum=optimum, runs=runs,
                median_ms={name: round(1000 * median([r['seconds'] for r in rows]), 3)
                           for name, rows in runs.items()})


def summary(tests):
    """One row per size: the median across models of each model's median solve time, in milliseconds."""
    rows = []
    for legs in sorted({t['legs'] for t in tests}):
        group = [t for t in tests if t['legs'] == legs]
        rows.append(dict(legs=legs, rotations=group[0]['rotations'], models=len(group),
                         **{name: round(1000 * median(median(r['seconds'] for r in t['runs'][name]) for t in group), 3)
                            for name in SOLVERS}))
    return rows


def processor():
    try:
        with open('/proc/cpuinfo') as cpuinfo:
            return next(line.split(':', 1)[1].strip() for line in cpuinfo if line.startswith('model name'))
    except (OSError, StopIteration):
        return platform.processor() or 'unknown'


def main():
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    p.add_argument('--limit', type=float, default=5.)
    p.add_argument('--repeats', type=int, default=4)
    a = p.parse_args()
    if a.limit <= 0 or a.repeats < 1:
        p.error('Positive time and repeat count required')
    import highspy as hs
    import lp_ip_craft as lp
    import numpy as np
    import scipy

    started = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    # Untimed warmup loads both backends before the comparison.
    compare(9, 1001, a.limit, 1)
    tests = [compare(legs, seed, a.limit, a.repeats) for legs in SIZES for seed in SEEDS]
    usable = len(os.sched_getaffinity(0)) if hasattr(os, 'sched_getaffinity') else os.cpu_count()
    print(json.dumps(dict(python=platform.python_version(), system=platform.system(), architecture=platform.machine(),
                          processor=processor(), usable_cpus=usable, started_utc=started,
                          highspy=hs.Highs().version(), numpy=np.__version__, scipy=scipy.__version__,
                          lp_ip_craft=lp.__version__, limit_seconds=a.limit, repeats=a.repeats, tests=tests),
                     indent=2))
    print('Legs  Rotations  Models  LP-IP-craft (ms)  HiGHS (ms)', file=sys.stderr)
    for row in summary(tests):
        print(f"{row['legs']:4}  {row['rotations']:9}  {row['models']:6}  {row['LP-IP-craft']:16.3f}  "
              f"{row['HiGHS']:10.3f}", file=sys.stderr)
    solves = [r for t in tests for rows in t['runs'].values() for r in rows]
    matched = sum(r['matched'] for r in solves)
    print(f'{matched} of {len(solves)} solves matched the independent optimum', file=sys.stderr)
    return 0 if matched == len(solves) else 1


if __name__ == '__main__':
    sys.exit(main())
