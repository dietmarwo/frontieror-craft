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


if __name__ == "__main__":
    unittest.main()
