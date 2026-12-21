# Calibrate the instance distribution before improving a solver

A checked failure answers whether more computation can buy a better solution on one input. Calibration asks whether that input belongs to a population relevant to the decision. Run both checks before requesting a change to an incumbent.

## First run

The small [discovery example](examples/discovery_demo.py) builds a complete bank and campaign using only the standard library. Run the commands in the [discovery guide](FrontierOR-discovery-plan.md). Keep real inputs, reference solutions, prompts, scores and receipts in a private working directory outside the repository.

1. Freeze the accepted program and dependency versions per problem. Record the checker, schema, objective direction, time class, CPU allocation, numerical tolerances and time spent in startup. A candidate archive is never a new baseline solely because someone created it.
2. Inventory the task statement, public data, original paper, generator, checker and any compatible benchmark. Verify units and recompute observed features. A shared filename or paper author does not establish equivalence. Treat unknown instance frequencies as unknown.
3. Decide which families and strata must be covered. Record the source, the decision-relevant failure threshold, response tolerances and any unmeasured factors before seeing results. Give equivalent or derived instances a single parent identifier in the external registry. Keep related examples in one split when measuring generalization to new parents.
4. Reserve calibration, failure, development, challenge and final holdout panels. Commit the bank. The final holdout stays unopened until a specific candidate has been frozen. Do not move a difficult calibration row into the failure panel. Draw a new case.
5. Use the strongest available evidence below. Record separately the reason when only structural evidence is available. A failed historical comparison calls for a better generator, a timing investigation or an explicit unresolved result. Do not downgrade it to structural evidence to get an approval.
6. A positive calibration result authorizes a search for checked failures. A positive failure result authorizes development. A promotion also needs matched performance and the broad safety and quality checks. Report every attempted generator, loss and timeout. Stop if no family qualifies.

## Choose the evidence

| Mode | When to use it | Required observations |
|---|---|---|
| `historical` | Documented comparisons of earlier versions under the same scoring rules | Pinned solver pairs and a record of response sizes and directions for each target stratum |
| `public` | Independent published benchmarks with comparable semantics, budgets and known paired results | The same numerical tests, with reference measurements from independent public inputs |
| `structural` | A new task has only a specification or too little comparative evidence | Explicit numeric or length tests derived from measured public features or documented ranges |

The engine verifies input hashes and the supplied tests. The operator must retain the source records behind the evidence digests, justify tolerances, check objective semantics, and audit semantic duplicates. A public score that has hit a cap, a missing answer, a changed denominator or a different time class cannot provide a clean cost ratio. A flat response can mean the tested code never ran. Inspect phase traces and pair it with another comparison that should move.

### Bank format

Each panel entry has a unique case name per input, a relative path, a family, a stratum, an integer seed, a positive integer time limit and the SHA-256 of the exact input bytes. A repeated seed on the same input provides no additional independent case. Record cold repeats with distinct seed labels. Keep one failure case name across all of its repeats.

```json
{
  "case": "capacity-17",
  "family": "inventory",
  "stratum": "late-arrival",
  "seed": 17,
  "limit": 60,
  "path": "inputs/capacity-17.json",
  "input_sha256": "<64 lowercase hex characters>"
}
```

The following is an example of the bank's `distribution_calibration` block for structural evidence. Fields point into the actual instance JSON. Numeric fields must be finite. Length counts array elements or object keys. Bounds include both endpoints. Represent constraints that cannot be tested with a single path in a separate, audited feature calculation and use the declared predicates only for observable quantities.

```json
{
  "mode": "structural",
  "source": "Published schema, section 3, and the measured public example. Jobs are keyed by id.",
  "strata": [{
    "family": "scheduling",
    "stratum": "large",
    "features": [
      {"path": ["jobs"], "measure": "length", "min": 100, "max": 250},
      {"path": ["limits", "machines"], "measure": "number", "min": 3, "max": 8}
    ]
  }]
}
```

For numerical evidence use a block like the one below. Replace placeholders with real digests and scores. Every comparison covers each declared stratum. Use an independent immutable result record for each evidence ID. Record interpreter and wheel versions alongside source pins. The adapter must run the correct environment for each solver. Do not count a checked fallback as a completed comparison.

```json
{
  "mode": "historical",
  "source": "Private evaluation ledger, fixed reference, 60 s per case",
  "sense": "minimize",
  "min_share": 0.8,
  "strata": [{"family": "delivery", "stratum": "dense"}],
  "profiles": [{
    "id": "earlier-policy",
    "baseline_sha256": "<baseline source digest>",
    "trial_sha256": "<trial source digest>",
    "metric": "score_ratio",
    "tolerance": 0.003,
    "anchors": [
      {"family":"delivery","stratum":"dense","evidence_id":"A","evidence_sha256":"<record A digest>","baseline":1.01,"trial":1.02},
      {"family":"delivery","stratum":"dense","evidence_id":"B","evidence_sha256":"<record B digest>","baseline":1.03,"trial":1.04}
    ]
  }]
}
```

