"""Source-only evidence about a published checker's report contract."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from textwrap import dedent
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
from checker_intake import inspect_source


class CheckerIntake(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "checker.py"

    def inspect(self, source):
        self.path.write_text(dedent(source), encoding="utf-8")
        advisory = inspect_source(self.path)
        self.assertEqual(json.loads(json.dumps(advisory)), advisory)
        self.assertIn("known-feasible answer", advisory["detail"])
        return advisory

    def test_recognizes_report_construction_without_executing_source(self):
        advisory = self.inspect('''
            from json import dumps as serialize
            from pathlib import Path
            Path(__file__).with_suffix(".executed").touch()
            raise RuntimeError("Intake must never import the checker")

            def check(instance, answer):
                report = dict(feasible=True)
                report["computed_objective_value"] = instance["value"]
                return report

            def main(args, instance, answer):
                args.result_path.write_text(serialize(check(instance, answer)))
        ''')
        self.assertEqual(advisory["status"], "field-referenced")
        self.assertFalse(self.path.with_suffix(".executed").exists())

    def test_finds_missing_field_ignoring_documentation_and_reads(self):
        advisory = self.inspect('''
            """A consumer requests computed_objective_value."""
            import json as serialization

            # computed_objective_value is read from the solution here.
            def main(args, solution):
                claimed = solution.get("computed_objective_value")
                if "computed_objective_value" in solution:
                    claimed = solution["computed_objective_value"]
                debug = {"computed_objective_value": claimed}
                print(serialization.dumps(debug))
                args.result_path.write_text(serialization.dumps({
                    "feasible": claimed is not None, "objective_value": claimed,
                    "computed_cost": 42, "reported_objective_value": claimed,
                    "diagnostics": debug,
                }))
        ''')
        self.assertEqual(advisory["status"], "field-not-found")
        self.assertEqual(advisory["possible_alternate_objective_keys"], ["computed_cost", "objective_value"])

    def test_reference_does_not_claim_runtime_presence(self):
        advisory = self.inspect('''
            import json
            report = {"feasible": passed}
            if internal_error:
                report.update(computed_objective_value=None)
            json.dump(report, output)
        ''')
        self.assertEqual(advisory["status"], "field-referenced")
        self.assertIn("Verify the published checker's JSON report", advisory["detail"])

    def test_field_written_after_serialization_does_not_count(self):
        advisory = self.inspect('''
            import json
            report = {"feasible": True}
            json.dump(report, output)
            report["computed_objective_value"] = 42
        ''')
        self.assertEqual(advisory["status"], "field-not-found")

    def test_inconclusive_for_unresolved_reports(self):
        sources = (
            '''
            from .engine import check
            check(instance, solution, result_path)
            ''',
            '''
            import json
            from helper import write_report
            if failed:
                json.dump({"feasible": False}, output)
            else:
                write_report(instance, solution, output)
            ''',
            '''
            import json
            report = {"feasible": True, get_key(): 4}
            json.dump(report, output)
            ''',
            '''
            import json
            json.dump({"feasible": True, **additional_fields()}, output)
            ''',
            '''
            import json
            def compute():
                return compute()
            json.dump(compute(), output)
            ''',
            '''
            import json
            def fill(value):
                value[get_key()] = 4
            report = {"feasible": True}
            fill(report)
            json.dump(report, output)
            ''',
            'result_path.write_text(load_report_template())',
        )
        for source in sources:
            with self.subTest(source=source):
                advisory = self.inspect(source)
                self.assertEqual(advisory["status"], "inconclusive")
                self.assertNotIn("could not be read or parsed", advisory["detail"])

    def test_parse_errors_unavailable_source_and_size_limit(self):
        self.assertEqual(inspect_source(self.path)["status"], "inconclusive")
        for source in (b"import json\n(\n", b"\x00", b"#" * (1024 * 1024 + 1)):
            with self.subTest(size=len(source)):
                self.path.write_bytes(source)
                self.assertEqual(inspect_source(self.path)["status"], "inconclusive")
        link = self.path.with_name("link.py")
        link.symlink_to(self.path)
        self.assertEqual(inspect_source(link)["status"], "inconclusive")

    def test_bounded_work_for_repetitive_source(self):
        start = time.monotonic()
        advisory = self.inspect("import json\nr = {'feasible': True}\n" + "json.dump(r, f)\n" * 3000)
        self.assertLess(time.monotonic() - start, 5)
        self.assertEqual(advisory["status"], "inconclusive")
        self.assertIn("work limit", advisory["detail"])

    def test_source_encoding_is_respected(self):
        self.path.write_bytes(b"# coding: latin-1\n# \xff\nimport json\njson.dump({'feasible': True}, f)\n")
        self.assertEqual(inspect_source(self.path)["status"], "field-not-found")


if __name__ == "__main__":
    unittest.main()
