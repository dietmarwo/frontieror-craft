# FrontierOR pre-upload discovery and validation

**20 December 2026 · Implementation and operating plan**

For a new investigation start with [an independent discovery study](Independent-discovery.md) before fixing the case generator. A pinned study adds a coverage check before the normal campaign and leaves promotion decisions to the checks below.

First [calibrate the case distribution](Distribution-calibration.md). Then find checked cases where the working solver leaves a material improvement available. Then ask independent reviewers what caused those failures. Turn their best claims into executable challengers, change the validation cases as the search learns, and keep one genuinely unseen test for the frozen winner. Measure the chance of a zero before optimizing small score differences.

## 1. Start from a working submission

Use the existing automatic workflow to classify a new task, build a cheap valid solution, run the official checker and save a standalone incumbent. For an existing problem, extract the solver from the exact incumbent ZIP. Record its digest, interpreter, package freeze, checker digest, problem version, direction of optimization, CPU and memory limits, output limit and time budget. Keep private evidence outside the public checkout.

Each problem gets its own campaign, panel bank and budget. Do a portfolio-wide validity pass first. Prioritize unresolved feasibility, deadline and coverage gaps. Then spend the remaining time on problems with the highest plausible effect on the aggregate. A visible leaderboard gap motivates an experiment. It cannot establish the private instance distribution.

## Mandatory failure discovery

Once a working solver exists, **verify distribution calibration and demonstrate a material failure before investing in an algorithm change**. New discovery campaigns run this stage before review, implementation or challenger evaluation. It runs again before another round with a promoted incumbent. The separate [alternative request workflow](CANDIDATES.md) requires a verified standalone screen. First-solver construction, feasibility and checker repairs, diagnostics, and replay of existing work remain available. Historical campaigns can be verified but cannot authorize new work. This change also alters `framework/race_requests.py`, which `automation.framework()` hashes, so automation plans, bundles, race requests and method-slate requests recorded before it are rejected and must be regenerated. Round locks and manifests stay valid.

### Find cases with room for improvement

1. Freeze the exact solver, checker, objective direction, deployment and normal budget. Choose a positive, decision-relevant gain in advance. Translate a score deficit to objective units under the task's actual scoring rule. Keep that target separate from the smaller threshold for promoting an individual improvement.
2. Reserve validation and holdout blocks first. Vary structural interactions, scales, costs, scarcity and correlations independently. Include simple limiting regimes alongside difficult-looking cases. Change one factor at a time around failures and retain matched controls. A similar ordering of old solvers on hidden and generated inputs is a clue about relevance, never proof of a large attainable gain.
3. Use [offline search](FrontierOR-offline-search.md) to compare checked baselines to older solvers, exact small models, higher-budget runs, independent constructions or relaxations followed by feasible repair. Try an intentionally simpler policy as well. A reference may wrap an offline portfolio and return its best checked solution. Keep all methods' input bytes and objective semantics identical. Larger resources establish opportunity only.
4. Repeat promising baselines from cold on quiet CPUs at the real limit. Record time to the last accepted plan, unsafe runs and seed variation. Guard against an apparent gain produced by a slow baseline or an unfinished stage. Keep the full screening ledger, including null results.
5. Inspect each witness before proposing changes. Decompose its objective difference, freeze one class of decisions at a time, and try transplanting edits alone and in combination. Distinguish a sufficient change from a necessary one. State a mechanism, a competing explanation and a small test that can refute it. The gate checks the numerical evidence. The team owns this causal interpretation.
6. Use fresh cases to test transfer. Compare a cold bounded implementation to the frozen incumbent, including startup and output. Require the usual development, challenge and one-use holdout checks. Wins from the diagnostic bank do not count toward promotion.

### Run a screen

