# Choosing a solver offline

Use a campaign to compare several independent improvements to **one** problem in a complete, previously checked portfolio. The reference stays in every comparison. A single finalist sees the blind cases. Only a challenger that clears every gate replaces the reference. A final build can combine campaigns on several problems. None of these commands contacts the competition or consumes an upload.

## Run a complete example

Use Linux, Python 3.12 and at least two logical CPUs. The example uses only the standard library. Keep real work outside the repository. Run from the repository root.

```sh
work=$(mktemp -d)
python -B examples/race_demo.py "$work/demo"
python -B framework/candidates.py run "$work/demo/config.json" "$work/run"
python -B framework/candidates.py verify "$work/run"
python -B framework/candidates.py report "$work/run" > "$work/report.md"
python -B examples/discovery_demo.py "$work/discovery"
python -B framework/candidates.py build "$work/portfolio" "$work/run" \
  --discovery "widget=$work/discovery/campaign"
```

The example schedules orders with overlapping time windows on one machine. The exact weighted interval algorithm should beat two greedy algorithms. Its deliberately small sample tests the mechanics. The portfolio directory receives a solver-only `candidate.zip` and a separate `portfolio.json` with source hashes, timing and checker evidence. Use `resume "$work/run"` after an interruption. A changed or missing trial in an already sealed stage is an error. For a new experiment use a new directory.

## Set up a real campaign

Run the existing [offline workflow](AUTOMATION.md) first. Use its checked `bundle/replay/candidate.zip` as the reference and `bundle/replay/inputs` for public fixtures. Candidate paths point to **standalone** programs with the competition CLI, such as `bundle/replay/algorithms/SLUG/solve.py`. The function modules in `generation/` need the supervisor before evaluation. The candidates may also come from the request workflow below.

A delivery configuration could be saved as `config.json` in a private workspace. Resolve paths relative to that file. Replace the example paths with the actual ones.

```json
{
  "baseline": "bundle/replay/candidate.zip",
  "inputs": "bundle/replay/inputs",
  "slug": "nagy2015",
  "generator": "race_vrpddp_families.py",
  "candidates": {
    "pricing": "briefs/pricing/response/solve.py",
    "repair": "briefs/repair/response/solve.py",
    "long_search": "briefs/long_search/response/solve.py"
  },
  "protect": "long_search",
  "threads": 8,
  "job_mib": 1024,
  "screen": 8,
  "screen_seconds": 10,
  "select": 24,
  "blind": 96,
  "repeat": 32,
  "threshold": 0.3,
  "stratum_floor": -0.2,
  "min_stratum_cases": 4,
  "require_positive": [],
  "memory_slack": 0.10,
  "memory_floor_mib": 256,
  "soak": 0
}
```

This example uses a larger sample for the four delivery families. The default counts remain 8, 12, 24 and 8. Each new campaign applies the absolute timing deadlines and resource checks. The lock records which optional settings you supplied.

Copy `examples/race_vrpddp_families.py` into the workspace for this schema. Use exactly the Python environment that should execute the solvers. Keep the complete inventory of public tasks with each task's original standalone checker, JSON instances, objective sense and time limits. Folder names must be Python identifiers. The base ZIP must have exactly one `SLUG/solve.py` per task. Checkers requiring sidecar assets are unsupported. A generator must emit JSON objects in the schema the checker accepts.

- The reference, inputs, generator, sources, settings, evaluation code hashes, Python build and installed package versions are bound in `lock.json`. Inspect the snapshot in `frozen/`. Copying these files does not install packages.
- Omitting `seed` generates a random seed when freezing. A positive integer explicitly reproduces a case design. This is helpful for debugging. Repeated use of the same seed with the same generator gives previously seen evidence. Never count it as a fresh holdout.
- `threads` defaults to eight and is capped at eight. Each worker receives two disjoint logical CPUs picked from the process affinity mask. An odd leftover CPU is unused. An estimate of `job_mib` MiB per worker plus a 256 MiB reserve determines concurrency against available system memory and visible cgroup limits. Raise the estimate for large models. There is no enforced per-job RAM ceiling. The recorded process peak can understate combined worker memory.
- Every generator, checker and solver runs locally as trusted code. Subprocess timeouts, limited environment forwarding, CPU affinity, temporary directories, process groups and orphan cleanup are operational safeguards. Use a dedicated isolated environment for untrusted code. The generator runs in the evaluator during verification as well as execution.
- Save only original generators, documentation and reusable tests in the public repository. Keep full histories and archives in private storage.

