# Qualification operation

Use a fresh workspace for each framework, image, package set, task inventory and timing decision. Bind a clean Linux wheel report with the exact image packages before planning. See [the automatic workflow](AUTOMATION.md) for the chat and build commands.

## Choose the right roster

Use the `qualification.py prepare` stage selector with an independently verified roster. December `testing` takes exactly eight slugs. January `qualification` takes exactly ten. Neither mode accepts missing organizer checkers or local rehearsal adapters. The independent rehearsal batch remains separate. The Testing probe renderer is separate from automatic assembly. A configuration containing probe plans is rejected by the automatic workflow.

## Inspect the published checker

Check the per-task `checker_intake` results at preparation and `checker_runtime` after the first floor. Only an independently confirmed omission on a qualification task can produce a floor-only recommendation. The operator must explicitly opt in using a fresh workspace. See [Stage 1 checker decisions](STAGE1-CHECKER.md) for statuses, diagnostic costs and the exact objective rule.

## First checked result

For a ten-second input at or above 380,000,000 on-disk bytes, both request paths ask for a separately qualified streaming or sample-based floor. The automatic planner exposes the largest qualifying byte count in `large_short_input_bytes` and defers local emitters for these tasks. The threshold flags a risk. Smaller inputs can still time out, and larger hidden cases may exist.

The normal function interface loads the whole JSON before calling the constructor. Processing a bounded sample of a decoded object cannot recover time already spent reading and decoding it. When that cost exhausts the initial budget, keep the normal path ineligible for promotion and measure a dedicated streaming implementation. Check every original constraint and the full original objective, including unsampled decisions. Check witness size before attempting large allocations. The local solution cap is 16,000,000 bytes. Keep the original checker and its assets.

For each affected file measure 20 cold trials on two CPUs with competing load. Require every checked publication by 5 seconds, exit by 8.25 seconds and peak memory below 3.4 GB. Log actual startup, read, decode, construction, validation, publication, child exit and group peak. An offline validation of repeated identical output does not establish inline checker latency.

## Optional shorter ten-second limits

The existing policy remains the default. Before preparing a new deployment, add `"timing_profile": "conservative_10s"` to the affected task JSON only after deciding to activate the fallback. The task is hash-bound. Rebuild the workspace, requests, trials and lock, then rerun preflight. For direct assembly use `assemble.py --timing-profile conservative_10s` with the usual positional arguments.

| Limit in seconds | Initial search cutoff | Soft target | Hard target |
|---|---:|---:|---:|
| 10 default | 6.60 | 6.75 | 8.25 |
| 10 conservative | 5.60 | 5.75 | 7.25 |
| 60 either | 51.35 | 51.75 | 55.75 |
| 300 either | 284.00 | 284.75 | 292.75 |

Measured publication overhead can move the search cutoff earlier. Keep a checked incumbent outside optional helpers. Budget for setup, validation and worker shutdown. Use one active search and one native thread. At 10 seconds omit the second process. Explicit OR-Tools (or PyJobShop, which loads CP-SAT on import) and HiGHS Python imports in one generated module fail source review, even in fallback branches. The syntax check does not resolve arbitrary runtime imports, transitive dependencies or package internals. Check the actual environment in isolated processes. Current candidate requests state the import rule, so that a reply does not lose an attempt to it.

## Checker and upload controls

Use the [explicit Stage 1 floor-only procedure](STAGE1-CHECKER.md) only for a published checker which omits the computed objective field. Never infer a qualifying score from a feasibility-only result.

From 28 December 2026 at 00:00 EST, the recommendation gate rejects probe-marked candidate solvers unless the plan explicitly declares `"stage": "testing"`. This also applies to verification of an old plan. From the same instant `recommend.py --output` refuses a testing plan, so it can only verify an existing receipt. Retain the old checkout and exact receipt for historical replay. Never add a Testing declaration to a qualification plan.

Before enabling the optional `round.py submit --confirmed-portal-schema PATH` check, observe an authenticated January response and compare it with the portal's calendar round and stage. Save a private JSON mapping with `stage_path` and `round_path` arrays of object keys, the exact scalar `stage_value` and a `round_type` of `integer` or `decimal-string`. Never store headers or credentials. The switch checks stage and round both before approval and immediately before transmission. Without the confirmed mapping the existing equality checks remain. Verify the actual stage, roster, quota and archive on the phone. A timeout or ambiguous acknowledgement requires checking history and the counter before any new attempt.
