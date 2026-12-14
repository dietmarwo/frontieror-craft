# frontieror-craft

Can a small Rust integer solver find the cheapest set of crew rotations? In this example, [LP-IP-craft](https://github.com/dietmarwo/LP-IP-craft) and [HiGHS](https://github.com/ERGO-Code/HiGHS) both reached the independently verified minimum on every run. LP-IP-craft had the lower median solve time on all 30 small generated models.

## Reproduce the comparison

Use Python 3.12 on Linux x86-64. Run from the repository root.

```sh
python -m venv .venv
.venv/bin/python -m pip install -r examples/requirements.txt
.venv/bin/python examples/crew_compare.py
```

Each rotation covers three flight legs. Select rotations so that every leg is covered exactly once, at minimum total cost. The [generator](examples/crew_compare.py) shuffles one feasible partition together with random alternatives. Both solvers receive the same sparse binary model. A separate enumeration checks the optimum. A validator checks the unrounded binary values within tolerance, coverage and cost. An invalid answer or a missed optimum makes the run fail.

| Legs | Rotations | Models | LP-IP-craft (ms) | HiGHS (ms) |
|---:|---:|---:|---:|---:|
| 12 | 48 | 10 | 0.699 | 5.616 |
| 18 | 72 | 10 | 1.219 | 8.420 |
| 24 | 96 | 10 | 2.599 | 52.582 |

Each cell shows the median across ten per-model medians, in milliseconds. The generator uses seeds 4100 through 4109 for each size. We ran four solves per backend per model. Both solvers matched the exact minimum in all 240 timed solves combined.

[Raw timings and solver statuses](examples/crew-results.json) cover four trials per solver and model, alternating order after a warmup on a separate instance. Both used one thread, a five-second limit and a zero relative gap target. Timings include the Python solve call and solution retrieval. They exclude imports, model setup, enumeration and validation. Time to first feasibility was not measured.

The run used LP-IP-craft 0.35.0 with its native Rust backend and highspy 1.15.1 on a shared Linux x86-64 host reporting AMD EPYC 9V74. Millisecond timings depend on host load and interface overhead. These small generated models give no estimate of comparative speed on larger scheduling problems. No contest data, generated competition solutions or portal access are needed.

## Exchange workflow

A small, file-based workflow for generating, checking and packaging optimization solvers across model sessions. Run the self-contained demonstration with Python 3.12 on Linux.

```sh
python tests/smoke.py
```

The test creates two original profit-selection tasks that share a filename. It verifies the expected objectives of 12 and 15, rejects a stale response, modified inputs, modified code, missing files, crashes, a timeout and a false objective, and checks that restoring approved responses reproduces the exact ZIP. No competition files or credentials are required.

## Exchange

The operator transfers files between a model and the runner. There is no model API client. Use a separate disposable work directory for real tasks. Review generated code and run only trusted files in an isolated execution environment. The runner uses subprocesses and wall-clock timeouts. It does not enforce network, memory or CPU isolation.

1. Create an inputs subdirectory per Python-identifier slug. Put task.json there with slug, instances (a list of filenames), checker (a filename), seconds, and any additional prompt fields. See tests/smoke.py for an example. Keep all inputs local.
2. Run `python framework/flow.py prepare SLUG`. Give the model its exchange request and task inputs. Have it write a complete solve.py in the corresponding exchange folder.
3. Run `python framework/flow.py record SLUG REQUEST_ID` with the identifier from that generation request. This records hashes for replay. It cannot authenticate model authorship.
4. Run `python framework/flow.py test`. This builds a deterministic ZIP, extracts it and invokes each solver and checker. Use only a successful run. The last passing candidate.zip is kept if a later test fails. The pack subcommand alone has no test gate.
5. To request another generation, use `python framework/flow.py revise SLUG "feedback"`. A fourth argument after the feedback can describe a revised runtime and its dependencies. Keep a checkpoint first. The previous exchange moves to history. Repeat steps 3 and 4 using the new identifier.
