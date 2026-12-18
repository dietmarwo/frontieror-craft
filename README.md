# frontieror-craft

Can a small Rust integer solver find the cheapest set of crew rotations? In this example, [LP-IP-craft](https://github.com/dietmarwo/LP-IP-craft) and [HiGHS](https://github.com/ERGO-Code/HiGHS) both reached the independently verified minimum on every run. LP-IP-craft had the lower median solve time on all 30 small generated models.

The [automatic workflow](AUTOMATION.md) classifies new optimization tasks, ranks solver strategies, generates or requests code, and selects a checked solver for offline replay. The original [exchange workflow](#exchange-workflow) remains available for individual responses.

[Compare multiple solver candidates](CANDIDATES.md) on two-CPU workers. Screen improvements, freeze a finalist, run paired blind checks and rebuild a complete portfolio locally. The [incremental plan](CANDIDATE-PLAN.md) describes the experiment design.

## Try a complete offline round

On Linux with Python 3.12, run the following from this checkout. The demonstration uses three original problems and needs no credentials or extra packages.

```sh
work=$(mktemp -d)
python -B examples/auto_demo.py "$work"
python -B framework/auto.py --root "$work" plan
python -B framework/auto.py --root "$work" run
python -B framework/auto.py --root "$work" build "$work/bundle"
python -B framework/auto.py --root "$work/bundle" verify
```

A passing run writes `bundle/replay/candidate.zip`. For unfamiliar schemas the default workflow produces a chat request and waits for a recorded reply. [Generation modes and limits](AUTOMATION.md) explains the offline and optional hosted paths.

## Reproduce the comparison

Use Python 3.12 on Linux x86-64. Run from the repository root.

```sh
python -m venv .venv
.venv/bin/python -m pip install -r examples/requirements.txt
.venv/bin/python examples/crew_compare.py > /tmp/crew-results.json
```

The script writes the raw results to standard output and a summary table to standard error. It exits with status 1 if any solve misses the optimum.

Each rotation covers three flight legs. Select rotations so that every leg is covered exactly once, at minimum total cost. The [generator](examples/crew_compare.py) shuffles one feasible partition together with random alternatives. Both solvers receive the same sparse binary model. A separate enumeration checks the optimum. A validator checks the unrounded binary values within tolerance, coverage and cost. An invalid answer or a missed optimum makes the run fail.

| Legs | Rotations | Models | LP-IP-craft (ms) | HiGHS (ms) |
|---:|---:|---:|---:|---:|
| 12 | 48 | 10 | 0.699 | 5.616 |
| 18 | 72 | 10 | 1.219 | 8.420 |
| 24 | 96 | 10 | 2.599 | 52.582 |

Each cell shows the median across ten per-model medians, in milliseconds. The generator uses seeds 4100 through 4109 for each size. We ran four solves per backend per model. Both solvers matched the exact minimum in all 240 timed solves combined.

[Raw timings and solver statuses](examples/crew-results.json) cover four trials per solver and model, alternating order after a warmup on a separate instance. Both used one thread, a five-second limit and a zero relative gap target. Timings include the Python solve call and solution retrieval. They exclude imports, model setup, enumeration and validation. For HiGHS the excluded setup includes loading the model into the solver. For LP-IP-craft the timed call includes handing the prepared model to Rust. Time to first feasibility was not measured.

This run used Python 3.12.16, LP-IP-craft 0.35.0 with its native Rust backend and highspy 1.15.1 on a shared Linux x86-64 host reporting AMD EPYC 9V74.

### Independent rerun

A second run on a different machine, with the same package versions and the script in this repository, again matched the minimum in all 240 solves. LP-IP-craft again had the lower median on all 30 models.

| Legs | Rotations | Models | LP-IP-craft (ms) | HiGHS (ms) |
|---:|---:|---:|---:|---:|
| 12 | 48 | 10 | 0.807 | 5.744 |
| 18 | 72 | 10 | 1.677 | 8.777 |
| 24 | 96 | 10 | 2.567 | 47.889 |

[Raw timings of the rerun](examples/crew-results-rerun.json) record their own environment: Python 3.12.13 on a cloud Linux x86-64 host with two usable CPUs reporting Intel Xeon at 2.30 GHz, on 14 December 2026. It is one unrepeated run.

Millisecond timings depend on host load and interface overhead. These small generated models give no estimate of comparative speed on larger scheduling problems. No contest data, generated competition solutions or portal access are needed.

## Exchange workflow

A small, file-based workflow for generating, checking and packaging optimization solvers across model sessions. The operator transfers files between a model and the runner. This manual exchange path uses no model API. The round workflow also offers an optional hosted client. Each request and response is hashed, so the solver in the archive is the one that was recorded and tested.

Run the self-contained demonstration with Python 3.12 on Linux. It needs no packages.

```sh
python tests/smoke.py
```

The test creates original profit-selection tasks. It verifies the expected objectives of 12 and 15. It rejects a stale response, modified inputs, modified code, missing files, malformed tasks, crashes, a timeout, a missing output and a false objective. It checks that a failed run leaves the last passing results and archive untouched, that workers do not outlive a test, that solvers cannot read the operator's environment, and that restoring approved responses reproduces the exact ZIP. No competition files or credentials are required.

### Steps

Use a separate disposable work directory for real tasks and pass it with `--root`. Without `--root` the runner works in the repository root, where `.gitignore` excludes its folders.

1. Create `inputs/SLUG/` for each task. The slug is a Python identifier. Put `task.json` there with `slug`, `instances` (a list of at least one filename), `checker` (a filename), `seconds`, and any additional prompt fields. Instances and the checker are plain filenames in the same folder. Keep all inputs local.
2. Run `python framework/flow.py --root WORK prepare SLUG`. Give the model `exchange/SLUG/request.json` and the task inputs. Have it write a complete `solve.py` into the same exchange folder.
3. Run `python framework/flow.py --root WORK record SLUG REQUEST_ID` with the identifier from that request. An optional third argument labels the model. This records hashes for replay. It cannot authenticate model authorship.
4. Run `python framework/flow.py --root WORK test`. This builds a deterministic `candidate.zip`, extracts it and invokes each solver and checker. Use only a successful run. If a test fails, the last passing `candidate.zip`, `results/` and `results/run.json` stay as they were. The `pack` subcommand alone has no test gate.
5. To request another generation, run `python framework/flow.py --root WORK revise SLUG "feedback"`. A third argument can describe a revised runtime and its dependencies. The previous exchange moves to `history/SLUG/REQUEST_ID`. Repeat steps 3 and 4 with the new identifier, which the command prints.
6. To freeze a checkpoint, run `manifest`. It writes `MANIFEST.json` with the hash of every file. Later, `verify` checks those hashes, checks that `candidate.zip` is the tested archive and rebuilds it from the recorded responses.

### Contracts

A solver runs as `python solve.py --problem SLUG --instance FILE --output FILE --time-limit SECONDS` from a read-only copy of its folder. It writes a JSON object with `objective_value` to the output file and exits with status 0 before the limit.

A checker runs as `python CHECKER --instance_path FILE --solution_path FILE --result_path FILE`. It writes a JSON object with `feasible` and `computed_objective_value`. A run passes only if `feasible` is `true` and the two objective values are equal.

### Limits

Review generated code and run only trusted files in an isolated execution environment. The runner is not a sandbox. It does not enforce network, memory, CPU or file isolation. It does the following.

- **Time.** Each solver gets a wall-clock limit of `seconds`. A checker gets 60 seconds.
- **Processes.** Each run has its own process group. The runner stops the group at the limit and again when the solver exits. `results/run.json` reports processes a solver left behind as `stray_processes`. This needs Linux.
- **Environment.** Solvers and checkers see only the variables listed as `PASS_ENV` in `framework/flow.py`, such as `PATH`, `HOME` and `PYTHONPATH`, and thread counts such as `OMP_NUM_THREADS`. Name further variables, separated by commas, in `FLOW_PASS_ENV`. Tokens in files remain readable.
- **Reproducible archive.** The ZIP has fixed metadata, so the same zlib build produces the same bytes. Python builds linked against zlib-ng compress to different bytes than builds with zlib. `results/run.json` therefore also records a digest of the entry names and uncompressed contents. `verify` accepts a rebuild that matches this digest and says when the bytes differ. Upload the recorded `candidate.zip`, not a rebuilt one.

## Supervised solvers

`framework/assemble.py` builds one standalone `solve.py` from a generated solver, a checker and `framework/supervisor.py`. The result has no other files and uses only the standard library around the solver.

```sh
python -B framework/assemble.py SOURCE CHECKER TARGET --sense minimize
```

Use `--sense maximize` where needed. Pass `-` for the checker when the solver supplies `validate(instance, answer)`.

A generated solver defines `floor(instance)` and `improve(instance, start, deadline, publish)`. It calls `publish(answer)` for its first feasible answer and for every improvement, and `prove(reason)` only with a certificate of global optimality. `validate` returns `feasible` and `computed_objective_value`. It is needed when no checker is available or the checker depends on other files.

The supervisor does the following.

- **Two processes.** The parent never runs solver code. The solver runs in a child with its own process group.
- **Checked answers only.** Each published answer goes through the checker, run as a script, or through `validate`. The objective is the recomputed one. An accepted improvement is written at once by atomic rename.
- **Deadlines.** Use all productive time to improve the checked solution. The supervisor gives the solver an absolute search cutoff, leaving time for validation, atomic publication and cleanup before the worker's soft target. The parent stops the process group at the hard deadline. Recovery preserves the answer, but preflight rejects a forced stop.

| Limit | Latest search cutoff | Worker soft target | Parent hard deadline |
|---:|---:|---:|---:|
| 10 s | 6.60 s | 6.75 s | 8.25 s |
| 60 s | 51.35 s | 51.75 s | 55.75 s |
| 300 s | 284.00 s | 284.75 s | 292.75 s |

All times start at supervisor startup. Budget for imports, the floor and setup on that same clock. The measured cost of checking the first answer can move the search cutoff earlier. See [using the time budget](AUTOMATION.md#using-the-time-budget).

- **Floor retry.** If the child ends without a checked answer, the parent runs the floor alone in the time that is left.
- **Memory.** The parent stops the child when its processes reach 3.4 GB. Where the kernel reports proportional sizes, memory shared between a solver and a worker it forked counts once.
- **Exit status.** 0 with a checked answer, 1 without one. A supervisor error or a slow cleanup after a published answer still ends with status 0.
- **Log.** The worker reports first and last publications, search cutoff, return time, unused seconds and stop reason in the `runtime` event. The parent records worker status. Local trial reports also measure the enclosing process through exit.

The supervisor needs Linux and `/proc`. It is not a sandbox. Local timings and memory figures depend on the host.

## Round workflow

`framework/round.py` keeps a round replayable. Requests, replies and selected solvers are hashed. A frozen workspace can be rebuilt and tested in an empty directory. Run it against a workspace outside this checkout. Inputs, model exchanges, generated solvers, results and credentials belong there.

| Command | Purpose |
|---|---|
| `round.py --root WORK intake STARTER_DATA` | Normalize the data of an initialized starter workspace. |
| `round.py --root WORK request SLUG STAGE REQUEST.json` | Prepare an analyst, floor or candidate request. `--prior FILE` adds earlier work or test feedback. |
| `round.py --root WORK record-chat REQUEST.json REPLY --model MODEL` | Record and hash a chat reply and test it. `--select` selects a passing solver reply. |
| `round.py --root WORK generate SLUG CONFIG.toml` | Run analyst, floor and one candidate through a model API, within spending caps. |
| `round.py --root WORK freeze --model MODEL` | Bind selected sources, inputs and the framework to the assembled solver hashes. |
| `round.py --root WORK replay EMPTY_DIR` | Rebuild and test a frozen workspace offline. A passing replay writes `candidate.zip`. |
| `round.py preflight REPLAY_DIR` | Check hashes and run every public case at its official limit and at 10 seconds. |
| `round.py submit REPLAY_DIR` | Submit through the installed starter client after a typed confirmation. |
| `round.py status REPLAY_DIR`, `round.py champion REPLAY_DIR ARCHIVE` | Read the run ledger. Assemble the best privately scored version of each problem. |

**Tested with mocks only.** The model client, the starter intake and the submission path have run against fake clients and fixtures. No real model request or submission has gone through them. The model client needs `OPENROUTER_API_KEY`. `submit` needs the starter client, a token and an interactive terminal.

## Rehearsal

`framework/sample.py PUBLIC_INDEX.json SAMPLE_DIR` fetches a bounded sample of 24 tasks from a pinned revision of the public FrontierOR benchmark: instances, checkers, schemas, descriptions and reference objectives. It uses `curl` over HTTPS. It leaves out the practice tasks, formulations and reference implementations.

`framework/rehearse.py REPLAY_DIR CATALOG.json REPORT.json` runs a frozen workspace on every instance at 10, 60 and 300 seconds and scores each accepted answer against its reference. The pass gate is 95% of runs accepted within 12 hours.

## Tests

```sh
python -B tests/smoke.py
python -B tests/check_results.py
python -B tests/supervisor09.py
python -B tests/memory09.py
python -B tests/round_replay.py
python -B tests/rehearse09.py
python -B tests/sample09.py
```

None of them needs a solver package, a network or a credential.

- `check_results.py` regenerates the 30 crew models, recomputes each optimum by enumeration and confirms that every published solve reached it. It recomputes both tables above from the raw timings. It also fails if the repository tracks an archive, a credential file or a local exchange folder.
- `supervisor09.py` and `memory09.py` run assembled solvers through faults: a hanging descendant, a crash after publication, memory pressure, an infeasible answer, an ignored deadline, a failed first attempt, a proof, an improvement followed by a hang, a forked worker, and checkers written as plain scripts or ending in `sys.exit`.
- `round_replay.py`, `rehearse09.py` and `sample09.py` use original synthetic tasks, fake model and submission clients and mocked downloads.

Pull requests also run the [pinned Craft integration tests](AUTOMATION.md#using-the-published-craft-packages) in a separate Python environment.

## License

[MIT](LICENSE)

### Offline delivery/pickup fragment analysis

Replay the analysis from newline-delimited JSON files with the standard library.

```sh
python examples/race_vrpddp_fragments.py persistence checkpoint-covers.jsonl
python examples/race_vrpddp_fragments.py decision matched-trials.jsonl
python -m unittest discover -s tests -p 'test_vrpddp_fragments.py'
```

- Persistence takes one record per case with `case` (an opaque string),
  `size` (the number of customers), and three lists of service routes
  called `early`, `middle` and `full`. Use depot-free service IDs from 1
  through twice the number of customers. The two IDs for one customer
  differ by `size`. The report includes pooled counts and equally
  weighted case-level retention rates for lengths two through four.
  Only cases with both recurring and new fragments contribute to a rate.
  The changed-route comparison excludes middle routes whose service
  membership set appears in the full cover.
- Decision takes rows with `case`, `arm` (`d`, `s`, `f`, `r`, `g`
  or `u`), `duration_ms` (500 or 2000), `baseline` and `cost`
  (integer objectives), `layout` (one of two strings), `valid` and
  `moved_recurring` (booleans). Supply all arms and durations for
  every case, with the same baseline and layout within each case.
  The default requires 32 cases. Use `--expected-cases` to replay
  synthetic fixtures. Set `valid` from independent solution checking.
  Set `moved_recurring` only for a verified improvement with membership
  changes across multiple routes and an originating proposal trace for
  a recurring block in a replacement route with a new service set.
  The report evaluates the timed gross screen with exact rational
  arithmetic, using input-level relative savings for paired differences.
  Check the JSON `advance` field for the decision. The command exits
  nonzero for malformed or incomplete input.

### Offline complete-exchange checks

Use `examples/race_vrpddp_exchanges.py` to independently replay the initial
transfer, ejections, service insertions and final within-route ordering
pass. Its `audit` function consumes a problem dictionary, depot-free
original routes and a native benchmark result. Pass `frozen_receiver=True`
for the fixed-receiver control. A branching claim must survive every
relabeling of the changed routes. Identical memberships are removed first.
The audit reconstructs the final cover from disjoint selected packages.

Run the paired decision check and its synthetic tests with

```sh
python examples/race_vrpddp_exchanges.py matched.jsonl --independent-checks checks.json
python -m unittest discover -s tests -p 'test_vrpddp_*.py'
```

Each JSONL row contains `case`, `layout` (C or U), `arm` (d, s, b, f, l or j),
`ms` (500 or 2000), integer `ref` and `cost`, and boolean `branched` for a
selected branching improvement. The external JSON object has boolean
fields `invariants`, `packing`, `memory`, `deadline` and
`frozen_receiver_replay`. Omitted checks block advancement. Keep actual
inputs, routing witnesses, trial results and solver logs outside the repository.
