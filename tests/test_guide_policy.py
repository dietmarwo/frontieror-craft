"""Replay complete historical prompts without upgrading their recorded hashes."""
from pathlib import Path
import unittest

from auto_requests import build
import flow
import automation
import guide_policy


class GuidePolicy(unittest.TestCase):
    def fixture(self, name):
        return flow.read(Path(__file__).with_name(f"guide_{name}.json"))

    def test_historical_messages_and_ids(self):
        for name, version in (("pre_pr19", guide_policy.PRE_PR19), ("pr19", guide_policy.PR19)):
            fixture = self.fixture(name)
            fields = fixture["inputs"]
            self.assertEqual(guide_policy.resolve(fields["portfolio"]), version)
            for stage, case in fixture["cases"].items():
                with self.subTest(source=fixture["source_revision"], stage=stage):
                    request = build(**(fields | case["args"]))
                    self.assertEqual(request["messages"], case["messages"])
                    self.assertEqual(request["request_id"], case["request_id"])
                    self.assertNotIn(guide_policy.FIELD, request)
                    self.assertNotIn(guide_policy.FIELD, request["decision"]["portfolio"])
                    changed = build(**(fields | case["args"] | {"framework": automation.framework()}))
                    self.assertNotEqual(changed["request_id"], case["request_id"])

    def test_explicit_policy_validation(self):
        fixture = self.fixture("pr19")
        fields = fixture["inputs"] | fixture["cases"]["candidate"]["args"]
        current = fields["portfolio"] | {guide_policy.FIELD: guide_policy.CURRENT}
        request = build(**(fields | {"portfolio": current}))
        self.assertEqual(request[guide_policy.FIELD], guide_policy.CURRENT)
        guide_policy.verify_request(request)
        self.assertNotEqual(request["request_id"], fixture["cases"]["candidate"]["request_id"])
        with self.assertRaisesRegex(ValueError, "Unsupported guide_policy_version"):
            build(**(fields | {"portfolio": current | {guide_policy.FIELD: "unknown"}}))
        with self.assertRaisesRegex(ValueError, "expected match_audit"):
            build(**(fields | {"portfolio": {k: v for k, v in current.items() if k != "match_audit"}}))
        with self.assertRaisesRegex(ValueError, "Missing guide_policy_version"):
            guide_policy.verify_request({k: v for k, v in request.items() if k != guide_policy.FIELD})


if __name__ == "__main__":
    unittest.main()
