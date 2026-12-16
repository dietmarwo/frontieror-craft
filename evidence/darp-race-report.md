# Dial-a-ride comparison

The frozen [protocol](darp-race-protocol.md) generated 12 warm-start cases, covering overlap, tight windows and clustered endpoints at 3, 16, 45 and 90 requests. Both arms received the same independently checked floor. Each arm ran with a single search worker, with two simultaneous cases confined to logical CPUs 2 and 3. Local Python 3.12.16 used vrp-craft 0.6.0 and OR-Tools 9.15.6755. The wall measurements include building each arm’s model, search, decoding and independent validation. Process startup and generation are outside the measurement.

The continuous native arm used the wheel’s default insertion search with the master disabled. The OR-Tools arm conservatively rounded time to ticks of 0.0001 and minimized scaled Euclidean distance. Both arms were scored on original continuous data, and a plan could replace the floor only after checking. [Raw paired trials](darp-race.jsonl) record the cost, solver outcome and time for each arm.

The generator, independent validator and exact three-request oracle were staged in the local vrp-craft checkout on base revision `5b3185722b7ecc91aa30c920cd9d10bec3a72bb5`. Their exact SHA-256 digests are recorded below. For larger cases, we also computed a supplemental lower bound with `evidence/darp_assignment_bound.py` using SciPy 1.18.1. It assigns each mandatory visit one incoming and one outgoing leg, plus one depart and return per vehicle. It rules out self-arcs, a delivery immediately preceding its own pickup, and arcs whose earliest possible arrival misses the successor window. Every feasible plan induces a matching in this relaxation. We take the larger of this and the protocol's MST or degree bound. The matching can contain subtours. Bounds never affect the paired gate, and their wide gaps on the overlapping and clustered cases leave room below both solvers’ answers.

| Benchmark module | SHA-256 |
|---|---|
| `generator.py` | `58a1b8db7f50ba1178e9d355c162fe33accf2b0f43aa520a2af524682764e383` |
| `validator.py` | `a9b2185ac11100d3245b543f203b3b2b958f67d005eb8b8518e1f8390e129ad6` |
| `oracle.py` | `f822a4f3e39212ba7c0d4dd5aa475ef437d1fb5810813803a091ff42d8e843eb` |

## Decision

Enable `darp-routing` for compatible homogeneous Euclidean dial-a-ride using vrp-craft 0.6.0, ahead of `routing-dimensions` among eligible library guides. Native cost was lower at both budgets and the paired interval for the per-case mean stayed above zero. OR-Tools remains the alternative, including profiles with individual ride limits, optional pairs or FIFO/LIFO policies.

| Budget and family | Native W / T / L | Mean gain | 95% paired interval |
|---|---|---:|---:|
| 10 s, all | 5 / 7 / 0 | +1.421% | +0.246%, +2.882% |
| 10 s, overlap | 1 / 3 / 0 | +0.002% | +0.000%, +0.005% |
| 10 s, tight | 2 / 2 / 0 | +2.095% | +0.000%, +4.190% |
| 10 s, clustered | 2 / 2 / 0 | +2.168% | +0.000%, +5.403% |
| 60 s, all | 5 / 7 / 0 | +0.698% | +0.159%, +1.378% |
| 60 s, overlap | 1 / 3 / 0 | +0.065% | +0.000%, +0.194% |
| 60 s, tight | 2 / 2 / 0 | +0.827% | +0.000%, +1.654% |
| 60 s, clustered | 2 / 2 / 0 | +1.202% | +0.000%, +2.542% |
| Per-case mean across both budgets | 5 / 7 / 0 | +1.060% | +0.197%, +2.112% |

Native guide gate passed.


| Budget | Requests | Yardstick | OR-Tools mean gap | Native mean gap |
|---|---:|---|---:|---:|
| 10 s | 3 | Exhaustive optimum | 0.00% | 0.00% |
| 10 s | 16 | MST, degree or assignment lower bound | 60.50% | 60.50% |
| 10 s | 45 | MST, degree or assignment lower bound | 47.62% | 45.88% |
| 10 s | 90 | MST, degree or assignment lower bound | 85.75% | 79.05% |
| 60 s | 3 | Exhaustive optimum | 0.00% | 0.00% |
| 60 s | 16 | MST, degree or assignment lower bound | 60.50% | 60.50% |
| 60 s | 45 | MST, degree or assignment lower bound | 46.98% | 45.88% |
| 60 s | 90 | MST, degree or assignment lower bound | 81.66% | 78.63% |

| Arm | Missing plans | Invalid or late | Minimum margin |
|---|---:|---:|---:|
| ortools | 0 | 0 | 0.461 s |
| darp | 0 | 0 | 0.535 s |
