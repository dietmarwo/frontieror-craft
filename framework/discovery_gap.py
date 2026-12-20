"""Track competitive context without estimating portal scores from local panels."""

import math


ARCHITECTURE_BRIEF = (
    "Develop fresh architectural hypotheses from the public problem. Consider a different "
    "representation, formulation, decomposition, or search construction. For each idea, "
    "describe the changed mechanism and a small experiment that could disprove its advantage."
)


class CompetitiveGap:
    def __init__(self, config):
        fields = {"incumbent_score", "target_score", "tolerance", "meaningful_gain",
                  "trigger_rounds"}
        if not isinstance(config, dict) or set(config) - fields:
            raise ValueError("invalid competitive_gap configuration")

        def number(key, default=None):
            value = config.get(key, default)
            try:
                valid = type(value) in (int, float) and math.isfinite(value)
            except OverflowError:
                valid = False
            if not valid:
                raise ValueError(f"competitive_gap.{key} must be finite")
            return value

        incumbent = number("incumbent_score")
        target = number("target_score")
        self.tolerance = number("tolerance", .01)
        self.meaningful_gain = number("meaningful_gain", .01)
        self.trigger_rounds = config.get("trigger_rounds", 1)
        if (self.tolerance < 0 or self.meaningful_gain <= 0 or
                type(self.trigger_rounds) is not int or self.trigger_rounds < 1):
            raise ValueError("invalid competitive_gap thresholds")
        scale = abs(target) or abs(incumbent) or 1
        residual = 0 if incumbent >= target else (target - incumbent) / scale
        if not math.isfinite(residual):
            residual = target / scale - incumbent / scale
        if not math.isfinite(residual):
            raise ValueError("competitive_gap residual must be finite")
        self.scores = {"incumbent_score": incumbent, "target_score": target,
                       "residual_relative_gap": residual, "tolerance": self.tolerance,
                       "meaningful_gain": self.meaningful_gain,
                       "trigger_rounds": self.trigger_rounds}
        self.material = residual > self.tolerance
        self.stalls = 0
        self.outstanding = None
        self.completed = []
        self.plateau_tested = False

    def observe(self, report, tested):
        """Advance after the round, using only paired local evidence for stalls."""
        number = report["round"]
        promoted = report["promoted"]
        challenge = report.get("challenge", {})
        development = next((candidate["development"] for candidate in report["results"]
                            if candidate["id"] == promoted and "development" in candidate), {})
        gains = [development.get("mean_gain"), challenge.get("mean_gain")]
        stalled = promoted is None or any(
            gain is None or gain < self.meaningful_gain for gain in gains
        )
        self.stalls = self.stalls + 1 if stalled else 0
        if not stalled:
            self.plateau_tested = False
        if self.outstanding and tested:
            self.completed.append(dict(self.outstanding, completed_round=number,
                                       tested_ideas=sorted(tested)))
            self.plateau_tested = stalled
            self.outstanding = None
        elif self.outstanding:
            self.outstanding = dict(self.outstanding, next_round=number + 1)
        if (self.material and self.stalls >= self.trigger_rounds and
                not self.plateau_tested and self.outstanding is None):
            self.outstanding = {"triggered_round": number, "next_round": number + 1}
        return stalled

    def allows_patience(self):
        return not self.material or (bool(self.completed) and self.outstanding is None)

    def status(self):
        return dict(self.scores, material=self.material, consecutive_stalls=self.stalls,
                    outstanding_reset=self.outstanding, completed_resets=list(self.completed))
