# Independent discovery before a campaign

Use this study when starting a new problem or investigating a plateau. It asks three reviewers to challenge the generator, solver and evidence before the first improvement round. It measures what the old controls miss, especially when scaling a public example changes the winning method.

The study is optional for existing campaigns. A configured study must pass before the campaign proceeds. The study has no promotion authority. Continue to require [distribution calibration](Distribution-calibration.md), [failure discovery](FrontierOR-discovery-plan.md#mandatory-failure-discovery), normal challenger checks and the unopened campaign holdout.

## Run the example

From the repository root on Linux, using the normal discovery environment, run

```sh
root=$(mktemp -d)
python -B examples/independent_discovery_demo.py "$root" --campaign
python -B framework/discovery_study.py verify "$root/study"
python -m json.tool "$root/study/analysis.json" | less
```

The example launches three scripted reviewers, then runs a greedy scheduler and an interval dynamic program through an independent checker. The five cases comprise one control and two pairs from different parents. Each pair changes the revenue of one job. The example then runs the existing campaign with the resulting evidence. It does not need a model account. Use the generated `study-inputs/` files as templates. These tiny cases test the interface only.

## 1. Prepare all three roles before sharing results

Work in a new private directory outside the checkout. The following commands reuse the example inputs in a second study. Replace the input directory with your own when ready.

```sh
src="$root/study-inputs"
work="$root/second-study"
study() { python -B framework/discovery_study.py "$@"; }
study prepare "$work" "$src/brief.json"
study collect "$work" --commands "$src/commands.json" --workers 3 --timeout 120
```

In `brief.json`, put only public data under `public`. Supply `slug`, `statement` and an `examples` array of JSON objects. Optional `checker` text and `sources` references must also be public. Provide a separate `audit` object for the adversarial review. Optional `routes` entries keyed by role may contain `model` and `reasoning_effort`. Your adapter must honor the requested route.

| Role | Information supplied | What a useful proposal establishes |
| --- | --- | --- |
| benchmark | Public packet | A correlation or load regime that scale alone can miss, and a matched comparison to expose it |
| algorithm | Public packet | A different construction that could scale, a counterexample and an equal-work test of repeat starts |
| adversarial | Public packet and audit context | Checks on the reference, distribution, scores, timing and bounds |

Each packet has an inline response schema. For a trusted local reviewer use an argument array or an object mapping all three roles to argument arrays. Each command reads one JSON packet on stdin and writes one JSON reply to stdout. The existing bridge accepts e.g. `["python","-B","framework/discovery_cli.py","codex"]` or the corresponding `claude` command with an installed, authenticated CLI. Confirm that each recipient may see the supplied data. Use a sufficiently long timeout for real reviews.

Alternatively give each independent reviewer only its own packet from `$work`, gather all three replies in one object keyed by role and run `study collect "$work" --responses "$src/replies.json"` in place of command dispatch. Keep notes and temporary files outside the study directory. The system validates fields and packet consistency. It cannot certify fresh reasoning, public provenance, host isolation or the truth of a claim. Use trusted commands, solvers and checkers.

## 2. Freeze the panel and schedules

Read `reviews.json` before designing cases. Document privately which proposals you accepted and why. Use a private generator to build new inputs. Keep its recipe and parent seeds. In the example the design is already available in `$src/plan.json`.

```sh
study freeze "$work" "$src/plan.json"
study run "$work" "$src/plan.json" --job-mib 1024
study verify "$work"
```

**For a real campaign, append `--reserve-bank /absolute/path/to/bank.json` to the freeze command.** The registry supplies protected paths and raw input hashes, plus normalized hashes where available. Include any additional reserved identities in `policy.excluded_sha256`. Keep the actual future campaign panels in separate storage. Never give these cases to the study. A raw digest alone cannot detect a reformatted copy before the corresponding input is opened. Use normalized digests from the original generation step as well. The campaign checks raw overlap on its registry and normalized overlap on inputs as it opens them. It does not open a holdout early to inspect its contents.

The design uses paths relative to its file. Freeze binds measured descriptors, case hashes, sources, checker, objective sense, threshold and schedules to the reviews. A local run re-reads and checks the sources. A change requires a new study. Preserve the printed hashes separately from the study directory.

| Design field | Meaning |
| --- | --- |
| `sense`, `min_gain`, `checker` | `minimize` or `maximize`, positive relative materiality threshold such as `0.03`, and independent Python checker |
| `methods` | Each has a unique `method`, Python `solver`, ordered distinct integer `seeds`, `cpus` of 1 or 2, nominal seconds `budget` and hard per-process `limit`. Supply exactly one start for `base` and at least one challenger. |
| `cases` | Each has unique `case`, input `path`, `family`, `parent`, `partition`, `scale`, `pair` and `variant`. No duplicate raw or normalized content. Never reuse a parent across partitions. |
| `rules` | Map each descriptor to a JSON `path` and `measure`. Paths use field names, zero-based indices or `"*"` for all array members. Use `length`, `value`, `sum`, `mean`, or supply an additional `other` path for `correlation` or `lag_share`. The latter measures how often the first series at index i equals the second at i+1. |
| `policy` | Required fields are described below. Use the populated demo for the JSON shape. |

- Keep historical controls as `partition: control`, `pair: ""`, `variant: control`. For each other pair, use one `anchor` and one `contrast` with the same parent, partition, family and scale. Set `changes[pair]` to the one measured descriptor that differs. Name the protected descriptors in `invariants`. This checks measured features only. Inspect unmeasured differences separately.
- Use `development` for exploration and `confirmation` for fresh draws. Declare `required_scales`, `min_parents` and `required_stages` by partition. Prefer multiple fresh parents. A new search seed on the same input is still one parent. Confirmation becomes development evidence once inspected.
- Use `public_targets` with measured `features` from a public example and positive `normalizers`. For measurements that should survive scaling, compare a load or dependence descriptor separately from size.
- Declare at least one entry in `required_regimes` with `name`, `partition`, `scale`, `feature`, inclusive `min` and `max` (one may be null), `min_parents` and `stages`. Require numeric size coverage as well as a scale label when size is material. Treat extrapolated private sizes as hypotheses.
- Use `method/checked` for a timely accepted answer and `method/stage` for reported stage coverage on such a run. Require a stage on every case only when appropriate. For a specialized method, put its stage on the relevant regime. Requiring every method to succeed everywhere can hide useful rescues.

## 3. Measure what reaches the checker

The local runner executes starts sequentially, alternating method order between cases and retaining the declared seed order. The solver receives `FRONTIEROR_STUDY_SEED` and `FRONTIEROR_STUDY_BUDGET`. Adapt it to consume both. The process limit is enforced separately. A wall time above the nominal budget is flagged. Reaching the hard limit disqualifies the answer.

Optional telemetry is one JSON object per line on solver stderr, e.g. `{"study_stage":"repair"}` or `{"study_candidate":123}`. This is self-reported, bounded by the captured log tail and may be absent on errors. The checker determines the cost. A better transient cost or a transient without a usable answer generates a warning when observed. Neither can win.

For measurements from a trusted external harness, replace `run` with `study import "$work" "$src/measurements.json"`. Provide exactly `design_sha256` from freeze and `rows`. Each row must have exactly the following fields.

```json
{"case":"control-control","method":"base","seed":1,"valid":true,"clean":true,"cost":12,"wall":0.21,"stages":[],"transient":null}
```

Enumerate `study_trials.schedule(design)` on the frozen `design.json`. Its third tuple element supplies the required case, method and seed. Include every failed start. Use null for unavailable wall, cost or transient observations. Keep the original measured files for audit. Import verifies identity, order and consistency, and relies on the harness for timing, source execution and independent checker verdicts. Verification recomputes the analysis without rerunning solvers.

## 4. Read the evidence before choosing the next experiment

- Inspect `analysis.json` for `issues` and `panel.coverage`. Supply all three partitions, measured target coverage and at least one accepted method on each case. An incomplete design can fail at freeze. A completed study with missing observed coverage returns `ready: false`. Check this field even when verification exits successfully.
- Review `contrasts` by method, pair and nominal budget relation. A `control_missed_signal` means a control loss or feasibility loss with no control win or rescue, alongside a confirmation win or rescue in that budget category. This is a reason to investigate the branch. The flag carries no statistical significance claim.
- Check `performance.cases` for ordered 1, 2, 4 and 8 starts when present, and for the entire schedule. Higher gains are better. Divide the signed improvement by the larger of 1 and the absolute base cost. Costs summarize accepted answers. Failure counts and hit rates retain all attempts. The best-of-k hit rate is the fraction of k-subsets of the recorded starts containing a material hit, sampled without replacement. It cannot predict an unseen distribution.
- Nominal work equals CPUs times nominal seconds times starts. Confirm hard limits, CPUs, actual wall and overruns separately. A best result across separate runs or a leave-one-method-out contribution estimates opportunity. Test any proposed combined schedule under a single real deadline before claiming it works.
- Use the four `archives` independently. Similarity uses the best public target score, one divided by one plus mean normalized absolute error. Headroom records checked improvements or rescues. Disagreement compares the best usable answer per method. Sensitivity uses within-method spread and changes in feasibility. The lists retain one representative per parent each. The complete results include losses and failures. Reuse descriptors in [instance search](Instance-search.md) and draw new cases for the campaign.

## 5. Bind the study to the campaign

Copy only the `independent_discovery` object from the verification result into the normal campaign configuration under that same key. The absolute path and manifest hash bind the evidence. Match problem slug and statement, incumbent bytes, checker bytes and objective direction. Keep the configuration pin independently. Stored digests detect drift relative to that pin. They do not authenticate the evidence producer.

Run [the normal campaign](FrontierOR-discovery-plan.md). An unready study stops it before building or opening a holdout. Informed reviewers and the builder receive a summary. Blind reviewers receive no study summary. The campaign retains a replayable copy of the records. Keep it private. Old automatic workflow locks include framework source identities. Use their original checkout for historical replay and freeze a new configuration for a changed framework.