## Request different strategies with offline chat

This optional path reuses automatic classification, the solver portfolio, package guides, strict reply validation and the supervisor. It accepts a checked function module with `floor(instance)` and `improve(instance, start, deadline, publish)`. The previous module is included in each request. Preserve the full exchange for later review. Existing standalone archives can be raced directly.

Before drafting alternatives, assemble the exact accepted source and standalone checker with the task's objective sense and timing profile. For a minimization task using the default timing profile, run the first command below. If `task.json` declares a timing profile, pass its value with `--timing-profile`. Set `base` in `config.json` to the assembled solver, `checker_sha256` to the standalone checker's byte SHA-256 and `gate.sense` to the task's objective. Pin the failure panel and a checked reference solver using the [discovery configuration](FrontierOR-discovery-plan.md).

First [calibrate the case distribution](Distribution-calibration.md). A candidate race by itself is diagnostic. A changed winner requires a verified discovery campaign approving the same problem, objective, solver pair and checker before portfolio assembly. The screen must show a material, reproducible objective gain. Drafting replays the saved decision against the accepted source, checker and objective before writing requests. The request ID binds a compact screen summary kept outside the model messages.

```sh
# root contains inputs/, floor.py, and config.json
python -B framework/assemble.py "$root/floor.py" "$root/inputs/nagy2015/checker.py" \
  "$root/solve.py" --sense minimize
python -B framework/discovery.py screen "$root/config.json" "$root/headroom"
cat > "$root/ideas.json" <<'JSON'
{
  "pricing": "Use smoothed prices to guide the generation of promising routes.",
  "repair": "Optimize a small neighborhood over previously validated routes.",
  "long_search": "Spend more time on the restricted master after stagnation."
}
JSON
python -B framework/race_requests.py --root "$root" draft nagy2015 \
  "$root/floor.py" "$root/ideas.json" "$root/briefs" --screen "$root/headroom" \
  --package numpy --package scipy --package highspy \
  --package lp-ip-craft==0.37.0 --package vrp-craft==0.6.0 \
  --package scheduling-craft==0.1.0
```

For each hypothesis give the model the corresponding `request.json` messages. Store its raw Python reply as a file. Use the printed request ID and actual model identifier. The following example records one response.

```sh
python -B framework/race_requests.py --root "$root" record \
  "$root/briefs/pricing" "$request_id" "$model" "$root/pricing-reply.py"
```

The command checks the request, dependencies, current task and framework. It preserves the exact reply, assembles a supervised solver and records hashes under `response/`. It does not call a model API or change the approved solution. A campaign locks the solver bytes. Keep the model receipts separately as provenance. A campaign cannot establish who wrote a standalone source file.

### Compare the automatic workflow's floor and candidate

The [automatic workflow](AUTOMATION.md) checks both alternatives at the floor, 10-second and official limits. When both pass and the task has incomplete objective references, the selector gives every official-limit instance equal weight. Each candidate score is relative to the checked floor's official-limit objective on that instance. For positive objectives use floor divided by candidate for minimization and candidate divided by floor for maximization. With two negative objectives, invert the corresponding ratio of magnitudes. Equal objectives score 1, including two zeros. Across zero or between opposite signs an improvement scores 2 and a loss scores 0. All scores are capped at 2.

The floor scores 1 on every instance. The candidate must exceed a mean score of 1, or equal the floor on every instance, and score at least 0.98 by default on every instance that is not small. An instance is small if its file has fewer than 10,000 bytes and a larger public instance exists. This guard measures the loss in normalized score from 1. For positive minimization, a floor cost of 100 and candidate cost of 102 give a score of 100/102, which clears the guard on that instance. In the automatic workflow the candidate also wins when it equals the floor on every instance. The generated-case campaign applies the selection rules below.