- `score_ratio` uses positive uncapped scores and positive local objectives. The observed score change represents a saving of `1 - base_score / trial_score`. The local quantity is `1 - trial_cost / base_cost` for minimization or `1 - base_value / trial_value` for maximization. A checked zero or negative local objective counts as an unusable pair and rejects its stratum.
- `relative_objective` uses the objective difference in the improving direction divided by `max(1, abs(base))`. Use this for raw comparable objectives.
- The tolerance is an absolute difference in fractional gains. A tolerance of 0.003 means 0.3 percentage points. The implementation caps it at 0.05. Justify the chosen value with timing repeats, precision and measurement noise. Freeze it before evaluation.
- A single profile requires two evidence records per stratum. With only one historical row, use at least two distinct pinned program comparisons. This does not add independent target instances. Each numerical comparison requires at least two distinct local inputs per stratum in calibration and again on the reserved holdout.
- The comparison takes the median across repeats per input. It checks the direction for consistently signed targets, the median, the range and its coverage. Individual outliers cannot cancel. These are conservative checks, not a statistical proof that a hidden population was identified.
- `min_share` is required in every new numerical bank. Fix it before any run, together with the tolerances, and never lower it after a rejection: it is part of the pinned manifest. Per stratum, at least `ceil(min_share × n)` of the `n` distinct local inputs must lie in the historical range plus tolerance. The median, the direction and the coverage of the range are then judged on those inputs only, so an excluded outlier can neither cover the range nor move the median. Allowed values are 0.5 to 1; the team's value is 0.8. Rounding up means two to four inputs per stratum still need every input in range, five inputs allow one outlier and ten allow two. Plan five or more inputs per stratum where one outlier should not reject a generator.
- With two or more profiles the check is also made per input. A historical record is an evidence ID that anchors every profile. An input matches when, on every profile, its median response lies within that profile's tolerance of one and the same record. The same share of inputs must match. This rejects a generated set that reproduces each profile separately while no input reproduces a recorded combination, for example records at (1%, 5%) and (5%, 1%) against inputs at (1%, 1%) and (5%, 5%). A stratum without a record seen by every profile has no pairing to check; the receipt marks it `checked: false` and the per-profile checks decide. The receipt reports this check as `joint`; the holdout repeats it as `distribution_joint`, and a failure there keeps the original.
- Structural mode is unchanged: every input must satisfy every declared feature bound, because the generator controls those features directly.
- A manifest recorded without `min_share` still verifies under the earlier rule (every input in range, no per-input check). It cannot be used for a new run.

## Run and verify

Provide `checker`, `distribution_calibration` and `panels` in the case bank. Include `calibration:0`, `failure:1`, `holdout:0`, and the `development:N` and `challenge:N` panels for every configured round. Use separate files, IDs and contents across splits. Reserve matching case budgets. Include unrelated controls to detect regressions in addition to the witnessed groups. Structural features are checked as panels open.

```sh
python -B framework/discovery_replay.py "$work/bank.json" --commit-failure --commit-distribution
python -B framework/discovery.py screen "$work/config.json" "$work/screen"
python -B framework/discovery.py verify "$work/screen"
```

Between the first and second commands, put the printed `checker_sha256` at the root of the configuration, the failure `panel_sha256` under `failure_discovery`, and the printed `distribution_calibration` block at the root. For numerical evidence extend that last block with `"solvers": {"earlier-policy": {"base": "/absolute/old.py", "trial": "/absolute/new.py"}}`, one pair per profile. Keep the independent higher-budget reference under `failure_discovery.reference`. The working baseline need not be one of the historical programs. The standard adapter uses one installed environment. If versions differ, use a trusted isolated adapter, bind its configuration, and verify the loaded backend.

Inspect `result.json`. A verified result can be a rejection. A failed response stops with `distribution_calibration` before the failure search. A valid comparison alone does not produce a witness. Feasibility, cold timing and promotional thresholds still apply. The full run repeats the preflight. When local evidence is reused through a trusted adapter, check the source, environment, checker, instance and answer hashes again. A change to any of them requires new measurements.

A custom adapter must return each row's committed identifying fields including `stratum`. Expect phases `calibration` and `calibration_holdout` with round zero for historical controls. The supplied source pair differs from the current optimization comparison. The second phase rechecks the historical response on the sealed holdout after freeze. Treat the final verified selection as authoritative. A failed held response keeps the original. A legacy receipt can support read-only inspection where supported, never a new improvement authorization.

## Designing informative banks

| Domain | Measure before generation | Independent evidence and failure search |
|---|---|---|
| Routing | Matrix rounding, depot, clustering, demand quantiles, paired service correlation, binding time or load constraints | Test separate and joint representations, compare elapsed and fixed-work progress, then recombine checked routes |
| Shuttles and scheduling | Demand bursts, feasible arcs, occupancy, slack and simultaneous resource conflicts | Generate feasible schedules first, perturb release patterns and compare a small exact model with search |
| Inventory | Shelf life versus lead time, scenario branching, cross-item shocks, setup thresholds and storage pressure | Replay a small tree exactly, then search joint quantities across items and periods |
| Network and facility design | Connectivity, redundant paths, demand concentration, fixed versus variable costs and capacity margins | Compare constructive feasible solutions, LP relaxations, exact small models and decomposed search |
| Packing and partitioning | Density, conflict degree, symmetry, cover multiplicity and near-integer relaxations | Use structurally distinct generators, a reference integer model and independent feasibility checks |

Vary both the generating **families** and the seeds. Include the limits where a different algorithm wins. If the source process selects instances by difficulty, stratify by measured solve progress, bounds and failure rates as well as raw features. Keep a broad sample so hard-case mining does not become the target distribution. Record how many draws were rejected and why. Attribute improvements to the affected solver path. Include a sensitivity calculation removing the largest win and a fresh replication of any apparent mechanism.

## Portfolio handoff

Start with a checked incumbent ZIP. Keep untouched solvers byte-identical. A standalone positive screen can authorize alternative work. A separate candidate race measures it. A changed race winner requires a full verified discovery decision on the exact solver pair, problem, objective and checker for portfolio assembly. Keep each proposal separate until it earns that approval. When no proposal qualifies, retain the existing archive and preserve the negative evidence.
