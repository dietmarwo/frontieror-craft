"""Check serial phase handoffs and classification of incomplete evidence."""

import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
from phase_trace import audit, read_jsonl


def phase(phase_id, name, begin, end, pid=900, workers=1):
    fields = dict(phase_id=phase_id, phase=name, pid=pid)
    return [dict(fields, event="phase_start", elapsed_s=begin, workers=workers, cpu_s=begin / 2),
            dict(fields, event="phase_end", elapsed_s=end, cpu_s=end / 2)]


class PhaseTrace(unittest.TestCase):
    def test_serial_handoff(self):
        events = [*phase(1, "warm", .5, 1), {"event": "incumbent"}, *phase(2, "master", 1, 3)]
        result = audit(events, cutoff_s=3)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["overlap_s"], 0)
        self.assertEqual(result["peak_workers"], 1)
        self.assertEqual([period["cpu_s"] for period in result["phases"]], [.25, 1])

    def test_concurrent_phases(self):
        first = phase(1, "warm", 0, 2)
        second = phase(1, "master", 1, 3, pid=901)
        events = [first[0], second[0], second[1], first[1]]
        self.assertFalse(audit(events, cutoff_s=3)["ok"])
        result = audit(events, cutoff_s=3, allow_overlap=True)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["overlap_s"], 1)
        self.assertEqual(result["peak_workers"], 2)

    def test_reject_bad_evidence(self):
        start, end = phase(1, "warm", .5, 1)
        for events in ([], [start], [end], [end, start], [start, start, end],
                       [start, end, start, end], [start, dict(end, phase="master")],
                       [dict(start, workers=2), end], [start, dict(end, elapsed_s=3.1)],
                       [start, dict(end, elapsed_s=float("nan"))],
                       [start, dict(end, cpu_s=0.0)], [start, dict(end, cpu_s=None)],
                       [start, end, []], [dict(start, elapsed_s=True), end]):
            with self.subTest(events=events):
                self.assertFalse(audit(events, cutoff_s=3)["ok"])
        self.assertTrue(audit([{"event": "floor"}], cutoff_s=3, allow_empty=True)["ok"])

    def test_cpu_ratio(self):
        events = phase(1, "master", 0, 2)
        self.assertTrue(audit(events, cutoff_s=3, max_cpu_ratio=1.1)["ok"])
        hidden = [events[0], dict(events[1], cpu_s=3.9)]
        self.assertTrue(audit(hidden, cutoff_s=3)["ok"])
        self.assertFalse(audit(hidden, cutoff_s=3, max_cpu_ratio=1.1)["ok"])
        self.assertTrue(audit([dict(hidden[0], workers=2), hidden[1]], cutoff_s=3, max_workers=2,
                              max_cpu_ratio=1.1)["ok"])
        untimed = [dict(events[0], cpu_s=None), dict(events[1], cpu_s=None)]
        self.assertFalse(audit(untimed, cutoff_s=3, max_cpu_ratio=1.1)["ok"])
        with self.assertRaises(ValueError):
            audit(events, cutoff_s=3, max_cpu_ratio=0)

    def test_jsonl(self):
        with tempfile.TemporaryDirectory() as directory:
            trace = Path(directory) / "trace.jsonl"
            events = phase("1", "master", 0, 1)
            trace.write_text("\n".join(map(json.dumps, events)), encoding="utf-8")
            self.assertTrue(audit(read_jsonl(trace), cutoff_s=1)["ok"])
            trace.write_text(trace.read_text(encoding="utf-8") + "\n{", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "trace line 3"):
                audit(read_jsonl(trace), cutoff_s=1)


if __name__ == "__main__":
    unittest.main()
