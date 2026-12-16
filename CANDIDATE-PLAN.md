# FrontierOR candidate evaluation and selection plan

15 December 2026 · frontieror-craft · starting revision 2dc468681161a0a0899597d3bb117f3bf04901de

## Decision and scope

Keep the last portal-tested portfolio as the reference. A newer, unsubmitted revision is an offline challenger only. Test distinct hypotheses on deliveries before changing the reference. Retain the other solvers byte for byte. A campaign can legitimately end without an upgrade. Never contact the dashboard. Keep solver code, statements, instances, checkers, logs and round archives out of the public patch. Include original examples and generators only.

Build a separate local command alongside auto.py and round.py. Use their task inventory, solver contract and independent checker. The campaign takes frozen offline responses or replayed solver files. Algorithm generation still goes through the recorded model workflow. Multiple trials must not overwrite an approved exchange. No package release or hosted model required.

## M1 · Specify and freeze the experiment

- Accept a base portfolio ZIP, inputs root, problem slug, named candidate sources, deterministic generator, fresh campaign seed, worker and memory budgets, threshold and optional protected slow starter. Require complete, safe, distinct solver files and an independent checker. Read objective direction and full limits from task.json.
- Copy exact artifacts into a new private directory. Hash solver bytes, checker, public inventory, package environment, configuration, generator and evaluation code. Commit all thresholds and seeds before inspecting results. Make repeated invocations resume only identical work. Never let a failed run disappear from the denominator.
- Test a changed solver, duplicate bytes, overlapping fixtures, invalid limits, stale results and missing checker. Preserve previous commands.

## M2 · Generate representative cases

Use original data from an offline Python generator. A deterministic public interface should also support completely new problem families. For deliveries, cross 100, 150 and 200 customers with uniform or clustered locations and moderate or tight capacity. Vary pickup and delivery independently, shuffle records, build rounded Euclidean matrices, preserve a feasible single-customer route. Balance the 12 cells in selection and give each two independent seeds in validation. Screening uses a balanced subset. Add an original small example with a known optimum.

Derive independent random streams per stage and index. Hash canonical JSON across inputs to reject duplicates. Only materialize validation inputs once the finalist is locked. Draw repeats from a predetermined subset of validation cases. No tuning on opened validation data. New campaigns require fresh seed material. Reproduction with a prior seed is a replay, never fresh evidence.

## M3 · Run checked jobs on eight logical CPUs

Use at most four isolated pairs selected from the actual Linux affinity mask. Reserve memory before scheduling based on current availability and an explicit per-job estimate. Reduce concurrency when the host is busy. Pin child processes and limit native thread pools. Use isolated directories, timeouts and process cleanup. Keep a checker verdict, objective, time, resource diagnostics and input/source identity for every trial. Treat non-finite objectives, modified inputs, missing outputs, deadline failures and checker disagreement as failures. Validate with crashing, late, invalid and successful solvers. This is trusted local execution, not a security boundary.

## M4 · Race several candidates

| Stage | Entrants including reference | Cases | Budget for 60 s class | Purpose |
|---|---:|---:|---:|---|
| Public checks | All contenders | All published | Task limits | Reject invalid programs |
| Screen | Up to seven in the initial experiment | 8 | 10 s | Advance two challengers |
| Select | Up to three | 12 | 60 s | Freeze one challenger |
| Blind validation | Two | 24 | 60 s | Estimate improvement once |
| Repetition | Two | 8 reused | 60 s | Check timing stability |
| Portfolio | Selected full archive | All public | Task limits | Verify extracted final bytes |

Pair each comparison by identical input, budget and hardware class. Shuffle order deterministically, reverse or reshuffle repeats. Keep the reference in every stage. Rank eligible challengers by paired gains, with deterministic tie handling. Protect one prespecified expensive method if necessary. Fail closed on missing evidence. For 10 s and 300 s classes use the actual full limit for selection, validation and repeats. With six challengers at four concurrent jobs, expect about 27 minutes of solver time for the synthetic stages at 60 s, plus public checks, generation, replay, and scheduling overhead. This estimate assumes all four pairs are available.

## M5 · Decide without fitting the holdout

Measure signed percentage change toward the objective using the absolute baseline as denominator. Handle zero explicitly. Give each generated instance equal weight. Report individual deltas, victories, draws, defeats, mean, median, worst loss, mean after removing the largest gain, and a deterministic paired bootstrap interval for the mean. Never count repeats as independent evidence. Report failure causes separately.

Default promotion requires all mandatory checks, at least 0.3 percent mean savings, nonnegative median, positive mean after removing the strongest case and repeatability. Report uncertainty even with a positive point estimate. Use a conservative interval test for the first campaign. Failures of the reference block comparison. A noisy or unsuccessful challenge leaves the reference unchanged. Synthetic gains do not predict a private score. The 24-case holdout is an economical sample, without a power guarantee.

## M6 · Assemble, replay and deliver

Build a deterministic local portfolio containing only one solve.py per original slug. Preserve all untouched solver bytes, allow multiple independently qualified replacements against the same base, and check the complete extracted portfolio. Keep promotion evidence separate from the competition ZIP. Recompute decisions offline from saved evidence, reject tampering and support resumption after interruption. Include runnable documentation, command-line examples, tests and CI. Verify the exported patch on a clean checkout and record exact test outcomes and limitations.

## M7 · First application and later rounds

Compare the reference, the unsubmitted revision and independently recorded strategy variants. Keep the published dependency pins. Freeze changes before validation. Record every rejection and the cost of the experiment. Do not upload a test archive. If the result is negative, use only development results to propose a different approach and reserve a fresh holdout. In qualification, prioritize feasibility across all problems, then run campaigns on the highest-value weaknesses and consolidate accepted changes in one local portfolio per day. Increase sample sizes after access to the larger machines arrives.


Compare process exit to the calibrated per-instance hard deadline and the supervised search stop to its soft target. A later safe finish can win on higher checked quality. An upload that changes timing or memory requires at least 300 failure-free full-limit finalist runs with difficult cases and cold starts. Use the `upload-readiness` command to verify the count in blind, repeat and soak. The offline comparison and archive build can proceed with fewer runs.
