# Qualification operation

Before improving a working solver, [calibrate the instance distribution](Distribution-calibration.md) and [verify a material failure](FrontierOR-discovery-plan.md#mandatory-failure-discovery). Keep broad diagnostics separate from evidence for a change.

Use a fresh workspace for each framework, image, package set, task inventory and timing decision. Bind a clean Linux wheel report with the exact image packages before planning. See [the automatic workflow](AUTOMATION.md) for the chat and build commands.

## Choose the right roster

Use the `qualification.py prepare` stage selector with an independently verified roster. December `testing` takes exactly eight slugs. January `qualification` takes exactly ten. Neither mode accepts missing organizer checkers or local rehearsal adapters. The independent rehearsal batch remains separate. The Testing probe renderer is separate from automatic assembly. A configuration containing probe plans is rejected by the automatic workflow.

## Inspect the published checker

Check the per-task `checker_intake` results at preparation and `checker_runtime` after the first floor. Only an independently confirmed omission on a qualification task can produce a floor-only recommendation. The operator must explicitly opt in using a fresh workspace. See [Stage 1 checker decisions](STAGE1-CHECKER.md) for statuses, diagnostic costs and the exact objective rule.

## First checked result

The floor trial allows a tenth of the official limit, at most 5 seconds, and more for a large input. An input of 100,000,000 bytes or more skips the extra 10-second trial. [The automatic workflow](AUTOMATION.md) gives the rule. The full trial at the official limit remains the gate for time. If every floor attempt misses only the early tests, a [slow floor](AUTOMATION.md#slow-floor) is kept with a warning.

For a ten-second input at or above 380,000,000 on-disk bytes, both request paths ask for a separately qualified streaming or sample-based floor. The automatic planner exposes the largest qualifying byte count in `large_short_input_bytes` and defers local emitters for these tasks. The threshold flags a risk. Smaller inputs can still time out, and larger hidden cases may exist.

The normal function interface loads the whole JSON before calling the constructor. Processing a bounded sample of a decoded object cannot recover time already spent reading and decoding it. When that cost exhausts the initial budget, keep the normal path ineligible for promotion and measure a dedicated streaming implementation. Check every original constraint and the full original objective, including unsampled decisions. Check witness size before attempting large allocations. The local solution cap is 16,000,000 bytes. Keep the original checker and its assets.

For each affected file measure 20 cold trials on two CPUs with competing load. Require every checked publication by 5 seconds, exit by 8.25 seconds and peak memory below 3.4 GB. Log actual startup, read, decode, construction, validation, publication, child exit and group peak. An offline validation of repeated identical output does not establish inline checker latency.

## When a problem is not ready

A problem which is missing from the archive scores zero, so a checked floor is always the better choice. Work in this order. Set `work` to the prepared workspace and `bundle` to a new directory outside its `inputs` and `automation` folders.

Stop improving and keep what passes. First run `run --accept-early-stop`: it selects every candidate that already passed and waits only for a [second request after an early end of its search](AUTOMATION.md#early-end-of-the-search). Then `--floor-only` selects the passing floor of every task which has no selection yet. Existing selections stay. If a candidate is selected and its stress audit is not ready, move `automation/SLUG/selected.json` out of the workspace first: the same command then selects the floor. `run` never replaces a selection, so prepare a second workspace from the same inputs, configuration and round number for further improvement. Its first requests have the same IDs, and the recorded floor replies can be used again.

```sh
python -B framework/auto.py --root "$work" run --accept-early-stop
python -B framework/auto.py --root "$work" run --floor-only
```

If a task still has no checked floor, build without it. Repeat the option per task. Without it, `build` refuses and names the task. A task with a checked floor cannot be left out this way.

```sh
python -B framework/auto.py --root "$work" build "$bundle" --allow-missing SLUG
python -B framework/qualification.py handoff "$bundle" > handoff.json
```

Recommend the archive. For floors without stress evidence, first print the identities, then write `plan.json` with `"floor": true` for those problems and a `floors` block naming this bundle, as described under [Recommend an archive](AUTOMATION.md#recommend-an-archive).

```sh
python -B framework/recommend.py "$bundle/replay/candidate.zip" --inputs-root "$work/inputs"
python -B framework/recommend.py "$bundle/replay/candidate.zip" plan.json --output recommendation.json
python -B framework/recommend.py "$bundle/replay/candidate.zip" plan.json --verify recommendation.json
```

An archive with left-out tasks goes through the portal dashboard, which asks to confirm the missing folders. `round.py submit` refuses it. After the upload, record the portal rows.

```sh
python -B framework/qualification.py receipt "$bundle" entry.json installed.txt receipt.json
```

A later upload can add the task: once it has a selection, build a fresh bundle without the option. If its attempts are used up, move `automation/SLUG` out of the workspace and run again. The task then starts from its first request.

## Optional shorter ten-second limits

The existing policy remains the default. Before preparing a new deployment, add `"timing_profile": "conservative_10s"` to the affected task JSON only after deciding to activate the fallback. The task is hash-bound. Rebuild the workspace, requests, trials and lock, then rerun preflight. For direct assembly use `assemble.py --timing-profile conservative_10s` with the usual positional arguments.

| Limit in seconds | Initial search cutoff | Soft target | Hard target |
|---|---:|---:|---:|
| 10 default | 6.60 | 6.75 | 8.25 |
| 10 conservative | 5.60 | 5.75 | 7.25 |
| 60 either | 51.35 | 51.75 | 55.75 |
| 300 either | 284.00 | 284.75 | 292.75 |

Measured publication overhead can move the search cutoff earlier. Keep a checked incumbent outside optional helpers. Budget for setup, validation and worker shutdown. The HiGHS time limit does not bound presolve, also through SciPy. Improvement requests of the automatic workflow which permit `highspy` or `scipy` say so and ask to switch presolve off for large integer models, or to solve them in a child started with `subprocess` which can be killed. Use one active search and one native thread. At 10 seconds omit the second process. Explicit OR-Tools (or PyJobShop, which loads CP-SAT on import) and HiGHS Python imports in one generated module fail source review, even in fallback branches. The syntax check does not resolve arbitrary runtime imports, transitive dependencies or package internals. Check the actual environment in isolated processes. Current candidate requests state the import rule, so that a reply does not lose an attempt to it.

## Checker and upload controls

Use the [explicit Stage 1 floor-only procedure](STAGE1-CHECKER.md) only for a published checker which omits the computed objective field. Never infer a qualifying score from a feasibility-only result.

From 28 December 2026 at 00:00 EST, the recommendation gate rejects probe-marked candidate solvers unless the plan explicitly declares `"stage": "testing"`. This also applies to verification of an old plan. From the same instant `recommend.py --output` refuses a testing plan, so it can only verify an existing receipt. Retain the old checkout and exact receipt for historical replay. Never add a Testing declaration to a qualification plan.

Before enabling the optional `round.py submit --confirmed-portal-schema PATH` check, observe an authenticated January response and compare it with the portal's calendar round and stage. Save a private JSON mapping with `stage_path` and `round_path` arrays of object keys, the exact scalar `stage_value` and a `round_type` of `integer` or `decimal-string`. Never store headers or credentials. The switch checks stage and round both before approval and immediately before transmission. Without the confirmed mapping the existing equality checks remain. Verify the actual stage, roster, quota and archive on the phone. A timeout or ambiguous acknowledgement requires checking history and the counter before any new attempt.

## Method slate and second family

The workflow builds one floor and one candidate per problem, and the first candidate that beats the floor ends the stage. Close comparisons of the two are [repeated](AUTOMATION.md#sources-and-tests). Nothing in that path makes the model compare structurally different method families. `framework/method_slate.py` adds an offline, hash-bound method slate request per problem and turns the recorded slate into named hypotheses for `race_requests.py`, so that a second, structurally different candidate can race the incumbent.

The slate advises which method families to pursue. Alternate draft requests require a separate positive discovery screen for the accepted incumbent. The deployment profile hashes every framework module, so a deployment profile recorded before this module existed must be regenerated.

```bash
python -B framework/method_slate.py --root WORK draft SLUG OUT_DIR --package NAME[==VERSION] ...
python -B framework/method_slate.py --root WORK record OUT_DIR REQUEST_ID REPLY --model MODEL
python -B framework/method_slate.py ideas OUT_DIR IDEAS.json [--incumbent FAMILY] [--limit N]
python -B framework/method_slate.py status OUT_DIR
```

`draft` writes `request.json`, `chat.json` and `manifest.json`. The user message carries the task statement and schemas exactly as the candidate request exposes them, the time limits, the declared packages, the fixed family checklist and the reply schema. It carries no instance, checker or case ID. The model must assess every family (`full_model`, `lp_rounding`, `cp_sat`, `decomposition`, `reduction`, `construct_search`, `paper_method`) at the largest allowed size on 2 vCPUs with one busy process, use only declared packages, never import OR-Tools and HiGHS in one process, and return no code. A family's `packages` lists only what its main process imports; a backend run in a child subprocess is named in `plan`.

`record` binds the unchanged reply file to the request id, the inputs and the framework, validates it and stores `reply.raw` and `slate.json`. Recording identical bytes again is a no-op. Different bytes or another model label are refused. The reply is exactly one JSON object:

```
{
  "families": {"<family id>": {"fits": "yes" | "no" | "unclear",
                               "reason": "<non-empty, at most 600 chars>",
                               "plan": "<at most 1200 chars; non-empty unless fits is no>",
                               "packages": ["<declared package imported by the main process>", ...]}, ... every family id ...},
  "bound": {"available": true | false, "method": "<at most 600 chars; non-empty if available>",
            "cheap": true | false (false unless available)},
  "primary": "<family id>",
  "second": "<family id>" | null,
  "second_reason": "<non-empty, at most 600 chars>"
}
```

Validation rejects missing or extra keys, duplicate keys, NaN, excessive nesting, a cheap bound that is not available, a primary or second with `fits` `no`, a second equal to the primary, a second from the primary's group while a family of another group fits, a null second while another family fits, undeclared packages and OR-Tools (or PyJobShop) listed with HiGHS in one family.

`ideas` writes a mapping of names (`slate_<family>`) to hypotheses for `race_requests.py draft`. It skips the incumbent family (default: the slate's primary) and families with `fits` `no`, takes the slate's second first, then other groups, then the rest, up to `--limit`. Each hypothesis keeps the incumbent's checked floor as fallback and starting solution, avoids the incumbent's main mechanism, publishes early, uses one busy process and forbids OR-Tools with HiGHS in one process. `ideas-ledger.json` records which families were issued. `status` reports slug, primary, second, fitting families, the bound and the ledger, and always exits 0.

Draft and record the slate before the first candidate of a problem. From the second day of a round, run `python -B framework/discovery.py screen config.json SCREEN` to verify headroom against the incumbent assembled from its accepted source. Follow the [assembly and screening steps](CANDIDATES.md#request-different-strategies-with-offline-chat).

If the screen passes, run `method_slate.py ideas`, then `race_requests.py draft` with the incumbent's accepted source and `--screen SCREEN`, then the usual `candidates.py` comparison.
