"""Compare sparse binary assignment solvers on original exact-cover models."""
from functools import lru_cache
from statistics import median
import argparse, json, math, os, platform, random, time
for key in ('OMP_NUM_THREADS','MKL_NUM_THREADS','OPENBLAS_NUM_THREADS'):
    os.environ[key]='1'
import lp_ip_craft as lp
import numpy as np
import scipy
import highspy as hs
from scipy.sparse import csr_matrix

def instance(legs,seed):
    """A rotation serves three legs. One complete cover ensures feasibility."""
    rng=random.Random(seed)
    order=list(range(legs))
    rng.shuffle(order)
    pool={tuple(sorted(order[j:j+3])) for j in range(0,legs,3)}
    while len(pool)<4*legs:
        pool.add(tuple(sorted(rng.sample(range(legs),3))))
    tours=sorted(pool)
    rng.shuffle(tours)
    cost=[rng.randint(12,95) for _ in tours]
    return tours,cost

def oracle(legs,tours,cost):
    # Independent enumeration by the first uncovered leg.
    by_leg=[[] for _ in range(legs)]
    for trip,price in zip(tours,cost):
        mask=sum(1<<i for i in trip)
        for i in trip:
            by_leg[i].append((mask,price))
    @lru_cache(None)
    def rec(left):
        if not left: return 0
        row=(left & -left).bit_length()-1
        return min((p+rec(left^t) for t,p in by_leg[row] if left&t==t),default=math.inf)
    return rec((1<<legs)-1)

def verify(x,legs,tours,cost):
    if x is None: return None
    if len(x)!=len(tours) or any(not math.isfinite(v) or min(abs(v),abs(v-1))>1e-6 for v in x):
        raise ValueError('Invalid binary vector')
    selected=[i for i,v in enumerate(x) if v>.5]
    if sorted(j for i in selected for j in tours[i])!=list(range(legs)):
        raise ValueError('Some legs are uncovered or duplicated')
    return sum(cost[i] for i in selected)

def compare(legs,seed,limit,repeats):
    tours,cost=instance(legs,seed)
    optimum=oracle(legs,tours,cost)
    n=len(tours)
    A=csr_matrix((np.ones(3*n),([i for t in tours for i in t],np.repeat(np.arange(n),3))),shape=(legs,n))
    A.sort_indices()
    model=lp.Model(objective=cost,sense='minimize',lower=[0]*n,upper=[1]*n,
        row_lower=[1]*legs,row_upper=[1]*legs,kinds=['binary']*n,
        indptr=A.indptr.tolist(),indices=A.indices.tolist(),values=A.data.tolist())
    # Preload the same row matrix for HiGHS. Recreate the solver for each trial.
    def prepare():
        h=hs.Highs()
        def check(status):
            if status!=hs.HighsStatus.kOk: raise ValueError(str(status))
        for key,value in [('output_flag',False),('threads',1),('time_limit',limit),('mip_rel_gap',0.)]:
            check(h.setOptionValue(key,value))
        check(h.addCols(n,cost,np.zeros(n),np.ones(n),0,[0],[],[]))
        check(h.changeColsIntegrality(n,np.arange(n,dtype=np.int32),np.ones(n,dtype=np.uint8)))
        check(h.addRows(legs,np.ones(legs),np.ones(legs),A.nnz,A.indptr,A.indices,A.data))
        return h
    def rust():
        r=lp.solve(model,backend='native',options=lp.Options(threads=1),
                   backend_options=lp.NativeOptions(time_limit_seconds=limit,mip_relative_gap=0.))
        return r.status,r.candidate
    def highs():
        h.run()
        sol=h.getSolution()
        return h.modelStatusToString(h.getModelStatus()),sol.col_value if sol.value_valid else None
    methods=[('LP-IP-craft',rust),('HiGHS',highs)]
    runs={name:[] for name,_ in methods}
    for k in range(repeats):
        for name,method in (methods if k%2==0 else methods[::-1]):
            if name=='HiGHS': h=prepare()
            start=time.perf_counter()
            status,x=method()
            elapsed=time.perf_counter()-start
            obj=verify(x,legs,tours,cost)
            runs[name].append(dict(seconds=elapsed,cost=obj,valid=obj is not None,matched=obj==optimum,status=status))
    return dict(legs=legs,rotations=n,seed=seed,optimum=optimum,runs=runs,
                median_ms={name:round(1000*median([r['seconds'] for r in rows]),3) for name,rows in runs.items()})

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--limit',type=float,default=5.)
    p.add_argument('--repeats',type=int,default=4)
    a=p.parse_args()
    if a.limit<=0 or a.repeats<1: p.error('Positive time and repeat count required')
    # Untimed warmup loads both backends before the comparison.
    compare(9,1001,a.limit,1)
    tests=[compare(legs,seed,a.limit,a.repeats)
           for legs in (12,18,24) for seed in range(4100,4110)]
    print(json.dumps(dict(python=platform.python_version(),system=platform.system(),architecture=platform.machine(),
                          highspy=hs.Highs().version(),numpy=np.__version__,scipy=scipy.__version__,lp_ip_craft=lp.__version__,
                          limit_seconds=a.limit,repeats=a.repeats,tests=tests),indent=2))
    if not all(r['matched'] for t in tests for rows in t['runs'].values() for r in rows): raise SystemExit(1)
