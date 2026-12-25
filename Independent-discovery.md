# Independent discovery before a campaign

Use this study when starting a new problem or investigating a plateau. It asks three reviewers to challenge the generator, solver and evidence before the first improvement round. It measures what the old controls miss, especially when scaling a public example changes the winning method.

**The usual mistake it guards against.** Test cases that are too small or too regular make different solvers look equal. The equal results are then read as "near the optimum". The study therefore asks an author who has seen no solver to build realistic cases, compares old and new cases, and says in plain words when the old ones could not show a difference.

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

## The short form

One problem, one incumbent, one or two challengers. With 14 new cases (28 if the author names a contrast), one public example and two methods with a 60-second limit, the runs take half an hour (an hour). Ten of the new cases are large; `--fresh-large 2` cuts the time in half and shows large gaps only.

```sh
study() { python -B framework/discovery_study.py "$@"; }
bank() { python -B framework/discovery_bank.py "$@"; }
study brief "$round/inputs/SLUG" brief.json          # public texts, examples and checker of the task
study prepare "$work" brief.json                     # then get one reply per role
study collect "$work" --responses replies.json
bank request "$work" "$ask"                          # give $ask/request.md to an author who knows no solver
bank check "$ask" reply.py                           # the author can run this too
bank build "$work" reply.py "$cases" --methods methods.json --sense minimize --control old-case.json
study freeze "$work" "$cases/plan.json"              # prints the number of starts and the minutes
study run "$work" "$cases/plan.json"                 # after an interruption add --resume
```

`methods.json` is the `methods` list of the plan. Paths in it are relative to that file. The incumbent is `base`. The `limit` includes start-up and exit, so keep it above the `budget`. Useful challengers are the incumbent itself with a longer limit, which shows whether it stops too early, and a solver of another kind.

```json
[
  {"method": "base", "solver": "current.py", "seeds": [1], "cpus": 2, "budget": 52, "limit": 60},
  {"method": "longer", "solver": "current.py", "seeds": [1], "cpus": 2, "budget": 230, "limit": 240},
  {"method": "other", "solver": "other.py", "seeds": [1], "cpus": 2, "budget": 52, "limit": 60}
]
```

Read `notes` and `room` in the result first. The sections below explain each step.

## 1. Prepare all three roles before sharing results

Work in a new private directory outside the checkout. The following commands reuse the example inputs in a second study. Replace the input directory with your own when ready.

```sh
src="$root/study-inputs"
work="$root/second-study"
study() { python -B framework/discovery_study.py "$@"; }
study prepare "$work" "$src/brief.json"
study collect "$work" --commands "$src/commands.json" --workers 3 --timeout 120
```

`study brief TASK_FOLDER brief.json` writes the brief for a normalized task folder, with the input and output format, the objective and the time limits in the statement. Add `--audit audit.json` for the adversarial reviewer. A campaign that binds the study needs exactly this statement.

In a brief of your own, put only public data under `public`. Supply `slug`, `statement` and an `examples` array of JSON objects. Optional `checker` text and `sources` references must also be public. Provide a separate `audit` object for the adversarial review. Optional `routes` entries keyed by role may contain `model` and `reasoning_effort`. Your adapter must honor the requested route.

| Role | Information supplied | What a useful proposal establishes |
| --- | --- | --- |
| benchmark | Public packet | A correlation or load regime that scale alone can miss, and a matched comparison to expose it |
| algorithm | Public packet | A different construction that could scale, a counterexample and an equal-work test of repeat starts |
| adversarial | Public packet and audit context | Checks on the reference, distribution, scores, timing and bounds |

Each packet has an inline response schema. For a trusted local reviewer use an argument array or an object mapping all three roles to argument arrays. Each command reads one JSON packet on stdin and writes one JSON reply to stdout. The existing bridge accepts e.g. `["python","-B","framework/discovery_cli.py","codex"]` or the corresponding `claude` command with an installed, authenticated CLI. Confirm that each recipient may see the supplied data. Use a sufficiently long timeout for real reviews.

Alternatively give each independent reviewer only its own packet from `$work`, gather all three replies in one object keyed by role and run `study collect "$work" --responses "$src/replies.json"` in place of command dispatch. Keep notes and temporary files outside the study directory. The system validates fields and packet consistency. It cannot certify fresh reasoning, public provenance, host isolation or the truth of a claim. Use trusted commands, solvers and checkers.

## 2. Get realistic test cases

`bank request STUDY FOLDER` writes `request.md` with the public material and the benchmark review, the complete examples and the checker. It contains neither the audit context nor the other two reviews. Give it to an author who has not seen a solver, an old test case or a result. The reply is one Python module with

- `generate(seed, scale, contrast)`, which returns one `medium` or `large` instance,
- `witness(seed, scale, contrast)`, which returns a feasible solution or `None`,
- the descriptors that define size, similarity to the public examples and scarcity.

`bank build` draws the seeds itself, so an author cannot pick convenient cases. It refuses a reply if

- the same seed gives another instance, or two cases are equal,
- the fields differ from the public format,
- the published checker rejects a witness,
- a large case is smaller than a public example or not larger than every medium one,
- a case equals a public example or an old control,
- a large case misses the declared scarcity,
- a contrast changes anything but the declared descriptor.

