# Search for different solver failures

The offline tool generates candidate test inputs and ranks parameter settings for further investigation. It leaves public sampling, calibration, solver assembly and upload decisions unchanged. Keep private adapters, archives and generated examples outside the checkout.

Use the [independent discovery study](Independent-discovery.md) to identify missing regimes. Carry similarity, headroom, disagreement and seed sensitivity forward separately. Regenerate nominated settings on fresh parents before drawing conclusions.

## Run the public example

The example uses a one-period inventory model with a simple ordering rule and an exact enumeration of feasible orders. It demonstrates the interface. Its very short calls do not measure solver throughput.

```sh
work=$(mktemp -d)
python -B examples/instance_search_demo.py "$work/a"
python -B framework/instance_evidence.py "$work/a" examples/instance_search_demo.py
python -B tests/test_instance_search.py
```

Gen-A uses the standard library. In a separate offline environment, install the optional optimizer for the other arms. The tested version supplies the Iso+Line emitter and native differential evolution.

```sh
python -m pip install 'fcmaes==2.4.0'  # also pulls numpy, scipy and scikit-learn
python -B examples/instance_search_demo.py "$work/d" --arm Gen-D
python -B examples/instance_search_demo.py "$work/f" --arm Gen-F
python -B tests/test_instance_search.py
```

## Search methods

| Method | Proposals | What assigns the niche |
|---|---|---|
| Gen-A | Uniform random draws in each scheduled family. Outcomes never influence later proposals. | Structural coordinates for reporting only |
| Gen-D | MAP-Elites with Iso+Line variation and differential evolution | Structural coordinates |
| Gen-F | Same emitters as Gen-D | Structural and observed solver-response coordinates |

All coordinates and generator parameters must be finite in [0, 1]. Each family has a separate archive with the same deterministic centroidal Voronoi tessellation. Centers use 12 Lloyd iterations over a fixed cloud. Gen-F divides each coordinate by the square root of twice its block dimension. Each block thus has half of the maximum squared distance. Measure response features from reproducible events or externally checked probes. Record probe costs and avoid unstable coordinates.

The runner submits one evaluation per lane per batch to a thread pool. Use an adapter that starts bounded solver processes for CPU-intensive work. The first half of QD lanes, rounded up, sample current family elites, or use uniform draws when empty. These lanes may receive a first-batch warm vector. The remaining lanes run independent fcmaes DE populations of four. At eight lanes this gives four MAP-Elites and four cold DE searches. Gen-D and Gen-F configurations must assign each family to both halves; the runner refuses others. Allow at least five batches for DE to act on feedback.

The coordinator uses fcmaes emitter primitives directly so that all proposals in a batch see the previous archive, results are committed in lane order, and duplicates consume a proposal slot without launching solvers. Within a batch, DE feedback measures loss reduction relative to the prior cell winner. A new niche beats any improvement within an occupied niche. Unsafe or skipped results receive a penalty and cannot occupy a cell. Elites maximize signed savings. Equal scores retain the earlier observation. Search reproducibility covers proposal replay given the recorded outcomes. Fresh timed solver results may vary.

## Integrate a private problem

Supply a trusted local Python adapter. The runner imports its code and calls three functions.

- `identity()` returns stable JSON metadata. Pin the generator, solver, checker and environment. Put file hashes under `sources` to recheck these dependencies during verification.
- `generate(family, parent, theta)` returns a JSON instance and a normalized list of structural coordinates. It must be deterministic and validate input legality. Raise an exception to record a rejected proposal. The parent identifies one underlying draw. Perturbations of that draw are siblings.
- `evaluate(case, directory, lane, limit, batch)` returns a JSON object with `base` and `trial`. Gen-F also requires a normalized `response` vector. The adapter can read the canonical `directory / "input.json"`. Save solver outputs, traces, checker receipts and timing there. Keep each lane isolated. The adapter owns subprocess timeouts, group cleanup, CPU affinity, thread limits, checker replay, and evidence for each completed stage. The coordinator checks declared measurements. It cannot interrupt a hung in-process adapter or authenticate fabricated verdicts.

Each run record requires a finite `cost`, a nonnegative `wall` strictly below the per-solver limit, boolean `valid` and `clean`, and a list of completed `stages`. Missing a required stage excludes that pair. For minimization, quality is `(base - trial) / max(1, abs(base))`. Maximization reverses the numerator. The unit floor matches the framework failure gate. For DE only, the bounded loss is `0.5 - 0.5 * gain / (0.1 + abs(gain))`. A global mathematical bound can separately exclude a target through the existing failure classifier. Never present an unachieved bound gap as a checked gain.

