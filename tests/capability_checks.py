"""Solver-source checks deliberately run without third-party packages."""
import ast
import inspect
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
import assemble
import capabilities
import requests_auto
import round as workflow


class Capabilities(unittest.TestCase):
    def test_standalone_probe(self):
        scope = {}
        exec(inspect.getsource(capabilities.missing_native_mip), scope)
        missing = scope["missing_native_mip"]
        api = dict(Model=int, NativeOptions=int, Options=int, solve=int)
        lp = SimpleNamespace(**api)
        for backends in (None, (), ("dummy",)):
            lp.BACKENDS = backends
            self.assertEqual(missing(lp), "native backend")
        lp.BACKENDS = ("native",)
        self.assertIsNone(missing(lp))
        self.assertEqual(missing(lp, evaluate=True), "evaluate")
        lp.evaluate = int
        for name in api:
            setattr(lp, name, None)
            self.assertEqual(missing(lp), name)
            setattr(lp, name, int)
        lp.__version__ = "unknown"
        self.assertIsNone(missing(lp, evaluate=True))

    def test_reject_gates(self):
        for text in (
            "if lp.__version__ != '0.37.0' or 'native' not in lp.BACKENDS: pass",
            "if vrp.__version__ in ('0.5.0', '0.6.0'): pass",
            "ok = getattr(lp, '__version__', '').startswith('0.3')",
            "from vrp_craft import __version__ as v\nassert v >= '0.4'",
            "from importlib.metadata import version as v\nx = v('lp-ip-craft')\nif x == '1': pass",
            "import importlib.metadata as md\nif md.version('example') < '2': pass",
            "if importlib.metadata.version('example') not in versions: pass",
            "match lp.__version__:\n    case '0.37.0': pass",
            "if lp.__version__ is '0.37.0': pass",
            "if (v := lp.__version__) >= '0.38': pass",
            "from packaging.version import Version\nif Version(lp.__version__) >= Version('0.38'): pass",
            "v, n = lp.__version__, 3\nif v == '0.37.0': pass",
            "if (x := lp.__version__):\n    print(x)\nif x == '0.37.0': pass",
            # A nested scope that rebinds the name must not clear it outside.
            "v = lp.__version__\ndef f(v): return v\nclass A:\n    v = 1\nok = [v for v in ()]\nif v > '0': pass",
            "v = lp.__version__\ndef f():\n    return v < '0.38'",
        ):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, "version gate"):
                capabilities.check_solver(ast.parse(text))

    def test_allow_telemetry_and_capability_checks(self):
        capabilities.check_solver(ast.parse("""
print(lp.__version__, 'lp-ip-craft==0.37.0')
def telemetry():
    v = lp.__version__
    print(v)
def route(v):
    return v < 1
if 'native' in lp.BACKENDS and callable(lp.solve): pass
if sys.version_info >= (3, 12) and data['version'] == 2: pass
"""))
        # Presence checks and every kind of rebinding clear a logged version name.
        for text in (
            "if getattr(lp, '__version__', None) is None: print('unknown', file=sys.stderr)",
            "v = getattr(lp, '__version__', None)\nif v is not None: print(v, file=sys.stderr)",
            "v = lp.__version__\nkeep = list(filter(lambda v: v > 0, costs))",
            "v = lp.__version__\ndef count(*v, **w): return len(v) > 0 and len(w) < 2",
            "v = lp.__version__\nfor v in range(3):\n    if v > 1: pass",
            "v = lp.__version__\nbest = [v for v in costs if v < 10]",
            "v = lp.__version__\nv, n = solve()\nif v < n: pass",
            "v = lp.__version__\nwith open(path) as v:\n    if v.read() == '': pass",
            "v = lp.__version__\ntry: pass\nexcept OSError as v:\n    if v.errno == 2: pass",
        ):
            with self.subTest(text=text):
                capabilities.check_solver(ast.parse(text))

    def test_reply_and_assembly(self):
        valid = "def floor(instance): pass\ndef improve(instance,start,deadline,publish): pass\n"
        gate = "if lp.__version__ == '0.37.0': pass\n"
        with self.assertRaisesRegex(ValueError, "version gate"):
            requests_auto.validate_source(valid + gate)
        with tempfile.TemporaryDirectory() as folder:
            source, checker, target = [Path(folder) / f for f in ("s.py", "c.py", "solve.py")]
            source.write_text(valid + gate)
            checker.write_text(gate)
            with self.assertRaisesRegex(ValueError, "version gate"):
                assemble.assemble(source, checker, target)
            self.assertFalse(target.exists())
            source.write_text(valid)
            assemble.assemble(source, checker, target)
            self.assertTrue(target.exists())
        self.assertIn("capabilities.py", workflow.framework_hashes())

    def test_incompatible_solver_imports(self):
        for source in (
            "import ortools, highspy",
            "import highspy as h\nimport ortools.sat.python.cp_model as cp",
            "from ortools.sat.python import cp_model as cp\nfrom highspy import Highs as H",
            "try:\n    import highspy\nexcept ImportError:\n    from ortools.linear_solver import pywraplp",
            "def floor(instance):\n    import ortools\ndef improve():\n    import highspy",
            "import ortools\n__import__('highspy._core')",
            "import builtins as b\nb.__import__('ortools')\nimport highspy",
            "from builtins import __import__ as load\nload('highspy')\nimport ortools",
            "import importlib as il\nil.import_module(name='ortools.sat.python.cp_model')\nimport highspy",
            "from importlib import import_module\n"
            "import_module('.cp_model', package='ortools.sat.python')\nimport highspy",
            "from importlib import import_module as load\nload('highspy')\nimport ortools",
            "import importlib\nload = importlib.import_module\nload('ortools')\nload('highspy')",
            "import ortools\ndef floor(instance): return load('highspy')\n"
            "from importlib import import_module as load",
            "import ortools\nfrom importlib import import_module as load\n"
            "def backend(): return load('highspy')\nbackend()\nload = None",
            "import ortools\ndef floor(instance):\n"
            "    def load_backend(): return load('highspy')\n"
            "    from importlib import import_module as load\n    return load_backend()",
            "import ortools\nif enabled:\n    from importlib import import_module as load\n"
            "else:\n    from site_api import load\nload('high' + ('s' + 'py'))",
            "import ortools\ntry:\n    from importlib import import_module as load\n"
            "except ImportError:\n    from site_api import load\nload('highspy')",
            "import ortools\nimport importlib\n"
            "load = other if enabled else importlib.import_module\nload('highspy')",
            # PyJobShop loads OR-Tools CP-SAT on import.
            "from pyjobshop import Model\nimport highspy",
            "import highspy\ndef improve():\n    import pyjobshop",
        ):
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, "separate Python processes"):
                capabilities.check_solver(ast.parse(source))

    def test_allow_separate_child_scripts_and_benign_references(self):
        for source in (
            '"""Use ortools or highspy."""\nimport ortools\n# import highspy\nnotes = "import highspy"',
            "import ortools\nfrom .highspy import helper",
            "import ortools\n__import__('highspy', level=1)",
            "import highspy\nimport ortools_tools",
            "import highspy\nreader.import_module('ortools')",
            "import highspy\nfrom importlib.util import find_spec\nfind_spec('ortools')",
            "import highspy\nfrom importlib import import_module as load\n"
            "def example(load):\n    return load('ortools')",
            "import highspy\nclass Reader:\n    from importlib import import_module as load\n"
            "from site_api import load\nload('ortools')",
            'import subprocess, sys\nimport highspy\n'
            'subprocess.run([sys.executable, "-c", "from ortools.sat.python import cp_model"], check=True)',
            'import subprocess, sys\n'
            'subprocess.run([sys.executable, "ortools_child.py"], check=True)\n'
            'subprocess.run([sys.executable, "highspy_child.py"], check=True)',
        ):
            with self.subTest(source=source):
                capabilities.check_solver(ast.parse(source))

    def test_candidate_and_assembly_reject_incompatible_solver_imports(self):
        source_code = (
            "import highspy\ndef floor(instance): pass\n"
            "def improve(instance, start, deadline, publish):\n"
            "    from ortools.sat.python import cp_model\n"
        )
        with self.assertRaisesRegex(ValueError, "separate Python processes"):
            requests_auto.validate_source(source_code)
        with tempfile.TemporaryDirectory() as folder:
            source, checker, target = [Path(folder) / f for f in ("s.py", "c.py", "solve.py")]
            source.write_text(source_code, encoding="utf-8")
            checker.write_text("", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "separate Python processes"):
                assemble.assemble(source, checker, target)
            self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()
