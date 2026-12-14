# Project status

14 December 2026

The repository contains the offline exchange runner, synthetic failure tests and a reproducible comparison on 30 original crew-cover instances. Each backend matched the independent optimum in 120 measured solves, in the original run and again in an independent rerun on a second machine. The comparison uses one thread per solve. See README.md for commands and individual results.

## Changes since source snapshot 03

The first pull request imported snapshot 03 unchanged and then fixed defects found in review. Each was reproduced on the snapshot and now has a test.

- A task without instances no longer passes the test gate.
- `revise` no longer fails after the same solver is recorded twice. History is keyed by request id.
- A failed test no longer overwrites the results of the last passing run.
- A timeout stops the solver's workers as well as the solver.
- Solvers and checkers no longer inherit the operator's environment.
- `verify` no longer fails on hosts whose Python uses zlib-ng. A new `manifest` command writes the file that `verify` reads.
- `record` takes the model label as an argument. Task files cannot point outside their folder. Failures show the solver's error output.

Request ids for unchanged inputs are the same as under snapshot 03. A response recorded under snapshot 03 still verifies. A history folder written by snapshot 03 is named after the solver hash, not the request id.

## Known limits

- The runner is not a sandbox. See the limits in README.md.
- Process cleanup and the `stray_processes` count need Linux.
- The objective check is exact equality. A checker that sums floating-point terms in a different order than the solver will be rejected.
- The comparison covers one problem class at three small sizes. It makes no claim about other classes or larger models.

## Next

For the next comparison, vary rotation length and density. Use a second CPU, keep all timeouts in the results and report time to first feasibility where the solver exposes it. Record the base commit, commands and outcomes. Run both tests before modifying the workflow. Keep competition materials, credentials and active submission archives outside public Git.