## Try a second scheduling process offline

Use this optional experiment for scheduling-craft 0.1.0 when both solver
workers are available, every official limit is at least 60 seconds and the
model matches the comparison scope. The previous candidate request must have
a scheduling guide and the exact tested external pin. Run the command from
the repository root with a fresh output path.

```sh
python -B examples/scheduling_hypotheses.py "$request" --workers 2 > "$root/ideas.json"
```

Supply the resulting file to the draft command above, keeping the same task,
floor and package declarations. The helper reads the existing request and
leaves it unchanged. A missing match exits with an error. This also covers
the older shift-roster guide, whose 0.1.0 wording stays fixed for replay.
Check the returned source for two single-threaded workers, a shared deadline,
cleanup, independent validation and a checked fallback. Confirm both paths
actually ran. A 10-second stress replay can still exercise code generated
for a 60-second request. The worker test belongs in the candidate itself
when a short replay must use only one process.

Run `python -B examples/scheduling_advice.py` to inspect the original candidate
messages for the twelve scheduling control gaps. The audit uses synthetic
statements and does not execute generated solvers.

The optional `--runtime-guard` flag adds worker instructions to the hypothesis.
It leaves existing guides and unflagged requests unchanged. The example
requires 30 seconds of **remaining soft budget** for an external launch.
This local cutoff separates 10-second stress runs from nominal 60-second
runs. The worker still needs to check the live deadline after setup.

```sh
python -B examples/scheduling_hypotheses.py "$request" --workers 2 --runtime-guard > "$root/ideas.json"
```

Watch for two silent failures in replies. In `improve`, both `start` and
`deadline` are monotonic timestamps. Recover a witness with `floor(instance)`
if needed. Also, `__file__` refers to the assembled supervisor. Use an
anonymous pipe for a child process. A valid fallback alone cannot establish
that a solver started or that a worker returned a checked result.

### Replay the twelve scheduling controls

The optional Linux example uses the public scheduling-craft generators,
formulations and independent objective calculations at revision
`af50faa9d00e5418592e04edec8970641c2af7bd`. Use a clean Python 3.12 environment
and a checkout of that revision in `$SCHEDULING`. The source checkout supplies
the benchmark modules. The installed wheel supplies the scheduling API.

```sh
python -m pip install scheduling-craft==0.1.0 ortools==9.15.6755 highspy==1.15.1 numpy==2.5.3 scipy==1.18.1
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
export PYTHONPATH="$SCHEDULING"
out=$(mktemp -d)
for model in baggage crew-recovery crew-roster cyclic-berth gantry lot-sizing \
             personal-roster quay-calls robust-appointments shift-roster surgery vehicle-crew
do
    python -B examples/scheduling_replay/replay.py "$model" "$out/$model" --first 26121901 --count 24 || exit 1
done
python -B examples/scheduling_replay/audit.py "$out"
```

For a smoke run, specify one model, use `--count 1`, and pass the same
`--model` to the audit. Keep the output outside the repository. The replay
creates two recorded sources per model from one deterministic template.
The only difference is the external launch switch. Each generated input
supplies the same checked constructor witness to both arms. This measures
worker delivery and the value of the second search on small generated
contracts. It cannot estimate how often an unaided model follows the guide
or how the floor performs on cold starts.

Both arms run through the ordinary floor, short and full checks. The audit
compares receipts, recorded sources, worker diagnostics, publication and
checker results. It fails on a missing worker, unclean exit or lost
improvement. Logs come from the local example and are diagnostic evidence.
The audit does not rerun solvers or authenticate untrusted records.

The quay control searches a half-unit position and eighth-unit time grid.
An optimal grid result does not certify the continuous problem. Use an
external model only within its stated scope and keep the checked floor.

## Compare point routing with time windows