The message names the case and the reason. Send it back to the author. `build` writes nothing unless freeze would accept the plan. The result holds the cases, the solvers, the checker, `plan.json` and `bank.json` with all measured descriptors. **Look at `bank.json` before you go on:** the sizes and the reasons for them, the similarity descriptors next to the public values, and the cases without a witness. The checks show that the cases keep the contract. Whether they resemble the hidden inputs stays a judgment.

The request asks the author to keep the proportions of the public examples when enlarging them, and to include options that pay only when many parts share their fixed cost. Solvers that change one part at a time never open such an option, and this shows on large instances only.

`--fresh` and `--fresh-large` set the medium and large confirmation draws (2 and 10), `--explore` the development draws per scale (1). The gap between two good solvers varies from case to case by more than its average, so decide between them on about ten large cases, each at the full time limit. With two methods, one start each and 60 seconds, these ten take 20 of the 30 minutes of the whole panel. Set `--fresh-large 2` for a quick look at large gaps only. A build with the same `--seed` and `--explore` and more confirmation draws keeps the earlier cases and adds new ones. Freeze it in a new study, and treat the cases you have already looked at as development cases. `--control FILE` adds an old test case. The public examples are always controls. `--seed` repeats earlier draws. The author's module is trusted local code. It runs in a separate process with a time limit, without a sandbox.

## 3. Freeze the panel and schedules

You can also write `plan.json` by hand. Then read `reviews.json` before designing cases, document privately which proposals you accepted and why, and keep the recipe and parent seeds of your generator. In the example the design is already available in `$src/plan.json`.

```sh
study freeze "$work" "$src/plan.json"
study run "$work" "$src/plan.json" --job-mib 1024
study verify "$work"
```

**For a real campaign, append `--reserve-bank /absolute/path/to/bank.json` to the freeze command.** The registry supplies protected paths and raw input hashes. It normally holds no normalized hashes, and freeze does not open the protected inputs, so a reformatted copy of one is found only when the campaign opens it. Include any additional reserved identities in `policy.excluded_sha256`. Keep the actual future campaign panels in separate storage. Never give these cases to the study. Add normalized digests from the original generation step to `policy.excluded_sha256` to find such a copy at freeze. The campaign checks raw overlap on its registry and normalized overlap on inputs as it opens them. It does not open a holdout early to inspect its contents.

The design uses paths relative to its file. Freeze binds measured descriptors, case hashes, sources, checker, objective sense, threshold and schedules to the reviews. A local run re-reads and checks the sources. A change requires a new study. Preserve the printed hashes separately from the study directory. Freeze also prints the number of starts and their total time: `nominal_minutes` with every start at its budget, `limit_minutes` with every start at its limit.

| Design field | Meaning |
| --- | --- |
| `sense`, `min_gain`, `checker` | `minimize` or `maximize`, positive relative materiality threshold such as `0.03`, and independent Python checker |
| `methods` | Each has a unique `method`, Python `solver`, ordered distinct integer `seeds`, `cpus` of 1 or 2, nominal seconds `budget` and hard per-process `limit`. Supply exactly one start for `base` and at least one challenger. |
| `cases` | Each has unique `case`, input `path`, `family`, `parent`, `partition`, `scale`, `pair` and `variant`. No duplicate raw or normalized content. Never reuse a parent across partitions. |
| `rules` | Map each descriptor to a JSON `path` and `measure`. Paths use field names, zero-based indices or `"*"` for all array members. A `"*"` also takes all members of an object, ordered by their keys with numbers in numeric order. A `"+"` gives the total of the members instead, for example one total per day. Use `length`, `value`, `sum`, `mean`, `max` or `cv` (standard deviation divided by the mean), or supply an additional `other` path for `ratio` (sum divided by sum), `correlation` or `lag_share`. The latter measures how often the first series at index i equals the second at i+1. `quotient` divides the product of the rules in `over` by the product of the rules in `under`, for example needed vehicle time by fleet size times horizon. |
| `generator` | Optional path of the program that made the cases. Freeze records its hash. |
| `policy` | Required fields are described below. Use the populated demo for the JSON shape. |

- Keep historical controls as `partition: control`, `pair: ""`, `variant: control`. A fresh draw without a partner has `pair: ""` and `variant: single`. In a pair, use one `anchor` and one `contrast` with the same parent, partition, family and scale. Set `changes[pair]` to the one measured descriptor that differs. Name the protected descriptors in `invariants`. This checks measured features only. Inspect unmeasured differences separately.
- Use `development` for exploration and `confirmation` for fresh draws. Declare `required_scales`, `min_parents` and `required_stages` by partition. Prefer multiple fresh parents. A new search seed on the same input is still one parent. Confirmation becomes development evidence once inspected.
- Use `public_targets` with measured `features` from a public example and positive `normalizers`. For measurements that should survive scaling, compare a load or dependence descriptor separately from size.
- Declare at least one entry in `required_regimes` with `name`, `partition`, `scale`, `feature`, inclusive `min` and `max` (one may be null), `min_parents` and `stages`. Require numeric size coverage as well as a scale label when size is material. Treat extrapolated private sizes as hypotheses.
- Use `method/checked` for a timely accepted answer and `method/stage` for reported stage coverage on such a run. Require a stage on every case only when appropriate. For a specialized method, put its stage on the relevant regime. Requiring every method to succeed everywhere can hide useful rescues.

