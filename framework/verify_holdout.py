"""Verify the frozen reservation offline without fetching any task data."""
import argparse
import json
from pathlib import Path

import sample


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path, help="Original private JSON manifest")
    parser.add_argument("--exclude", type=Path, action="append", default=[],
                        help="Private JSON list of previously used IDs (repeatable)")
    args = parser.parse_args()
    try:
        receipt = sample.verify_holdout(args.manifest, args.exclude)
    except (OSError, ValueError, RecursionError):
        parser.error("Invalid frozen manifest, unreadable file or invalid/overlapping exclusion list")
    print(json.dumps(receipt, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
