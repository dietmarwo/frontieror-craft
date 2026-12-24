"""Exercise matched panels with original descriptor and stage fixtures."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
import discovery_panel


def digest(name):
    return sha256(name.encode()).hexdigest()


def case(name, *, partition, parent, pair, variant, size, load):
    return dict(case=name, family="assembly", parent=parent, pair=pair, variant=variant,
                partition=partition, scale="large" if size >= 80 else "small",
                input_sha256=digest(name), content_sha256=digest(name + ":canonical"),
                features=dict(size=size, load=load, capacity=12))


def pair(name, partition, *, load=0.85, size=100, parent=None):
    if parent is None:
        parent = name + "-parent"
    return [case(name + "-base", partition=partition, parent=parent, pair=name, variant="anchor",
                 size=size, load=0.5),
            case(name + "-load", partition=partition, parent=parent, pair=name, variant="contrast",
                 size=size, load=load)]


class PanelAudit(unittest.TestCase):
    def setUp(self):
        control = case("old", partition="control", parent="old-parent", pair="", variant="control",
                       size=10, load=0.2)
        self.cases = [control, *pair("dev", "development"), *pair("check", "confirmation", load=0.9)]
        self.policy = {
            "invariants": ["size"],
            "changes": {"dev": "load", "check": "load"},
            "public_targets": [{"features": {"size": 100, "load": 0.9}, "normalizers": {"size": 100, "load": 1}}],
            "required_scales": {"control": ["small"], "confirmation": ["large"]},
            "min_parents": {"development": 1, "confirmation": 1},
            "required_regimes": [{"name": "high-load", "partition": "confirmation", "scale": "large",
                                  "feature": "load", "min": 0.8, "max": None, "min_parents": 1,
                                  "stages": ["search", "repair"]}],
            "required_stages": {"confirmation": ["search"]},
            "excluded_sha256": [],
        }

    def audit(self, stages=None):
        return discovery_panel.audit(self.cases, self.policy, stages)

    def test_design_separates_controls_confirmations_and_similarity(self):
        original = deepcopy((self.cases, self.policy))
        report = self.audit()
        self.assertTrue(report["ready"])
        self.assertEqual(report["issues"], [])
        coverage = report["coverage"]
        self.assertEqual(coverage["phase"], "design")
        self.assertEqual(coverage["partitions"]["control"]["cases"], ["old"])
        self.assertEqual(coverage["partitions"]["confirmation"]["scales"], {"large": ["check-parent"]})
        self.assertIsNone(coverage["partitions"]["confirmation"]["measured_scales"])
        self.assertEqual(coverage["regimes"]["high-load"]["cases"], ["check-load"])
        self.assertEqual(coverage["regimes"]["high-load"]["parents"], ["check-parent"])
        self.assertEqual(report["similarity"]["check-load"], 1)
        self.assertGreater(report["similarity"]["dev-load"], report["similarity"]["old"])
        self.assertEqual(report["pairs"]["dev"]["changed_features"], ["load"])
        self.assertEqual(report["pairs"]["dev"]["parent"], "dev-parent")
        self.assertEqual(report["pairs"]["dev"]["variants"], {"anchor": ["dev-base"], "contrast": ["dev-load"]})
        self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)
        self.assertEqual((self.cases, self.policy), original)
        self.assertEqual(discovery_panel.audit(self.cases[::-1], self.policy), report)

    def test_smaller_rules_of_the_audit(self):
        self.policy["required_stages"] = {"confirmation": ["search"], "development": []}
        self.policy["required_regimes"][0]["stages"] = ["repair"]
        stages = {row["case"]: ["search", "repair"] for row in self.cases}
        self.assertTrue(self.audit(stages)["ready"])
        stages["check-load"] = ["repair"]
        self.assertIsNone(self.audit()["coverage"]["regimes"]["high-load"]["measured_parents"])
        self.assertEqual(self.audit(stages)["coverage"]["regimes"]["high-load"]["measured_parents"], [])
        regime = self.policy["required_regimes"][0]
        regime.update(min=2, max=1)
        with self.assertRaisesRegex(ValueError, "ordered interval"):
            self.audit()
        regime.update(min=0.8, max=None)
        self.policy["excluded_sha256"] = [self.cases[1]["input_sha256"].upper()]
        self.cases[1]["input_sha256"] = self.cases[1]["input_sha256"].upper()
        self.assertEqual(self.audit()["coverage"]["excluded"], ["dev-base"])
        self.policy["excluded_sha256"] = []
        self.cases[1]["features"]["extra"] = 1
        self.assertIn("pair 'dev' variants have different descriptor fields", self.audit()["issues"])
        self.cases = [row for row in self.cases if row["partition"] != "confirmation"]
        self.assertIn("partition 'confirmation' has no cases for its required stages",
                      self.audit({row["case"]: ["search"] for row in self.cases})["issues"])

    def test_single_fresh_draws_need_no_pair(self):
        single = case("alone", partition="confirmation", parent="alone-parent", pair="", variant="single",
                      size=120, load=0.9)
        self.cases.append(single)
        report = self.audit()
        self.assertTrue(report["ready"], report["issues"])
        self.assertIn("alone-parent", report["coverage"]["regimes"]["high-load"]["parents"])
        for change in (dict(variant="control"), dict(variant="anchor"), dict(partition="control"), dict(pair="check")):
            self.cases[-1] = {**single, **change}
            with self.subTest(change), self.assertRaisesRegex(ValueError, "matched pair or be an unpaired"):
                self.audit()

    def test_measured_stages_constrain_regime_and_scale_coverage(self):
        stages = {row["case"]: ["search"] for row in self.cases}
        stages["check-base"].append("repair")
        report = self.audit(stages)
        self.assertFalse(report["ready"])
        self.assertEqual(report["coverage"]["regimes"]["high-load"]["measured_parents"], [])
        self.assertIn("regime 'high-load' needs 1 distinct measured parents, has 0", report["issues"])
        stages["check-load"].append("repair")
        report = self.audit(stages)
        self.assertTrue(report["ready"])
        self.assertEqual(report["coverage"]["phase"], "measured")
        self.assertEqual(report["coverage"]["regimes"]["high-load"]["measured_cases"], ["check-load"])
        self.assertEqual(report["coverage"]["partitions"]["confirmation"]["stages"]["repair"],
                         ["check-base", "check-load"])
        stages["old"] = []
        del stages["check-base"]
        report = self.audit(stages)
        self.assertFalse(report["ready"])
        self.assertIn("partition 'control' lacks measured coverage for scale 'small'", report["issues"])
        self.assertIn("case 'check-base' is missing required stages: search", report["issues"])

    def test_counts_only_distinct_parents_and_requires_scale(self):
        self.cases.extend(pair("more", "confirmation", parent="check-parent"))
        self.policy["changes"]["more"] = "load"
        self.policy["min_parents"]["confirmation"] = 2
        self.policy["required_scales"]["confirmation"].append("largest")
        self.policy["required_regimes"][0]["min_parents"] = 2
        report = self.audit()
        self.assertFalse(report["ready"])
        self.assertIn("partition 'confirmation' needs 2 distinct designed parents, has 1", report["issues"])
        self.assertIn("partition 'confirmation' lacks designed coverage for scale 'largest'", report["issues"])
        self.assertIn("regime 'high-load' needs 2 distinct designed parents, has 1", report["issues"])

    def test_incomplete_pairs_changed_invariants_and_undeclared_changes(self):
        self.cases.pop()
        self.cases[2]["features"].update(size=110, capacity=14)
        self.policy["changes"]["stale"] = "load"
        report = self.audit()
        self.assertFalse(report["ready"])
        self.assertIn("pair 'check' requires exactly one anchor and one contrast", report["issues"])
        self.assertIn("pair 'dev' changed invariant 'size'", report["issues"])
        self.assertIn("pair 'dev' must change exactly the declared feature 'load'", report["issues"])
        self.assertIn("declared pair 'stale' has no cases", report["issues"])
        self.assertEqual(report["pairs"]["dev"]["changed_features"], ["capacity", "load", "size"])
        self.assertFalse(report["pairs"]["dev"]["valid"])

    def test_pair_identity_and_missing_descriptors(self):
        self.cases[2]["family"] = "transport"
        self.cases[2]["scale"] = "small"
        del self.cases[2]["features"]["size"]
        del self.cases[4]["features"]["load"]
        report = self.audit()
        self.assertFalse(report["ready"])
        self.assertIn("pair 'dev' variants disagree on family", report["issues"])
        self.assertIn("pair 'dev' variants disagree on scale", report["issues"])
        self.assertIn("pair 'dev' missing invariant 'size'", report["issues"])
        self.assertIn("case 'check-load' lacks feature 'load' for regime 'high-load'", report["issues"])
        self.assertNotIn("dev-load", report["coverage"]["similarity_compared"])

    def test_requires_an_observed_invariant_even_when_none_is_named(self):
        self.policy["invariants"] = []
        for row in self.cases[1:3]:
            row["features"] = {"load": row["features"]["load"]}
        self.policy["public_targets"] = []
        report = self.audit()
        self.assertFalse(report["ready"])
        self.assertIn("pair 'dev' has no unchanged measured descriptor", report["issues"])

    def test_duplicate_identity_and_raw_canonical_hash_aliases(self):
        aliases = (
            ("case", "case"),
            ("input_sha256", "input_sha256"),
            ("content_sha256", "content_sha256"),
            ("input_sha256", "content_sha256"),
            ("content_sha256", "input_sha256"),
        )
        for field, borrowed in aliases:
            with self.subTest(field=field, borrowed=borrowed):
                cases = deepcopy(self.cases)
                value = cases[0][borrowed]
                cases[2][field] = value if field == "case" else value.upper()
                with self.assertRaisesRegex(ValueError, "duplicate"):
                    discovery_panel.audit(cases, self.policy)
        self.cases[0]["content_sha256"] = self.cases[0]["input_sha256"].upper()
        self.assertTrue(self.audit()["ready"])

    def test_rejects_reuse_of_confirmation_parents(self):
        self.cases[3]["parent"] = self.cases[1]["parent"]
        with self.assertRaisesRegex(ValueError, "reused across partitions"):
            self.audit()

    def test_protected_raw_and_normalized_inputs_are_excluded(self):
        self.policy["excluded_sha256"] = [self.cases[0]["input_sha256"], self.cases[4]["content_sha256"].upper()]
        report = self.audit()
        self.assertFalse(report["ready"])
        self.assertEqual(report["coverage"]["excluded"], ["check-load", "old"])
        self.assertEqual(report["coverage"]["partitions"]["control"]["cases"], [])
        self.assertEqual(report["coverage"]["regimes"]["high-load"]["cases"], [])
        self.assertEqual(report["similarity"]["check-load"], 0)
        self.assertNotIn("check-load", report["coverage"]["similarity_compared"])

    def test_similarity_handles_extreme_finite_values_and_multiple_targets(self):
        self.cases[0]["features"]["size"] = -1e308
        self.policy["public_targets"] = [
            {"features": {"size": 1e308}, "normalizers": {"size": 1e308}},
            {"features": {"size": -1e308}, "normalizers": {"size": 1}},
        ]
        report = self.audit()
        self.assertTrue(report["ready"])
        self.assertEqual(report["similarity"]["old"], 1)
        del self.policy["public_targets"][1]
        self.assertEqual(self.audit()["similarity"]["old"], 1 / 3)

    def test_malformed_panel_policy_and_stages(self):
        for value in (True, float("nan"), float("inf"), "0.5"):
            with self.subTest(feature=value), self.assertRaisesRegex(ValueError, "finite numbers"):
                cases = deepcopy(self.cases)
                cases[0]["features"]["load"] = value
                discovery_panel.audit(cases, self.policy)
        for stages in ([], {"unknown": []}, {"old": "search"}, {"old": ["search", "search"]}, {"old": [True]}):
            with self.subTest(stages=stages), self.assertRaises(ValueError):
                self.audit(stages)
        for field, value in (("unknown", {}), ("changes", {"dev": "size"}),
                             ("required_stages", {"holdout": []}), ("min_parents", {"control": True}),
                             ("excluded_sha256", ["0" * 63]), ("invariants", ["size", "size"])):
            with self.subTest(field=field), self.assertRaises(ValueError):
                discovery_panel.audit(self.cases, {**self.policy, field: value})


if __name__ == "__main__":
    unittest.main()
