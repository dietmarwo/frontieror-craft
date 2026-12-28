# Automatic solver workflow

Before improving a working solver, [calibrate the instance distribution](Distribution-calibration.md) and [verify a material failure](FrontierOR-discovery-plan.md#mandatory-failure-discovery). Keep broad diagnostics separate from evidence for a change.

Use `framework/auto.py` from a checkout on Linux with Python 3.12. The default path is offline. One directory represents one round, with a single set of package declarations and attempt limits. Use a separate directory for each new round or change in policy.

Before changing a package pin, follow the [offline search and native release workflow](FrontierOR-offline-search.md). It separates algorithm changes from wheel changes and keeps the old deployment available for rollback.

## Run a round

Start with an existing `WORK/inputs/` tree or import downloaded starter data into a fresh directory. In the shell examples, substitute paths appropriate for your machine.

```sh
work=$(mktemp -d)
python -B framework/round.py --root "$work" intake /path/to/data
python -B framework/auto.py --root "$work" plan --package highspy==1.15.1 --attempts 2
python -B framework/auto.py --root "$work" run
```

For a standalone example replace the intake line with `python -B examples/auto_crew.py "$work"`. This creates an original minimum-cost exact-cover task for a chat model. To test all stages without a model, use `examples/auto_demo.py` instead. Never point an example at an active round.

The planner writes `automation/SLUG/plan.json`. Inspect the supported features, alternative families, evidence weights, minimum time limit, allowed backends and risks. It reads checker syntax without importing it. It does not run any solver or execute the checker. Repeating the same plan is safe. A changed input, framework hash or policy requires a fresh work directory.

| Exit | Meaning |
|---:|---|
| 0 | The requested action completed. A successful plan only describes the tasks. |
| 1 | A command or one or more tasks failed. Review the task report. Other eligible tasks can still advance. |
| 2 | The run needs one or more model answers. The JSON report supplies the pending IDs and chat file paths. |

### Chat sessions and offline replay

1. Give the model only the indicated `chat.json` for each pending task. It contains a request ID and the model messages. Review the file before sharing. The local `request.json` contains additional information, including the full original task and hashes. Keep it local.
2. Save the reply as returned. One Markdown fence around the whole reply, with no tag or `python`, `python3` or `py`, is removed: the JSON output then says `"fence_removed": true` and the unchanged file is kept as `reply.raw` next to `reply.json`. Text outside the fence or several blocks are not repaired, and such a reply fails as invalid Python. Run the following with the task's actual ID and model label.

```sh
python -B framework/auto.py --root "$work" record roster REQUEST_ID /path/to/reply.py --model MODEL_ID
python -B framework/auto.py --root "$work" run
```

   A model that can run code should test its module before the reply is recorded. This command runs the real floor and full trials on one instance, in a temporary copy. It uses no attempt and leaves no record. The instance can be a public case or generated input. Your own input runs at the general limit of the task. Use `--limit` to replace it, for example with the shortest limit when instances have different ones.

```sh
python -B framework/try_module.py --root "$work" roster /path/to/reply.py /path/to/instance.json
```

3. Repeat for the candidate or a repair. Independent tasks can be answered in any order. A candidate request includes the passing floor. Diagnostics contain a bounded summary of the latest failure. For an uncaught exception they name its type and the line in the module, never its text. A syntax error is reported the same way. If `floor` has published and the supervisor then stops the process at the final deadline or at the memory limit, if a child process is left running, or if the solver returns too late, the request says so and names the limit of the run. If the published checker rejects an answer and lists `violations`, the request adds up to three of them as `broken_rules`. Only words that occur in the checker source pass: other words become `?`, and a number becomes `#` unless the checker source contains it after the same word. The default allows two attempts per stage, with a configurable range of one to five. The first candidate that beats the floor ends the improvement stage. A candidate that passes every trial but does not beat the floor uses up its attempt. If one is left, the next request carries its source and its difference from the floor per instance in percent. Equal results on every case lead to another request only after an [early end of the search](#early-end-of-the-search). A failed candidate cannot displace a verified floor. To end the open tasks with the best solver that has passed so far, use `run --finish`. It evaluates every recorded reply, waits for no further one and leaves tasks without a usable floor open. `run --floor-only` selects the passing floor without evaluating candidate replies, unless a candidate has already won and only its second request is open. Existing selections stay fixed. If every floor attempt fails, the task is blocked, unless a [slow floor](#slow-floor) can be kept.
4. Build to a **new** path after all tasks are selected, or name each unready task as [described below](#leave-out-an-unready-task).

```sh
python -B framework/auto.py --root "$work" build "$work/bundle"
python -B framework/auto.py --root "$work/bundle" verify
python -B framework/round.py --root "$work/bundle/frozen" replay "$work/second-replay"
cmp "$work/bundle/replay/candidate.zip" "$work/second-replay/candidate.zip"
```

Build copies the inputs and trial records, rechecks selections and freezes exact source using the existing round workflow. It independently reassembles the supervised programs and runs preflight. Every public case must pass at its official limit. A failed extra 10 s run of a longer task is printed and recorded, and `handoff` lists it, but it does not block the archive. Only a passing replay publishes the destination. The resulting ZIP contains only `SLUG/solve.py` members. No automatic command submits or installs anything. Byte comparisons assume a matching compression runtime.

#### Leave out an unready task

A problem which is missing from the upload scores zero, so first try to give it a checked floor. If one task still has no selection, the others can be packed without it.

```sh
python -B framework/auto.py --root "$work" build "$work/bundle" --allow-missing SLUG
```

Repeat the option for each task to leave out. A task with a selection, an unknown slug and a repeated slug are refused, as is any unselected task which is not named. A task with a checked floor, slow or not, is refused too: `run --finish` packs its best solver. At least one task must be selected. The bundle keeps the inputs and records of the left-out tasks. Its round lock and `handoff` map each one to a short reason, `verify` lists their slugs, and the ZIP, replay and preflight cover the other tasks only. `round.py submit` refuses such an archive. The owner uploads `candidate.zip` in the portal dashboard, which asks to confirm the missing folders.

The bundle includes an automation lock over the frozen and replay trees. Keep this evidence unchanged and use a separate replay for further tests. Hashes detect drift relative to the trusted records. They do not authenticate a model label or defend against someone rewriting both files and hashes.

### Optional hosted generation

Supplying `run --hosted /path/to/settings.toml` explicitly enables the existing OpenRouter client. Without that flag, no model API is called. This example uses placeholder model IDs. Configure the key in the runner's environment as `OPENROUTER_API_KEY` and keep it out of task files.

```toml
[round]
round_cap_usd = 4.0
problem_cap_usd = 1.0
reserve_per_call_usd = 0.25

[round.models]
floor = "PROVIDER/FLOOR_MODEL"
candidate = "PROVIDER/CANDIDATE_MODEL"
```

The adapter sends only the model messages, model ID, generation limit and usage request. Those messages contain task text, schemas, published checker, instance shapes, strategy guidance and prior floor when applicable. Keep secrets out of every shared field. Review the data-sharing terms before enabling hosted generation. Hosted runs execute returned code during the same invocation. Use a disposable isolated environment with external controls on network, files, memory, CPU and credentials. The supervisor's process groups, time limits and filtered environment are insufficient as a security boundary for untrusted Python.

Before a call the adapter checks the declared reservation against remaining round and task budgets for this automatic workspace. Actual usage must be reported and fit the reservation. An incomplete charge blocks new spending pending review. This cannot enforce the provider's bill. Configure provider-side limits too. Calls made by other clients or workspaces are outside these totals. Recorded chat spend stays unknown. Built-in generators report zero model spend.

## Bind a qualification or final round

Use a fresh private work directory and keep a clean copy of the workflow source. The following optional path binds the package resolution, image, framework modules, stage, round and task assets before the first solver request. Use the existing recorded environment and source to replay older rounds.

Resolve all direct pins in an empty Linux x86-64 environment for the chosen algorithm image. Include the image packages as explicit requirements in this resolution. Retain the dependency licenses privately. Review the actual image inventory before labelling packages as provided. A local resolution alone cannot establish the portal image contents.

```sh
python -m pip install --only-binary=:all: --report resolved.json -r all-pins.txt
python -m pip check
```

Use the Python 3.12 operator for the rest of the workflow. Set `BASE` to the full framework base commit and keep any local source patch with the record. The configuration includes a hash of every framework Python module. This example assumes four reviewed image pins. The remaining direct pins become the extra package lines. Use only supported planner declarations. The exact extras `pyjobshop==0.0.9`, `numba==0.68.1` and `llvmlite==0.50.0` are also accepted. Requests then list them as permitted, solver modules may import them, and the deployment and the installed-version receipt record them. They add no solver strategy, and requests give no advice on compiled code. Numba compiles for several seconds and cannot be interrupted meanwhile, so compile in a child process which `improve` can stop. `cache=True` fails in the wrapper. Keep raw pip reports private since they may include index URLs.

```sh
python -B framework/qualification.py profile resolved.json --image python-3.14 \
  --revision "$BASE" --image-pin highspy==1.15.1 --image-pin ortools==9.15.6755 \
  --image-pin numpy==2.5.3 --image-pin scipy==1.18.1 > config.json
work=$(mktemp -d)
python -B framework/round.py --root "$work" intake "$DATA"
python -B framework/qualification.py prepare "$work" config.json slugs.txt \
  --stage qualification --round 1
python -B framework/auto.py --root "$work" plan
python -B framework/auto.py --root "$work" run
python -B framework/qualification.py status "$work"
```

For Stage 1, copy the 10 expected slugs from the authenticated round announcement, one per line. Qualification requires the exact announced roster with one directory per slug, organizer instances and checkers, and per-instance limits of 10, 60 or 300 seconds. For a final use the checkerless intake below if appropriate, then prepare with `--stage final --round 1` and that stage's roster. Record checker replies before solving. For a rollback, repeat intake and preparation in a fresh directory with its own complete profile. Regenerate requests from that configuration. An existing selection stays fixed.

Serve pending floor requests first. Follow the chat recording procedure above for every revision, including seed changes. Review the reported errors and the matching rationale in each plan. Resolve missing checked floors before answering improvement requests. Record the quota and current stage separately from the archive. The offline commands have no portal access.

```sh
python -B framework/auto.py --root "$work" build "$bundle"
python -B framework/qualification.py handoff "$bundle" > handoff.json
```

Use a fresh bundle directory. Keep its lock, frozen inputs and responses, decision records and replay together with the operator environment, methodology notes and source. The build produces `replay/candidate.zip` for evaluation. Before recommending it for upload, complete the [recommendation gate](#recommend-an-archive). The handoff includes the recommendation receipt, archive digest, package lines, per-task source identities and risks. Review the real round, counter and remaining time before any separately authorized submission. Keep authorization, credentials and private inputs outside public artifacts.

After a submission, use an existing ledger entry with a full `id`, UTC `at`, `archive_sha256` and all rows under `result.problems`. For a bundle with left-out tasks, supply one row per packed task. Rows for the left-out tasks may be present or absent, and the receipt keeps the `missing` map. The installed package file lists the complete environment, image packages included, with one resolved name==version per line, for example from `python -m pip list --format=freeze`. The receipt compares every declared pin by normalized name and exact version. It is always written; a missing, duplicate or different pin returns exit status 1, so a corrected retry needs a new destination. Write a new private receipt outside the bundle. A bundle built with an older framework needs that framework's checkout.

```sh
python -B framework/qualification.py receipt "$bundle" entry.json installed.txt receipt.json
```

### Reuse a period routing model

See `examples/period_routing.py` for the standalone construction and pricing example. The helper in `framework/period_routing.py` supports integral deliveries and specified service order, with an explicit same-period production bound. Supply a checked alternative calendar if a stock-feasible calendar cannot be routed. A routing failure leaves feasibility unresolved. Use the original objective callback for additional terms and keep a deadline reserve for returning the result. A generated standalone solver cannot import the framework from the operator checkout.

## How decisions are made

### Guide policy and replay

New plans, deployment profiles and requests carry `guide_policy_version` set to
`p1.6`. Keep that field and the match audit intact. Old, unversioned portfolios
use PR 19 behavior when they contain `match_audit` and the earlier behavior
otherwise. Reconstruct a historical request with its recorded inputs and source
hashes. A different checkout, version or resource policy requires a fresh
workspace. Run `python -B tests/test_qualification.py` for an offline, synthetic
10-task Stage 1 round through the handoff and a separate receipt. The 15-task mixed-budget pressure batch in `tests/auto_batch.py` runs independently of Stage 1 preparation.

### Input contract

Each `inputs/SLUG/task.json` uses a Python identifier for `slug`, a nonempty list of JSON object filenames in `instances`, a `checker` filename, `objective` set to `minimize` or `maximize`, and positive `seconds`. Include `statement`, `input_schema` and `output_schema` for useful generation. Optional `limits` and `references` are maps keyed by instance filename. Checker sidecar paths go in `checker_assets`. Without an explicit local checker mode, a missing checker permits classification only. Put any checker assets inside the task directory. Avoid links and reserve the runner's output filenames.

### Checkerless final intake

Use `round.py --root ROUND intake STARTER --checkerless` when the organizer omits a checker. If no public instances are available, the task can still hold the statement and schemas. To supply original synthetic cases, add `--synthetic CASES`. Put an `index.json` with `file` and `time_limit_s` entries and the corresponding JSON files under `CASES/SLUG`. Trial evidence identifies organizer and synthetic cases.

Run `auto.py --root ROUND checker-request SLUG` and give the request to a separate checker author working from the specification and schemas. Then run `auto.py --root ROUND checker-record SLUG REQUEST_ID CHECKER.py --author AUTHOR` before generating solvers. The record binds the checker source to the isolated request. Install `jsonschema` and `referencing` in the operator environment for the audit.

The solver supplies its own `validate(instance, answer)` for runtime use. Trial and replay evidence includes schema validity, both feasibility decisions, both recomputed objectives and the independent checker provenance. A discrepancy disqualifies a revision and keeps the accepted floor eligible. The recorded checker runs only in local evaluation. The candidate archive contains the assembled solver.

In a checkerless round both local validators run separately on Linux. The
deployment profile's `local_checker_resources` defaults to a 512 MiB address
space limit per process, a 64 KiB report and 60 seconds per validator. The
runner samples total process-group RSS against the same memory allowance.
Brief aggregate spikes can escape sampling. This is resource control, not a
sandbox for untrusted code. Set positive integer `memory_bytes`, `report_bytes`
and `timeout_s` in the profile before preparation if necessary. Leave
`enforcement` unchanged. Unavailable enforcement or incomplete cleanup blocks
the revision. Keep room for the parent and schema checks.

Claimed, solver and independent objectives must agree exactly. Evidence includes
the numeric types and exact pairwise differences. Booleans and nonfinite values
are invalid. Selection rechecks the comparison and the policy, so a failed
improvement can leave a checked floor in place.

### Family and backend

Rules look for related terms in statements, schemas, instance keys and checker identifiers. Multiple terms in one rule must co-occur in an evidence source. The result includes alternative scores and confidence. Specialized domain evidence takes precedence over generic integer and linear terminology. An explicit site-selection output can outweigh background traffic-flow vocabulary. Scores are rule weights, not probabilities. A novel task may receive `unknown` or low confidence. Mixed tasks need review even when confidence is high. Weights, values and a capacity also occur in many scheduling and flow tasks. These words count for the knapsack label only with a sign that things are taken or left: a choice among items, projects, orders or similar things in the statement or the output schema, such things with a weight and a value in the statement, or as records in the input schema or an instance, or the word knapsack. An objective value does not count as a value. If the label still rests only on such words, the risks in the plan and in every request say so. Two labels are easy to mistake: `adaptive_policy` needs tests or inspections whose results decide the next action, and lot sizing stays with inventory.

Read `confidence_explanation` for the score, runner-up, supporting sources
and unmet conditions. A typed relationship such as start time and machine ID
on the same job can corroborate a scheduling statement. The two output schema
representations share one vote. Ambiguous schema branches do not establish
relationships. High confidence alone cannot qualify a backend.

Read the scheduling match audit before selecting a deadline convention.
CP-SAT can model a common integer completion bound, a mandatory completion
sum, or bounded optional integer capacity at a stated unit price when supported.
CalendarProject needs a zero-duration sink and distinguishes an all-activity
deadline from a sink-only one. MultimodeRCPSP has no external deadline field.

| Family | Starting approach |
|---|---|
| Routing | Constrained insertion, resource checks and route repair. Check the exact variant before mapping to vrp-craft or OR-Tools. |
| Scheduling | Construct ready jobs and repair resource conflicts. Consider CP-SAT for discrete time or scheduling-craft on supported models. |
| Exact cover | Branch on scarce elements. A compatible sparse set-partitioning solver can improve the cover. At-least-once covering needs different rows. |
| Assignment and network flow | Build matching or path witnesses. Enforce unsplittability and capacity across commodities. |
| Facility location and inventory | Open and reassign facilities, or preserve material balances over periods. Check scenario coupling explicitly. |
| Knapsack, packing and graph | Use problem-specific selection, placement or graph invariants. |
| Linear and integer models | Consider a sparse HiGHS, SciPy or LP-IP-craft model after deriving all required rows and checking units. |

The default capability is Python's standard library. Repeat `--package` to declare target availability. Supported declarations are `highspy`, `lp-ip-craft`, `numpy`, `ortools`, `pyvrp`, `scipy`, `scheduling-craft` and `vrp-craft`, optionally pinned using `==`. The extras `pyjobshop==0.0.9`, `numba==0.68.1` and `llvmlite==0.50.0` are accepted only with exactly these versions. Pin development builds explicitly. The rich routing and scheduling recommendations use the exact versions listed in `framework/portfolio.py`. The VRPDDP recommendation requires separate pickups and deliveries and an unlimited fleet. A paired passenger trip is a different model. Specialized advice is conditional on faithful schema conversion.

The planner recognizes two structured minimization models from the statement and schema relationships. A perishable inventory model with a demand tree, first-expiring-first-out sales and supplier activation gets `perishable-scenario-tree-cp-sat`. Preserve one order decision per observed history, the age buckets and due orders inherited by each child, and the original supplier and express charges. Dispatch of reusable shuttles on a catalogue of fixed routes gets `fixed-route-shuttle-cp-sat`. Model passengers released in batches, time-indexed boardings and overlapping trips. Assign concrete vehicle IDs after the trip schedule is feasible. These paths use a declared `ortools` backend and keep a task-specific standard-library construction for short limits and missing backends.

The candidate request's portfolio translations include these modelling constraints. The request names a lazy, guarded call to `lp_ip_craft.perishable.solve`, `scheduling_craft.shuttle.solve` or `vrp_craft.fixed_route.assign` only for an exact pin listed in `STRUCTURED_HELPER_PINS` in `framework/portfolio.py`: `lp-ip-craft==0.44.0`, `0.42.0` or `0.41.0`, `scheduling-craft==0.5.0` or `0.4.0` with `ortools` declared, and `vrp-craft==0.7.0`. Every other pin, and a bare package name, gives a request without these names. Even a listed pin does not prove that the installed module is present, so the call stays guarded. As for every other external model, CP-SAT leads only with high confidence and more than ten seconds. The opt-in adapter in `framework/structured_candidate.py` keeps the independent floor and validates the decoded candidate before publication.

At ten seconds or below, or with medium confidence, a Python constructor comes first. Low confidence keeps a general strategy. A declared dependency is a planning assumption. The parser checks direct imports against declarations. Dynamic imports and installed versions still require a controlled test environment. Package names do not install packages, guarantee performance or certify that a model followed the strategy.

### Using the published Craft packages

Use a fresh work directory containing the imported tasks. The package declarations become part of the replay records. A new framework hash or a different package list requires a new work directory.

```sh
python -B framework/auto.py --root "$work" plan \
  --package lp-ip-craft==0.44.0 \
  --package vrp-craft==0.7.0 \
  --package scheduling-craft==0.5.0
python -B framework/auto.py --root "$work" run
```

These are the newest pins with guides and the set installed on the competition portal on 22 December. The set `lp-ip-craft==0.41.0`, `vrp-craft==0.7.0` and `scheduling-craft==0.4.0` remains the fallback; these are the lines of `tests/requirements-craft-h41.txt`. To replay Practice 15, declare `lp-ip-craft==0.37.0`, `vrp-craft==0.6.0` and `scheduling-craft==0.1.0` instead; these are the lines of `tests/requirements-craft.txt`.

The guides accept `vrp-craft` 0.7.0, 0.6.2, 0.6.1, 0.6.0, 0.5.0 and 0.4.0, `scheduling-craft` 0.5.0, 0.4.0, 0.2.0, 0.1.1, 0.1.0 and 0.1.0a4, and `lp-ip-craft` 0.44.0, 0.42.0, 0.41.0, 0.39.0, 0.38.0 and 0.37.0. The releases `lp-ip-craft` 0.40.0 and `scheduling-craft` 0.3.0 were skipped and get no guide, and `lp-ip-craft` 0.43.0 was never published. The direct native MIP smoke test runs in every row of the wheel matrix below, which has no row for `lp-ip-craft` 0.42.0 any more. With `vrp-craft` 0.6.1, which changes only speed and proof handling, every guide reads as with 0.6.0. The same holds for 0.6.2, whose delivery-and-pickup search is faster with identical answers at a fixed iteration budget, and for 0.7.0, which adds only the opt-in module `vrp_craft.fixed_route`. With `lp-ip-craft` 0.39.0 the guides read as with 0.38.0. With 0.41.0, which keeps the solver of 0.39.0 and adds only the opt-in modules `neighbourhood.repair_backbone` and `perishable`, they read as with 0.39.0. With 0.42.0, which keeps that solver and changes only the opt-in module `perishable` and adds `perishable_lp`, they read as with 0.41.0. With 0.44.0, which adds only opt-in inventory functions (`perishable.evaluate_batch`, `perishable_quantity` and `perishable_dp`), they read as with 0.42.0, and requests do not advertise the additions. The selection, quadratic-selection, clique and assignment guides then add three notes:

- the new stop reason `completed`, which is not a proof;
- the sparse clique mode for graphs above 32,768 vertices;
- the graph colouring mode for pure conflict colouring.

Version 0.39.0 also adds the strategy `graph-colouring`, which the later releases keep. The classifier sets the feature `graph_coloring` when a statement names graph or vertex colouring, or says that adjacent vertices take different colours, and also asks for the fewest colours. Selective, partition, weighted, sum, bandwidth, equitable, list, edge, precoloured, acyclic, distance-2, hypergraph and minimum-conflict colouring, among others, set `colouring_variant` instead, which blocks the strategy. Its guide calls `solve_assignment(..., mode='colouring')` with the checked floor as start. With an older `lp-ip-craft` pin the plan keeps the Python floor and names the missing pin as a risk. For pure colouring that is not declared a maximization, the floor advice adds DSATUR at every pin. When a statement also names a maximum clique, only an explicit objective direction chooses between the colouring and clique strategies.

The guides of `scheduling-craft` 0.1.1, released on 16 December, describe its time-only search. The guides of 0.2.0, released on 17 December, read as with 0.1.1. Twelve of them add one note, because the 0.2.0 wheels can run a native search for these models inside the same call, depending on the input and limits: baggage, crew recovery, crew roster, cyclic berth, gantry, lot sizing, personal roster, quay calls, robust appointments, shift roster, surgery and vehicle crew. The note says that the search returns before the time limit but can use most of it, and that the stop reason `completed` is not a proof. A wheel test compares the twelve models with `scheduling_craft.native_searches()`. The guides of 0.4.0, released on 19 December, read as with 0.2.0, including the twelve notes. The lot-sizing guide adds one note: from 0.3.0 on, lot sizing counts each simplex pivot as a move, so a fixed `max_moves` cap allows less search than in 0.2.0, and the time-only form `max_moves=None`, which this accounting does not affect, is the one to use. The HiGHS alternatives and the sink-only calendar deadline of 0.2.0 apply to 0.4.0 as well. The guides of 0.5.0, released on 20 December, read as with 0.4.0, including the lot-sizing note: 0.5.0 changes only the opt-in Python module `shuttle` and adds `shuttle_flow`, and its native searches give the results of 0.4.0. Any other version gets no specialized strategy and no guide. Guides also cover image packages at exact pins: `routing-dimensions` for `ortools` 9.15.6755, and `period-routing` and `cardinality-qp` for `highspy` 1.15.1 and 1.16.1. The 38 scheduling models without an earlier guide have one from `scheduling-craft` 0.1.0 on; the four that need `numpy`, `scipy` and `highspy` get theirs only when all three are declared. With the newer pins, the delivery-and-pickup guide also describes the paired search `strategy='dual'`, and every scheduling guide says how to keep the default work cap from ending a search early. With `vrp-craft` 0.6.0 the guides of the earlier strategies are the same as with 0.5.0, and 0.6.0 also enables the dial-a-ride guide (`darp-routing`). Guidance of every earlier guide is unchanged for the older pins. The `pyvrp-routing` guide requires `pyvrp==0.14.1` and covers minimization for compatible point visits with vehicle capacities, time windows, service times, route duration, vehicle types, multiple depots, optional visit penalties and asymmetric costs.

The planner uses only the declared packages. It never inspects the local installation. Check the primary strategy and alternatives in `automation/SLUG/plan.json`. In the model workflow, the candidate's `chat.json` carries `api_guides` in the user message for matching strategies and exact versions, including alternatives. The guides explain how to translate inputs, check native results and bound search time. Current candidate and repair requests require documented public functions and signatures for the exact declared package version. If a release has no documented public API for a capability, keep that capability in the generated solver. The floor uses the standard library and receives no API guide.

An API guide needs a recognized task. So every current candidate and repair request also carries `library_catalogue`, whatever the classifier says. It lists the public solvers of `lp-ip-craft` 0.44.0, `vrp-craft` 0.7.0 and `scheduling-craft` 0.5.0, each with its call and one or two sentences on what it solves. That includes routines without a guide, such as the block search for general integer models in `lp_ip_craft.neighbourhood`, the single-item search `lp_ip_craft.perishable_dp.improve` and `vrp_craft.route_pool.optimize`. The request asks the model to compare the statement with the list before it writes its own search, to read `help()` of a routine if it can run code, and to check and rescore every answer. The field `loads` marks a routine which brings HiGHS or OR-Tools into the calling process, because the two cannot share one. Without the declared package the list shows the mode without it, or leaves the routine out. Other versions of the three libraries get no list. The wheel rows C15 and C16 bind each listed call to the installed signature and run a sample of them. After a library release, change `PINS` in `framework/library_catalogue.py` only together with these tests.

| Package | Specialized advice | Examples of limits |
|---|---|---|
| vrp-craft | Separate pickup and delivery, time windows, mixed fleets, required roads, budgeted demand deviations or explicit demand scenarios | Separate services must be atomic. Rich routes are closed and single-trip. Passenger pairing, uncertain travel times and split demand require separate treatment. |
| PyVRP | Point routing with integer costs and times, depot-specific fleets and optional visit penalties | Recheck the integer conversion, route duration, visit coverage and omitted penalties in the original checker units. |
| scheduling-craft | Weighted-tardiness job shop, weighted completion on parallel machines, normalized load deviation, multimode projects, calendar projects, shift or nurse rosters, duty partitioning | Project delay and sink start are different objectives. Calendar capacities sum consumption over specified periods. General machine downtime needs another model. |
| lp-ip-craft | Binary selection, independent sets, cliques, minimum graph colouring (0.39.0), bin assignment, quadratic profits and exact partition repair | Check conflict versus compatibility edges, distinguish per-item weights from machine-dependent loads and use exact partition repair only for exact coverage. Colouring variants with weights, clusters or colour lists need their own model. |
| lp-ip-craft | Continuous scenario recourse, robust rows with budgeted deviations and repeated LP solves | Verify first-stage coupling, second-stage continuity, coefficient signs and the row budget. Keep model IDs and revisions consistent across edits. |

Recommendations are conditional. Compare units, objective direction and *every* constraint with the checker. Retain the checked floor if no backend matches or a call fails. Only the explicit contracts below produce built-in code. For other tasks, an offline model reply or the optional hosted provider still supplies the solver.

Use the same wheel check locally and in CI. From the repository root, create a fresh Linux environment for each row and pass its interpreter to the script.

```sh
python3.12 -m venv /tmp/frontieror-c15
PYTHON=/tmp/frontieror-c15/bin/python bash tests/craft-wheel-matrix.sh C15
```

| Row | LP-IP-craft / vrp-craft / scheduling-craft | HiGHS | Python in CI |
|---|---|---|---|
| P37 | 0.37.0 / 0.6.0 / 0.1.0 | 1.15.1 | 3.12 |
| P38 | 0.38.0 / 0.6.0 / 0.1.0 | 1.15.1 | 3.12 |
| H37 | 0.37.0 / 0.6.0 / 0.1.0 | 1.16.1 | 3.12 |
| H38 | 0.38.0 / 0.6.0 / 0.1.0 | 1.16.1 | 3.12 |
| P39 | 0.39.0 / 0.6.1 / 0.1.1 | 1.15.1 | 3.12 |
| H39 | 0.39.0 / 0.6.1 / 0.1.1 | 1.16.1 | 3.12 |
| P39B | 0.39.0 / 0.6.2 / 0.2.0 | 1.15.1 | 3.12 |
| H39B | 0.39.0 / 0.6.2 / 0.2.0 | 1.16.1 | 3.12 |
| P41 | 0.41.0 / 0.7.0 / 0.4.0 | 1.15.1 | 3.12 |
| H41 | 0.41.0 / 0.7.0 / 0.4.0 | 1.16.1 | 3.12 |
| C15 | 0.44.0 / 0.7.0 / 0.5.0 | 1.15.1 | 3.12 and 3.14 |
| C16 | 0.44.0 / 0.7.0 / 0.5.0 | 1.16.1 | 3.12 and 3.14 |

The matrix installs the selected pin file with the scheduling `cp,mip` extras and OR-Tools 9.15.6755. It logs the resolved packages and import paths, checks the installed APIs, and verifies synthetic supervised replay. P37 and P38 are the historical pins with the HiGHS of the competition image, the only HiGHS version their guides advise. H37 and H38 keep the version those pins resolved to in earlier CI runs. P39 and H39 hold the pins that were current until 17 December, P39B and H39B those that were current until 19 December, and P41 and H41 those that were current until 20 December, with both HiGHS versions their guides advise. The C rows hold the Craft pins installed on the competition portal on 22 December, C15 with its HiGHS version, and P41 remains the fallback. On the P41, H41 and C rows the wheel test also runs the three structured helpers on small made-up instances, directly and through `structured_candidate`. On the C rows it also checks `perishable.solve(..., starting_plan=...)`, `shuttle.solve(..., initial=...)` and, in a separate process without OR-Tools, `perishable_lp.build_stages` with `perishable.lp_start` and the adapter's LP start. Every row also runs `tests/selection_rules.py`. Use `base` with an empty environment for the dependency-free smoke checks; CI runs it as the `craft-base` job. The separate crew comparison uses `examples/requirements.txt`. Keep the selected package pins with each experiment. These tests do not submit a solution. If a submission uses the Craft packages, supply the exact pins separately in the portal's extra packages field. They are absent from the solver ZIP.

HiGHS 1.16.1 is advised for lot sizing, order windows, robust appointments, tree profit and unit commitment when the request declares scheduling-craft 0.1.1, 0.2.0, 0.4.0 or 0.5.0. The paired comparisons behind this advice were measured with 0.1.1. C16 checks that the same calls work with the 0.5.0 wheel, H41 with 0.4.0, H39B with 0.2.0 and H39 with 0.1.1; no row repeats the comparison. Lot sizing and robust appointments have a native search in 0.2.0, so their comparison is the first to repeat. Those alternatives need at least 60 seconds and a free second worker. C16 also qualifies bounded binary-selection starts with LP-IP-craft 0.44.0 (H41 with 0.41.0, H39B with 0.39.0), period routing and fixed-support convex cardinality QPs. Keep C15 when the common-commitment HiGHS alternative is required. An installed version alone does not select advice. Declare the exact package pin in the request.

### Runtime capability checks

Keep exact pins for installation, guide selection and replay. Generated solvers must decide whether to use an optional library from the backend and APIs they actually need. For a direct LP-IP-craft solve, candidate requests with an LP guide include the standalone `missing_native_mip` probe from `framework/capabilities.py`. Pass `evaluate=True` when validating a start with `lp.evaluate`. A successful probe only establishes that the entry points exist. Guard the actual call, bound its time, check feasibility and objective on the original model and require a matching bound before declaring optimality. Preserve the checked fallback and report errors on stderr.

The reply and assembly checks reject common version comparisons, membership and prefix tests in solver source. They allow version logging and a test whether version metadata exists (`is None`), track rebinding of names in functions, loops, comprehensions and unpacking, and leave published checkers untouched. This syntactic check cannot establish which branch ran. Test every adapter with an eligible instance and a missing backend. Use a fresh workspace with the new framework hashes. Keep the previous checkout for historical replay.

The separate `open-source-wheels` job installs OR-Tools 9.15.6755 and PyVRP 0.14.1 and runs `python -B tests/auto_open_source_wheels.py` for known-answer routing calls.

### Sources and tests

The deterministic generators require one of the following explicit `auto_contract` values. Inputs are JSON objects with exactly the specified fields. All indices start at zero.

| Contract | Input and output | Improvement |
|---|---|---|
| `knapsack-v1` | Positive integer weights, nonnegative integer values and capacity. Return selected item indices in `selected`. | Pareto frontier dynamic programming with work and state guards |
| `assignment-v1` | Nonempty square matrix of nonnegative integer `costs`. Return one distinct column per row in `assignment`. | Hungarian algorithm |
| `parallel-machines-v1` | Positive integer `durations` and `machines`. Return a machine per job in `machine_of`. | Bounded branch and bound |

The first maximizes value. The other two minimize cost and makespan respectively. All answers include `objective_value`. The formats are original examples for exercising generation. A classification alone never activates a generator. Confirm organizer policy before using any reusable code in a competition.

For other schemas, the model writes `floor(instance)` returning a complete solution and `improve(instance, start, deadline, publish)`. Times are absolute monotonic timestamps. Call `publish(answer)` on improvements, and use `prove(reason)` only with a valid global proof. The supervisor cannot independently verify the proof itself. For an asset-dependent checker, also supply `validate(instance, answer)` returning `feasible` and `computed_objective_value`. The full published checker still runs independently in the trials.

Each alternative faces the same floor-only tests, then full runs at 10 seconds and the official limit. Identical limits are deduplicated. Requests ask for a floor within the smaller of one second and 10 percent of the official limit. The floor test itself allows 10 percent of the limit, at most 5 seconds, because it also pays for process starts and up to two runs of the published checker. At 10 seconds both are one second. For an input file above 10,000,000 bytes the requested time grows, and the test allows at least as much: each further 1,000,000 bytes on disk adds 0.05 seconds, up to half of the limit, because this time includes reading and decoding the file. Requests for such tasks state the floor times. From 100,000,000 bytes the only full run is at the official limit. Any missing or failed row disqualifies the alternative, except for the last resort below. Rank quality using only the official-limit run for each instance. With complete references, compare the mean unrounded oriented ratio, capped at two. Only an exact tie uses lower mean elapsed time as a fraction of each limit. With partial or absent references, use the passing floor as the reference on every official case. Keep it if the candidate loses on the mean, if a candidate ratio falls below 0.98 on an input that is not small, or if different ratios cancel out to an exact tie. An input is small if its file has fewer than 10,000 bytes and a larger public input exists. Small examples say little about the hidden inputs. Its ratio still counts in the mean, its answer must still be valid, and `comparison.json` records such a loss as `small_input_losses`. If a second candidate replaces the first one, `selected.json` records its losses to the floor as `small_input_losses_to_floor`. If the candidate equals the floor on every case, select the candidate: small public cases often cannot separate the two, and the recommendation gate still requires its stress audit. The threshold is a normalized score of 0.98 on the worst case that is not small. For a positive cost that is about 2.04 percent more cost than the floor. The guard is strict on purpose: a candidate that is much better on most cases and 3 percent worse on one input that is not small is rejected. The reference path uses the same overflow-safe ratio.

One run of a time-limited search is one draw, so a close first comparison is repeated. Close means a candidate mean within 0.05 of the floor's, or a candidate that is better on the mean and loses only by its worst case. Both alternatives then run again at the official limit, one after the other, on every case where their results differ. The order changes from case to case and from round to round. Averages over all runs decide by the rules above, in favor of either side. A second round follows only if the decision is still close. A comparison with a second candidate also counts the complete rounds of floor runs from the first one. If one alternative fails a repeated run, the other wins. If both fail, the floor stays. A selected floor that failed a repeated run carries a `warning` in `selected.json` and in the report of `run`. `candidate-N/repeat-1.json` and `repeat-2.json` keep the runs, `candidate-N/comparison.json` keeps the decision, and build and verify recompute it from them. Two rounds for a task with one 60 second and one 300 second case take up to 24 minutes of solver time per candidate. Under time pressure use `run --repeats 0` or `1`. A finished comparison keeps the number it was made with. Tasks with a local checker are compared once.

#### Slow floor

The early floor test and the full run at 10 seconds show how much time a solver has to spare. The portal applies only the official limit, and an empty slot scores zero. So if no floor attempt passes all tests, the task keeps a floor that passed every public case at its official limit: the attempt with the fewest failed tests, or the latest of equals. The candidate request then asks for an earlier first answer. To keep the slow floor without another attempt, use `run --finish`. A candidate that passes all tests replaces the slow floor, whatever its quality. Another slow candidate competes with it at the official limits. `selected.json` and the report of `run` carry a `warning` if the selected solver is slow. Test such a solver on large inputs before an upload, because a hidden case can be larger than the public ones.

#### Early end of the search

A candidate that wins or equals the floor normally ends its task. It gets one more request if attempts are left and its official run on the largest input ended with more than half of the search time unused, without a proof. Inputs below 10,000 bytes are not judged, because small examples are often solved at once. The next request shows the module and how its search ended. The new candidate is compared with the previous one by the rules above. It replaces it only if it also wins against the floor, because two small losses in a row could exceed the guard. If the previous candidate had only equaled the floor, the new one is compared with the floor alone. No further request follows, even if attempts are left. If the kept candidate failed a repeated run, the selection carries a `warning`. To keep the first candidate without waiting for a reply, use `run --finish`. `selected.json` then names the unanswered attempt in `stopped_before`.

### Using the time budget

The supervisor publishes the checked floor before improvement. The supplied `deadline` already reserves at least 0.15, 0.40 or 0.75 seconds inside the [worker soft target](README.md#supervised-solvers) for the 10, 60 and 300 second classes. The actual reserve is the larger of that amount and twice the measured first publication cost plus 0.05 seconds. This allows for a second check after objective correction. These are local defaults. A larger witness, slow native return or worker shutdown can need more.

Use the injected `remaining_time(extra=0.0)` immediately before expensive work. Supply only extra overhead still due, measured on repeated cold runs. Skip calls without a positive safe budget. All workers and retries share one deadline. Publish improvements promptly. Reuse time left by a move limit or a stalled phase for another productive step, such as a warm start or a changed neighborhood. A restricted optimum cannot justify a global proof. Return `"exhausted"` or `"no_safe_step"` when appropriate. Plain returns remain compatible. Never sleep to fill a budget.

Review the trial's `runtime` fields and unexplained early returns. At the official limit a late worker, forced recovery or missed exit reserve fails preflight even if a valid answer survived. Rebuild changed solvers through generation in a fresh workspace. Replay old bundles with their pinned revision.

Run `python -B tests/runtime_policy.py` for fast checks. For actual cold starts, run `python -B tests/runtime_wall.py all --output /tmp/frontieror-wall` on Linux. The three processes solve a generated 500-city tour, keep a midpoint sample and check the final permutation and distance independently. Run limits individually on smaller hosts. Compare the last improvement and exit margin across repeats before reducing any reserve. See [candidate evaluation](CANDIDATES.md) for the separate upload checks.

Run `python -B tests/auto_batch.py` to generate a 15-task mixed-budget batch and independently check the replay against exhaustive optima. The full CI command list is in `.github/workflows/tests.yml`.

## Compare additional strategies

Use [offline candidate selection](CANDIDATES.md) to challenge a checked archive. The campaign keeps the original exchange intact and accepts assembled solver files from replay or separately recorded model responses.

### Compare serial search phases

Use `python -B framework/race_requests.py` with `draft` and `--screen DIR` to record each scheduling
hypothesis and scope in a separate request. Follow the [headroom screening steps](CANDIDATES.md#request-different-strategies-with-offline-chat).

After `record`, freeze the byte SHA-256s of `request.json` and `response/receipt.json` in the experiment record.
`python -B framework/verify_race_response.py --root ROOT TRIAL --request-sha256 HASH --receipt-sha256 HASH`
checks the response against those hashes and the frozen inputs and framework.
It assembles two fresh standalone files and checks both hashes against the
recorded assembly.

For one- and two-CPU comparisons, pass `cpus_per_job=1` or `2` and
`single_search_thread=True` to `race_workers.run_jobs`. Also set the solver's
worker count explicitly in each phase. Take timings without diagnostic logging.

Write separate JSONL events for the start and end of each active search phase.
Both events carry `pid`, `phase_id`, `phase` and `elapsed_s` on the supervisor's
parent-relative clock. Use a distinct phase ID per process and include `workers`
on each `phase_start`. Include `cpu_s` on both events to measure process CPU time.
Run `python -B framework/phase_trace.py TRACE --cutoff-s SECONDS` with the actual search
cutoff from that run. The audit checks the recorded intervals and reports their
overlap and peak worker count. Add `--max-cpu-ratio 1.1` to also reject a phase
whose CPU time exceeds its declared workers, such as an unlimited thread pool.
Pair it with the independent checker, supervisor deadline milestones and process
cleanup checks.

### Select the remaining development tasks offline

Use the local file index for the pinned benchmark revision and one or more
private JSON lists of previously used benchmark IDs. Supply the original
benchmark IDs even if a workspace directory has a different name. The selector
checks the task filename inventory, removes practice and registered reserve
IDs, and subtracts the union of the supplied lists. Separate usage lists may
overlap. An empty list and repeated IDs within one list, including case
variants, are errors.
The catalogue determines spelling and the result is sorted.

```bash
python -B framework/remaining.py "$INDEX" "$NEW_PRIVATE_DIRECTORY" \
  --used "$PRIOR_IDS" --used "$RECENT_IDS" --expect "$COUNT" \
  --expect-sha256 "$EXPECTED_ROSTER_SHA256"
```

For a first inventory, omit the optional digest. If the count differs, the
command stops and prints the count that it found. A count alone cannot detect
an exchange of two IDs. Compare the roster to an independent usage record
before pinning the SHA-256 of the exact `remaining.json` bytes for future runs.
The tool cannot detect activity missing from the supplied records. It makes
no network requests and reads no problem contents or reference values.

Use a fresh private directory and keep it outside version control. Require
the final `receipt.json` and verify its three file hashes before using a result.
The command prints the receipt without IDs. The other files are private.

* `remaining.json` lists the complete remainder, including tasks that require
  additional checker support.
* `standard.json` lists the subset without known additional checker contracts.
  It can be passed to the explicit development sampler once opening tasks is
  authorized. File names alone establish neither file sizes nor validity.
* `contracts.json` maps each other ID to its extra validation files. The
  sampler continues to refuse these tasks until their contracts are handled.

The explicit development sampler preserves the benchmark ID for source paths,
reference lookup and the catalogue's `benchmark_id`. It replaces interior
hyphens with underscores in local workspace names, prefixing an underscore
if the hyphenated ID starts with a digit. Input IDs cannot contain underscores.
This mapping is for ordinary development. Named rehearsal slates still require
exact equality between benchmark IDs and workspace names. Automatic stratified
sampling and the reserve registry are unchanged.

### Audit a saved development replay

This audit is for replays that an own script has run, for example on a roster
which `framework/rehearse.py` does not accept. Apart from `remaining.json`, no
tool in this repository writes its input files. The rows of a `rehearse.py`
report lack the plan fields.
Freeze the task roster, collect the verified bundle decisions and record the
replay first. Use private paths.

```bash
python -B framework/replay_audit.py remaining.json slots.json run-lock.json \
  evaluation/all.json evaluation/finished.json --limits 10 60 > audit.json
```

The manifest uses original IDs. Supply a JSON array of planned slots, one for
every workspace slug, standard instance filename and integer limit. Each slot
has `slug`, `instance`, `limit`, `present` (boolean), `reference` (number or null)
and `objective_sense` (minimize or maximize). The lock contains `slots` (the
SHA-256 of the plan file) and `tasks` keyed by workspace slug. Set each task's
`selected` to true only after successful bundle verification.

Save an array of rows that repeat the slot fields and `selected`. Include
`attempted`, the raw `observed_pass`, and the credited `accepted` and `score`.
Keep the framework result fields including `independent_checker`, `elapsed_s`,
`objective` on success and `error` on failure. The finish receipt records the
whole replay's `elapsed_s`. The audit assumes trusted lock, clock, references
and checker records. Keep the solver sources, the saved answers and their hashes
for a separate integrity check. This tool cannot authenticate a bundle or recheck feasibility.

An absent row, unavailable input, missing reference, diagnostic result or
rejection earns zero. The stress mean also discards all credit for any task
with a miss. Exit 0 requires all planned slots eligible and attempted, at
least 95% accepted and elapsed time under 12 hours. Exit 1 gives the report
for a valid record below that gate. Exit 2 flags malformed inputs, including
duplicate keys, changed decisions and inconsistent scores. No solver runs.

### Reserved evaluation tasks

The ordinary sampler excludes the reserved set by hashed ID before selection.
For an explicit development sample, repeat `--task ID` or pass `--manifest FILE`
with a private JSON list. Reserve `--holdout --manifest FILE` for the frozen
evaluation. Its file must match the recorded byte digest. A partial test uses
`--holdout --task ID`. The flag alone never selects the reserved set.
Tasks with extra validation contracts require an adapter before import.

**The current reserved set is spent.** The team evaluated it on 23 December 2026.
Results on these tasks are development results now. For a new blind test, choose
exactly 30 tasks that nobody has opened, with IDs without a hyphen. Replace `RESERVED` (SHA-256 of each task
ID in lower case) and `HOLDOUT_SHA256` (SHA-256 of the private list file) in
`framework/sample.py` before any work on them. Until then ordinary sampling, the
local intake, cold audits and ordinary rehearsals still refuse the old task IDs.

Before a one-use evaluation, check the frozen list offline from the repository root.

```bash
python -B framework/verify_holdout.py "$RESERVED_MANIFEST" \
  --exclude "$REHEARSAL_IDS" --exclude "$DEVELOPMENT_IDS"
```

Each optional exclusion file contains a nonempty JSON list of distinct task IDs
made of ASCII letters and digits with optional single interior hyphens.
Lists may overlap each other. The verifier
checks the original manifest bytes, all 30 distinct reserved identities and
separation from practice and every supplied list. It prints only counts, hashes
and the pinned dataset identity. It reads no task files and makes no network
requests. This check cannot establish whether a task has been used outside the
supplied records. The sampler and the rehearsal do print task IDs.

The sampler rejects mixed or ordinary IDs in holdout mode. Even a whitespace
change to the frozen manifest invalidates its digest. Explicit partial checks
with `--holdout --task` fetch task data and can expose the final test.
The sampler checks reference coverage before fetching reserved task files.
It accepts files up to 10 MB, and `framework/local_intake.py` refuses reserved
tasks. Choose a reserve whose files fit, or prepare an import for larger ones
before anyone opens a task.
The holdout rehearsal requires the pinned revision, the exact 30 identities,
all six published instance filenames per task and a verified solver for every
task. Any other rehearsal refuses reserved tasks.

For an approved frozen evaluation, sample into a fresh private workspace, then
use the normal offline plan, record, candidate and verified replay stages.
Run `framework/rehearse.py WORK CATALOG REPORT --slate holdout` on the
verified replay to test 30 reserved IDs, or `--slate chat15` for the disjoint
15-task exercise. Both use 10 s and 60 s. The ordinary 24-task rehearsal
keeps its three budgets. The report gives acceptance and mean reference
scores by class and limit. Missing runs count as zero. For the chat exercise,
record human effort and retries separately from solver time.

## Offline routing and scheduling checks

The [time-window comparison](evidence/vrptw-report.txt) uses generated point
routes. With both compatible pins declared, the planner tries PyVRP before
Rich for time windows. Rich keeps priority for supported required-edge and
robust-capacity models. Keep a feasible constructor and validate every mapped result. For
[dial-a-ride cold starts](evidence/darp-cold-report.txt), the tested default
insertion search found a plan on each tight instance. Pass a checked warm
start when available and keep it if the native solver fails.

The [scheduling audit](evidence/scheduling-advice.txt) traces the external
solver recommendation into an executed shift-roster example. The optional
[second-process experiment](CANDIDATES.md#try-a-second-scheduling-process-offline)
leaves older scheduled model guidance intact.

### Freeze routing test inputs

Use the helpers in `examples/race_vrpddp_panels.py` to derive reproducible seeds,
construct synthetic service matrices and check the solver branch. Record the
namespace, generator revision, dimensions, stratum, replicate and rejected draws
before scoring. The canonical hash ignores labels and sorts customer records by
ID while retaining physical matrix order. Compare it against earlier panels and
all previously accepted inputs. Keep an untouched stage for final confirmation.
Run `python -B tests/test_vrpddp_panels.py` to check seed extraction, canonical
identity and matrix transformations. Generated input and result files belong
outside the repository.

### Replay VRPDDP fragment and exchange decisions

The vrp-craft assignment benchmark (`benchmarks/vrpddp/assignment/` there)
produces the raw records. Two standard-library scripts re-check them offline:

```sh
python -B examples/race_vrpddp_fragments.py persistence checkpoint-covers.jsonl
python -B examples/race_vrpddp_fragments.py decision matched-trials.jsonl
python -B examples/race_vrpddp_exchanges.py matched.jsonl --independent-checks checks.json
python -B tests/test_vrpddp_fragments.py
python -B tests/test_vrpddp_exchanges.py
python -B tests/test_vrpddp_exchange_witnesses.py
```

- `persistence` reads one line per case: `case` (string), `size` (customers)
  and the depot-free covers `early`, `middle` and `full`, using service IDs
  1 to 2 × `size`. It reports pooled and equally weighted per-case retention
  of recurring and new fragments of length two to four. Middle routes whose
  membership survives into `full` are excluded from the changed-route view.
- `decision` (fragment arms `d s f r g u`) reads `case`, `arm`, `duration_ms`
  (500 or 2000), integer `baseline` and `cost`, `layout` (two values), and the
  booleans `valid` (from an independent checker) and `moved_recurring`.
  `--expected-cases` overrides the default of 32 for synthetic fixtures.
- `race_vrpddp_exchanges.py` (exchange arms `d s b f l j`) reads `case`,
  `layout` (`C` or `U`), `arm`, `ms`, integer `ref` and `cost`, and boolean
  `branched`. `checks.json` holds the booleans `invariants`, `packing`,
  `memory`, `deadline` and `frozen_receiver_replay`; a missing one blocks
  advancement. Its `audit` function replays a native exchange result against
  the incoming routes; pass `frozen_receiver=True` for the fixed-receiver arm.

Both decisions use exact rational arithmetic, print the verdict in the JSON
`advance` field and exit nonzero on malformed or incomplete input. Keep inputs,
witnesses, results and solver logs outside the repository.

### Check VRPDDP initial-route races

The P8 cold-start race (vrp-craft `initial` mode) is kept for reproduction
only; its candidate missed the ten-second gate. Two importable modules re-check
its records offline. They have no command line.

- `examples/race_vrpddp_initial.py`: `order` gives the run schedule, `verify`
  walks expanded depot-free routes on the integer matrix, and
  `decide(rows, independent_checks=...)` applies the gate with exact fractions.
  Each row holds `case`, `layout` (`C` or `U`), `arm` (`c v r t e g m`), `ms`
  (2000 or 10000), integer `cost` and the booleans `imported`, `valid` and
  `late`. A start that was not imported stays in the analysis. `persistence`
  needs SciPy.
- `examples/audit_vrpddp_initial.py`: `verify_round` rebuilds one recorded
  merge round (candidate graph, cheapest legal interleavings, disjoint
  selection, exact matching on components of at most 14 paths). `highs_matching`
  needs highspy and only proves optimality over the edges it is given.

The bootstrap intervals in the execution log are not computed by these
modules. With the pinned solvers from `examples/requirements.txt` installed, run

```sh
python -B tests/test_vrpddp_initial.py
python -B tests/test_vrpddp_initial_oracle.py
```

### Solve VRPDDP route pools offline

The P9 route recombination is kept for reproduction only; it missed its
ten-second gate (vrp-craft `evolve` mode, arm `p9`). `examples/vrpddp_masters.py`
re-solves a recorded route pool as a set partition, outside any solve. It has
no command line and is not part of a submission.

`solve(columns, rows, warm, engine, seconds)` selects complete routes at
minimum total cost so that every expanded service ID in `1..rows` is covered
exactly once by at most `rows // 2` routes. Each column is
`(integer_cost, service_ids)`. `warm` lists zero-based column indices of a
feasible cover; it is checked first and returned unchanged unless the engine
finds a checked cheaper cover. The engines are `highs` (highspy), `cp`
(OR-Tools CP-SAT) and `craft` (LP-IP-craft), each with one solver thread.

```python
from examples.vrpddp_masters import solve

columns = [(7, [1, 3]), (6, [2, 4]), (11, [1, 2, 3, 4])]
result = solve(columns, 4, [0, 1], "highs", 2.0)
print(result["cost"], result["proved"])
```

- `proved` is true only at an optimal termination with a checked incumbent
  and a matching bound. It refers to the supplied columns only and bounds
  neither the full problem nor any other pool.
- A missing package gives the status `unavailable: ...` and the warm cover.
  A time limit, a backend error or an invalid candidate also keeps the best
  checked cover, without proof.
- The caller checks every route against the instance before building the
  pool and validates the final solution afterwards.
- Use one engine per interpreter: the HiGHS and OR-Tools wheels can bundle
  incompatible native libraries. The time limit covers model setup and
  search; supervise process start and termination separately.

With the pinned solvers from `examples/requirements.txt` installed, run each
engine test in its own process. OR-Tools is not in that file, so the `cp`
test skips unless it is installed separately.

```sh
python -B tests/test_vrpddp_masters.py MasterEngines.test_highs
python -B tests/test_vrpddp_masters.py MasterEngines.test_craft
python -B tests/test_vrpddp_masters.py MasterEngines.test_cp
python -B tests/test_vrpddp_masters.py MasterFallback
```

### Check the VRPDDP stagnation experiment

The P11 experiment (vrp-craft `stalled` mode) offered crossover children to a
stalled search. It missed its ten-second gate and is kept for reproduction
only. `examples/paired_stagnation.py` applies its screen to recorded results.

```sh
python examples/paired_stagnation.py < rows.json
```

The input is a JSON array of 256 independently checked rows: 32 cases, the
arms `c` (baseline), `shadow` (passive crossover), `mut` (active mutation) and
`x` (active crossover), and the budgets 2000 and 10000 ms.

- Each case has a string or integer `case` ID, `layout` `C` or `U` and `n` 100
  or 199, with eight cases per combination.
- Each row has its `arm` and `ms`, positive integer `cost`, `us` and
  `hwm_kib`, the booleans `valid` and `reaped`, and a nonnegative integer
  `stats.adoptions`.
- The caller checks routes, input and seed identity before setting the flags.

The evaluator checks completeness and resource limits, then compares exact
paired savings as a percentage of the baseline cost. It prints the verdict,
every failed requirement and the statistics as JSON. Exit code 1 means
rejection, including malformed input. A pass qualifies for further testing
only; this tool never selects an upload. Keep the rows outside the repository.

```sh
python -B tests/test_paired_stagnation.py
```

### Call optional structured-model helpers

When the portfolio translations advertise at least one helper for the declared pins, the candidate request carries two more context fields and one instruction sentence:

- `structured_candidate_source`: the source of `structured_candidate` from `framework/structured_candidate.py`. The function uses the standard library only and imports the helper modules by name at run time, so the pasted source names no package that the request does not permit. The generated solver must contain it, because the archive holds only the solver, supervisor and checker.
- `structured_helpers`: the feature name to pass, short advice and one description per advertised helper with its arguments, the instance fields of the library docs, the answer keys, what `None` and `ValueError` mean, and that time limits are cooperative.

The advice follows the review measurements on large generated cases: `lp_ip_craft.perishable.solve` and `scheduling_craft.shuttle.solve` were 1.5% and 17% worse than a good custom solver, while `vrp_craft.fixed_route.assign`, which changes boarding only and keeps every departure, vehicle and route, improved a custom shuttle timetable by 2.7% and never made a result worse. The request therefore keeps the generated solver's own constructor and search as the main line. A helper is an optional extra candidate within a bounded share of the remaining time, checked by the solver's own validator and compared with its own incumbent. For shuttle dispatch, the boarding assignment runs as a post-pass on the solver's own timetable. Requests for any other pin carry neither field.

The notes follow the declared pins, and those for `lp-ip-craft==0.41.0` and `scheduling-craft==0.4.0` are unchanged. With `lp-ip-craft==0.42.0` or `0.44.0` the inventory note says that `perishable.solve` takes the solver's own checked plan as `starting_plan` and never returns a costlier plan. It describes the LP-guided start `perishable.lp_start` with the stage model of `perishable_lp.build_stages` only when the request declares `highspy` and neither `ortools` nor `pyjobshop`, because HiGHS 1.15.1 and OR-Tools 9.15.6755 cannot be loaded into one process; otherwise it says why the LP start is left out. The LP start is for time limits of 60 seconds or more, with at most 10 seconds and at most 23% of the remaining search time. Its stage bound is valid but weak and is no stopping rule. The note also gives the library authors' measurement on 24 unseen generated trees at 60 seconds: their pipeline of the better of two own policies, the stage LP start and the library search was 7.78% cheaper on average than a strong custom solver. With `scheduling-craft==0.5.0` the shuttle note says that `shuttle.solve` takes the solver's own checked plan as `initial` and returns it when nothing better is found, and that more near-saturated instances get a plan while `None` remains possible. The HiGHS flow model `shuttle_flow` is mentioned only as a module that must not share a process with the CP-SAT phase; it and the experimental hybrid are not advertised.

```python
events = []
candidate = structured_candidate(
    "fixed_route_shuttle", instance, own_timetable, validate,
    ["vrp-craft"], start_of_post_pass + share, events=events,
)
publish(candidate)
```

The function tries `scheduling_craft.shuttle.solve` only when `scheduling-craft` and `ortools` are both named, then `vrp_craft.fixed_route.assign` on the better timetable when `vrp-craft` is named. Name only `vrp-craft` for the post-pass. Use `perishable_scenario_tree` with `["lp-ip-craft"]` for inventory. Pins in the names are ignored. The function probes the installed entry points, never their versions. When `perishable.solve` has a `starting_plan` parameter, it passes the incumbent's `regular` and `express` matrices as the start; when `shuttle.solve` has an `initial` parameter, it passes the incumbent's trips and an integer `objective_value`. Before the inventory search it tries `perishable.lp_start` with `perishable_lp.build_stages` only when both exist, `highspy` is named, `ortools` and `pyjobshop` are neither named nor loaded, and at least 30 seconds remain. That call gets `min(10, 0.23 * remaining)` seconds, and its plan is validated like every other candidate and kept only if it is strictly cheaper. An exception or a return after the deadline leaves the incumbent and is recorded under the stage `lp_start`. With the older wheels, which lack these parameters and functions, the calls are those of before. The instance and incumbent use the helper's format, and the validator returns `feasible` and `computed_objective_value` in the helper's objective units; for the inventory helper this is the sum over all paths of the tree. The function expects minimization and returns the incumbent unless a helper answer passes the validator with a strictly lower `objective_value`. It cannot interrupt a library call: a late answer is discarded, but the call returns only when the library returns. Publish the incumbent first. The supervisor remains responsible for the hard deadline. A recommendation alone never imports a solver or changes a submitted file.

### Four checks for the first upload

Current candidate requests include a scale check, an independent comparator, a progress check and a domain-informed search start. Floor requests are unchanged. The four sentences describe properties of the returned module. The comparison runs themselves happen outside it. Keep generated stress cases, their seeds, checker reports and raw supervisor logs in the private replay directory. Exercise the largest realistic solver branch, including a tight resource. Include cases which keep the structure of the public example at the largest realistic size. Keep any planted answers away from the solver.

The recommendation gate runs this audit for every solver that is neither byte-identical to an uploaded one nor a checked floor. A solver that replaces an uploaded one needs it too. During development, run `python -B framework/first_upload.py private/stress.json` per problem for diagnostics. Exit 0 means the review fields are complete and the supplied runs passed operational checks. Exit 1 lists missing or failing evidence under `issues`. Exit 2 reports a malformed manifest. The standalone command accepts `--max-loss` for diagnostic comparisons. Recommendations require the default 0.02 tolerance. Use the ordinary independent checker and public preflight separately. The review trusts the supplied checker flags and descriptions. It cannot authenticate them or determine which solver branch ran. Keep the raw evidence.

```json
{
  "sense": "minimize",
  "start_policy": "Construct a resource-feasible plan with the domain's dispatch rule",
  "yardstick": "Independent priority-rule plan checked in the original model",
  "cases": [
    {
      "case": "large-tight", "large": true, "tight": true,
      "log": "large-tight/solver.log", "checked": true, "cost": 101,
      "yardstick_checked": true, "yardstick_cost": 108,
      "elapsed_s": 51.2, "limit_s": 60,
      "second_mechanism": "Restarted from a perturbed incumbent after the first descent"
    }
  ]
}
```

Use relative paths below the manifest directory. Absolute paths and `..` are refused. An unchecked answer, unsafe exit, missing independent measurement or missing large tight case prevents clearance. The last checked publication comes from the parent-relative runtime summary because publication logs can be throttled. If more than half the safe search budget remains after the last improvement, record a second mechanism actually attempted or investigate the stall. A certified optimum is exempt. This diagnostic measures absence of published improvement, which can include productive search and time inside a library call. Never infer CPU idleness solely from the timestamps.

A checked schedule can still be too costly. A ratio below the default 0.98 threshold against even one independent feasible plan blocks this audit, unless the solver packed instead is clearly worse, see [below](#when-the-solver-packed-instead-is-worse). Use lower or upper bounds for additional reporting only. A bound need not be attainable. After regenerating a method using a comparator, keep a separate comparator for subsequent evaluations.

#### When the solver packed instead is worse

Refusing an improved solver does not leave the problem empty. The archive then carries the checked floor, or the solver uploaded before. In the rehearsal of 28 December an improved solver was 4.8% behind the yardstick on one of three large cases and was refused. The floor packed instead cost 48% more on two of these cases and had no answer on the third.

Record the runs of that other solver on the same cases, at the same limit, to have this counted. It must be the best solver that would really be packed: the one of the last upload if that holds the problem, otherwise the checked floor. Never name a weaker one:

```json
{
  "instead": {"solver": "first solver from the reserve archive", "solver_sha256": "..."},
  "cases": [
    {"case": "large-tight", "instead": {"checked": true, "cost": 150, "elapsed_s": 12.5, "log": "large-tight/first.log"}}
  ]
}
```

- Every case needs the entry. Set `checked` to `false` when the other solver gave no valid answer, and keep its log.
- A ratio below the yardstick tolerance becomes an entry under `warnings`, and no longer blocks, when the improved solver answers every case and clearly beats the other one: over the large cases which both answer, better by more than 0.02 on average and by more than 0.02 worse on none.
- When the other solver answers no large case, nothing is compared. Such runs are more likely broken than its method.
- All other checks stay. An unchecked answer, an unsafe run or a missing tight case still blocks.
- The gate cannot tell whether `instead` names the right solver or whether these runs are genuine, as with the other supplied flags. Repeat a failed run of the other solver before recording `false`, a disturbed machine looks the same.
- The receipt keeps the ratios, the warnings and the log hashes. Read the warnings: the yardstick still shows room for improvement.

Without `instead` the rule is the one above. Run a floor on the stress cases before packing it, too: the gate itself runs no solver and takes a checked floor on the public instances alone.

These rules are part of the framework digest and so of the candidate requests. Prepare existing workspaces again. Frozen bundles still replay.

### Recommend an archive

After packaging and public preflight, snapshot the candidate identity, complete a private plan, and run the gate. Use verification immediately before handing the archive off for upload.

```sh
python -B framework/recommend.py private/candidate.zip --inputs-root private/inputs
python -B framework/recommend.py private/candidate.zip private/plan.json --output private/recommendation.json
python -B framework/recommend.py private/candidate.zip private/plan.json --verify private/recommendation.json
```

Copy `archive_sha256` and the complete `problems` map from the first command into the plan. Add `version` set to 1, the portal `image`, the `packages` list of exact pins, and `inputs_root`. Under that directory keep each slug's public instances, checker and any sidecars. Paths in the plan are relative to its directory or absolute. Choose exactly one primary evidence field for each problem.

- `first_upload` names a stress manifest for the exact packaged solver. Record the same `solver_sha256`, `inputs_sha256`, `image` and `packages` as the plan. Add `input` and `input_sha256` to every case to identify the generated instance the two methods ran on. Keep each input and log below the manifest directory. For a normalized `task.json`, the stress objective direction and run limits must match the task.
- `previous_upload` contains `archive`, `archive_sha256` and `submission_id`. Use this only when the operator confirms that the previous archive was uploaded and checked for this same problem. The gate verifies the prior archive hash and slug, and refuses a solver or wrapper whose bytes differ from the uploaded file. Such a solver needs `first_upload`. Use the uploaded solver as its yardstick unless a stronger independent one is available. When the yardstick is a stronger one, give the runs of the uploaded solver as [`instead`](#when-the-solver-packed-instead-is-worse). Problems can name different previous archives, so an archive assembled from the best uploaded solvers needs no new audit. The gate does not know the image and packages of the previous upload. If they changed, run the audit.
- `floor` set to `true` is for a checked floor that has neither, and needs no stress manifest. Add `"floors": {"bundle": "PATH", "reason": "TEXT"}` to the plan itself, naming the [build](#run-a-round) which produced the archive and why floors are uploaded. The gate runs `auto.py verify` on the bundle, so it needs the checkout which built it. The bundle's archive must be the reviewed one, the task must have selected its floor, and preflight must hold a passing, independently checked run of every public instance at its official limit. The plan must state the `image` and, as `packages`, the `expected_packages` which `qualification.py handoff` prints for a bound bundle, and its inputs must be the same files. A selected candidate cannot use this field. The gate does not compare a floor with earlier uploads, so do not replace a better uploaded solver with a floor. Carry that solver over with `previous_upload`. The receipt status is then `recommended-floors`, and the receipt lists left-out tasks under `missing`. It shows that the floors work, and says nothing about their score. A [slow floor](#slow-floor) or one with a failed repeat is accepted, and the receipt repeats its `warning`.

A `floor` field without the `floors` block is refused, and so is a `floors` block which no problem uses.

You can also add `"cold_audit": {"work": "work", "plan": "cold/plan.json", "report": "cold/report.json"}` to a problem alongside its primary evidence. This opts that problem into the [cold-start check](FrontierOR-discovery-plan.md#repeat-the-frozen-selection-from-cold-starts). Recommendation requires a passing audit for the same problem and exact packaged solver. When `task.json` is present the objective direction must agree and the audit must cover every official limit. The receipt pins the plan and report. Without this field the usual checks apply. The cold check uses the discovery checker, which may be a local adapter. Retain the required independent submission evidence.

Start a fresh automation workspace when changing framework versions. Current generation prompts can change with the framework hash. Preserve the previous checkout for reproducing existing automation bundles.

An optional `artifacts` object maps names to private files, such as the public replay or testing plan, to include those files in receipt verification. The receipt binds the archive, current input inventory, plan and audit evidence. Any missing or failed evidence blocks its creation. Verification reruns the checks and detects changes to those files. Archive creation and recommendation remain offline, and the operator still authorizes any portal submission separately.

See [qualification operation](QUALIFICATION.md) for the December Testing roster, input-size warning, optional timing profile, checker exception and January portal checks.
