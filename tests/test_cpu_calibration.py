"""Deterministic checks for CPU contention, lane allocation, and drift."""

from contextlib import redirect_stdout
from copy import deepcopy
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
import cpu_calibration as calibration


CPUS = [0, 3, 7, 9, 12, 14]


def settings(cpus):
    return {"machine": "test-machine", "kernel": "test-kernel", "python": ["CPython", "3.12"],
            "allowed_cpus": CPUS, "cpu_settings": {str(cpu): {} for cpu in cpus}, "cpu_quotas": []}


def synthetic(group, iterations):
    times = {cpu: 1.0 + cpu / 10 for cpu in group}
    if tuple(group) == (0, 3):
        times[3] *= 1.25
    if tuple(group) == (7, 9, 12, 14):
        times[9] *= 1.25
        times[12] *= 1.25
    return times


class CpuCalibrationTests(unittest.TestCase):
    def setUp(self):
        environment = patch.object(calibration, "environment", side_effect=settings)
        self.environment = environment.start()
        self.addCleanup(environment.stop)

    def profile(self, **options):
        return calibration.calibrate(CPUS, workers=2, measure=synthetic, **options)

    def test_automatic_configuration_pins_profile_and_preserves_original(self):
        import quiet_acceptance as quiet

        with tempfile.TemporaryDirectory() as root, patch.object(quiet, "LOCK_PATH", Path(root) / "lock"):
            work = Path(root) / "campaign"
            command = ["python", "framework/discovery_replay.py", "bank.json"]
            config = {"evaluate_command": command.copy()}
            profile = calibration.calibrate(CPUS, workers=1, measure=synthetic)
            with patch.object(calibration, "calibrate", return_value=profile):
                updated = quiet.configure_campaign(config, work, "auto")
            self.assertEqual(config, {"evaluate_command": command})
            saved = calibration.load_profile(Path(root) / "campaign.timing" / "profile.json")
            self.assertEqual(updated["quiet_acceptance"]["calibration_id"], calibration.calibration_id(saved))
            self.assertEqual(updated["quiet_acceptance"]["cpu_lanes"]["2"], profile["lanes"][0])
            self.assertEqual(updated["quiet_acceptance"]["cpu_lanes"]["1"], profile["lanes"][0][:1])
            self.assertFalse(work.exists())
            with self.assertRaises(ValueError):
                quiet.configure_campaign(updated, work, "auto")
            with self.assertRaises(FileExistsError):
                quiet.configure_campaign(config, work, "auto")
            # A calibration that cannot start leaves nothing behind, so the same name can be retried.
            retry = Path(root) / "retry"
            with patch.object(calibration, "calibrate", side_effect=calibration.MeasurementError("no CPUs")):
                with self.assertRaises(calibration.MeasurementError):
                    quiet.configure_campaign(config, retry, "auto")
            self.assertFalse((Path(root) / "retry.timing").exists())
            # A completed but failing calibration keeps its profile for inspection.
            failed = dict(profile, status="fail")
            with patch.object(calibration, "calibrate", return_value=failed), \
                    patch.object(calibration, "_save_profile",
                                 side_effect=lambda path, _: Path(path).write_text("{}")):
                with self.assertRaises(ValueError):
                    quiet.configure_campaign(config, retry, "auto")
            self.assertTrue((Path(root) / "retry.timing" / "profile.json").exists())

    def test_pair_and_full_load_evidence(self):
        calls = []

        def measure(group, iterations):
            calls.append(tuple(group))
            time_samples = synthetic(group, iterations)
            if calls.count(tuple(group)) == 1:
                return {cpu: seconds * 3 for cpu, seconds in time_samples.items()}
            return time_samples

        profile = calibration.calibrate(reversed(CPUS), workers=2, measure=measure)
        self.assertEqual(profile["status"], "pass")
        self.assertEqual(profile["conflicts"], [[0, 3]])
        self.assertEqual(profile["lanes"], [[0, 7], [9, 12]])
        self.assertEqual(profile["allocation_checks"][0]["cpus"], [7, 9, 12, 14])
        self.assertEqual(profile["allocation_checks"][0]["slow_cpus"], ["9", "12"])
        self.assertEqual(profile["solo_samples"]["0"], [3.0, 1.0, 1.0])
        self.assertEqual(profile["pair_samples"]["0,3"]["0"], [3.0, 1.0, 1.0])
        self.assertEqual(profile["allocation_checks"][-1]["samples"]["0"], [3.0, 1.0, 1.0])
        self.assertEqual(len(calls), 3 * (6 + 15 + 2))
        self.assertEqual(calibration.validate_profile(json.loads(json.dumps(profile, sort_keys=True))), profile)

    def test_allocation_checks_interference_across_lanes(self):
        result = self.profile(allocation_attempts=1)
        self.assertEqual(result["status"], "no_allocation")
        self.assertEqual(result["lanes"], [])
        self.assertEqual(calibration.compare_profile(result, measure=synthetic)["status"], "invalid")

    def test_no_independent_set_avoids_concurrent_trials(self):
        cpus = list(range(32))
        groups = [range(start, start + 4) for start in range(0, len(cpus), 4)]
        conflicts = [(a, b) for group in groups for a in group for b in group if a < b]
        self.assertEqual(list(calibration._allocation_sets(cpus, conflicts, 10)), [])
        first = next(calibration._allocation_sets(cpus, conflicts, 8))
        self.assertEqual(first, tuple(range(0, len(cpus), 4)))
        self.assertEqual(list(calibration._allocation_sets(cpus, [], 8, search_limit=3)), [])

    def test_drift_rejects_comparison_and_exposes_evidence(self):
        profile = self.profile()

        def drift(group, iterations):
            times = synthetic(group, iterations)
            if len(group) == 1 and group[0] == 0:
                times[0] *= 0.79
            return times

        verdict = calibration.compare_profile(profile, workers=2, measure=drift)
        self.assertEqual(verdict["status"], "drift")
        self.assertEqual(verdict["lanes"], [])
        self.assertEqual(verdict["changed"][0]["cpu"], 0)
        self.assertEqual(verdict["slow_cpus"], ["0"])
        evidence = json.loads(json.dumps(verdict["evidence"], sort_keys=True))
        self.assertEqual(calibration.evaluate_probe(profile, evidence)["changed"], verdict["changed"])

    def test_full_probe_slowdown_can_fail_within_baseline_drift_limits(self):
        profile = self.profile()

        def loaded(group, iterations):
            factor = 0.9 if len(group) == 1 else 1.15
            return {cpu: seconds * factor for cpu, seconds in synthetic(group, iterations).items()}

        verdict = calibration.compare_profile(profile, measure=loaded)
        self.assertEqual(verdict["status"], "drift")
        self.assertEqual(verdict["changed"], [])
        self.assertEqual(verdict["slow_cpus"], ["0", "7", "9", "12"])

    def test_match_and_complete_probe_covers_all_lanes(self):
        profile = self.profile(trials=1, iterations=765)
        calls = []

        def measure(group, iterations):
            calls.append((tuple(group), iterations))
            return synthetic(group, iterations)

        result = calibration.compare_profile(profile, workers=2, measure=measure)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["lanes"], profile["lanes"])
        self.assertEqual(calls, [((0,), 765), ((7,), 765), ((9,), 765), ((12,), 765), ((0, 7, 9, 12), 765)])
        self.assertEqual(list(result["evidence"]["solo_samples"].values()), [[1.0], [1.7], [1.9], [2.2]])
        self.assertEqual(result["evidence"]["allocation_samples"], result["evidence"]["solo_samples"])
        result["evidence"]["allocation_seconds"].pop("7")
        self.assertEqual(calibration.evaluate_probe(profile, result["evidence"])["status"], "invalid")

    def test_probe_recomputes_medians_from_all_samples(self):
        profile = self.profile(trials=2)
        probe = calibration.capture_probe(profile, measure=synthetic)
        probe["solo_samples"]["0"][0] = 1.25
        self.assertEqual(calibration.evaluate_probe(profile, probe)["status"], "invalid")
        probe["solo_seconds"]["0"] = 1.125
        self.assertEqual(calibration.evaluate_probe(profile, probe)["status"], "pass")
        probe["allocation_samples"]["0"].pop()
        self.assertEqual(calibration.evaluate_probe(profile, probe)["status"], "invalid")

    def test_wrong_environment_and_worker_count_skip_timings(self):
        profile = self.profile()
        with patch.object(calibration, "measure_trial") as measure:
            self.assertEqual(calibration.compare_profile(profile, workers=1)["status"], "invalid")
            self.environment.side_effect = lambda cpus: {**settings(cpus), "kernel": "changed-kernel"}
            self.assertEqual(calibration.compare_profile(profile)["status"], "drift")
            self.environment.side_effect = calibration.AffinityUnavailable("unsupported platform")
            self.assertEqual(calibration.compare_profile(profile)["status"], "unsupported")
            measure.assert_not_called()

    def test_probe_environment_change_during_measurement_fails(self):
        profile = self.profile()
        self.environment.side_effect = [settings(CPUS), {**settings(CPUS), "cpu_quotas": [["100000 100000"]]}]
        result = calibration.compare_profile(profile, measure=synthetic)
        self.assertEqual(result["status"], "drift")
        self.assertEqual(result["lanes"], [])

    def test_invalid_profile_rejects_corrupt_lanes_and_timings(self):
        profile = self.profile()
        changes = {
            "lanes": [[0, 7], [7, 12]],
            "conflicts": [],
            "workers": True,
            "tolerance": float("nan"),
            "solo_seconds": {**profile["solo_seconds"], "0": 0.0},
            "pair_seconds": {},
            "allocation_checks": [],
        }
        for key, value in changes.items():
            with self.subTest(key=key), self.assertRaises(ValueError):
                calibration.validate_profile({**profile, key: value})
        bad = deepcopy(profile)
        bad["allocation_checks"][-1]["seconds"]["0"] *= 10
        self.assertEqual(calibration.compare_profile(bad, measure=synthetic)["status"], "invalid")

    def test_profile_version_and_failed_full_load_lanes_are_rejected(self):
        profile = self.profile()
        for version in (1, 3, True, "2"):
            with self.subTest(version=version), self.assertRaisesRegex(ValueError, "Unsupported"):
                calibration.validate_profile({**profile, "version": version})
        failed, passed = profile["allocation_checks"]
        self.assertTrue(failed["slow_cpus"])
        cpus = failed["cpus"]
        moved = {**profile, "allocation_checks": [passed, failed],
                 "lanes": [cpus[:2], cpus[2:]]}
        with self.assertRaisesRegex(ValueError, "do not qualify"):
            calibration.validate_profile(moved)

    def test_cpu_list_parsing_rejects_ids_outside_affinity(self):
        with patch.object(calibration, "available_cpus", return_value=[0, 1, 2, 3]):
            self.assertEqual(calibration._parse_cpu_list("0-1,3"), [0, 1, 3])
            for text in ("0-9", "4", "1,1", "2-1", "", "-1", "a"):
                with self.subTest(text=text), self.assertRaises(ValueError):
                    calibration._parse_cpu_list(text)

    def test_profile_recomputes_solo_pair_and_allocation_medians(self):
        profile = self.profile(trials=1)
        bad = deepcopy(profile)
        bad["solo_samples"]["0"][0] *= 1.05
        with self.assertRaisesRegex(ValueError, "Invalid solo or paired timing evidence"):
            calibration.validate_profile(bad)
        bad = deepcopy(profile)
        bad["pair_samples"]["0,3"]["0"][0] *= 1.05
        with self.assertRaisesRegex(ValueError, "Invalid solo or paired timing evidence"):
            calibration.validate_profile(bad)
        bad = deepcopy(profile)
        bad["allocation_checks"][-1]["samples"]["0"][0] *= 1.05
        with self.assertRaisesRegex(ValueError, "Invalid full allocation timing evidence"):
            calibration.validate_profile(bad)

    def test_cli_writes_verifiable_json_and_reports_drift(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(calibration, "available_cpus", return_value=CPUS):
            path = Path(directory) / "profile.json"
            with redirect_stdout(io.StringIO()) as stdout, patch.object(calibration, "measure_trial", side_effect=synthetic):
                code = calibration.main(["calibrate", "--cpus", "0,3,7,9,12,14", "--workers", "2",
                                         "--output", str(path)])
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(stdout.getvalue())["lanes"], [[0, 7], [9, 12]])
            loaded = calibration.load_profile(path)
            self.assertEqual(calibration.calibration_id(loaded), calibration.calibration_id(self.profile()))
            self.environment.side_effect = lambda cpus: {**settings(cpus), "machine": "other-machine"}
            with redirect_stdout(io.StringIO()) as stdout:
                code = calibration.main(["compare", str(path), "--workers", "2"])
            self.assertEqual(code, 1)
            self.assertEqual(json.loads(stdout.getvalue())["status"], "drift")
            path.write_text('{"version":1,"version":1}')
            with self.assertRaisesRegex(ValueError, "Duplicate calibration field"):
                calibration.load_profile(path)

    def test_unsupported_affinity_is_explicit(self):
        with patch.object(calibration.sys, "platform", "darwin"), self.assertRaisesRegex(
            calibration.AffinityUnavailable, "Linux CPU affinity is required"
        ):
            calibration.available_cpus()


if __name__ == "__main__":
    unittest.main()