The [comparison report](evidence/vrptw-report.txt) covers a single-depot
integer metric with travel equal to duration. The generator in
`tests/race_vrptw_families.py` crosses four sizes, three layouts and two
window widths. Use 24 blind cases, a shared fresh seed for the two nominal
budgets and byte-identical assembled solver files. Keep raw trials and
replies private. After auditing both campaign directories, run

```sh
python -B examples/vrptw_evidence.py "$run10" "$run60" "$results"
```

The script expects the Rich baseline and a challenger named `pyvrp` with the
same diagnostic convention as the report. It checks paired inputs and
costs, computes metric lower bounds and resamples whole layouts across
budgets. Repeats stay separate. A guide-order decision leaves the separate
campaign promotion gates in effect.

## How selection works

1. Run every entrant on every target public instance. Honor per-instance limits. Exclude candidates with a missing, late, invalid or checker-rejected result. Public objective changes are reported separately and carry no synthetic weight.
2. Screen all survivors on eight generated cases by default. The budget defaults to the smaller of 10 seconds or the task limit. Set `screen_seconds` to a positive number up to the task limit for slower starters. Sort by pooled mean gain, then median gain, then name. Keep the best two challengers. An optional `protect` name reserves the last place for an eligible method that needs a long startup. Protection applies only to screening.
3. Run the surviving challengers and the reference at the full task limit on 12 new cases by default. Use the same pooled ranking. Record the best challenger in `select.json` before generating blind cases. The blind stage always compares just that challenger to the reference. Never try a runner-up on the opened set.
4. Run the blind pairs at the full limit. By default, run 24 pairs and repeat eight predetermined cases in a separately shuffled order. Retries are a timing check. They add no independent samples. Any reference failure blocks a build from the affected campaign. If a challenger fails, its missing pairs are never silently dropped.
5. A positive integer `soak` adds that many full-limit runs of the finalist alone. The default is zero. The gain rules in steps 7 and 8 are applied after the repeat stage, and the soak runs only for a finalist that passed them. A finalist that already lost costs no soak time. Cycle through a seeded permutation of the blind cases. A failed, late or unchecked run retains the reference. Soak objectives never enter a gain statistic.
6. For minimization compute 100 × (reference − challenger) / |reference| for each pair. Reverse the sign for maximization. A double zero gives a tie. A zero reference paired with a nonzero result makes the relative comparison ineligible. These percentages estimate improvement on this generator. They are not leaderboard scores.
7. Promote only if the blind mean reaches the threshold in percentage points (default 0.3), the median is nonnegative, the mean after removing the best case is positive, the lower endpoint of the 95% interval is positive and the repeat mean is nonnegative. The interval uses 4,096 deterministic percentile bootstrap draws resampling paired gains. It describes this small generated sample. It gives no guarantee on private data or against adaptive reuse.
8. For each blind stratum with at least `min_stratum_cases` pairs (default 4), require a mean gain at least `stratum_floor` (default −0.2%). The report marks smaller groups as too small. Names in `require_positive` must also have strictly positive means. Labels are not cases, so the design is checked when the campaign is frozen: an invalid label in any stage, or an unknown or undersized required group, refuses the run before a single trial.
9. Check each trial against the calibrated hard process-exit deadline for its instance limit. A later finish can win on higher checked quality if it preserves the reserve. When supervisor milestones are available, also require a safe search stop by the soft target and clean completion. Missing or malformed milestones in a reported runtime record, forced stops, abnormal exits and breached reserves fail the trial. Older standalone solvers without a supervisor runtime record must still exit normally within the calibrated deadline and pass the independent checker. Compare maximum per-process memory peaks across blind, repeat and soak. At or above `memory_floor_mib` (default 256 MiB), the finalist may exceed the reference by at most `memory_slack` (default 0.10, or 10%). A finalist peak above `job_mib` always fails this resource check.
10. Review the full stage JSON, including losses and per-case gains. For multiple problems run `python -B framework/candidates.py build NEW_DIRECTORY RUN_A RUN_B --discovery SLUG_A=DIR_A --discovery SLUG_B=DIR_B`. Give exactly one `--discovery` per changed solver and none for a problem whose reference won. Each run must use a different slug, the same original ZIP and identical inputs. Worker settings come from the first run. Untouched solver bytes are preserved. The rebuilt archive appears only after every extracted member passes all public instances. A failed public run leaves separate evidence in `failed.json`. If no change passes, the checked portfolio contains only the reference solvers. There is no reason to upload an unchanged portfolio.

