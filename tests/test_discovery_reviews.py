"""Check the discovery review protocol with synthetic problems and local commands."""

import json
from pathlib import Path
import sys
from threading import Barrier, Lock
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
import discovery_reviews as discovery


def responses():
    return {role: {"finding": "Generated a finding.", "ideas": []} for role in discovery.ROLES}


def idea(idea_id, proposal="Test the change.", *, impact=4, confidence=3, effort=2):
    return dict(id=idea_id, proposal=proposal, impact=impact, confidence=confidence, effort=effort)


class ReviewPackets(unittest.TestCase):
    def test_role_briefs_and_blind_review(self):
        problem = {"name": "Synthetic assignment problem", "input": {"jobs": 2}}
        incumbent = {"method": "incumbent-marker"}
        history = [{"finding": "prior-finding-marker"}]
        for round_no in (1, 2, 3, 9):
            with self.subTest(round_no=round_no):
                prompts = discovery.packets(problem, incumbent, history, round_no)
                self.assertEqual(tuple(prompts), discovery.ROLES)
                self.assertEqual(len({packet["brief"] for packet in prompts.values()}), 7)
                for role, packet in prompts.items():
                    self.assertEqual(packet["role"], role)
                    self.assertEqual(packet["problem"], problem)
                    self.assertEqual(packet["round"], round_no)
                    self.assertEqual(json.loads(json.dumps(packet)), packet)
                    if role in ("problem", "formulation"):
                        self.assertTrue(packet["blind"])
                        self.assertNotIn("incumbent", packet)
                        self.assertNotIn("history", packet)
                        self.assertNotIn("incumbent-marker", json.dumps(packet))
                        self.assertNotIn("prior-finding-marker", json.dumps(packet))
                    else:
                        self.assertFalse(packet["blind"])
                        self.assertEqual(packet["incumbent"], incumbent)
                        self.assertEqual(packet["history"], history)

    def test_packets_do_not_share_mutable_contents(self):
        problem = {"input": {"jobs": 2}}
        history = [{"ideas": []}]
        prompts = discovery.packets(problem, {}, history, 1)
        prompts["problem"]["problem"]["input"]["jobs"] = 8
        prompts["runtime"]["history"][0]["ideas"].append("extra")
        prompts["native"]["response_schema"]["required"].clear()
        self.assertEqual(prompts["formulation"]["problem"], problem)
        self.assertEqual(prompts["native"]["history"], history)
        self.assertEqual(prompts["runtime"]["response_schema"]["required"], ["finding", "ideas"])

    def test_inputs_are_checked(self):
        for args in (([], {}, [], 1), ({}, [], [], 1), ({}, {}, {}, 1),
                     ({}, {}, [""], 1), ({}, {}, [], True), ({}, {}, [], 0),
                     ({"cost": float("nan")}, {}, [], 1)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                discovery.packets(*args)


class RankReviews(unittest.TestCase):
    def test_deduplication_scoring_and_ties(self):
        reviews = responses()
        reviews["problem"]["ideas"] = [
            idea("b-single"), idea("a-single"), idea("repeat", " Test the change. "),
            idea("broader"), idea("repeat"), idea("fast", effort=1),
        ]
        reviews["runtime"]["ideas"] = [
            idea("repeat", impact=3, confidence=4, effort=3), idea("broader"),
        ]
        ranked = discovery.rank(reviews)
        self.assertEqual([row["id"] for row in ranked],
                         ["fast", "broader", "a-single", "b-single", "repeat"])
        self.assertEqual(ranked[-1], {
            "id": "repeat", "proposal": "Test the change.", "roles": ["problem", "runtime"], "score": 5,
        })
        reversed_reviews = {role: {**review, "ideas": list(reversed(review["ideas"]))}
                            for role, review in reversed(list(reviews.items()))}
        self.assertEqual(discovery.rank(reversed_reviews), ranked)

    def test_requires_all_roles_and_allows_empty_ideas(self):
        reviews = responses()
        self.assertEqual(discovery.rank(reviews), [])
        reviews.pop("problem")
        with self.assertRaisesRegex(ValueError, "exactly these roles"):
            discovery.rank(reviews)

    def test_invalid_review_or_rating(self):
        invalid_reviews = [
            {"finding": " ", "ideas": []},
            {"finding": "A finding.", "ideas": {}},
            {"finding": "A finding.", "ideas": [idea("bad space")]},
            {"finding": "A finding.", "ideas": [idea("test", " ")]},
            {"finding": "A finding.", "ideas": [idea("test", impact=True)]},
            {"finding": "A finding.", "ideas": [idea("test", confidence=0)]},
            {"finding": "A finding.", "ideas": [idea("test", effort=6)]},
        ]
        for invalid in invalid_reviews:
            reviews = responses()
            reviews["native"] = invalid
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "native"):
                discovery.rank(reviews)

    def test_conflicting_ids(self):
        reviews = responses()
        reviews["problem"]["ideas"] = [idea("same")]
        reviews["native"]["ideas"] = [idea("same", "Try something else.")]
        with self.assertRaisesRegex(ValueError, "conflicting proposals"):
            discovery.rank(reviews)
        reviews["native"]["ideas"] = []
        reviews["problem"]["ideas"].append(idea("same", effort=1))
        with self.assertRaisesRegex(ValueError, "conflicting ratings"):
            discovery.rank(reviews)


