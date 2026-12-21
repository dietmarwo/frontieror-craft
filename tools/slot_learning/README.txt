Learning from one upload across independent problems
=====================================================

Optional offline tools tested with frontieror-craft 431ed0208a9cd9e4c6a4e0d7e148427d4bdedd9f.
Extract at the repository root. The only added directory is tools/slot_learning.
No framework code, recommendation gates, competition code, quota, or submit command
changes. Only the separately prepared competition ZIP is for the portal.

Run from the repository root with Python 3.12 or newer
    python -B -m unittest discover -s tools/slot_learning -v
    python -B tools/slot_learning/plan_slot.py CANDIDATE.zip WORK/ledger.json request.json > frozen.json

CANDIDATE.zip must be the exact file that will be uploaded. When round.py submit uploads,
pass the round workspace WORK instead of a ZIP: the planner then hashes the archive exactly as
round.py submit packages it. A ZIP rebuilt by hand with the same solvers has a different hash,
and the review refuses it after the upload. For a phone upload, the ledger entry must carry the
SHA-256 of the uploaded ZIP as archive_sha256 and the solve.py hashes as algorithms.

Prepare one explicit baseline per problem from completed ledger entries. Use exact full
submission IDs. The example is synthetic. Replace all IDs and hypotheses, include every
problem in the candidate, and set the actual number of slots remaining in the decision
window and your chosen reserve. Confirm the quota and deployment externally.
The context is an operator-supplied identity for the stage, round, instance set, scoring
reference, budget, runtime image, exact package pins and evaluator. Only reuse a context
when comparable. Never assign the same context to different rounds solely to obtain deltas.

{
  "stage": "qualification",
  "remaining": 2,
  "reserved": 1,
  "context": "example-round-set-image-pins-budget",
  "contexts": {
    "101": "example-round-set-image-pins-budget",
    "102": "example-round-set-image-pins-budget"
  },
  "problems": {
    "inventory": {"baseline_id": "101", "hypothesis": "Combined orders reduce cost"},
    "shuttle": {"baseline_id": "102", "hypothesis": "Repair avoids missing plans"},
    "routing": {"baseline_id": "101"}
  }
}

The archive inventory and baseline ledger decide which solvers changed. A different
solver needs one explicit hypothesis, a control has none. The planner checks the
candidate ZIP and refuses testing probes unless the declared stage is testing. The stage,
remaining and reserved are what the operator declares; nothing checks them against the portal.
It does not validate local quality. Use normal safety, preflight and stage rules separately.
Submit only via the normal operator workflow. Keep private results outside the repository.

frozen.json carries plan_sha256 over every planned value except the candidate ID and the
candidate's context. Do not edit it. After the upload has completed:
    python -B tools/slot_learning/slot_review.py WORK/ledger.json frozen.json \
        --candidate-id EXACT_ID [--candidate-context ACTUAL_CONTEXT] > results.json
Pass --candidate-context only if the deployment differed from the plan; the comparison then
reports deployment_context_changed and gives no score changes. The review refuses a plan whose
baselines, hypotheses, contexts, hashes, stage, changes or controls were edited after planning,
a candidate that did not complete, and solver hashes that contradict the planned controls.

Review exact private row names and errors before means. A zero is labelled and counts
if it is a numeric score with no failure. mean_private_score_change is the unweighted mean of
the matched private rows' score changes, candidate minus baseline (higher is better), over
private_rows rows. It is not a change of the overall portal score. Missing, duplicate
or failed rows do not become zeros. Releases with different row sets can show comparable
overlap only. Unchanged code is a control. Movement on controls suggests timing, reference
or evaluation changes, and cannot be subtracted mechanically from other problems.
The ledger and context declarations must be trusted. No hidden-instance data are needed.

Scarce slots
------------
1. With no existing scored reference, establish a reliable coverage baseline first.
2. Prioritize zero risks, reproducible effects and changes whose outcome would alter the
   next decision. Combine independent problem changes into the same archive. Leave other
   solvers untouched. Do not change shared pins while attributing code effects.
3. Reuse the best comparable baseline per problem. Freeze improvements and rerun noisy
   questions alongside other independent work. Changes within a problem are one bundle.
4. If a later submission must consolidate winners, reserve its slot up front. When only
   that slot remains, do not spend it on an experiment. Use the existing verified release
   workflow. There is no automatic champion change or auto-submission in this tool.