The report shows a pooled table followed by paired results within each stratum and the resource measurements. Each summary includes a one-sided `sign_flip_p` for positive gains. It compares the observed sum to 4,096 fixed-seed random sign assignments, counts ties as extreme and reports (extreme draws + 1) / 4,097. This diagnostic has no effect on promotion.

## Design a new instance family

Provide a standalone Python file with `generate(stage, index, seed) -> dict`. Use a local random number generator, stable JSON values and a known feasible construction. Stage is one of `screen`, `select`, `blind`. The index starts at zero. The seed is independently derived per stage and case. Do not use candidate results or previously hidden answers. Repeats read existing blind inputs. Canonical JSON hashes catch exact duplicates across stages but cannot detect near duplicates. Always vary the features that drive feasibility, solver cost and solution quality. Check generated witnesses with the independent checker first.

Optionally define `stratum(stage, index) -> str` beside `generate`. Return a stable label matching `[a-z][a-z0-9_-]{0,31}`. Without this function all cases are labeled `all`. Labels belong only to the stage evidence, outside the checker input. Repeats and soak inherit labels via `blind_indices`. A single pair is valid and has a null `without_best_pct`.

The original `examples/race_vrpddp.py` retains its fixed design and limits. For a larger experiment, use `examples/race_vrpddp_families.py` with 8 screen, 24 selection, 96 blind and 32 repeat cases. The first three families follow the constructions in [Nagy et al. (2015), section 6.2](https://doi.org/10.1287/trsc.2013.0501). All quantities and customer coordinates are synthetic. The capacity is 200. Each customer can be served on a route of its own.

| Family | Delivery and pickup |
|---|---|
| `low` | Both average about 4% of capacity, with a maximum of 22%. |
| `moderate` | Multiply the base quantities by four and add 20. The range is 10–98%, averaging about 26%. |
| `opposed` | Alternate the larger quantity by customer ID before shuffling. One is 75–97% and the other 20–42%. |
| `independent` | Draw each quantity independently from 3 through 115, as in the original moderate regime. |

The generator cycles through 48 cells at any nonnegative integer index. Each group of four covers every family on one combination of size (100, 150 or 200 customers), layout (uniform or seven clusters) and coordinate extent (100 or 1,000). The smaller extent increases the effect of rounding Euclidean distances. A 96-case blind set covers each cell twice with fresh draws. Avoid reading holdout inputs before selection. The freeze assumes a trusted operator.

## Guard against overfitting

A campaign estimates the gain on the generator you wrote. It says nothing about instances drawn another way, and a clean result on the wrong distribution is still overfitting. These controls keep the estimate honest.

- **One look.** A blind set supports one decision. After reading a blind result, any change to a solver or to the generator starts a new campaign with a new seed. Count the campaigns run for a problem and report that number with every promotion.
- **Three roles.** Development cases are for ideas, selection cases for choosing, blind cases for one estimate. Public competition instances only show that a program is valid. A handful of them cannot support tuning.
- **Several instance families.** Freeze at least three before any blind case exists: one that follows the source publication of the problem, one matched to measurable features of the public instances, and one original stress family. Useful features are size, ratios such as demand to capacity, correlations between fields, geometry and value scale. Match features, never solver results. Read the result for every family. A challenger that wins on the mix and loses in one family is not ready.
- **Measure the noise first.** The repeat stage shows how far one pair moves on a rerun. With k candidates of equal quality and n development cases, the best one leads by up to about s·√(2 ln k / n) by chance, where s is the standard deviation of the paired gains. Differences near either figure carry no information.
- **Size the blind set.** The standard error of the blind mean is s / √n. If the gain you hope to confirm is below about three standard errors, raise `blind` and use a generator that supports that many cases.
- **Failures outweigh gains.** Where a failed instance scores zero, one added percentage point of failure probability cancels a 1% objective gain. Timing safety uses an absolute deadline. The memory gate uses the reference peak and the configured job budget. A process peak can miss memory used concurrently by other processes. For n clean full-limit finalist runs after selection (blind, repeat and soak), the report shows 3/n, an approximate 95% upper bound under independent trials with zero failures. Shared cases weaken that interpretation. Once a failure occurs the zero-failure bound no longer applies.
- **Expect less.** The estimate for a selected challenger is biased upward on every case that took part in selecting it. Only the blind number is free of that bias, and it still describes your generator. Plan with a fraction of it until real results show how local gains transfer.
- **Calibrate when you can.** Where a platform offers practice submissions without credit, submit pairs of archives that differ in one solver. Write down the expected change first and compare it with the observed one. Record every pair, including those without an effect.
- **Know the mechanism.** Note which instance feature drives a gain. A gain that can be explained transfers better than a mean, and it tells you where a simple switch between two solvers would be safer than replacing one.

Further reading: Dwork et al., [Generalization in adaptive data analysis and holdout reuse](https://arxiv.org/abs/1506.02629) (2015). Blum and Hardt, [The Ladder](https://arxiv.org/abs/1502.04585) (2015). Roelofs et al., [A meta-analysis of overfitting in machine learning](https://papers.nips.cc/paper/9117-a-meta-analysis-of-overfitting-in-machine-learning) (2019). Cawley and Talbot, [On over-fitting in model selection](https://jmlr.org/papers/v11/cawley10a.html) (2010). Smith and Winkler, [The optimizer's curse](https://doi.org/10.1287/mnsc.1050.0451) (2006). Eggensperger, Lindauer and Hutter, [Pitfalls and best practices in algorithm configuration](https://arxiv.org/abs/1705.06058) (2019). López-Ibáñez et al., [The irace package](https://doi.org/10.1016/j.orp.2016.09.002) (2016). Hooker, [Testing heuristics: we have it all wrong](https://doi.org/10.1007/BF02430364) (1995).

## Cost and recovery

A new campaign uses lock format 4. `verify` regenerates both instances and strata. `audit` reads the sealed labels and recomputes results without executing campaign code. It also checks format 1, 2 and 3 evidence using the original record shapes and promotion rules, including the relative timing gate used in format 3. Keep the original checkout and environment for any ongoing campaign. Only strict verification in the matching environment allows a resume or build. The portfolio format is unchanged.

Before a timing- or memory-changing upload, run `python framework/candidates.py upload-readiness CAMPAIGN --discovery DIR`. The command succeeds when the challenger won, its measured peak stayed at or below the reference peak, the discovery campaign verifies a passing calibrated holdout for the same problem, checker, objective and exact solver pair, and the campaign recorded at least 300 failure-free full-limit finalist runs from blind, repeat and soak. Plan enough soak runs to reach that total and include difficult blind cases and fresh process starts. An offline decision or built archive can be produced with fewer runs. Verify the tested budget classes, cold starts and target conditions before using the run count as upload evidence.

For six challengers the default synthetic workload is 56 short solves, 36 full selection solves, 48 blind solves and 16 repetitions. With four CPU pairs and a 60-second task, the nominal synthetic budget is about 27 minutes and 20 seconds. Public checks, checker time, memory pressure, process setup and early solver exits affect wall time. For five-minute tasks the same design takes about 127 minutes plus overhead. Reduce the number of challengers or use a smaller development pilot if necessary. Reserve untouched evidence for the final decision.

Rows in `trials/` bind the solver, instance and lock hashes to checker verdicts, CPU pairs, wall times, bounded diagnostics and objectives. `verify` regenerates the cases and recomputes stage decisions without running a solver. On a second machine, use `python -B framework/candidates.py audit RUN` to check saved files, pairings, verdicts and decisions without launching any generator, solver or checker. This read-only audit skips the runtime comparison. It cannot authorize a build. A full timing replay uses a new output directory and the same seed with the original source paths. Timing-sensitive objectives may differ. Hashes detect accidental changes and are not signatures. Retain the exact framework version for replay.
