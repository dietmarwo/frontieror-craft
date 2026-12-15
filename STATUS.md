# Project status

14 December 2026

The repository contains five parts.

- **[Automatic workflow](AUTOMATION.md)** (`framework/auto.py`) classifies problem structure, ranks compatible strategies, compares checked solver alternatives and creates a frozen offline round.
- **Exchange runner** (`framework/flow.py`): hashed requests and responses, a test gate and a reproducible archive.
- **Supervisor** (`framework/supervisor.py`, `assemble.py`): a standalone `solve.py` that keeps the best checked answer and exits before its limit.
- **Round workflow and rehearsal** (`framework/round.py`, `rehearse.py`, `sample.py`): replayable rounds, preflight, and a scored rehearsal on a public benchmark sample.
- **Crew comparison** (`examples/`): 30 original crew-cover instances. Each backend matched the independent optimum in 120 measured solves, in the original run and in a rerun on a second machine.

See README.md for commands and results.

## Automatic workflow qualification

A generated 15-task synthetic batch covered three explicit formats. All 50 full replay checks matched the small-instance enumeration. A separate crew task used a model-generated floor and improvement through the offline exchange. The three selected costs matched the independent optimum. These examples exercise the pipeline on original inputs. Official benchmark performance and remote execution remain unverified.

## Changes in the second pull request

It added the supervisor, the round workflow and the rehearsal tools from one patch, then fixed defects found in review. Each was reproduced on the patch and now has a test.

- An improvement published within a second of the previous one was held in memory. If the solver never published again and was stopped at the deadline, the improvement was lost. Accepted improvements are now written at once.
- A checker without `main()`, or one ending in `sys.exit(0)`, made every answer count as rejected, so the run ended without a result. The checker now runs as a script.
- Memory was the sum of resident sizes. A 1.0 GB solver with one forked worker measured 2.0 GB and was stopped. Shared memory now counts once where the kernel reports proportional sizes.
- The parent scanned the process table 66 times a second and used about a quarter of one CPU. It now uses about 3%.
- A supervisor error, a child slow to die or a cleanup error after a published answer could end the run with a failure. They no longer can.
- `freeze` labelled responses without a recorded model with one fixed model name. The default is now `unspecified`.
- Candidate ranking and rehearsal scoring disagreed when a reference was zero or signs differed. They share one function now.

A workspace frozen with the patch's framework does not verify against this one, because the lock records the framework hashes. Freeze it again.

## Not yet verified

- The model client, the starter intake and the submission path have run against fake clients and fixtures only.
- The supervisor has not run in the competition sandbox. Whether that sandbox reports proportional memory sizes is unknown. Without them the memory guard falls back to resident sizes.
- No rehearsal pass has been run.

## Known limits

- The runner and the supervisor are not sandboxes. See the limits in README.md.
- Process cleanup, memory accounting and the `stray_processes` count need Linux.
- The objective check is exact equality. A checker that sums floating-point terms in a different order than the solver will be rejected.
- Time-dependent solvers give different answers on a loaded host. A rehearsal measures quality only if each run has its own CPUs.
- The comparison covers one problem class at three small sizes. It makes no claim about other classes or larger models.

## Next

- Pin each rehearsal run to its own two CPUs and cap its memory, so that parallel runs do not disturb each other.
- Run the intake and the read-only client calls against a real starter workspace.
- For the next crew comparison, vary rotation length and density, keep all timeouts in the results and report time to first feasibility where the solver exposes it.

Run all tests before modifying the workflow. Keep competition materials, credentials and active submission archives outside public Git.