## 4. Measure what reaches the checker

The local runner executes starts sequentially, alternating method order between cases and retaining the declared seed order. The solver receives `FRONTIEROR_STUDY_SEED` and `FRONTIEROR_STUDY_BUDGET`. Adapt it to consume both. The process limit is enforced separately. A wall time above the nominal budget is flagged. Reaching the hard limit disqualifies the answer. A solver which ignores the seed repeats the same search, so its starts show timing noise only.

Every finished start is written to `STUDY.partial` next to the study folder. After an interruption, continue with `study run "$work" "$cases/plan.json" --resume`. The start that was running is measured again, finished ones are not, and the record counts the restarts. Without `--resume` a partial file with finished starts stops the run, and a second `run` or `import` of the same study is refused while one is active. The file is removed once the study is complete.

Optional telemetry is one JSON object per line on solver stderr, e.g. `{"study_stage":"repair"}` or `{"study_candidate":123}`. Stage names contain no `/`, and `checked` is reserved; other lines are ignored. Only the last 2,000 characters of the solver log are kept, so a solver that prints much should repeat its stages at the end. The values are self-reported and may be absent on errors. The checker determines the cost. A better transient cost or a transient without a usable answer generates a warning when observed. Neither can win.

For measurements from a trusted external harness, replace `run` with `study import "$work" "$src/measurements.json"`. Provide exactly `design_sha256` from freeze and `rows`. Each row must have exactly the following fields.

```json
{"case":"control-control","method":"base","seed":1,"valid":true,"clean":true,"cost":12,"wall":0.21,"stages":[],"transient":null}
```

Enumerate `study_trials.schedule(design)` on the frozen `design.json`. Its third tuple element supplies the required case, method and seed. Include every failed start. Use null for unavailable wall, cost or transient observations. Keep the original measured files for audit. Import verifies identity, order and consistency, and relies on the harness for timing, source execution and independent checker verdicts. Verification recomputes the analysis without rerunning solvers.

## 5. Read the evidence before choosing the next experiment

- Start with `notes`, plain statements that `verify` and the campaign repeat. `room` gives the numbers behind them for each partition: the cases on which any method gained at least `min_gain`, counted per case and per independent parent, the median and largest gain, and the failures of the incumbent. **No room on fresh cases does not mean that the incumbent is near the optimum.** It can also mean that the cases are easy or that all methods share a weakness.
- Inspect `analysis.json` for `issues` and `panel.coverage`. Supply at least one accepted method on each case. Freeze already refuses a design without all three partitions, scales, a target regime or a comparable public descriptor. A completed study with missing observed coverage returns `ready: false`. Check this field even when verification exits successfully.
- Review `contrasts` by method, pair and nominal budget relation. `control_missed_signal` lists the budget categories in which confirmation cases show a material win or a rescue and no control does. `controls` says whether the controls spoke against the method (`loss`) or showed no difference (`flat`). Differences below `min_gain` count as flat. This is a reason to investigate the branch. The flag carries no statistical significance claim.
- Check `performance.cases` for ordered 1, 2, 4 and 8 starts when present, and for the entire schedule. Higher gains are better. Divide the signed improvement by the larger of 1 and the absolute base cost. Costs summarize accepted answers. Failure counts and hit rates retain all attempts. The best-of-k hit rate is the fraction of k-subsets of the recorded starts containing a material hit, sampled without replacement. It cannot predict an unseen distribution.
- Nominal work equals CPUs times nominal seconds times starts. Confirm hard limits, CPUs, actual wall and overruns separately. A best result across separate runs or a leave-one-method-out contribution estimates opportunity. Test any proposed combined schedule under a single real deadline before claiming it works.
- Use the four `archives` independently. Similarity uses the best public target score, one divided by one plus mean normalized absolute error. Headroom records checked improvements or rescues. Disagreement compares the best usable answer per method. Sensitivity uses within-method spread and changes in feasibility. The lists retain one representative per parent each. The complete results include losses and failures. Reuse descriptors in [instance search](Instance-search.md) and draw new cases for the campaign.

## 6. Bind the study to the campaign

Copy only the `independent_discovery` object from the verification result into the normal campaign configuration under that same key. The absolute path and manifest hash bind the evidence. Match problem slug and statement, incumbent bytes, checker bytes and objective direction. Keep the configuration pin independently. Stored digests detect drift relative to that pin. They do not authenticate the evidence producer.

Run [the normal campaign](FrontierOR-discovery-plan.md). An unready study stops it before building or opening a holdout. Informed reviewers and the builder receive a summary. Blind reviewers receive no study summary. The campaign retains a replayable copy of the records. Keep it private. Old automatic workflow locks include framework source identities. Use their original checkout for historical replay and freeze a new configuration for a changed framework.
