# Finding missed improvements with larger offline searches

Before improving a working solver, [calibrate the instance distribution](Distribution-calibration.md) and [verify a material failure](FrontierOR-discovery-plan.md#mandatory-failure-discovery). Keep broad diagnostics separate from evidence for a change.

**The useful output of a large search is a small change the regular solver can discover for itself.** Take one checked plan that resisted the regular solver. Find a better feasible plan with more compute. Establish the smallest decision changes that help, implement a bounded way to find them, then test the resulting solver from a cold start on fresh inputs.

Use this workflow before a first upload, after a material competitive gap triggers an architectural review, or when more runtime yields no new plans. [Failure discovery](FrontierOR-discovery-plan.md#mandatory-failure-discovery) is mandatory before algorithm development. Choose the least expensive reference that demonstrates sufficient room. Larger offline budgets are optional. All solver budgets, machine allocations and decision thresholds below are examples unless the framework or task sets them explicitly. A release and pin update are assumed available after qualification.

## 1. Run a small example

From the repository root with Python 3.12, run these commands. No external packages, credentials or remote services are needed.

```sh
work=$(mktemp -d)
python -B examples/offline_demo.py "$work/sample"
python -B framework/offline_search.py examples/offline_pool.json \
  "$work/sample/bank.json" "$work/manifest.json"
python -B -m unittest discover -s tests -p 'test_discovery*.py'
```

The demo generates 48 different allocation problems. A greedy allocator admits jobs in order, a dynamic program selects the least expensive combination, and exhaustive enumeration independently checks the DP on every input. The planner then writes a **proposed** schedule of 480 calls. It does not launch the jobs, rent hardware, contact a model or modify any promotion decision.

In the four-job example, capacity is four. Admitting a job saves its outsourcing bill.

| Job | Capacity used | Bill | Greedy | DP |
|---|---:|---:|---|---|
| 0 | 2 | 4 | Admit | Outsource |
| 1 | 2 | 5 | Admit | Outsource |
| 2 | 3 | 11 | Outsource | Admit |
| 3 | 1 | 1 | Outsource | Admit |

Greedy cost is 12. Dropping either admitted job raises cost. Adding either other job exceeds capacity. Of 16 edit combinations, seven are infeasible. **The smallest improving change drops jobs 0 and 1 and admits job 2**, reducing cost to 10. Adding job 3 brings it to 9. An optimizer limited to improving one job at a time cannot escape. A bounded capacity DP or a two-for-one exchange can.

## 2. Freeze the question and the evidence

One coordinator owns the input registry and the untouched holdout. Use four separate data sets.

| Set | Purpose | Reuse |
|---|---|---|
| Development | Representative draws, known weaknesses and boundary cases | Open to repeated experiments |
| Stress search | Adversarially selected failures, reduced examples and near misses | Diagnose mechanisms, keep out of headline averages |
| Fresh challenge | New draws from a predeclared mixture, including ordinary cases | Evaluate a frozen candidate once, retire after inspection |
| Final holdout | Independent comparison with the original solver | Open once after selection, with a separate owner |

Record the checker, objective direction, units, tolerances, time and memory limits, package inventory, code digests, generator version and actual input hashes. Distinguish the input draw from the solver's search seed. Group related parameter variants under one parent draw. Detect repeated inputs by canonical content as well as seed. Keep the holdout and its derivatives off search workers.

Use the exact regular entry point, including startup, imports, serialization and final publication. Save the best independently replayed answer and an improvement trace. Compare its cost over time on a quiet host and a loaded host. Measure when each stage started, finished, first improved and last improved, and whether its result survived to the output. When a stage never runs under load, fix the timing experiment before concluding that the algorithm failed.

### Generate cases that expose a weakness

1. Vary structural features deliberately. Examples include capacity slack, lead time, branching depth, demand correlation, route asymmetry, time-window overlap, setup charges and bottleneck utilization. Include extremes and ordinary draws. Verify every generated case independently.
2. Start with a stratified random bank. Run several immutable baseline versions and preserve their ranking. If historical observations exist, compare ratios only when scoring and reference values make them comparable. Record a complete observed response pattern, including regressions. A single matching score cannot identify an unknown input.
3. Search generator parameters using random sampling and optionally fcmaes DE with equal expensive-evaluation budgets. Use common underlying draws, retain a family-matched random control, and keep an exploration quota for apparently easy cases. Save every attempt, including failures and duplicate proposals. Resample promising settings with new draws.
4. Keep two separate rankings, one for attainable improvement and one for similarity to observed behavior. The framework ships no matching tool. A matching helper should support positive minimized costs and complete response patterns. A large checked gain with poor similarity is still valuable stress evidence. Without historical observations, prioritize checked gains, diversity and recurrence.

## 3. Buy information with the extra compute

First measure a smoke batch, including peak memory and per-stage overhead. Widen the search across methods, seeds and input regimes before committing hours to one method. The following ladder uses a 60-second target. Scale it to the real task.

| Pass | Budget example | Question and decision |
|---|---|---|
| Baseline | Regular solver at 60 s on every case | Is the answer valid, reproducible and improving near the deadline? |
| Breadth | Four 600 s controls per case and seed | Does time, randomness, a new representation or joint optimization help? |
| Depth | 3,600 s per surviving method on selected failures and representative controls | Does the same advantage recur across seeds and nearby draws? |
| Explanation | Enumeration on reduced cases, restricted integer models or DP with explicit limits | Which choices must change together? What can be proved? |
| Transfer | Full solver back at 60 s on fresh pairs | Can it recover the move after paying all costs and displacing existing work? |

Use **long regular** as a time control. Give it the longer budget and record early exit. A time-limited loop that exits after exhausting its moves needs a separate forced-restart control. For **random repair** and **evolution**, start from the same saved plan, use the same legal decoder, repair rules and scoring code, and compare both fixed wall time and equal work. Count proposals, unique decoded plans, expensive evaluations, valid plans and best checked improvements separately. Deduplicate on the resulting decisions. A million vectors can map to one policy.

For fcmaes retry, assign different deterministic search seeds to independent attempts. Test eight single-worker retries against eight independent random runs with the same aggregate CPU allowance. Record the distribution, best of 1, 2, 4 and 8, and time to first improvement. Use a single native scoring kernel for both arms. Run the best plan through an independent checker. Add at least one method that bypasses the decoder entirely, such as a restricted integer solve, an exact conditional DP, a fresh construction or a different decomposition. This distinguishes weak exploration from a representation that cannot express the move.

Run a warm-started repair and a search blind to the incumbent when feasible. Never give one method a hidden free seed in an end-to-end comparison. Charge the regular solve once as a shared offline input to seeded experiments. Charge it inside the deadline of every deployable solver.

### Plan a seven-machine lab

For seven 16-physical-core hosts, reserve one entire machine for calibration, quiet replay and acceptance. Keep build jobs, agents and concurrent screens off that machine. Six search hosts provide **96 physical cores**, or up to 48 simultaneous two-core jobs, subject to memory. The example uses 96 GiB usable per host, 4 GiB per job and 12 seconds per call for overhead. Replace these planning allowances with measurements.

| Setting | Allocation | Result |
|---|---|---|
| Workstation | 16 available cores, 2 per job | 8 concurrent calls if memory permits |
| Lab screen | 6 × 16 cores, 2 per job | 48 concurrent calls |
| Lab retry | 6 × 16 cores, 8 single-worker retries per group | 12 independent eight-way groups if memory permits |
| Acceptance | Seventh host, one serial pair at a time | Same calibrated CPUs and image for both arms |

In `examples/offline_pool.json`, 48 cases × two solver seeds make 96 bundles. Every bundle runs the 60-second regular method first, then four 600-second methods sequentially. Including five overhead allowances, each bundle occupies a lane for 2,520 seconds. Two waves need **84 planned minutes and 134.4 scheduled core-hours**. The configured ceilings are 5,400 elapsed seconds and 500,000 core-seconds. These are arithmetic estimates. A straggler, replay or cold image can push real time beyond them. Calibrate and enforce actual timeouts separately.

The planner computes lanes per host as the smaller of usable cores divided by cores per job and usable MiB divided by peak MiB per job, both rounded down. Use physical CPU topology to assign lane numbers to disjoint CPU sets. A lane number is not an OS CPU ID. Include every native thread, child, BLAS pool and solver worker in the allocation. Eight retries on a two-core lane oversubscribe it. Use a separate eight-core pool for that experiment. Run different job widths or machine classes as separate manifests.

### From local files to a cluster or rented pool

The planner accepts one pool JSON and a private development bank. The example bank uses the demo script digest as a placeholder. In real use hash an immutable campaign descriptor containing the generator, method implementations, checker, image, package lock, objective semantics and seed policy. Pass its lowercase digest as `campaign_sha256`. Each element of `cases` contains exactly `family` and `input_sha256`. Verify the bytes against that digest on the worker. Keep draw metadata in the private registry. The planner trusts those digests.

- Assign a host or array worker each `(host, lane)` and execute its bundles by wave. For a job array use `host = index % hosts` and `lane = index // hosts` for zero-based indices below `parallel_capacity`. A queue may instead lease one complete bundle to an equivalent free slot. Execute methods in manifest order. Do not mix host types inside a bundle.
- Stage the frozen environment once per node. Fetch inputs by digest and use a fresh directory per attempt. Write answers, traces and metadata locally, then upload immutable objects to private storage. A coordinator verifies hashes, replays answers and commits one complete result per bundle. Requeue lost leases with the same ID and seeds. Preserve failures and conflicting duplicate results for review. Never pick the better accidental retry.
- The ID binds campaign, input, method sequence and limits, job width, memory and solver seed. Changing host count or lane assignment preserves it. Reject unexpected IDs, missing methods, duplicate completions and stale digests. Retain the manifest hash with every run. The planner creates a new file exclusively and rejects duplicate inputs or an over-budget plan. Dispatch, leases, collection, rate limits and accounting belong to the operator or an external scheduler.
- For a cluster, use a shared queue or scheduler array to spread independent bundles. Group very short calls to amortize startup. For rented instances, compare checked improvements per paid node-hour on a small pilot. Estimate cost from billed node-hours by class plus storage, transfer and retry allowance. Set concurrency, provider spend ceiling and shutdown time before launch. Use interruptible capacity for restartable discovery. Keep acceptance on stable hardware. Send only permitted material to authorized machines.

Keep a private record per method with bundle ID, attempt, host class, affinity, worker counts, input and seed plan digests, solver seed, code and environment digests, wall and CPU time, peak memory, exit status, checker verdict, checked cost, bound and proof status if any, best-plan digest, unique evaluation count, stage trace and cost components. Keep timed-out, invalid and missing outcomes in the denominator. A valid checkpoint from a crashed worker can support diagnosis but cannot qualify that run.

## 4. Turn better answers into explanations

For a positive minimized objective, the attainable saving is `(regular − checked_witness) / regular`. A better feasible answer establishes at least that much room for improvement. A valid lower bound puts a ceiling on how much more can be saved. Keep feasible answers, bounds and proven optima separate. Compare only equivalent objectives on the same input. For other signs or maximization use the direction and normalization of `framework/discovery_gate.py`. A failed baseline is a reliability problem. Do not assign a quality percentage to it.

For each family plot best checked cost against both elapsed time and unique work. Report the distribution across input draws, including ties and harms. Measure the fraction that crosses a meaningful threshold, time to cross, and the worst loss. Rank weaknesses by frequency × attainable impact × plausible recovery at the real budget. Include implementation and testing cost when ordering experiments. Avoid treating eight seeds on one hard case as eight independent cases.

| Observation | Follow-up experiment | Candidate change if confirmed |
|---|---|---|
| Same source changes result between quiet and loaded hosts | Match work counts and trace the missing stage | Reserve setup and replay time, change scheduling or accelerate the stage |
| Regular search still improves at the deadline | Compare another seed with one uninterrupted continuation | Longer uninterrupted solves or a faster kernel |
| All seeds stall, a different method wins | Start the alternative at the regular plan, then reverse the order | Change the move family, decomposition or construction |
| Evolution and random proposals collapse to the same plans | Enumerate decoder coverage on the reduced case, try to encode the witness | Add joint decisions, remove symmetries or switch representation |
| Fixing the activation pattern still leaves a gain | Holding the same pattern, reoptimize quantities, routes or times jointly | Restricted integer repair or DP |
| Improvement appears only after changing the pattern | Freeze quantities, relax selected activations, compare both free | Destroy and recreate a coupled block |
| One stage saves cost yet the final solver loses | Rerun the old and new finish from an identical saved intermediate plan | Restore the displaced stage or dispatch by observable structure |
| Only selected failures improve | Resample nearby and ordinary draws with labels hidden from the solver | Narrow the claim, change the generator or abandon the change |

### Reconstruct the smallest useful move

Canonicalize interchangeable IDs and align decisions by meaning. Diff plans by item, route, job, time, supplier, branch or mode. Transplant entire groups in each direction. Recompute feasibility and the full cost breakdown from the original input after each transplant. Record both savings and penalties shifted elsewhere. Never silently repair an infeasible transplant.

```python
from framework.edit_diagnosis import diagnose_edits

# evaluate(names) builds a fresh copy of the baseline, applies just those
# named changes and independently replays it. Return None only for infeasibility.
report = diagnose_edits(edit_names, evaluate, direction="min", max_evaluations=4096)
smallest = report["smallest_improving"]
```

The helper evaluates the empty set and every combination. Twelve edits require 4,096 replays. It rejects a larger search before calling the checker. Use `direction="max"` for rewards. Integer objectives retain precision. Unexpected checker errors must propagate. For noisy objectives use fixed paired scenarios during diagnosis, then replicate from scratch on other draws. Require gains above the task's numerical tolerance before drawing conclusions from strict comparisons.

For larger diffs first test blocks, remove one block at a time or solve a binary choice model that selects baseline or witness values while enforcing the original constraints. Minimize the number of changed decisions subject to a material improvement. For integer minimization require cost at most baseline minus one or a larger chosen threshold. Then minimize cost at that cardinality. Check the reconstructed plan externally. Claim minimum cardinality only with complete enumeration or a proof, and only within the specified edit set. A different decision value might provide a smaller escape.

### Send a precise problem back to discovery

A private diagnosis should fit on one page. Record the problem family and frequency, regular and witness costs, timing curves, objective components, smallest successful edit, failed controls, proposed method, falsifier, target budget and deployment risk. Attach immutable digests of the inputs and plans. Never expose private evidence to blind reviewers. Ask a blind reviewer for a different formulation from the public statement, and an informed reviewer to explain the observed mechanism. Give a builder the operator contract, synthetic failing example, checker, runtime cap and rollback behavior.

Use a fresh proposal ID in the next discovery round. Keep the existing travel and home model profiles independent of the compute pool. If `competitive_gap` triggers a reset, test a genuinely different mechanism. A planned offline experiment does not complete a reset or count as a successful comparison. Pause an expensive arm when additional independent batches stop discovering new checked failures or better explanations. Record a budget stop when funding or time runs out. A flat search is evidence only about the methods and cases tried.

## 5. Build a bounded alternative and put reusable code in a library

Choose the owner by the mathematical operation. For example, a conditional inventory DP fits **LP-IP-craft** alongside its inventory primitives. Resource-constrained route labeling belongs with **vrp-craft**, a machine-sequence repair with **scheduling-craft**, and domain-independent population or retry logic with **fcmaes-rust** or **fast-cma-es**. Keep the problem mapping, feature thresholds, time allocation and portfolio decision in the private adapter. Publish only reusable APIs, independent reference code and newly manufactured examples that may be shared.

### Worked design for a Rust single-item tree DP

1. **Specify the conditional problem.** Fix every other item's policy. For the free item, choose regular and express packs at each observed history. Compute residual order capacity at dispatch and storage capacity at receipt. Charge the difference in the supplier's invoice with and without this item's order, including rebates on other packs. Charge an express activation only if other items did not already trigger it. Respect every path's remaining express allowance.
2. **Define a sufficient state.** At a node carry age-indexed stock, pending arrivals by due date and remaining shared allowance. Preserve the exact order of arrivals, capacity checks, dispatch, demand, FIFO sales, expiry and holding from the problem specification. Include any other history that changes future costs or feasibility. A decision precedes the observed branch. Distinct future demands cannot choose different actions at the same node.
3. **Derive the recurrence.** With normalized conditional branch probabilities, minimize immediate order cost plus the probability-weighted sum of branch cost and successor value. For a sum-over-leaves objective multiply common costs by descendant count and sum child costs in the same units. Include terminal disposal. Cache by node and full state. Store choices for reconstruction. Recompute the full multi-item objective independently after reinsertion.
4. **Prove or label pruning.** Check bounds on pack counts against delayed receipt, minimum order quantities, shelf life, rebate breakpoints and incumbent quantities. A demand-only cap can discard a profitable supplier rebate. Validate any dominance argument on tiny enumerated cases. Keep an unpruned reference. Mark heuristic or interrupted coordinates separately from completed exact solves.
5. **Bound the work.** Limit states, bytes, sweep count and remaining wall time. Poll during preparation and native transitions. Reserve time to reconstruct, validate and publish. Keep a fully evaluated feasible root choice across interruption. If no such choice exists return the checked incumbent. Reject unsupported dimensions or overflow before narrowing integers. Rerun another item against the updated policy. Parallel proposals computed against one snapshot must be rechecked after each acceptance.
6. **Expose a small API.** For example, propose `improve_item(instance, incumbent, item, time_limit, max_states, max_bytes)` returning plan, cost, completion status, states, elapsed time and fallback reason. This is an illustrative interface. Start with a Python reference and an exhaustive tiny oracle. Move only the measured bottleneck to Rust, with owned validated arrays, checked arithmetic and a single-worker default. Release the Python GIL during pure native work. Batch transitions or proposals across the boundary when conversion dominates.
7. **Test both the operator and its use.** Cross-check costs, reconstructed orders and feasibility on exhaustive tiny instances and random boundary cases. Include zero time, cap interruption, malformed input, unavailable extension, extreme integers, identical-cost ties and mismatched objective reports. Prove the native branch ran using counters. Compare fixed-work throughput and equal-wall-time joint solver quality separately. Record whether a later step undoes or crowds out the gain.

In LP-IP-craft, inspect `docs/perishable.md`, the native inventory module under `crates/native/src`, the PyO3 bridge under `crates/python/src`, the public wrapper and stubs under `python/lp_ip_craft`, and the corresponding tests. A fast batch evaluator scores proposed decisions. A DP constructs new ones. Give the new operation its own documented capability. Verify it from an installed wheel outside the source checkout.

## 6. Separate the release, pin and algorithm decisions

Keep the old environment replayable. Before publishing, run the owning library's test and release procedures, exercise its unpublished build in a clean environment and review the public diff for private data. After approval use a new version and verify the published artifact. Follow the repository's release instructions for all registries affected by a tag. Never assume that a local development build with the same version as a published wheel contains the same code.

| Arm | Environment | Solver behavior | What the comparison isolates |
|---|---|---|---|
| A | Previous exact pin | Frozen regular path | Reproducible control |
| B | New exact pin | Same regular path, feature off | Package and transitive dependency effects versus A |
| C | New exact pin | Same adapter with feature on | Benefit and opportunity cost of the new method versus B |
| D | Previous pin or missing capability | New adapter, forced fallback | Compatibility and recovery |

Measure A against C for the actual deployment decision. If the adapter changes shared code, add a feature-off run of that adapter on the old pin as a separate control. Install each inventory in isolation. Identical seeds and input bytes do not remove the need to balance run order. Test cold startup, all supported limits, and the other tasks sharing the same pin.

- Resolve from binary wheels in the target image. Run `python -m pip install --only-binary=:all: --report resolved.json -r all-pins.txt` and `python -m pip check`. Verify the actual imports, callable signature, executable smoke result and wheel hashes. Keep the resolver report private.
- Review `framework/portfolio.py`, `framework/craft_guides.py`, the current requirements and wheel matrix, and the generator or adapter in `framework/structured_candidate.py`. Update relevant declarations and tests while keeping older supported versions covered. Exact versions belong in deployment and tested capability tables. In generated solver code check package permission, callable availability, supported inputs and remaining time. Log invocation, completion and accepted gain. An install alone cannot activate a new stage.
- Follow `AUTOMATION.md` to regenerate `qualification.py profile` and `prepare` records in a fresh work directory. Keep all wheel and framework hashes tied to that deployment. Verify the actual installed inventory and the package declarations used by the replay. Use the approved dependency route for a native wheel. Keep compiled development binaries and private archives out of solver submissions and public patches.
- On an unavailable wheel, import conflict, unsuccessful check, timeout or material regression, retain the checked incumbent and restore the previous deployment. Preserve all failure records. Publishing a library and choosing a competition pin are separate decisions.

## 7. Accept the regular solver on fresh evidence

Run the full CLI from a cold start. Include imports, native loading, seed creation, search, verification, output and process exit in the target limit. Verify the file independently afterward. Run each pair serially on the same quiet calibrated CPUs, balancing which arm starts first. For a discovery campaign, `python -B framework/discovery.py run CONFIG WORK --quiet-cpus auto` provides the fresh calibration and journals, as described in [Require quiet acceptance evidence](FrontierOR-discovery-plan.md#require-quiet-acceptance-evidence). Report parallel screens separately. Repeat borderline cases under predeclared seeds and timings.

Use ordinary development, challenge and one-use holdout comparisons. The default `discovery_gate.assess` aggregates gains over seeds within case, cases within family and families equally. It requires a positive mean of at least 0.20% for ordinary quality promotion, limits individual loss to 2% and family mean loss to 0.5%, and requires at least two families by default. Its separate rescue rule applies to failing baselines. A trial must be valid, clean and strictly inside the time limit. Check safety and coverage even if mean quality improves.

Publish a private decision with paired raw costs, family summaries, wall times, activation and cutoff counts, strongest counterexample and a clear keep or revert decision. If a new rule helps only on long horizons, use observable input features to design a switch and evaluate it on another fresh bank. Do not score a switch on the cases that suggested it. Keep the original solver until the frozen replacement passes its release checks.

## Campaign handoff checklist

| Owner | Deliverable before the next step |
|---|---|
| Coordinator | Signed-off resource estimate, fixed budgets, input registry, method and environment digests, disjoint panels and private storage |
| Search workers | Reproducible seed plans, checked witnesses, stage traces, invalid attempts and costs by method |
| Analyst | One reduced failure, successful and failed transplants, frequency on new draws, explanation and falsifier |
| Library maintainer | Generic operation, reference implementation, tests, build and wheel evidence, compatibility and fallback contract |
| Framework maintainer | Explicit capability and call path, previous and new pin controls, cold-start and cross-task checks |
| Acceptance owner | Frozen candidate, quiet paired measurements, single-use holdout, verdict and rollback inventory |
