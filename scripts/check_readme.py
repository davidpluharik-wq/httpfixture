#!/usr/bin/env python3
"""Verify that every console block in README.md matches real output."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parent.parent
README = ROOT / "README.md"

SPECS: List[Tuple[str, Tuple[str, ...], int, str]] = [
    ("version", ("--version",), 0, "$ httpfixture --version\n"),
    (
        "validate-api",
        ("validate", "examples/api.json"),
        0,
        "$ httpfixture validate examples/api.json\n",
    ),
    (
        "routes-api",
        ("routes", "examples/api.json"),
        0,
        "$ httpfixture routes examples/api.json\n",
    ),
    (
        "run-plan",
        ("run", "examples/api.json", "examples/plan.json"),
        0,
        "$ httpfixture run examples/api.json examples/plan.json\n",
    ),
    (
        "run-plan-fail",
        ("run", "examples/limits.json", "examples/plan-fail.json"),
        1,
        "$ httpfixture run examples/limits.json examples/plan-fail.json\n",
    ),
    (
        "validate-broken",
        ("validate", "examples/broken.json"),
        1,
        "$ httpfixture validate examples/broken.json\n",
    ),
    (
        "routes-missing",
        ("routes", "examples/does-not-exist.json"),
        2,
        "$ httpfixture routes examples/does-not-exist.json\n",
    ),
]


def console_blocks(text: str) -> List[str]:
    parts = text.split("```console\n")
    return [part.split("```")[0] for part in parts[1:]]


# Console blocks that show a terminal session include the stderr message that
# follows stdout; every other block must match stdout alone.
COMBINED_OUTPUT = {"routes-missing"}


def run(*args: str, expect: int, combined: bool = False) -> str:
    proc = subprocess.run(
        [sys.executable, "-m", "httpfixture", *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )
    if proc.returncode != expect:
        raise SystemExit(
            "command exited {}, expected {}: httpfixture {}\n{}".format(
                proc.returncode, expect, " ".join(args), proc.stderr
            )
        )
    if combined:
        return proc.stdout + proc.stderr
    return proc.stdout


def expected_blocks() -> List[Tuple[str, str]]:
    blocks: List[Tuple[str, str]] = []
    for label, args, expect, prompt in SPECS:
        output = run(*args, expect=expect, combined=label in COMBINED_OUTPUT)
        blocks.append((label, prompt + output))
    return blocks


def _closest(blocks: List[str], wanted: str) -> str:
    def score(block: str) -> int:
        return len(set(block.splitlines()) & set(wanted.splitlines()))

    return max(blocks, key=score)


def main() -> int:
    documented = console_blocks(README.read_text(encoding="utf-8"))
    expected = expected_blocks()
    failures = 0
    checked = 0
    for label, wanted in expected:
        if wanted not in documented:
            failures += 1
            print("DRIFT  {}".format(label))
            if documented:
                closest = _closest(documented, wanted)
                for real, shown in zip(wanted.splitlines(), closest.splitlines()):
                    if real != shown:
                        print("   real:   {}".format(real))
                        print("   README: {}".format(shown))
            continue
        checked += 1
    print("{} of {} documented command blocks match real output".format(checked, len(expected)))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
