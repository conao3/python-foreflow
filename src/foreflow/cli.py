from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import yaml

from .types import StateMachine


def _load(raw: str) -> Any:
    # PyYAML rejects tab-indented JSON and does not combine surrogate pairs.
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return yaml.safe_load(raw)


def main() -> int:
    # The original command printed this greeting with no arguments.
    if len(sys.argv) == 1:
        print("hello")
        return 0

    parser = argparse.ArgumentParser(description="Inspect local Foreflow workflows.")
    subcommands = parser.add_subparsers(dest="command", required=True)
    validate = subcommands.add_parser("validate", help="Check a YAML or JSON workflow.")
    validate.add_argument("workflow", help="File to check, or '-' to read from stdin.")
    args = parser.parse_args()

    source = "stdin" if args.workflow == "-" else args.workflow
    try:
        raw = (
            sys.stdin.read()
            if args.workflow == "-"
            else Path(args.workflow).read_text(encoding="utf-8")
        )
        machine = StateMachine.model_validate(_load(raw))
        machine.validate_transitions()
    except (OSError, ValueError, yaml.YAMLError) as exc:
        print(f"{parser.prog}: {source}: {exc}", file=sys.stderr)
        return 1

    count = len(machine.states)
    label = "state" if count == 1 else "states"
    print(f"Valid workflow: {count} {label}, starting at {machine.start_at}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
