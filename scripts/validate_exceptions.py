"""Validate an estimate-exceptions JSON file before shipping it."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from fishao_market.estimate import EXCEPTIONS_PATH, EstimateError, load_exception_file


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate a FISHAO estimate-exceptions JSON document.")
    parser.add_argument(
        "path", nargs="?", type=Path, default=EXCEPTIONS_PATH,
        help="exceptions file (default: bundled fish_exceptions.json)")
    args = parser.parse_args(argv)
    try:
        rules = load_exception_file(args.path)
    except EstimateError as exc:
        print(f"Invalid: {exc}", file=sys.stderr)
        return 1
    print(f"OK: {len(rules)} exception(s)")
    for fish_id, rule in sorted(rules.items()):
        fields = ", ".join(f"{key}={value}" for key, value in rule.items()
                           if key != "description")
        print(f"#{fish_id}: {fields}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