Sample configuration for the public adapter follows. Save it as `$work/config.json`. The lane list fixes family weights. Each arm gets its own fresh directory.

```json
{
  "arm": "Gen-F",
  "families": ["inventory", "inventory", "inventory", "inventory",
               "inventory", "inventory", "inventory", "inventory"],
  "parents": {"inventory": 1774},
  "dimension": 3,
  "structural_dim": 3,
  "response_dim": 1,
  "seed": 4481,
  "cells": 12,
  "batches": 6,
  "sense": "minimize",
  "limit": 1,
  "stages": {"base": ["scored"], "trial": ["scored"]}
}
```

```sh
python -B framework/instance_search.py "$work/config.json" examples/instance_search_demo.py "$work/run"
python -B framework/instance_evidence.py "$work/run" examples/instance_search_demo.py
```

The manifest pins the context, adapter and configuration. Each attempt has a record including its parent, emitter and outcome. Checkpoints mark complete batches. Only a completed run has an archive. Existing directories are never overwritten. The verifier regenerates proposed inputs, including those recorded as rejected, and recomputes gains, stage checks, niche assignments, elite choices and ledger digests. It accepts only the six known record statuses, and an `error` record must carry no measurement. The adapter's `identity()` must equal the recorded context. To verify on another machine, pass `--other-environment`: then only the recorded `sources` hashes must match. Both CLIs report errors without a traceback and exit with status 1.

Its checks are local consistency checks, not authentication. A result in the last batch, or any Gen-A result, can be relabelled as `error`, or its measurement and gain edited together, without changing any later proposal, and timing fields can be rewritten. None of this can create a nomination without a fabricated measurement, but it can hide results and distort a per-core-hour comparison between arms. Independently replay the underlying solver outputs with the problem checker before relying on them, and compare arms only from runs whose raw receipts you hold.

### Reuse an archive

Supply a target config with new parent seeds, no warm vectors and compatible parameters. The following command writes only normalized parameter vectors into the new config. Previously measured fitness and solver policies stay behind. Re-evaluate the vectors like every other proposal.

```sh
python -B framework/instance_evidence.py "$work/d" examples/instance_search_demo.py \
  --warm-config "$work/next.json" > "$work/seeded.json"
```

### Confirm a candidate independently

Rank the strongest eligible elite per family. The default rank is one. If every gain is nonpositive, even the highest rank is only a diagnostic control. Choose fresh parent seeds before seeing confirmation results. Supply a JSON registry with exactly two arrays, `parents` (nonnegative integers) and `hashes` (64-character lowercase SHA-256 strings), covering other reserved draws and inputs. Any other shape is refused. Matching parent IDs, repeated inputs and overlaps with the current discovery history are rejected. Keep the same registry across all arms. Use a real checker implementing the framework checker contract.

```sh
python -B framework/instance_evidence.py "$work/run" "$adapter" \
  --freeze "$work/fresh" --checker "$checker" --reserved "$registry" \
  --parent 31001 --parent 31002 --limit 60
python -B framework/discovery_replay.py "$work/fresh/bank.json" --commit-failure
```

Here `$work/run` must be a run from that same adapter. The new bank has two repeat labels per parent and a pinned `failure:1` panel. Pins commit to the inputs and checker. They grant no admission. The new bank is a standalone `failure:1` panel. A calibrated screen or campaign needs it inside a [distribution calibration](Distribution-calibration.md) bank that pins `min_share`; no tool merges the two, so copy the panel rows and inputs by hand before committing that bank. Then run the [failure discovery](FrontierOR-discovery-plan.md) workflow. Apply the same full time limits and hardware, alternate order, and count distinct verified failure parents per core-hour. Identical nominations shared by several arms contribute one piece of evidence. Preserve independent development, challenge and holdout sets.

## Effect on the rest of the framework

The three modules live in `framework/`, so they change the digest of `deployment.framework_files()`: regenerate deployment profiles after this change. They are not in `automation.framework()` or `round.framework_hashes()`, so plans, race requests and round locks stay valid. No generated solver, gate or submission path imports them. CI runs every arm in a separate job with `fcmaes==2.4.0`; the main test job runs the dependency-free tests only.
