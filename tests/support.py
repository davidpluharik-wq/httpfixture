"""Shared helpers for the httpfixture test suite."""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from httpfixture.blueprint import Blueprint, parse_blueprint
from httpfixture.cli import main

ROOT = Path(__file__).resolve().parent.parent


def run_tool(*args: str) -> "subprocess.CompletedProcess[str]":
    return subprocess.run([sys.executable, *args], cwd=str(ROOT), capture_output=True, text=True)


def run_cli(*args: str) -> Tuple[int, str, str]:
    """Call ``httpfixture.cli.main`` in-process and capture stdout and stderr."""
    stdout, stderr = io.StringIO(), io.StringIO()
    code = 0
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        try:
            code = main(list(args))
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 1
    return code, stdout.getvalue(), stderr.getvalue()


def blueprint(
    routes: Optional[List[Dict[str, Any]]] = None,
    fallback: Optional[Dict[str, Any]] = None,
) -> Blueprint:
    data: Dict[str, Any] = {"version": 1, "routes": routes or []}
    if fallback is not None:
        data["fallback"] = fallback
    return parse_blueprint(data)


def write_json(directory: str, name: str, data: Any) -> str:
    path = Path(directory) / name
    path.write_text(json.dumps(data), encoding="utf-8")
    return str(path)


class TempDir:
    """Context manager around ``TemporaryDirectory`` that also exposes its path."""

    def __enter__(self) -> str:
        self._tmp = tempfile.TemporaryDirectory(prefix="httpfixture-test-")
        return self._tmp.name

    def __exit__(self, *exc_info: object) -> None:
        self._tmp.cleanup()