class DispatchReviews(unittest.TestCase):
    def setUp(self):
        self.prompts = discovery.packets({"name": "Synthetic problem"}, {}, [], 1)

    def test_subprocess_protocol(self):
        program = """
import json
import sys

packet = json.load(sys.stdin)
assert packet["blind"] == ("history" not in packet and "incumbent" not in packet)
print(json.dumps({"finding": packet["role"], "ideas": []}))
"""
        reviews = discovery.dispatch(self.prompts, [sys.executable, "-c", program])
        self.assertEqual(tuple(reviews), discovery.ROLES)
        self.assertEqual([review["finding"] for review in reviews.values()], list(discovery.ROLES))

    def test_parallel_dispatch_respects_worker_limit(self):
        active = peak = 0
        lock = Lock()
        first_workers = Barrier(2, timeout=5)

        def run(command, *, input, stdout, stderr, timeout):
            nonlocal active, peak
            role = json.loads(input)["role"]
            with lock:
                active += 1
                peak = max(peak, active)
            try:
                if role in ("problem", "formulation"):
                    first_workers.wait()
                return discovery.subprocess.CompletedProcess(
                    command, 0, b'{"finding":"A finding.","ideas":[]}'
                )
            finally:
                with lock:
                    active -= 1

        with patch.object(discovery.subprocess, "run", side_effect=run) as launched:
            self.assertEqual(discovery.rank(discovery.dispatch(
                self.prompts, ["reviewer"], workers=2, timeout=10
            )), [])
            self.assertEqual(launched.call_count, len(discovery.ROLES))
        self.assertEqual(peak, 2)

    def test_subprocess_failures_do_not_return_partial_reviews(self):
        programs = [
            ("import sys; sys.exit(7)", RuntimeError, "status 7"),
            ("print('not a review')", RuntimeError, "stdout"),
            ('print(\'{"finding":"First","finding":"Second","ideas":[]}\')', RuntimeError, "stdout"),
            ("print('{}')", ValueError, "finding and ideas"),
            ("import time; time.sleep(10)", RuntimeError, "exceeded"),
        ]
        for program, kind, message in programs:
            with self.subTest(program=program), self.assertRaisesRegex(kind, message):
                discovery.dispatch(self.prompts, [sys.executable, "-c", program], workers=7, timeout=1)

    def test_rejects_blind_packet_contamination_before_launch(self):
        self.prompts["problem"]["incumbent"] = {"name": "incumbent-marker"}
        with patch.object(discovery.subprocess, "run") as launched:
            with self.assertRaisesRegex(ValueError, "blind packet"):
                discovery.dispatch(self.prompts, ["reviewer"])
            launched.assert_not_called()


if __name__ == "__main__":
    unittest.main()
