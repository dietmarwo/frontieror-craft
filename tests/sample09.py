"""Exercise the bounded benchmark sampler entirely with original synthetic data."""
import gzip
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
import sample
from supervisor09 import CHECKER


class SampleTests(unittest.TestCase):
    def test_holdout(self):
        from hashlib import sha256
        key = "reservedexample"
        reserved = sha256(key.encode()).hexdigest()
        self.assertEqual(len(sample.RESERVED), 30)
        with patch.object(sample, 'RESERVED', {reserved}), patch.object(sample, 'fetch') as get:
            with self.assertRaisesRegex(ValueError, 'holdout'):
                sample.prepare_task({"paper_id": key}, Path("."))
            with self.assertRaisesRegex(ValueError, 'holdout'):
                sample.explicit_tasks([key], [], set())
            get.assert_not_called()
            meta = [{"paper_id": key}]
            files = {f"tasks/{key}/{name}" for name in sample.FILES}
            self.assertEqual(sample.explicit_tasks([key], meta, files, True), meta)
            for ids in ([key, key], ["../invalid"]):
                with self.assertRaises(ValueError):
                    sample.explicit_tasks(ids, meta, files, True)

    def test_selection_and_normalization_without_downloads(self):
        metadata = []
        indexed = set()
        references = ["task_id,instance,objective_value,feasible"]
        for group, category in enumerate(sample.STRATA):
            for index, formulation in enumerate(sorted(sample.FORMULATIONS)):
                slug = f"toy{group}{index}"
                metadata.append({"paper_id": slug, "problem_class": category, "category": "synthetic",
                                 "formulation_type": formulation, "direction": "min"})
                indexed.update(f"tasks/{slug}/{name}" for name in sample.FILES)
                references.extend(f"{slug},{key},4,true" for key in sample.INSTANCES)
        values = sample.references(gzip.compress("\n".join(references).encode()))
        selected = sample.choose(metadata, indexed, values)
        self.assertEqual(len(selected), 24)
        self.assertEqual({paper["formulation_type"] for paper in selected}, sample.FORMULATIONS)

        def fixture(relative):
            if relative.endswith("feasibility_check.py"):
                return CHECKER.encode()
            if relative.endswith("problem_description.txt"):
                return b"Return the input minimum."
            return b'{"minimum":4}'

        with TemporaryDirectory() as directory, patch.object(sample, "fetch", side_effect=fixture) as fetch:
            root = Path(directory)
            slug = selected[0]["paper_id"]
            record = sample.prepare_task(selected[0], root)
            self.assertEqual(set(record["normalized"]),
                             {"task.json", "feasibility_check.py", *sample.INSTANCES.values()})
            self.assertTrue((root / slug / "task.json").is_file())
            self.assertEqual({call.args[0] for call in fetch.call_args_list},
                             {f"tasks/{slug}/{name}" for name in sample.FILES})


if __name__ == "__main__":
    unittest.main()
