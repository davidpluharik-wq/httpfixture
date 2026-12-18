#!/usr/bin/env python3
"""Generate the deterministic httpfixture example blueprints and replay plans.

Usage:
    python tools/make_demo.py           # write examples/
    python tools/make_demo.py --check   # verify examples/ without writing

The examples are embedded below so regenerating them needs no network, no
server and no third-party package, and always produces identical bytes.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "examples"

API: Dict[str, Any] = {
    "version": 1,
    "routes": [
        {
            "name": "health",
            "method": "GET",
            "path": "/health",
            "json": {"status": "ok"},
        },
        {
            "name": "users-page",
            "method": "GET",
            "path": "/users",
            "query": {"page": "1"},
            "headers": {"X-Page": "1"},
            "json": {
                "users": [{"id": 1, "name": "ada"}, {"id": 2, "name": "grace"}],
                "page": 1,
            },
        },
        {
            "name": "user-detail",
            "method": "GET",
            "path": "/users/{id}",
            "json": {"id": "{{id}}", "name": "user-{{id}}"},
        },
        {
            "name": "create-user",
            "method": "POST",
            "path": "/users",
            "status": 201,
            "headers": {"Location": "/users/3"},
            "json": {"id": 3, "created": True},
        },
        {
            "name": "flaky-once",
            "method": "GET",
            "path": "/flaky",
            "times": 1,
            "status": 503,
            "json": {"error": "unavailable"},
        },
        {
            "name": "flaky-then-ok",
            "method": "GET",
            "path": "/flaky",
            "json": {"ok": True},
        },
        {
            "name": "legacy-prefix",
            "method": "*",
            "path": "/legacy/*",
            "match": "prefix",
            "status": 410,
            "body": "moved\n",
        },
    ],
}

LIMITS: Dict[str, Any] = {
    "version": 1,
    "routes": [
        {
            "name": "slow",
            "method": "GET",
            "path": "/slow",
            "latency_ms": 120,
            "json": {"slow": True},
        },
        {
            "name": "teapot",
            "method": "GET",
            "path": "/teapot",
            "status": 418,
            "body": "short and stout\n",
        },
        {
            "name": "cache-flush",
            "method": "DELETE",
            "path": "/cache",
            "status": 204,
        },
    ],
    "fallback": {"status": 404, "json": {"error": "no route matched"}},
}

PLAN: Dict[str, Any] = {
    "requests": [
        {
            "name": "health",
            "method": "GET",
            "path": "/health",
            "assert": {
                "status": 200,
                "headers": {"content-type": "application/json"},
                "json": {"status": "ok"},
            },
        },
        {
            "name": "users page 1",
            "method": "GET",
            "path": "/users",
            "query": {"page": "1"},
            "assert": {
                "status": 200,
                "headers": {"x-page": "1"},
                "json_paths": {
                    "users.length": 2,
                    "users[0].name": "ada",
                    "page": 1,
                },
            },
        },
        {
            "name": "user 42",
            "method": "GET",
            "path": "/users/42",
            "assert": {"json": {"id": "42", "name": "user-42"}},
        },
        {
            "name": "create user",
            "method": "POST",
            "path": "/users",
            "json": {"name": "linus"},
            "assert": {
                "status": 201,
                "headers": {"location": "/users/3"},
                "json": {"id": 3, "created": True},
            },
        },
        {
            "name": "flaky first",
            "method": "GET",
            "path": "/flaky",
            "assert": {"status": 503, "json": {"error": "unavailable"}},
        },
        {
            "name": "flaky second",
            "method": "GET",
            "path": "/flaky",
            "assert": {"status": 200, "json_paths": {"ok": True}},
        },
        {
            "name": "legacy prefix",
            "method": "GET",
            "path": "/legacy/v1/items",
            "assert": {"status": 410, "body_equals": "moved\n"},
        },
    ],
    "expect_record": {
        "count": 7,
        "routes": [
            "health",
            "users-page",
            "user-detail",
            "create-user",
            "flaky-once",
            "flaky-then-ok",
            "legacy-prefix",
        ],
        "methods": ["GET", "GET", "GET", "POST", "GET", "GET", "GET"],
        "bodies": ["", "", "", '{"name":"linus"}', "", "", ""],
    },
}

PLAN_FAIL: Dict[str, Any] = {
    "requests": [
        {
            "name": "slow ok",
            "method": "GET",
            "path": "/slow",
            "assert": {
                "status": 200,
                "json_paths": {"slow": True},
                "latency_ms": {"min": 50, "max": 5000},
            },
        },
        {
            "name": "missing route",
            "method": "GET",
            "path": "/nope",
            "assert": {"status": 200, "json": {"error": "no route matched"}},
        },
        {
            "name": "teapot",
            "method": "GET",
            "path": "/teapot",
            "assert": {
                "status": 418,
                "body_contains": "stout",
                "headers": {"content-type": "text/plain; charset=utf-8"},
            },
        },
        {
            "name": "cache flush",
            "method": "DELETE",
            "path": "/cache",
            "assert": {"status": 204, "body_equals": ""},
        },
    ],
    "expect_record": {
        "count": 4,
        "routes": ["slow", None, "teapot", "cache-flush"],
    },
}

BROKEN: Dict[str, Any] = {
    "version": 2,
    "routes": [
        {
            "name": "health",
            "method": "GET",
            "path": "health",
            "status": 99,
            "colr": "red",
        },
        {
            "name": "health",
            "method": "FETCH ALL",
            "path": "/items/{id}/{id}",
            "body": "hi",
            "json": {"a": 1},
            "latency_ms": -5,
            "times": 0,
        },
        {
            "name": "prefix",
            "method": "*",
            "path": "/files",
            "match": "prefix",
        },
        {
            "name": "tpl",
            "method": "GET",
            "path": "/users/{id}",
            "body": "hello {{name}}",
        },
    ],
    "extra": True,
}

EXAMPLES: Dict[str, Any] = {
    "api.json": API,
    "limits.json": LIMITS,
    "plan.json": PLAN,
    "plan-fail.json": PLAN_FAIL,
    "broken.json": BROKEN,
}


def render(value: Any) -> str:
    return json.dumps(value, indent=2, ensure_ascii=False) + "\n"


def expected_files() -> Dict[str, str]:
    return {name: render(value) for name, value in EXAMPLES.items()}


def main(argv: "list[str] | None" = None) -> int:
    parser = argparse.ArgumentParser(description="Generate or check the httpfixture examples.")
    parser.add_argument(
        "--check",
        action="store_true",
        help="verify examples/ is up to date without writing files",
    )
    parser.add_argument(
        "--out",
        default=str(DEFAULT_OUT),
        help="output directory (default: examples/ next to tools/)",
    )
    args = parser.parse_args(argv)
    out = Path(args.out)
    files = expected_files()

    if args.check:
        problems = []
        if out.exists() and not out.is_dir():
            problems.append("{} is not a directory".format(out))
        else:
            for name, text in files.items():
                path = out / name
                if not path.is_file():
                    problems.append("{} is missing".format(name))
                elif path.read_text(encoding="utf-8") != text:
                    problems.append("{} differs from the generator".format(name))
            if out.is_dir():
                for path in sorted(out.iterdir()):
                    if path.name not in files:
                        problems.append("{} is not generated".format(path.name))
        if problems:
            for problem in problems:
                print("DRIFT  {}".format(problem))
            return 1
        print("{} is up to date ({} files)".format(out.name + "/", len(files)))
        return 0

    out.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (out / name).write_text(text, encoding="utf-8")
    print("wrote {} files to {}".format(len(files), out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