Follow the [bank format and evidence rules](Distribution-calibration.md#bank-format). Reserve a distinct `calibration:0` panel. In `failure:1`, repeat an input with the same case name, family, stratum, digest, path and limit. Use distinct integer repeat IDs in `seed`. The standard CLI uses these as trial labels. Use a trusted adapter for RNG control. Labels sent to reviewers must be safe to share.

Compute both commitments before looking at outcomes.

```sh
python -B framework/discovery_replay.py /absolute/bank.json --commit-failure --commit-distribution
```

Copy the returned checker pin and distribution block into the configuration. Add the returned failure panel hash under `failure_discovery`. For historical and public comparisons add the pinned program paths under `distribution_calibration.solvers` as described in the guide. Here is a standalone configuration after replacing paths and placeholders. Set the CPU and memory budget for the task. The five-percent target here is illustrative.

```json
{
  "problem": {"slug": "widget"},
  "base": "/absolute/solve.py",
  "checker_sha256": "<checker digest>",
  "distribution_calibration": {"bank": "/absolute/bank.json", "sha256": "<distribution digest>"},
  "gate": {"sense": "maximize"},
  "cpus": 2,
  "job_mib": 4096,
  "evaluate_command": ["python", "-B", "framework/discovery_replay.py", "/absolute/bank.json"],
  "failure_discovery": {
    "reference": "/absolute/reference.py",
    "min_gain": 0.05,
    "min_cases": 1,
    "panel_sha256": "<failure panel digest>"
  }
}
```

```sh
python -B framework/discovery.py screen config.json private/screen
python -B framework/discovery.py verify private/screen
```

A standalone screen contacts no reviewers or builders. Inspect `result.json` first. A distribution rejection stops before the failure search. Inspect `r1-failure-decision.json` when the search ran. Successful execution can still mean no qualifying failure. Only `stop=screen` with a matching solver, checker, task and objective authorizes `race_requests.py draft --screen private/screen`. Normal `discovery.py run` uses the same fields and runs the screen itself. Add review and implementation commands, public problem details and the regular evaluation panels as in the demo. Set `timeout` high enough for the entire serial failure panel, including external checking.

The standard adapter runs the diagnostic arms serially, alternates order and uses the independent checker's recomputed cost. Both arms normally get the row limit. An optional positive integer `failure_discovery.reference_limit` gives the reference its own seconds in ordinary replay. For quiet campaigns with matched limits, omit that setting. A precomputed offline reference can emit its saved feasible plan for independent checking. Retain separate provenance and compute costs for producing it. Keep the same CPU width on the calibration, failure and holdout panels. The framework enforces this for numerical calibration; structural calibration runs no solver, so keep the failure and holdout widths equal by configuration.

### Decision and stop rules

The reference snapshot is the trial arm. Custom adapters receive phase `failure`, current round and the usual evaluation fields. Use the same committed panel on every recheck. Deliver the standard raw pairs with `valid`, `clean`, `wall` and checker-derived `cost`. An optional row-level `bound` has the form `{"scope":"global","value":123}` or scope `restricted`. A global bound must cover the complete original problem in the correct direction. Retain the underlying proof privately. Adapter truthfulness and mathematical validity of a supplied bound remain the operator's responsibility.

For the best safe baseline B, the target difference is `min_gain × max(1, abs(B))`. Reverse signs for maximization. Equality qualifies. Set a meaningful scale for zero or near-zero baselines. Use a consistent objective offset throughout.

| Classification | Required evidence | Action |
|---|---|---|
| Witness | At least two clean, checked, in-budget baselines on the same input, every baseline safe, and a checked feasible reference meeting the target against the best baseline | Count once per input hash. At least `min_cases` distinct witnesses unlock review. |
| Ruled out | A global lower bound for minimization or upper bound for maximization strictly excludes the target | Retain as a regression control for this target. Smaller improvements can remain. |
| Unresolved | Insufficient repeat evidence, unsafe baseline, no adequate reference, or only a weak or restricted bound | Fix measurement, strengthen the reference, or vary the bank. A timeout alone proves nothing. |

Malformed, contradictory or changed evidence aborts. When too few witnesses qualify, `stop=failure_discovery` prevents further reviews and builds, regardless of competitive pressure or patience. The original solver stays selected on an initial stop. A provisional winner still faces its holdout on a later stop. An unchanged incumbent can reuse its screen inside the campaign. Blind reviewers receive no screen information. Other reviewers and builders get the count, family labels, target and decision hash. Full evidence stays local.

Keep a single external registry of content hashes across campaigns. The standard adapter checks bank paths and declared input hashes against the failure panel without opening sealed files. The standard bank requires `input_sha256` on every reserved panel entry to detect copied inputs early. The registry owner computes these hashes when sealing the inputs. A custom adapter must enforce equivalent separation. The session also checks actual hashes when each panel runs. Guard against semantic duplicates and related seed blocks externally. Verification replays decisions from captured evidence without running solvers. Preserve the manifest independently.

### Repeat the frozen selection from cold starts

A tie or a stopped search can still leave an unreliable solver. Run this optional
Linux check after a calibrated screen or campaign, including when no challenger
advanced. It tests the exact selected program with the committed checker. It
cannot change the selection, promote a challenger or replace the quality gate.

Save a private plan beside its inputs. Replace the sample digests with SHA-256
of the raw files. Pick an easy control and a demanding fresh case before looking
at the results. Include each target time limit and increase repeats for a flaky
solver.

```json
{
  "slug": "synthetic",
  "cases": [
    {"case": "control", "path": "small.json", "input_sha256": "<64 hex digits>"},
    {"case": "stress", "path": "large.json", "input_sha256": "<64 hex digits>"}
  ],
  "limits": [10, 60],
  "repeats": 3
}
```

```sh
python -B framework/discovery_audit.py private/work private/cold/plan.json private/cold/report.json
python -B framework/discovery_audit.py private/work private/cold/plan.json private/cold/report.json --verify
```

Use at least two distinct JSON objects below the plan directory and at least
two repeats per case and limit. At least one input must have a digest outside
the committed panels and differ from the normalized inputs observed during
discovery. This catches simple reformatting of observed inputs. It cannot
establish statistical independence. Never supply reserved tasks or sealed
data. The audit rejects reserved slugs, registered holdout paths and hashes,
and the exact registered files of every panel that has not run yet.
Keep the original campaign and bank available. Choose a new report path
outside the campaign.

Each trial uses a fresh process in a separate directory. Trials run serially
with the CPU allocation and thread setting of the failure screen (including a
`failure:1` override), so one CPU means one native thread. The
solver must also set its own explicit worker options. Every trial needs a
clean exit, a finite independently checked objective and the race worker's
hard exit reserve. An exit between the soft and hard cutoffs is a warning.
One failed trial blocks the audit even if a retry passes. A trial that the
machine could not start, for example for lack of memory, is listed under
`not_started`. It says nothing about the solver, but the audit does not pass.
Exit codes are 0 for a pass, 1 for an audit that did not pass and 2 for invalid
inputs or evidence. The gate sees only the report you name. Keep the reports
of earlier runs, and do not repeat a failed audit until it passes.

A passed repeat cannot clear a recorded unsafe run of the same selected
source in the campaign. The audit lists these observations under
`campaign_failures` with the panel record, arm, case, seed, limit and issues.
This blocks a selection even when every cold repeat passed. The same campaign
cannot pass later. Reproduce the failure on the listed case, fix the program
and run a new campaign with the fixed source, which has another digest. The
campaign keeps only cost, validity and time of a run, not the worker's log.

Runs of other sources, runs of a calibration profile and runs of the failure
reference with a longer `reference_limit` do not count. A trial that the
machine could not start is no run at all. `discovery_replay.py` repeats it
after a pause of 10 seconds and once more after 30 seconds. A repeat can run
after the other arm of its pair. If the trial still cannot start, the
evaluation aborts without evidence. Quiet acceptance aborts without a repeat.
A trial that ran and left a folder that cannot be removed counts as a failure. Campaigns recorded before
this rule may hold such a trial as a failure. Reports for affected campaigns
made without `campaign_failures` no longer verify, and a new report does not
pass. Reports for clean campaigns keep their format.

If the statement and checker may disagree about the objective, use the
[second objective adapter](framework/rehearsal_adapter.txt) in offline
rehearsal before relying on gains. Check more than one instance type.

Verification replays decisions and checks pins and the complete schedule
from trusted local worker records without running the solver. Keep the report
private and bind it to a [recommendation](AUTOMATION.md) for change detection.
The report alone does not authenticate its author or prove performance on the
portal.

## 2. Choose resources explicitly

| Setting | Travel (smaller host) | Home workstation |
|---|---|---|
| Profile | `travel` | `home16` |
| Discovery | GPT-6.3 Astra, extra high | Codex default model at extra high. Claude Code handles independent formulation and skeptical review at extra high |
| Implementation | GPT-6.2 Sol, high | Codex default model at high, replaceable by Claude Code or a custom adapter |
| Concurrent reviewers | 3 | 4 |
| Total local benchmark CPUs | 8 | 16 |
| Example with two CPUs per solver | Up to 4 simultaneous solver runs | Up to 8 simultaneous solver runs |
| Memory estimate per run | 1,024 MiB | 2,048 MiB |

Switching requires an explicit profile selection. No date trigger, paid model call or change of reasoning effort occurs at installation. The home split is an editable starting point. The CLI's installed default may differ between hosts. Pin explicit model names supported by each account before a controlled campaign. Leave discovery at `xhigh` unless the budget decision changes.

The travel profile inherits the campaign's review and implementation commands. In chat, dispatch short role packets to agents and capture their reports through an offline adapter. A Python program cannot directly invoke an in-chat agent. The home profile uses the local CLI bridge. To switch builders, change `implement_command` to `["{python}", "-B", "{bridge}", "claude"]` and choose the implementation model and effort independently. Override any of the seven review roles with `command`, `model` and `reasoning_effort`. Use `default` to leave CLI model selection to the installed environment. A provider change does not change the checker, gates or competition CPU allowance.

For multiple machines, start by partitioning independent campaigns by problem. Use one work directory and one owner of the holdout per campaign. Pin each host to physical cores with Linux affinity appropriate to its topology. Use the same CPU class, environment and worker count for both arms of a pair. Keep generated panels, development histories and live results away from blind reviewers. Copy the finished campaign with its manifest back to one coordinator for verification. The framework has no network scheduler. The offline planner below only proposes a schedule.

### When ordinary comparisons stop explaining the gap

Use the [offline search workflow](FrontierOR-offline-search.md) during development or an architectural reset. One problem can occupy several machines when case bundles are disjoint. Give one coordinator the case registry and the unopened holdout. Return a checked better plan, a minimal change that explains a weakness and a proposed bounded repair to the next discovery round. A deep run cannot promote a solver.

Keep the original pins fixed for the comparison. If a reusable method needs a new library version, qualify a separate deployment and compare the old and new pins with the feature disabled before measuring it enabled. Regenerate the deployment profile whenever the framework module set changes.

## 3. Budget a real search

Use these planning proportions for each problem. The runner enforces round, candidate and subprocess limits. The operator allocates the wall-clock budget across phases.

| Share | Work | Exit condition |
|---|---|---|
| 30% | Check the floor, vary inputs, run references and repeat promising baselines | Enough witnessed failures or an explicit stop |
| 40% | Repeat discovery, development and adversarial comparisons | Failure screen closes, eligible patience or a budget stop |
| 20% | Freeze, run the one-use holdout, verify stability and resource use | A decision against the original baseline |
| 10% | Build and replay the full ZIP | Exact bytes, all required solutions and a separate release decision |

For a 60-second test with 12 cases, one paired panel costs up to 24 solver-minutes plus setup and checking. With eight parallel two-CPU jobs on 16 cores, allow at least three one-minute waves plus overhead. Avoid loading unrelated jobs on those cores. Run short screens to discard weak variants. Repeat surviving ideas at the actual target duration. A long-running branch that is never entered makes a short screen inconclusive.

## 4. Run each discovery round

1. Prepare seven packets with the public statement, schemas, checker semantics, allowed packages and exact resource constraints. Use the question **What did we overlook that could change our decision?** Require a falsifiable prediction, failure mode and smallest discriminating test in each proposal.
2. Give the first two reviewers fresh contexts. They receive the public problem, role brief and round number. The other five receive the incumbent source and previous summaries. Isolate their files and sessions as well. Omitting a path from a prompt is insufficient if an agent can browse the entire work tree.
3. Rank concrete proposals by mean impact times confidence divided by effort on 1–5 ratings. Break ties by endorsements then stable ID. Agree on one ID and text per mechanism. Repeated IDs with conflicting text in a round fail validation. The builder may choose a lower-ranked, complementary experiment and should record why.
4. Implement at most two challengers by default. Give each implementer a separate copy, specific acceptance tests and a strict change boundary. Preserve the supervisor, output schema, fallback and pins. Test operators on small cases against brute force or independent simulation. Log branch entry, backend success, elapsed time, direct objective gain and whether the improvement reached the final checked file.
5. Run the same development panel for all challengers. Reject duplicate solver bytes and repeated proposal IDs. The best eligible candidate by rescued pairs and then mean gain faces a disjoint challenge panel against the incumbent. Only a second pass replaces the provisional incumbent.
6. Feed failures and unexplained differences into the next round. Change the case mix, search mechanism or formulation. Record dismissal reasons. Carry forward untested proposals. A proposed fix needs a new ID and a new comparison.
7. Freeze after three consecutive eligible rounds with no promotion, or at the configured cap. Promotion, detected unsafe pairs, inadequate family coverage, duplicate candidate bytes or unresolved ideas prevent the flat counter advancing in that round. A malformed or incomplete panel aborts. A cap exit with a backlog is **budget-limited**. It does not establish convergence.

| Review role | Concrete question |
|---|---|
| Problem, blind | Which constraints actually couple decisions, and what invariants does the checker enforce? |
| Formulation, blind | Can a decomposition, relaxation, exact subproblem or new representation change the search space? |
| External | Does a permitted library already solve a difficult subproblem? Does it load alongside the other dependencies? |
| Native | Which specialized operator, incremental update or compiled kernel removes the dominant bottleneck? |
| Runtime | Which cores sit idle? When is the best result finally written? Are branches displacing better work? |
| Validation | Which generator assumptions, scales, failures and timing patterns are missing? |
| Skeptic | What alternative explanation would make the apparent gain disappear? |

### Trace the last useful improvement

When the solver stops early, record the exit reason, the number of accepted moves and the time of the last checked improvement for each phase. Record the objective entering and leaving the phase. Compare three runs on the same inputs and budget where practical.

1. Run the initial construction and its cheap repairs alone.
2. Allow the expensive phase to continue beyond its old iteration cap, subject to the same wall deadline.
3. Restart or change neighborhoods after stagnation, retaining a checked incumbent across attempts.

Count only improvements that survive the independent checker. A large number of expansions with an unchanged objective calls for an ablation. If the last improvement occurs near the old cap, test a longer run before replacing the method.

For a native call that can overrun its time limit, measure the entire process through output and exit. On systems allowing a supervised child, keep the last checked solution outside the native call. Test a stalled solve, a crash after a checkpoint and a crash before any checkpoint. Verify that the supervisor reaps the child, retains the better valid solution and leaves enough time to publish. Repeat at short budgets to measure startup costs.

## 5. Design the panels before comparing

Choose at least two genuinely different families. Vary scale, structural density, constraint tightness, data dependence and search regime. Include a small exact oracle, public cases where permitted, stress tests and legacy cases known to favor the incumbent. Distinguish originals from generated and matched reconstructions. Never infer private input contents from a score.

For correlated scenarios, split by generator family or independent seed block. Pair by case and seed, alternate order, use identical limits, log wall time through process exit and keep failures in the denominator. Repeat noisy comparisons on fresh cases. Estimate timing noise with duplicate baseline runs. On larger panels, report paired uncertainty and worst-family results alongside the mean. A tiny pilot is descriptive.

| Pilot problem | Vary | Check independently |
|---|---|---|
| Perishable inventory | Tree depth, branch correlation, substitution, sparse shocks, fees, shelf life and lead times | FEFO replay, incoming receipts, pre-sale capacity, branch probabilities and pathwise express use |
| Shuttle | Peak utilization, synchronized arrivals, route durations, destination skew and scarce seats | Queue conservation, boarding release dates, interval overlap, complete passenger service and final reboarding |
| Divisible delivery and pickup | Low, moderate, opposed and independent demand mixes, geometry, scale and forbidden arcs | Separate coverage, every prefix load, depot arcs, split services, route ordering and actual matching gain |

### Decision rule

For minimization use `(base − trial) / max(1, abs(base))`. Reverse the numerator for maximization. Aggregate seeds within cases, cases within families and families with equal weight. Report wins, ties, losses, worst individual pair and every family. The default minimum mean is **+0.20%**. The maximum loss is 2% on any comparable pair and 0.5% on a family mean, tightened by a smaller configured loss cap.

Every trial must be checker-valid, finite, cleanly terminated and strictly inside its deadline. A safe trial that rescues a failed baseline may advance with nonnegative average gain on the remaining comparable observations. At least one comparable pair is required. A successful fallback can hide a crashed search worker. Treat that as unsafe for promotion.

Write `freeze.json` before opening the holdout. Compare the frozen finalist to the **original** solver to detect accumulated drift. Restore the original on a failed holdout. Skip the holdout if the incumbent never changed. The runner refuses an existing work directory. If a holdout run is interrupted, treat it as spent, retain the incomplete directory and start a separately budgeted campaign with a fresh holdout. Protect the case bank externally so another directory cannot silently reuse it.

### Require quiet acceptance evidence

For a fresh campaign using the standard replay adapter, run the following from the repository root.

```sh
python -B framework/discovery.py run config.json new-campaign --quiet-cpus auto
```

This measures all CPUs in the current affinity and selects an independent pair before discovery. Use a subset such as `--quiet-cpus 0-7` for a large host. The two-CPU lane and a one-CPU subset are available to the configured panels. The existing panel widths still determine how many CPUs each run uses. Each new campaign requires a fresh output path and a fresh sibling path `new-campaign.timing` for the profile and journals. A failed allocation leaves its profile there for diagnosis. Run only one calibration at a time. Keep compilations and unrelated processes off the host.

To reuse an existing profile, omit the automatic flag and follow the manual setup below. Raw probe durations and recomputed medians are part of version 2 profiles. The default tolerance is 20 percent. Recalibrate on each new machine, software environment and CPU assignment.

Collect parallel screens and stress runs separately. For promotion evidence, take the screen and stress workloads off the benchmark host, then calibrate its Linux CPU lanes. Calibrate where the campaign will run, using the same Python and CPU affinity. Replace `4,6` with two CPUs from your allowed affinity and use the resulting lane IDs in the campaign.

```sh
python -B framework/cpu_calibration.py calibrate --workers 1 --cpus 4,6 --output /absolute/quiet-profile.json
PYTHONPATH=framework python -B -c 'from cpu_calibration import calibration_id, load_profile; print(calibration_id(load_profile("/absolute/quiet-profile.json")))'
python -B examples/discovery_demo.py /absolute/quiet-demo --quiet-calibration /absolute/quiet-profile.json
```

For a discovery campaign, include these settings and replace the example hash with the printed calibration ID. A `panel_cpus` override needs an entry for its width. A one-CPU entry can select either CPU in a calibrated lane.

```json
{
  "cpus": 2,
  "quiet_acceptance": {
    "calibration_id": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "cpu_lanes": {"1": [4], "2": [4, 6]}
  },
  "evaluate_command": ["python", "-B", "framework/discovery_replay.py", "/absolute/bank.json", "--calibration", "/absolute/quiet-profile.json", "--journal", "/absolute/quiet-journals"]
}
```

The policy applies to calibration, failure, development, challenge and holdout panels. Quiet replay runs one arm at a time and alternates order within each matched pair. Every solver and checker inherits its worker's exact CPU affinity. The adapter takes live calibration probes across the full calibrated allocation before and after the panel. The host lock excludes other quiet replay panels sharing `/tmp/frontieror-quiet-acceptance.lock`. Keep unrelated jobs off these CPUs and share the local lock path across cooperating environments on the same host.

Store the journal directory outside the campaign directory. The unique JSONL journal records the planned jobs, drift checks, commands, timestamps, CPU affinity, and finished or failed results. A journal without a completion event records an incomplete attempt. A checked solver failure stays in the denominator. A contention, drift, missing arm or provenance failure aborts evaluation before the promotion decision. Verification recomputes drift and checks provenance from the saved evidence without accessing the original hardware or journal. The quiet policy is opt-in and can be added to a newly configured campaign. Existing campaign verification continues to use its recorded configuration.

### Use competitive results to trigger a new search

To activate this policy, include the following object in the campaign configuration. Replace the example scores with comparable, observed, higher-is-better scores for a single problem and retain their dated source with the private evidence.

```json
{
  "competitive_gap": {
    "incumbent_score": 0.95,
    "target_score": 1.0,
    "tolerance": 0.01,
    "meaningful_gain": 0.01,
    "trigger_rounds": 1
  }
}
```

Both scores are required. The last three fields show the defaults. Omitting the entire object preserves the original workflow. The relative deficit is the positive part of target minus incumbent, divided by the absolute target. A zero target uses the absolute incumbent or one. Only a deficit strictly above the tolerance is material. Local gains never change the observed scores. Start a new campaign to incorporate new portal evidence.

A round stalls if there is no promotion or if either paired panel for the promoted solver falls below the meaningful gain. A material deficit and enough consecutive stalls trigger a new architectural review in the next round. Two reviewers see only the public problem and the brief. The other five receive the round summaries, which record both observed scores, so treat their prompts as private evidence. Fresh proposal IDs from the reset take priority. Use distinct mechanisms and reserve new IDs for genuine changes. The runner checks ID freshness and solver bytes. A reviewer still has to assess whether the mechanism is original.

The build adapter can return a `deferred` object mapping queued IDs to nonempty explanations. Without `competitive_gap` the runner ignores it and the command-line bridge rejects it. Those ideas leave the active queue and remain visible in summaries and the freeze record. They remain untested. A reset stays open until at least one fresh proposal has an eligible comparison. Development safety or evidence failures and a blocked challenge cannot satisfy this requirement for the affected idea. One completed reset suffices per plateau. A meaningful confirmed promotion permits another reset on a subsequent stall.

For a material gap, patience requires a completed reset, no pending reset, and consecutive eligible flat rounds with actual development comparisons. Deferring everything cannot by itself end the search early. The hard round budget still applies. Inspect `competitive_gap` in the freeze record for completed and outstanding reviews, cutoff and deferrals. A patience stop says only that the tested alternatives stopped winning under the configured gates. It gives no evidence that the competitive deficit has closed. The original holdout and rollback rules still apply.

## 6. Operate the framework

From the patched checkout on Linux, first run the self-contained demonstration. Its model responses are fixtures. It executes both solvers and the independent checker.

```sh
work=$(mktemp -d)
python -B examples/discovery_demo.py "$work"
python -B framework/discovery.py verify "$work/campaign"
python -B -m unittest discover -s tests -p 'test_discovery*.py'
```

Use the example's saved `config.json` as the schema reference. Supply real inline public problem details, a baseline file, checker, bank and appropriate adapters. Keep secrets out of configurations and command arguments because the resolved configuration is archived. Use absolute paths or launch from a fixed working directory. Preview a profile without contacting a model.

```sh
python -B framework/discovery.py run campaign.json private/run-01 \
  --profiles examples/discovery_profiles.json --profile home16 --dry-run
```

After checking the account, data sharing permissions and spend limits, remove `--dry-run` to execute. The travel profile sets no commands, so supply your own review and implementation adapters in the configuration, for example one that replays reports captured from chat. This patch ships none. To verify a copied campaign without the original adapters, run `python -B framework/discovery.py verify private/run-01`.

| Interface | Contract |
|---|---|
| Review command | Reads one JSON packet on stdin. Writes one object containing a nonempty finding and an ideas array. Each idea has id, proposal, impact, confidence and effort. |
| Implementation command | Receives problem, round, incumbent path, ranked queue, candidate limit and model settings. Returns candidates with proposal ID and local Python file path. May include dismissed IDs mapped to reasons. |
| Evaluation command | Use `["python", "-B", "framework/discovery_replay.py", "/absolute/bank.json"]` or a trusted equivalent. Receives phase, round, problem, base, trial and CPU settings. Returns solver and checker SHA-256 values and matched rows. |
| Case bank | Contains the checker path, distribution policy and panels keyed by `calibration:0`, `failure:1`, `development:1`, `challenge:1`, subsequent round numbers and `holdout:0`. Each item has path, case, family, stratum, input digest, integer seed and integer limit. Paths, including the checker path, are relative to the bank and must stay inside its directory; absolute paths, `..` escapes and links that leave the directory are rejected. The seed identifies the input draw. |
| Configuration | Require `checker_sha256`, `distribution_calibration` and `failure_discovery` as described above. Declare `panel_sizes` for every reachable promotion panel and preferably its `panel_sha256` using the example's sorted signature. `gate` passes `sense`, `min_gain`, `max_loss` and `min_families` to the gate; `max_loss` can only tighten the 2% and 0.5% caps. Use `cpus` for each solver, `panel_cpus` for explicit overrides and `host_cpus` for total machine capacity. |
| Verification | Recomputes ranking, gates, freeze, fallback, selection, hashes and file roster. It verifies captured evidence. Re-execution and process isolation remain separate controls. |

Use JSON on stdout and diagnostics on stderr. Treat adapters and generated programs as sensitive. Execute untrusted solver code only in a suitable isolated environment. The two CLI providers can receive problem or source content when enabled. A model requested by a packet is a routing instruction. Keep provider receipts separately if actual model identity must be attested.

## 7. Release and learn

Archive the original bytes, reviewer records, build rationale, raw paired evidence, hashes, environment and rejected alternatives privately. Keep task-specific submissions out of the reusable patch. Run the recommended solver through the existing portfolio and recommendation checks. Compile every member of the final ZIP, verify identical untouched solvers and run all public instances on the extracted archive. Retain the original ZIP for rollback.

Record each private row after the first live upload. Analyze whether reductions came from feasibility, the new operator, search-path variation or score normalization. Add structural regressions to future development panels. Never tune on a spent holdout and continue calling it unseen. Open the next campaign only when there is a new hypothesis or evidence that changes the decision.
