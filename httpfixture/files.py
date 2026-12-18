"""Small JSON-file helpers that report errors without tracebacks."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from httpfixture.errors import HttpFixtureError


def read_json_file(path: str, kind: str) -> Any:
    """Read ``path`` as UTF-8 JSON or raise :class:`HttpFixtureError`."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        reason = exc.strerror or str(exc)
        raise HttpFixtureError("{}: cannot read {}: {}".format(path, kind, reason)) from exc
    except UnicodeDecodeError as exc:
        raise HttpFixtureError("{}: {} is not valid UTF-8 ({})".format(path, kind, exc)) from exc
    try:
        return json.loads(text)
    except ValueError as exc:
        raise HttpFixtureError("{}: invalid JSON in {}: {}".format(path, kind, exc)) from exc
