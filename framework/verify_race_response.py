"""Verify a frozen race request and response, then assemble two fresh replays."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

import automation
import flow
import requests_auto
from round import digest, input_files, require


def _bound_bytes(path, expected):
    require(path.is_file() and not path.is_symlink(), f"Missing or linked {path.name}")
    data = path.read_bytes()
    require(isinstance(expected, str) and digest(data) == expected.lower(), f"Changed {path.name}")
    return data


def _replay(source, checker, sense):
    with tempfile.TemporaryDirectory(prefix="race-replay-") as directory:
        path = Path(directory)
        code, check, output = (path / name for name in ("source.py", "checker.py", "solve.py"))
        code.write_bytes(source)
        check.write_bytes(checker)
        script = Path(__file__).with_name("assemble.py").resolve()
        result = subprocess.run([sys.executable, "-B", script, code, check, output, "--sense", sense],
                                cwd=path, stdin=subprocess.DEVNULL, capture_output=True)
        require(result.returncode == 0, f"Fresh assembly failed with exit code {result.returncode}")
        return flow.sha(output)


def verify(root, folder, *, request_sha256, receipt_sha256):
    """Check the caller's frozen byte digests and the current inputs and framework."""
    require(folder.is_dir() and not folder.is_symlink(), "Missing or linked request directory")
    request = json.loads(_bound_bytes(folder / "request.json", request_sha256))
    slug = request["task"]["slug"]
    task, instances, _ = automation.read_problem(root, slug)
    require(request["task"] == task and request["files"] == input_files(root, slug)
            and request["instances_sha256"] == flow.digest(instances), "Frozen inputs changed")
    require(request["framework"] == automation.framework(), "Frozen framework changed")
    require(task.get("checker") and not task.get("checker_assets"), "Require a standalone checker")
    checker_name = Path("inputs") / slug / task["checker"]
    checker = _bound_bytes(root / checker_name, request["files"][checker_name.as_posix()])

    response = folder / "response"
    automation.plain_tree(response)
    receipt = json.loads(_bound_bytes(response / "receipt.json", receipt_sha256))
    expected_names = {"reply.json", "source.py", "solve.py"}
    require(set(receipt["hashes"]) == expected_names and
            {path.name for path in response.iterdir()} == expected_names | {"receipt.json"},
            "Unexpected response inventory")
    files = {name: _bound_bytes(response / name, receipt["hashes"][name]) for name in expected_names}
    model, source = requests_auto.parse_reply(request, json.loads(files["reply.json"]))
    require(receipt["request_id"] == request["request_id"] and receipt["model"] == model,
            "Response receipt does not match the request and reply")
    require(source.encode("utf-8") == files["source.py"], "Recorded source differs from the reply")

    hashes = [_replay(files["source.py"], checker, task["objective"]) for _ in range(2)]
    require(all(value == receipt["hashes"]["solve.py"] for value in hashes), "Fresh replay differs from recorded solver")
    return dict(request_id=request["request_id"], model=model, request_sha256=request_sha256,
                receipt_sha256=receipt_sha256, hashes=receipt["hashes"], replay_sha256=hashes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--request-sha256", required=True)
    parser.add_argument("--receipt-sha256", required=True)
    args = parser.parse_args()
    try:
        result = verify(args.root, args.folder, request_sha256=args.request_sha256,
                        receipt_sha256=args.receipt_sha256)
    except (OSError, ValueError, KeyError, TypeError, SyntaxError) as error:
        parser.error(str(error))
    print(json.dumps(result, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
