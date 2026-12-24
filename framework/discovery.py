"""Budgeted pre-upload discovery. Run trusted adapters locally or replay their evidence."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

import distribution_calibration as distribution
import failure_discovery
from discovery_gap import ARCHITECTURE_BRIEF, CompetitiveGap
from discovery_gate import assess, _safety_issues
from discovery_reviews import ROLES, dispatch, packets, rank
from discovery_profiles import resolve


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(value):
    return (json.dumps(value, allow_nan=False, sort_keys=True, indent=2) + "\n").encode()


def read(path):
    return json.loads(path.read_bytes(), object_pairs_hook=strict_object)


def strict_object(pairs):
    require(len({key for key, _ in pairs}) == len(pairs), "duplicate JSON object keys")
    return dict(pairs)


def invoke(command, packet, timeout):
    require(isinstance(command, list) and command and all(isinstance(x, str) for x in command),
            "expected a command argument list")
    proc = subprocess.run(command, input=encode(packet), stdout=subprocess.PIPE,
                          timeout=timeout, check=True)
    return json.loads(proc.stdout, object_pairs_hook=strict_object)


def panel_signature(rows):
    signature = []
    inputs = {}
    for row in rows:
        sha = row["input_sha256"]
        require(re.fullmatch("[0-9a-f]{64}", sha), "invalid input hash")
        require(inputs.setdefault(sha, row["case"]) == row["case"], "aliased input")
        signature.append([row[k] for k in ("case", "family", "seed", "limit", "input_sha256")])
    return sorted(signature)


class Session:
    """One directory per campaign. Verification replays the decisions without adapters."""
    def __init__(self, root, verify=False):
        self.root = Path(root).resolve()
        self.verify = verify
        self.files = {}
        self.panels = {}
        self.checker = None
        self.used = set()
        self.distribution = None
        self.distribution_receipt = None
        self.profile_rows = {}
        self.witnesses = []
        self.active_witnesses = []
        self.input_content = {}
        self.study_inputs = set()
        self.study = None
        self.unsafe_runs = {}

    def record(self, name, data):
        path = self.root / name
        if self.verify:
            require(not path.is_symlink(), f"linked campaign record {name}")
            require(path.read_bytes() == data, f"changed record {name}")
        else:
            with path.open("xb") as stream:
                stream.write(data)
        self.files[name] = digest(data)

    def exchange(self, key, call):
        name = key + ".json"
        result = read(self.root / name) if self.verify else call()
        self.record(name, encode(result))
        return result

    def snapshot(self, key, source):
        name = key + ".py"
        data = ((self.root / name) if self.verify else Path(source)).read_bytes()
        compile(data, name, "exec")
        self.record(name, data)
        return name

    def bind_input_content(self, panel, rows, content):
        distribution.verify_content(rows, content)
        if panel == "calibration:0":
            require(content == self.distribution["content_sha256"], "calibration input content changed")
        for sha, normalized in content.items():
            require(not self.study_inputs.intersection((sha, normalized)),
                    "study input reused in campaign")
            require(self.input_content.setdefault(normalized, (panel, sha)) == (panel, sha),
                    "equivalent JSON input reused across panels")

    def record_safety(self, key, evidence, reference_limit=None):
        """Keep failed observations by exact source, independently of paired ranking."""
        for row in evidence["rows"]:
            for arm in ("base", "trial"):
                if arm == "trial" and reference_limit not in (None, row["limit"]):
                    continue  # No official run has the longer time of a failure reference.
                issues = _safety_issues(row[arm], row["limit"])
                if issues:
                    source = evidence[arm + "_sha256"]
                    self.unsafe_runs.setdefault(source, []).append(dict(
                        record=key, arm=arm, case=row["case"], seed=row["seed"], limit=row["limit"], issues=issues))

    def evaluate(self, key, phase, number, base, trial, *, profile=None):
        cfg = self.cfg
        screen = phase == "failure"
        panel = ("failure:1" if screen else "holdout:0" if phase == "calibration_holdout"
                 else f"{phase}:{number}")
        cpus = cfg.get("panel_cpus", {}).get(panel, cfg.get("cpus", 1))
        require(type(cpus) is int and cpus in (1, 2), "invalid panel CPU count")
        request = dict(problem=cfg["problem"], phase=phase, round=number, cpus=cpus,
                       base=str(self.root / base), trial=str(self.root / trial))
        if self.distribution is not None:
            request["distribution_calibration"] = cfg["distribution_calibration"]["sha256"]
        if screen and "reference_limit" in cfg["failure_discovery"]:
            request["reference_limit"] = cfg["failure_discovery"]["reference_limit"]
            require(self.quiet_policy is None, "quiet replay requires matched limits")
        for option in ("host_cpus", "job_mib"):
            if option in cfg:
                request[option] = cfg[option]
        if self.quiet_policy is not None:
            request["quiet_acceptance"] = self.quiet_policy
            require(str(cpus) in self.quiet_policy["cpu_lanes"], "quiet acceptance has no lane for this panel")
        require(request.get("host_cpus", cpus) >= cpus, "host budget smaller than worker")
        structural = self.distribution is not None and self.distribution["policy"]["mode"] == "structural"

        def capture():
            observations = {}
            if self.distribution is not None:
                bank = Path(cfg["distribution_calibration"]["bank"]).resolve()
                observations = distribution.observe_panel(bank, self.distribution, panel)
                self.bind_input_content(panel, self.distribution["panels"][panel],
                                        observations["content_sha256"])
            result = invoke(cfg["evaluate_command"], request, self.timeout)
            require(not observations.keys() & result.keys(), "observations must come from the case bank")
            return result | observations

        evidence = self.exchange(key, capture)
        require(self.quiet_policy is not None or "quiet_acceptance" not in evidence,
                "quiet acceptance evidence without a configured policy")
        for arm, name in (("base", base), ("trial", trial)):
            require(evidence[f"{arm}_sha256"] == self.files[name] ==
                    digest((self.root / name).read_bytes()), "solver drift")
        checker = evidence["checker_sha256"]
        require(re.fullmatch("[0-9a-f]{64}", checker) and checker ==
                cfg.get("checker_sha256", checker), "unexpected checker")
        if self.checker is None:
            self.checker = checker
        require(checker == self.checker, "checker changed")
        rows = evidence["rows"]
        if self.distribution is not None:
            expected = self.distribution["panels"].get(panel)
            require(expected is not None and distribution.signature(rows) == expected,
                    f"{panel} differs from the calibrated panel")
            self.bind_input_content(panel, rows, evidence["content_sha256"])
        if structural:
            distribution.verify_structure(self.distribution["policy"], rows, evidence["structural_features"])
        if screen:
            policy = cfg["failure_discovery"]
            verdict = failure_discovery.classify(
                rows, sense=self.policy.get("sense", "minimize"), min_gain=policy["min_gain"],
                min_cases=policy.get("min_cases", 1), reference_limit=policy.get("reference_limit"),
                strata=self.strata if self.distribution is not None else None)
        elif profile is not None:
            policy = self.distribution["policy"]
            share = {"min_share": policy["min_share"]} if "min_share" in policy else {}
            verdict = distribution.compare(profile, rows, policy["sense"], **share)
            self.profile_rows[(phase, profile["id"])] = rows
        else:
            verdict = assess(rows, **self.policy)
            require(verdict["pairs"] == len(rows) > 0, "invalid evidence or policy")
        if self.quiet_policy is not None:
            from discovery_replay import _verdict
            from quiet_acceptance import enforce

            enforce(self.quiet_policy, request, evidence, _verdict)
        sig = panel_signature(rows)
        if screen:
            require(digest(encode(sig)) == policy["panel_sha256"], "unplanned failure panel")
        elif profile is None and self.distribution is None:
            require(len(sig) == cfg["panel_sizes"][panel], f"incomplete {panel}")
            if "panel_sha256" in cfg:
                require(digest(encode(sig)) == cfg["panel_sha256"][panel], "unplanned panel")
        if panel in self.panels:
            require(self.panels[panel] == sig, "different challenger panels")
        else:
            hashes = {r[-1] for r in sig}
            require(hashes.isdisjoint(self.used), "input reused across panels")
            self.used.update(hashes)
            self.panels[panel] = sig
        if phase == "holdout" and self.distribution is not None:
            matched = distribution.assess_holdout(rows, self.witnesses, self.policy)
            verdict["matched_distribution"] = matched
            if not matched["promote"]:
                verdict.update(promote=False, mode=None)
                verdict["reasons"].append("Matched holdout did not substantiate the witnessed strata")
        if phase in ("development", "challenge") and self.distribution is not None:
            matched = distribution.assess_matched(rows, self.active_witnesses, self.policy, complete=False)
            verdict["matched_distribution"] = matched
            if not matched["promote"]:
                verdict.update(promote=False, mode=None)
                verdict["reasons"].append("Paired gains did not pass in the witnessed strata")
        if screen or phase in ("development", "challenge", "holdout"):
            self.record_safety(key, evidence, request.get("reference_limit"))
        if phase != "holdout" or self.distribution is None:
            self.record(key + "-decision.json", encode(verdict))
        return verdict

    def bind_study(self, original):
        if "independent_discovery" in self.cfg:
            from discovery_study import bind

            self.study = bind(self, original)

    def calibrate(self, original):
        """Pin the full panel registry, then check historical solver responses if supplied."""
        name = "distribution-calibration.json"
        cfg = self.cfg
        block = cfg.get("distribution_calibration")
        require(isinstance(block, dict) and isinstance(block.get("bank"), str)
                and Path(block["bank"]).is_absolute(),
                "a pinned distribution_calibration bank is required")
        if self.verify:
            previous = read(self.root / name)
            require(previous["base_sha256"] == self.files[original], "solver drift from calibration")
            manifest = previous["manifest"]
        else:
            manifest = distribution.read_bank(Path(block["bank"]).resolve())
        self.distribution = distribution.prepare(manifest, cfg)
        require(self.study_inputs.isdisjoint(row["input_sha256"]
                for panel in manifest["panels"].values() for row in panel),
                "study input reused in calibrated bank")
        self.bind_input_content("calibration:0", manifest["panels"]["calibration:0"],
                                manifest["content_sha256"])
        policy = manifest["policy"]
        self.strata = {distribution.stratum(row) for row in policy["strata"]}
        self.profile_sources = {}
        for profile in policy.get("profiles", []):
            profile_id = profile["id"]
            paths = block["solvers"][profile_id]
            pair = tuple(self.snapshot(f"distribution-{profile_id}-{arm}", paths[arm])
                         for arm in ("base", "trial"))
            require(tuple(self.files[source] for source in pair) ==
                    (profile["baseline_sha256"], profile["trial_sha256"]),
                    f"calibration solver drift in {profile_id}")
            self.profile_sources[profile_id] = pair
        results = self.response_profiles("calibration")
        paired = self.joint_responses("calibration")
        self.distribution_receipt = {
            "mode": policy["mode"],
            "allow": all(result["match"] for result in results) and (paired is None or paired["match"]),
            "sha256": block["sha256"], "profiles": results, "base_sha256": self.files[original],
            "problem_sha256": digest(encode(cfg["problem"])),
            "sense": self.policy.get("sense", "minimize"),
        }
        if paired is not None:
            self.distribution_receipt["joint"] = paired
        self.record(name, encode({"manifest": manifest, **self.distribution_receipt}))
        return self.distribution_receipt["allow"]

    def joint_responses(self, phase):
        """Per-input check of the response vector; None where the policy does not ask for it."""
        policy = self.distribution["policy"]
        return distribution.joint(policy, {
            profile["id"]: self.profile_rows.get((phase, profile["id"]), [])
            for profile in policy.get("profiles", [])
        })

    def response_profiles(self, phase):
        return [
            self.evaluate(f"distribution-{phase}-{profile['id']}", phase, 0,
                          *self.profile_sources[profile["id"]], profile=profile)
            for profile in self.distribution["policy"].get("profiles", [])
        ]

    def run(self, cfg, *, screen_only=False):
        if not self.verify:
            self.root.mkdir(mode=0o700, parents=True, exist_ok=False)
        self.cfg = cfg
        self.record("config.json", encode(cfg))
        # Historical campaigns may be replayed, with the exact formats they recorded.
        modern = not self.verify or "distribution_calibration" in cfg
        mode_file = self.root / "mode.json"
        screened = modern or mode_file.exists()
        if screened:
            failure_discovery.validate(cfg.get("failure_discovery"))
            require("checker_sha256" in cfg, "pin checker_sha256 before screening")
            mode = {"screen_only": screen_only}
            self.record("mode.json", encode(mode | {"schema": 2} if modern else mode))
        problem = cfg["problem"]
        require(isinstance(problem["slug"], str) and problem["slug"], "missing slug")
        self.timeout = cfg.get("timeout", 1800)
        cap = cfg.get("max_rounds", 6)
        patience = cfg.get("patience", 3)
        width = cfg.get("max_candidates", 2)
        require(all(type(n) is int and n > 0 for n in (cap, patience, width, self.timeout)),
                "budgets must be positive integers")
        require(type(cfg.get("cpus", 1)) is int and cfg.get("cpus", 1) in (1, 2),
                "expected one or two CPUs")
        roles = cfg.get("roles", {})
        require(isinstance(roles, dict) and set(roles) <= set(ROLES), "unknown review role")
        for key in ("host_cpus", "job_mib", "review_workers"):
            require(type(cfg.get(key, 1)) is int and cfg.get(key, 1) > 0, f"invalid {key}")
        self.policy = cfg.get("gate", {})
        self.quiet_policy = None
        if "quiet_acceptance" in cfg:
            from quiet_acceptance import policy

            self.quiet_policy = policy(cfg["quiet_acceptance"])
        gap = CompetitiveGap(cfg["competitive_gap"]) if "competitive_gap" in cfg else None
        discovery = dict(model=cfg.get("discovery_model", "gpt-6.3-astra"),
                         reasoning_effort=cfg.get("discovery_effort", "xhigh"))
        build = dict(model=cfg.get("implementation_model", "gpt-6.2-sol"),
                     reasoning_effort=cfg.get("implementation_effort", "high"))
        original = incumbent = self.snapshot("original", cfg["base"])
        self.bind_study(original)
        covered = self.study is None or self.study["ready"]
        calibrated = covered and (self.calibrate(original) if modern else True)
        if modern and covered and not screen_only:
            require(all(f"{phase}:{number}" in self.distribution["panels"]
                        for number in range(1, cap + 1) for phase in ("development", "challenge")),
                    "planned rounds are missing calibrated development or challenge panels")
        screening = None
        if screened:
            reference = self.snapshot("reference", cfg["failure_discovery"]["reference"])
        known = {self.files[original]}
        history, backlog, attempted = [], {}, set()
        deferred, seen_proposals, architectural_ideas = {}, set(), set()
        flat, stop = 0, "budget" if calibrated else "distribution_calibration"
        if not covered:
            stop = "independent_discovery"
        for number in range(1, cap + 1 if calibrated else 1):
            prefix = f"r{number}"
            if screened and (screening is None or screening["base_sha256"] != self.files[incumbent]):
                key = prefix + "-failure"
                decision = self.evaluate(key, "failure", number, incumbent, reference)
                screening = dict(base_sha256=self.files[incumbent], allow=decision["allow"],
                                 counts=decision["counts"], record=key + "-decision.json")
                evidence = failure_discovery.brief(decision, self.files[screening["record"]])
                screening.update(round=number, brief=evidence)
                if self.distribution is not None:
                    self.active_witnesses = evidence.get("strata", [])
                if screen_only or not decision["allow"]:
                    stop = "screen" if decision["allow"] else "failure_discovery"
                    break
            prompts = packets(problem, {"sha256": self.files[incumbent],
                                        "source": (self.root / incumbent).read_text(encoding="utf-8")},
                              history, number)
            reset = gap.outstanding if gap else None
            if reset:
                for prompt in prompts.values():
                    prompt["brief"] += " " + ARCHITECTURE_BRIEF
            commands = {}
            for role, prompt in prompts.items():
                if screened and not prompt["blind"]:
                    if self.study is not None:
                        prompt["independent_discovery"] = self.study
                        prompt["brief"] += " Check the independent findings against the current solver."
                    prompt["failure_discovery"] = evidence
                    prompt["brief"] += " Target a witnessed family and describe a falsifiable mechanism."
                route = roles.get(role, {})
                require(isinstance(route, dict) and set(route) <= {"command", "model", "reasoning_effort"},
                        "invalid review route")
                commands[role] = route.get("command", cfg.get("review_command"))
                prompt.update({k: route.get(k, v) for k, v in discovery.items()})
                require(all(isinstance(prompt[k], str) and prompt[k] for k in discovery), "invalid model")
            self.record(prefix + "-prompts.json", encode(prompts))
            reviews = self.exchange(prefix + "-reviews", lambda: dispatch(
                prompts, commands, workers=cfg.get("review_workers", 4),
                timeout=self.timeout))
            ranked = rank(reviews)
            for idea in ranked:
                idea_id = idea["id"]
                if reset and idea_id not in seen_proposals:
                    architectural_ideas.add(idea_id)
                if idea_id not in attempted and idea_id not in deferred:
                    backlog[idea_id] = idea
                seen_proposals.add(idea_id)
            queue = sorted(backlog.values(), key=lambda x: (
                bool(reset) and x["id"] not in architectural_ideas,
                -x["score"], -len(x["roles"]), x["id"],
            ))
            self.record(prefix + "-queue.json", encode(queue))
            spec = dict(problem=problem, round=number, base=str(self.root / incumbent),
                        queue=queue, max_candidates=width, **build)
            if screened:
                require(digest((self.root / incumbent).read_bytes()) == self.files[incumbent],
                        "solver drift before implementation")
                if self.study is not None:
                    spec["independent_discovery"] = self.study
                spec["failure_discovery"] = evidence
                spec["failure_round"] = screening["round"]
                if modern:
                    spec["distribution_calibration"] = self.distribution_receipt["sha256"]
            if gap:
                spec["allow_deferrals"] = True
            if reset:
                spec["architectural_discovery"] = {
                    **reset,
                    "directive": ARCHITECTURE_BRIEF,
                    "fresh_idea_ids": [idea["id"] for idea in queue
                                       if idea["id"] in architectural_ideas],
                }
            plan = self.exchange(prefix + "-build", lambda: invoke(
                cfg["implement_command"], spec, self.timeout)) if queue else {"candidates": []}
            candidates = plan["candidates"]
            require(isinstance(candidates, list) and len(candidates) <= width, "invalid build count")
            closed = plan.get("dismissed", {})
            require(isinstance(closed, dict), "invalid dismissal")
            for idea_id, reason in closed.items():
                require(idea_id in backlog and isinstance(reason, str) and reason.strip(),
                        "invalid dismissal")
                del backlog[idea_id]
                attempted.add(idea_id)
            new_deferrals = plan.get("deferred", {}) if gap else {}
            require(isinstance(new_deferrals, dict), "invalid deferrals")
            for idea_id, reason in new_deferrals.items():
                require(idea_id in backlog and isinstance(reason, str) and reason.strip(),
                        "invalid deferral")
                deferred[idea_id] = reason
                del backlog[idea_id]
            report = dict(round=number, results=[], dismissed=closed, promoted=None)
            eligible = []
            blocked = False
            offered = set()
            tested = set()
            for i, candidate in enumerate(candidates):
                idea_id = candidate["id"]
                require(idea_id in backlog and idea_id not in offered, "repeated or unknown proposal")
                offered.add(idea_id)
                key = prefix + f"-c{i}"
                trial = self.snapshot(key, candidate["path"])
                if self.files[trial] in known:
                    report["results"].append(dict(id=idea_id, duplicate=True))
                    blocked = True
                    continue
                known.add(self.files[trial])
                del backlog[idea_id]
                attempted.add(idea_id)
                gate = self.evaluate(key + "-dev", "development", number, incumbent, trial)
                report["results"].append(dict(id=idea_id, development=gate))
                trial_blocked = self.blocker(gate)
                blocked |= trial_blocked
                if reset and idea_id in architectural_ideas and not trial_blocked:
                    tested.add(idea_id)
                if gate["promote"]:
                    ranking = gate["matched_distribution"]["gate"] if modern else gate
                    eligible.append((ranking["rescued_pairs"], ranking["mean_gain"], idea_id, trial))
            if eligible:
                _, _, idea_id, trial = max(eligible)
                decision = self.evaluate(prefix + "-challenge", "challenge", number, incumbent, trial)
                report.update(finalist=idea_id, challenge=decision)
                if self.blocker(decision):
                    blocked = True
                    tested.discard(idea_id)
                if decision["promote"]:
                    incumbent = trial
                    report["promoted"] = idea_id
                    if modern:
                        self.witnesses.extend(evidence["strata"])
            made_comparison = any("development" in item for item in report["results"])
            if gap:
                stalled = gap.observe(report, tested)
                report["competitive_gap"] = dict(
                    gap.status(), stalled=stalled, architectural_round=bool(reset),
                    deferred=dict(deferred), safety_or_evidence_blocked=bool(blocked),
                    made_comparison=made_comparison,
                )
                if not gap.outstanding:
                    architectural_ideas.clear()
            flat_eligible = not (report["promoted"] or blocked or backlog)
            if gap and gap.material and not made_comparison:
                flat_eligible = False
            flat = flat + 1 if flat_eligible else 0
            report.update(flat=flat, pending=sorted(backlog), incumbent=self.files[incumbent])
            self.record(prefix + "-summary.json", encode(report))
            history.append(report)
            if flat >= patience and (gap is None or gap.allows_patience()):
                stop = "patience"
                break

        freeze = dict(stop=stop, rounds=len(history), flat=flat, pending=sorted(backlog),
                      original=self.files[original], finalist=self.files[incumbent])
        if self.study is not None:
            freeze["independent_discovery"] = self.study
            if not calibrated:
                freeze["investigate"] = "Revisit panel coverage and calibration before interpreting solver quality."
            elif gap and gap.material:
                freeze["investigate"] = "External deficit remains unresolved until independently remeasured."
        if screened:
            freeze["failure_discovery"] = screening
        if modern:
            freeze["distribution_calibration"] = self.distribution_receipt
        if gap:
            freeze["competitive_gap"] = dict(
                gap.status(), deferred=dict(deferred),
                cutoff={"patience": "eligible_flat_rounds", "budget": "round_budget"}.get(stop, stop),
                flat_round_criterion_met=stop == "patience",
            )
        self.record("freeze.json", encode(freeze))
        holdout = None
        if original != incumbent:
            self.record("holdout-opened.json", encode(freeze))
            holdout = self.evaluate("holdout", "holdout", 0, original, incumbent)
            if modern and holdout["promote"]:
                responses = self.response_profiles("calibration_holdout")
                if responses:
                    holdout["distribution_profiles"] = responses
                if any(not response["match"] for response in responses):
                    holdout.update(promote=False, mode=None)
                    holdout["reasons"].append("Held responses do not match the historical profiles")
                paired = self.joint_responses("calibration_holdout")
                if paired is not None:
                    holdout["distribution_joint"] = paired
                    if not paired["match"]:
                        holdout.update(promote=False, mode=None)
                        holdout["reasons"].append("Held inputs do not reproduce single historical records")
            if modern:
                self.record("holdout-decision.json", encode(holdout))
            if not holdout["promote"]:
                incumbent = original
        summary = dict(**freeze, selected=incumbent, selected_sha256=self.files[incumbent],
                       holdout=holdout)
        self.record("result.json", encode(summary))
        for name, expected in self.files.items():
            require(digest((self.root / name).read_bytes()) == expected, f"drift in {name}")
        self.record("manifest.json", encode(self.files))
        require({p.name for p in self.root.iterdir()} == set(self.files) and
                all(p.is_file() and not p.is_symlink() for p in self.root.iterdir()),
                "unexpected campaign file or link")
        return summary

    def blocker(self, gate):
        return (gate["unsafe_trial_pairs"] or gate["unsafe_base_pairs"] or
                len(gate["families"]) < self.policy.get("min_families", 2))


def verified_session(root):
    """Replay the recorded decision and retain the observed input identities."""
    root = Path(root)
    mode = root / "mode.json"
    screen_only = read(mode)["screen_only"] if mode.exists() else False
    require(type(screen_only) is bool, "invalid screen mode")
    session = Session(root, True)
    result = session.run(read(root / "config.json"), screen_only=screen_only)
    return session, result


def verify(root):
    return verified_session(root)[1]


def verify_screen(directory, *, slug, base_sha256, checker_sha256, sense):
    """Replay a standalone screen before exporting improvement requests."""
    root = Path(directory)
    cfg = read(root / "config.json")
    require("distribution_calibration" in cfg, "need a calibrated discovery screen")
    result = Session(root, True).run(cfg, screen_only=True)
    require(result["stop"] == "screen" and result["original"] == base_sha256
            and cfg["problem"]["slug"] == slug and cfg["checker_sha256"] == checker_sha256
            and cfg.get("gate", {}).get("sense", "minimize") == sense,
            "need a passing screen matching solver, checker, problem and objective")
    return result["failure_discovery"]["brief"] | {
        "distribution_calibration": result["distribution_calibration"]["sha256"],
    }


def verify_promotion(directory, *, slug, base_sha256, trial_sha256, checker_sha256, sense):
    """Bind a final calibrated decision to the exact replacement and current incumbent."""
    root = Path(directory)
    cfg = read(root / "config.json")
    require("distribution_calibration" in cfg and cfg["problem"]["slug"] == slug
            and cfg["checker_sha256"] == checker_sha256
            and cfg.get("gate", {}).get("sense", "minimize") == sense,
            "promotion needs calibrated evidence for the same problem, checker and objective")
    result = verify(root)
    require(result["original"] == base_sha256 and base_sha256 != trial_sha256
            and result["selected_sha256"] == trial_sha256
            and result["distribution_calibration"]["allow"]
            and result["holdout"] and result["holdout"]["promote"],
            "promotion needs passing calibrated holdout evidence for the exact solver pair")
    return digest((root / "manifest.json").read_bytes())


def verify_build(packet, base, source):
    """Recompute the active screen before the standalone bridge contacts a builder."""
    number = packet.get("failure_round")
    require(type(number) is int and number > 0, "missing failure screen for build")
    session = Session(base.parent, True)
    cfg = session.cfg = read(session.root / "config.json")
    failure_discovery.validate(cfg.get("failure_discovery"))
    require(cfg["problem"] == packet["problem"] and "checker_sha256" in cfg,
            "incorrect build problem or checker")
    session.policy = cfg.get("gate", {})
    session.quiet_policy = None
    if "quiet_acceptance" in cfg:
        from quiet_acceptance import policy

        session.quiet_policy = policy(cfg["quiet_acceptance"])
    mode = read(session.root / "mode.json")
    require(mode.keys() == {"screen_only", "schema"} and mode["schema"] == 2
            and type(mode["screen_only"]) is bool,
            "need a calibrated campaign for build")
    original = session.snapshot("original", None)
    session.bind_study(original)
    if session.study is not None:
        require(session.study["ready"] and encode(packet.get("independent_discovery")) == encode(session.study),
                "missing or stale independent discovery")
    else:
        require("independent_discovery" not in packet, "unexpected independent discovery")
    require(session.calibrate(original) and
            packet.get("distribution_calibration") == session.distribution_receipt["sha256"],
            "missing or stale distribution calibration")
    session.files[base.name] = digest(source.encode("utf-8"))
    reference = session.snapshot("reference", None)
    key = f"r{number}-failure"
    decision = session.evaluate(key, "failure", number, base.name, reference)
    evidence = failure_discovery.brief(decision, session.files[key + "-decision.json"])
    require(decision["allow"] and packet.get("failure_discovery") == evidence,
            "missing or stale build evidence")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    screen = commands.add_parser("screen")
    screen.add_argument("config", type=Path)
    screen.add_argument("work", type=Path)
    screen.add_argument("--quiet-cpus", metavar="AUTO_OR_IDS")
    run = commands.add_parser("run")
    run.add_argument("config", type=Path)
    run.add_argument("work", type=Path)
    run.add_argument("--profiles", type=Path)
    run.add_argument("--profile")
    execution = run.add_mutually_exclusive_group()
    execution.add_argument("--quiet-cpus", metavar="AUTO_OR_IDS",
                           help="calibrate before discovery using 'auto' or IDs like 0-3,6,7")
    execution.add_argument("--dry-run", action="store_true", help="only print the resolved configuration")
    commands.add_parser("verify").add_argument("work", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "verify":
            output = verify(args.work)
        else:
            config = read(args.config)
            if args.action == "run" and (args.profiles or args.profile):
                require(args.profiles and args.profile, "specify both --profiles and --profile")
                config = resolve(config, read(args.profiles), args.profile)
            if args.quiet_cpus is not None:
                from quiet_acceptance import configure_campaign

                config = configure_campaign(config, args.work, args.quiet_cpus)
            output = config if getattr(args, "dry_run", False) else Session(args.work).run(
                config, screen_only=args.action == "screen")
        sys.stdout.buffer.write(encode(output))
    except (OSError, KeyError, ValueError, RuntimeError, TypeError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"discovery failed: {exc}\n")
