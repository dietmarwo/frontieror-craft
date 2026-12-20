# Stage 1 checker reports without an objective

The default supervised round requires the published checker to report `feasible: true` and a matching `computed_objective_value`. If the published Stage 1 checker confirms feasibility but omits the objective field, add `"stage1_floor_only": true` to that task's local `inputs/<slug>/task.json` before preparing the qualification deployment or generating requests. Use a fresh workspace if the task has already been bound to a deployment or request. The opt-in applies to that task alone.

The automatic workflow requests and selects a floor program. The standalone submission invokes `floor(instance)` once. The source still defines the standard `improve` function, which can have an empty body. The floor must compute and return a finite numeric `objective_value` from the instance and its decisions, in the task's original units. If checker assets prevent embedding the published checker, the runtime also needs a self-contained generated `validate(instance, answer)` that independently checks the claim. The external published checker still runs on the selected output during trials and replay.

Every trial and archive preflight requires the original published checker to exit successfully and report JSON with `feasible: true`. An absent `computed_objective_value` records `feasibility-only` evidence. A field with a numeric value must match the published claim; the wrapper adopts the checker's value once before it publishes. False or malformed verdicts and null, boolean, nonfinite, or mismatched computed values fail the gate. The handoff identifies floor-only tasks and their observed objective evidence. The recommendation gate judges this task's stress logs as floor-only runs; its `cost` and yardstick still need independent evidence. A feasibility-only report leaves the objective as a solver claim and provides no basis for quality ranking.

Use the organizer checker as downloaded. The submission workflow rejects rehearsal adapter reports. Use the standard strict workflow when the published checker supplies an objective on every successful report.

## What the operator sees

1. Run the ordinary starter intake. The JSON field `checker_intake` in the intake command and in `qualification.py prepare` summarizes each published checker. The source inspection never imports or executes it. It looks for serialized report keys in Python source up to 1 MiB and stops with `inconclusive` at a fixed analysis work limit. `field-referenced` means the key appears in a possible report, even if a branch sets it to null. `field-not-found` and `inconclusive` both need a real trial. Dynamic code, helper modules and mixed report shapes can defeat source analysis. No source hint changes task policy.
2. Run the first floor through the normal workflow. Inspect `checker_runtime` in the automatic result or in `python -B framework/qualification.py status WORK`. The status command uses completed trial records with checked hashes. Each independently observed verdict has a `checker_status` in the trial rows. `unverified` means that no usable checker observation has been recorded.
3. If `recommendation` is `stage1_floor_only`, inspect the objective formula and the original report. The recommendation requires a qualification deployment, at least one independently confirmed omission and no conflicting checker observations. It does not waive any other error. In particular, repair a slow or failing floor before relying on it. Set the task flag only in fresh inputs and prepare again. Confirm the resulting floor selection and its evidence in the handoff.
4. A rejected proposal sometimes never reaches the output file. The local floor trial can submit that proposal separately to the original checker for diagnosis. When a supervised full candidate trial exits with code 1 and no solution, a local diagnostic floor replay can take up to 10 additional seconds plus the external check. Neither path changes a failed trial to a pass. Neither relies on messages printed by the solver. A crash, timeout or absent proposal alone cannot establish the checker contract.

| Runtime observation | Meaning and action |
|---|---|
| `computed` | The checker recomputed the value and the published claim agrees. Keep normal selection. |
| `missing-objective` | A feasible report omitted the canonical field. Review the recommendation above. |
| `feasibility-only` | The explicitly enabled fallback accepted a missing field. No objective ranking is allowed. |
| `null-objective`, `malformed-objective`, `objective-mismatch` | The field exists but is null, has the wrong type, or differs numerically. Investigate the checker and the submitted decisions. |
| `alternate-objective-key`, `invalid-reported-objective` | Inspect the actual schema. A similar top-level key, a nested `computed_objective_value` or an inconsistent echo of the claim is unsafe evidence for a downgrade. Once a task explicitly enables `stage1_floor_only`, neither a similar key nor the echo blocks its feasibility-only floor. |
| `malformed-report`, `malformed-verdict`, `invalid-claim`, `infeasible`, `rehearsal-adapter` | Resolve the indicated defect. Invalid JSON and duplicate keys are malformed. A nonfinite computed objective is `malformed-objective`. A nonfinite number in any other field is ignored. |
| `mixed` | Inspect the per-status counts and trial rows. No automatic fallback recommendation. |

### A feasible verdict that lists violations

The evaluator follows the checker's `feasible` verdict, so the wrapper and the external gate do the same. A report with `feasible: true` is never rejected because of its `violations` field, whatever its type. An empty, null or absent value is ordinary. Any other value adds `checker_warning: feasible-with-violations` to the trial row. `checker_runtime` then counts it under `warnings`, withholds the floor-only recommendation, and the handoff lists it under the task's risks. Read the checker and the report before the upload: a note or a per-category count of zero is harmless, a real violation under a true verdict is a checker defect to raise with the organizers.

## Numerical comparison

The normal wrapper and the floor-only wrapper can replace the proposed claim with a finite checker recomputation and recheck the same decisions once. Each publishes only on a consistent feasible verdict. The external gate requires equality when a computed value is present. No global absolute or relative tolerance is applied. Preserve required integer types, units, decision order and the checker's summation order. Never round an objective for display before submitting it. With sidecar assets compare the generated validator to the external checker on public instances.

The assembled runtime and framework hashes changed. Keep older builds with their exact checkout for replay. Prepare a fresh profile, workspace, requests and lock for the new version.
