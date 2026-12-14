# frontieror-craft

Can a small Rust integer solver find the cheapest set of crew rotations? In this example, [LP-IP-craft](https://github.com/dietmarwo/LP-IP-craft) and [HiGHS](https://github.com/ERGO-Code/HiGHS) both reached the independently verified minimum on every run. LP-IP-craft had the lower median solve time on all 30 small generated models.

The repository also holds the small [exchange workflow](#exchange-workflow) used to generate, check and package solvers across model sessions.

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

A small, file-based workflow for generating, checking and packaging optimization solvers across model sessions. The operator transfers files between a model and the runner. There is no model API client. Each request and response is hashed, so the solver in the archive is the one that was recorded and tested.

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

## Tests

```sh
python -B tests/smoke.py
python -B tests/check_results.py
```

The second test needs no solver. It regenerates the 30 crew models, recomputes each optimum by enumeration and confirms that every published solve reached it. It recomputes both tables above from the raw timings. It also fails if the repository tracks an archive, a credential file or a local exchange folder. Both tests and the comparison run on every pull request.

## License

[MIT](LICENSE)
