"""Examples, README output and packaging documentation stay in sync."""

from __future__ import annotations

import ast
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Dict

from httpfixture import __version__
from httpfixture.assertions import parse_plan
from httpfixture.blueprint import parse_blueprint, substitute
from httpfixture.errors import BlueprintError
from tests.support import ROOT, run_tool

EXAMPLES = ROOT / "examples"
EXPECTED_UNIT_TESTS = 246
EXAMPLE_FILES = [
    "api.json",
    "broken.json",
    "limits.json",
    "plan-fail.json",
    "plan.json",
]

MIT_TEXT = (
    "MIT License\n"
    "\n"
    "Copyright (c) 2026 David Pluhařík\n"
    "\n"
    "Permission is hereby granted, free of charge, to any person obtaining a copy\n"
    'of this software and associated documentation files (the "Software"), to deal\n'
    "in the Software without restriction, including without limitation the rights\n"
    "to use, copy, modify, merge, publish, distribute, sublicense, and/or sell\n"
    "copies of the Software, and to permit persons to whom the Software is\n"
    "furnished to do so, subject to the following conditions:\n"
    "\n"
    "The above copyright notice and this permission notice shall be included in all\n"
    "copies or substantial portions of the Software.\n"
    "\n"
    'THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR\n'
    "IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,\n"
    "FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE\n"
    "AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER\n"
    "LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,\n"
    "OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE\n"
    "SOFTWARE.\n"
)


def normalized(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def example_bytes(directory: Path) -> Dict[str, bytes]:
    return {name: (directory / name).read_bytes() for name in EXAMPLE_FILES}


class DemoGeneratorTests(unittest.TestCase):
    def test_make_demo_check_passes(self):
        proc = run_tool("tools/make_demo.py", "--check")
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertEqual(proc.stdout, "examples/ is up to date (5 files)\n")
        self.assertEqual(proc.stderr, "")

    def test_example_directory_shape(self):
        names = sorted(
            path.relative_to(EXAMPLES).as_posix() for path in EXAMPLES.rglob("*") if path.is_file()
        )
        self.assertEqual(names, EXAMPLE_FILES)
        directories = [path for path in EXAMPLES.rglob("*") if path.is_dir()]
        self.assertEqual(directories, [])

    def test_example_blueprints_parse(self):
        api = parse_blueprint(json.loads((EXAMPLES / "api.json").read_text(encoding="utf-8")))
        self.assertEqual(
            api.route_names(),
            [
                "health",
                "users-page",
                "user-detail",
                "create-user",
                "flaky-once",
                "flaky-then-ok",
                "legacy-prefix",
            ],
        )
        self.assertEqual(api.count_by_match(), {"exact": 6, "prefix": 1})
        self.assertEqual([item.status for item in api.routes], [200, 200, 200, 201, 503, 200, 410])
        self.assertEqual(api.routes[4].times, 1)
        self.assertEqual(api.routes[6].method, "*")
        limits = parse_blueprint(json.loads((EXAMPLES / "limits.json").read_text(encoding="utf-8")))
        self.assertEqual(limits.routes[0].latency_ms, 120)
        self.assertEqual(limits.routes[2].status, 204)
        self.assertEqual(limits.fallback.status, 404)
        self.assertEqual(limits.fallback.json_body, {"error": "no route matched"})

    def test_example_plans_parse(self):
        plan = parse_plan(json.loads((EXAMPLES / "plan.json").read_text(encoding="utf-8")))
        self.assertEqual(len(plan.requests), 7)
        self.assertEqual(
            plan.expect_record.routes,
            [
                "health",
                "users-page",
                "user-detail",
                "create-user",
                "flaky-once",
                "flaky-then-ok",
                "legacy-prefix",
            ],
        )
        self.assertEqual(plan.expect_record.bodies[3], '{"name":"linus"}')
        failing = parse_plan(json.loads((EXAMPLES / "plan-fail.json").read_text(encoding="utf-8")))
        self.assertEqual(
            [item.name for item in failing.requests],
            ["slow ok", "missing route", "teapot", "cache flush"],
        )
        self.assertEqual(failing.requests[0].expect.latency_min, 50)
        self.assertEqual(failing.expect_record.routes, ["slow", None, "teapot", "cache-flush"])

    def test_broken_example_is_invalid(self):
        data = json.loads((EXAMPLES / "broken.json").read_text(encoding="utf-8"))
        with self.assertRaises(BlueprintError) as caught:
            parse_blueprint(data)
        problems = caught.exception.problems
        self.assertEqual(len(problems), 12)
        self.assertEqual(problems[0], "blueprint: unknown field 'extra'")
        self.assertIn("routes[2].match: prefix routes must end the path with '*'", problems)
        self.assertIn(
            "routes[3].body: placeholder {{name}} does not name a path parameter", problems
        )

    def test_example_placeholders_refer_to_parameters(self):
        api = json.loads((EXAMPLES / "api.json").read_text(encoding="utf-8"))
        detail = api["routes"][2]
        self.assertEqual(substitute(detail["json"]["name"], {"id": "42"}), "user-42")

    def test_generator_writes_and_checks_temporary_directory(self):
        with tempfile.TemporaryDirectory(prefix="httpfixture-demo-test-") as tmp:
            out = Path(tmp) / "examples"
            proc = run_tool("tools/make_demo.py", "--out", str(out))
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            self.assertEqual(proc.stdout, "wrote 5 files to {}\n".format(out))
            self.assertEqual(proc.stderr, "")
            self.assertEqual(example_bytes(out), example_bytes(EXAMPLES))
            check = run_tool("tools/make_demo.py", "--out", str(out), "--check")
            self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
            self.assertEqual(check.stdout, "examples/ is up to date (5 files)\n")

    def test_generator_is_deterministic(self):
        with tempfile.TemporaryDirectory(prefix="httpfixture-demo-a-") as first:
            with tempfile.TemporaryDirectory(prefix="httpfixture-demo-b-") as second:
                for directory in (first, second):
                    proc = run_tool("tools/make_demo.py", "--out", directory)
                    self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
                    self.assertEqual(proc.stderr, "")
                self.assertEqual(example_bytes(Path(first)), example_bytes(Path(second)))

    def test_check_detects_missing_changed_or_extra_files(self):
        for case in ("missing_file", "changed_file", "extra_file", "empty_directory"):
            with self.subTest(case=case):
                with tempfile.TemporaryDirectory(prefix="httpfixture-demo-stale-") as tmp:
                    copy = Path(tmp) / "examples"
                    if case != "empty_directory":
                        copy.mkdir()
                        for name in EXAMPLE_FILES:
                            shutil.copy2(str(EXAMPLES / name), str(copy / name))
                    wanted = None
                    if case == "missing_file":
                        (copy / "api.json").unlink()
                        wanted = "api.json is missing"
                    elif case == "changed_file":
                        path = copy / "limits.json"
                        path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
                        wanted = "limits.json differs from the generator"
                    elif case == "extra_file":
                        (copy / "extra.json").write_text("{}\n", encoding="utf-8")
                        wanted = "extra.json is not generated"
                    proc = run_tool("tools/make_demo.py", "--out", str(copy), "--check")
                    self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
                    self.assertEqual(proc.stderr, "")
                    self.assertTrue(proc.stdout.startswith("DRIFT  "))
                    if wanted is None:
                        self.assertEqual(proc.stdout.count("DRIFT  "), 5)
                    else:
                        self.assertIn("DRIFT  " + wanted, proc.stdout)

    def test_check_missing_directory_or_regular_file(self):
        with tempfile.TemporaryDirectory(prefix="httpfixture-demo-missing-") as tmp:
            missing = Path(tmp) / "examples-not-here"
            proc = run_tool("tools/make_demo.py", "--out", str(missing), "--check")
            self.assertEqual(proc.returncode, 1)
            self.assertEqual(proc.stderr, "")
            self.assertEqual(proc.stdout.count("DRIFT  "), 5)
            self.assertIn("plan.json is missing", proc.stdout)
            regular = Path(tmp) / "file"
            regular.write_text("x", encoding="utf-8")
            proc = run_tool("tools/make_demo.py", "--out", str(regular), "--check")
            self.assertEqual(proc.returncode, 1)
            self.assertEqual(proc.stderr, "")
            self.assertIn("is not a directory", proc.stdout)


class DocumentationTests(unittest.TestCase):
    def readme(self) -> str:
        return (ROOT / "README.md").read_text(encoding="utf-8")

    def test_check_readme_script_matches_current_output(self):
        proc = run_tool("scripts/check_readme.py")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(proc.stdout, "7 of 7 documented command blocks match real output\n")
        self.assertEqual(proc.stderr, "")

    def test_readme_documents_sections_and_behavior(self):
        text = normalized(self.readme())
        for phrase in (
            "# httpfixture",
            "## Purpose",
            "## Problem",
            "## Features",
            "## Demo",
            "## Installation",
            "## Quick start",
            "### Blueprint format",
            "### Replay plans and assertions",
            "### JSON output",
            "## Configuration",
            "## Architecture",
            "## Stack",
            "## Testing",
            "## Security notes",
            "## Limitations",
            "## License",
            "httpfixture --version",
            "httpfixture validate examples/api.json",
            "httpfixture routes examples/api.json",
            "httpfixture run examples/api.json examples/plan.json",
            "httpfixture run examples/limits.json examples/plan-fail.json",
            "httpfixture validate examples/broken.json",
            "httpfixture routes examples/does-not-exist.json",
            "httpfixture serve examples/api.json --port 0",
            "httpfixture --json run examples/limits.json examples/plan-fail.json",
            "`latency_ms`",
            "`times`",
            "`expect_record`",
            "`json_paths`",
            "`{{param}}`",
            "1 MiB",
            "127.0.0.1",
            "Python 3.9",
            "zero runtime dependencies",
            "MIT",
            "0.1.0",
            "Exit code 2",
            "The checked-in test suite has {} tests.".format(EXPECTED_UNIT_TESTS),
        ):
            self.assertIn(phrase, text, phrase)
        self.assertNotIn("@@" + "media", text)
        self.assertNotIn("TO" + "DO", text)

    def test_readme_console_blocks_are_only_the_checked_ones(self):
        text = self.readme()
        blocks = text.split("```console\n")[1:]
        self.assertEqual(len(blocks), 7)
        commands = [block.splitlines()[0] for block in blocks]
        self.assertEqual(
            commands,
            [
                "$ httpfixture --version",
                "$ httpfixture validate examples/api.json",
                "$ httpfixture routes examples/api.json",
                "$ httpfixture run examples/api.json examples/plan.json",
                "$ httpfixture run examples/limits.json examples/plan-fail.json",
                "$ httpfixture validate examples/broken.json",
                "$ httpfixture routes examples/does-not-exist.json",
            ],
        )

    def test_readme_json_example_matches_cli(self):
        text = self.readme()
        marker = "prints (and still exits 1):\n\n```json\n"
        self.assertIn(marker, text)
        block = text.split(marker, 1)[1].split("```", 1)[0]
        documented = json.loads(block)
        proc = run_tool(
            "-m",
            "httpfixture",
            "--json",
            "run",
            "examples/limits.json",
            "examples/plan-fail.json",
        )
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertEqual(proc.stderr, "")
        self.assertEqual(json.loads(proc.stdout), documented)
        self.assertEqual(list(documented), ["passed", "failed", "total", "requests"])
        self.assertEqual(
            (documented["passed"], documented["failed"], documented["total"]), (4, 1, 5)
        )
        self.assertEqual(documented["requests"][1]["failures"], ["status: expected 200, got 404"])

    def test_changelog_is_current(self):
        text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertTrue(
            text.startswith("# Changelog\n\n## 0.1.0 — 2026-12-18\n\nInitial release.\n")
        )
        flat = normalized(text)
        for phrase in (
            "`httpfixture validate BLUEPRINT`",
            "`httpfixture routes BLUEPRINT`",
            "`httpfixture serve BLUEPRINT [--host HOST] [--port PORT] [--record FILE]`",
            "`httpfixture run BLUEPRINT PLAN [--record FILE] [--json]`",
            "`{{param}}`",
            "1 MiB request body limit",
            "Exit codes: 0 clean or completed, 1 invalid blueprint from `validate` or failed checks from `run`, 2 usage, I/O, invalid plan, invalid port or bind errors",
            "matrix for Python 3.9, 3.11, 3.13 and 3.14",
            "Python 3.9+, zero runtime dependencies, {} unit tests; MIT licensed.".format(
                EXPECTED_UNIT_TESTS
            ),
            "Loopback by default",
        ):
            self.assertIn(phrase, flat, phrase)
        self.assertEqual(
            text.rstrip("\n").splitlines()[-1],
            "- Loopback by default, no subprocesses, no outbound connections except the loopback requests made by `run`, and no environment variables read.",
        )

    def test_ci_workflow_shape(self):
        text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        for phrase in (
            'python-version: ["3.9", "3.11", "3.13", "3.14"]',
            "actions/checkout@v7",
            "actions/setup-python@v7",
            "python -m pip install -e .",
            "python -m unittest discover -s tests -t . -v",
            "httpfixture --version",
            "httpfixture validate examples/api.json > /dev/null",
            "httpfixture validate examples/api.json --json > /dev/null",
            "httpfixture --json validate examples/limits.json > /dev/null",
            "httpfixture routes examples/api.json > /dev/null",
            "httpfixture --json routes examples/limits.json > /dev/null",
            "httpfixture run examples/api.json examples/plan.json > /dev/null",
            "httpfixture --json run examples/api.json examples/plan.json > /dev/null",
            "httpfixture run --json examples/api.json examples/plan.json > /dev/null",
            "if httpfixture run examples/limits.json examples/plan-fail.json > /dev/null 2>&1; then",
            "if httpfixture --json run examples/limits.json examples/plan-fail.json > /dev/null 2>&1; then",
            "if httpfixture validate examples/broken.json > /dev/null 2>&1; then",
            "if httpfixture validate examples/broken.json --json > /dev/null 2>&1; then",
            "if httpfixture routes examples/broken.json > /dev/null 2>&1; then",
            "if httpfixture routes examples/does-not-exist.json > /dev/null 2>&1; then",
            "if httpfixture run examples/api.json examples/does-not-exist.json > /dev/null 2>&1; then",
            "if httpfixture serve examples/broken.json > /dev/null 2>&1; then",
            "if httpfixture > /dev/null 2>&1; then",
            "test $? -eq 1",
            "test $? -eq 2",
            "set -euo pipefail",
            'python-version: "3.12"',
            "python tools/make_demo.py --check",
            "python scripts/check_readme.py",
            "ruff==0.17.7",
            "ruff check .",
            "ruff format --check .",
        ):
            self.assertIn(phrase, text, phrase)
        self.assertNotIn("pip install pytest", text)

    def test_publish_script_metadata(self):
        path = ROOT / "publish.sh"
        text = path.read_text(encoding="utf-8")
        for phrase in (
            'REPO="davidpluharik-wq/httpfixture"',
            "v0.1.0",
            "Local HTTP fixture server with deterministic routing, request recording, latency injection and JSON assertions for integration tests.",
            '"cli","fixture","http","json","mock","server","stub","testing"',
            "8 topics",
            "repository exists",
            "already exists",
            "set -euo pipefail",
            'gh release create "$TAG" --verify-tag',
        ):
            self.assertIn(phrase, text, phrase)
        self.assertNotIn("git push --force", text)
        self.assertEqual(text.count('"names":'), 1)
        self.assertTrue(path.stat().st_mode & 0o111)
        proc = subprocess.run(["bash", "-n", str(path)], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)


class PackagingTests(unittest.TestCase):
    def pyproject(self) -> str:
        return (ROOT / "pyproject.toml").read_text(encoding="utf-8")

    def test_readme_is_shipped_as_project_readme(self):
        pyproject = self.pyproject()
        self.assertIn('readme = "README.md"', pyproject)
        self.assertIn('httpfixture = "httpfixture.cli:main"', pyproject)
        self.assertIn('license-files = ["LICENSE"]', pyproject)
        manifest = (ROOT / "MANIFEST.in").read_text(encoding="utf-8")
        for phrase in (
            "include LICENSE",
            "include README.md",
            "include CHANGELOG.md",
            "include httpfixture/py.typed",
            "recursive-include tests *.py",
            "recursive-include scripts *.py",
            "recursive-include tools *.py",
        ):
            self.assertIn(phrase, manifest, phrase)
        for name in EXAMPLE_FILES:
            self.assertIn("include examples/" + name, manifest, name)
        self.assertNotIn("recursive-include examples", manifest)

    def test_pyproject_metadata(self):
        pyproject = self.pyproject()
        for phrase in (
            'name = "httpfixture"',
            'version = "0.1.0"',
            'requires-python = ">=3.9"',
            'license = "MIT"',
            "David Pluhařík",
            "https://github.com/davidpluharik-wq/httpfixture",
            "Local HTTP fixture server with deterministic routing",
            "line-length = 100",
            'target-version = "py39"',
            'select = ["E", "F", "I", "B"]',
            'ignore = ["E501"]',
            'known-first-party = ["httpfixture"]',
            'httpfixture = ["py.typed"]',
            'packages = ["httpfixture"]',
            '"http"',
            '"mock"',
            '"fixture"',
            '"testing"',
            '"server"',
            '"stub"',
            '"cli"',
            '"json"',
        ):
            self.assertIn(phrase, pyproject, phrase)

    def test_no_runtime_dependencies_declared(self):
        pyproject = self.pyproject()
        self.assertNotIn("dependencies =", pyproject)
        self.assertNotIn("[project.optional-dependencies]", pyproject)

    def test_package_imports_only_stdlib(self):
        allowed = {
            "__future__",
            "argparse",
            "dataclasses",
            "http",
            "httpfixture",
            "json",
            "os",
            "pathlib",
            "re",
            "sys",
            "threading",
            "time",
            "typing",
            "urllib",
        }
        for path in sorted((ROOT / "httpfixture").glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [alias.name.split(".")[0] for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    names = [node.module.split(".")[0]]
                for name in names:
                    self.assertIn(name, allowed, "{} imports {}".format(path.name, name))

    def test_package_module_list(self):
        names = sorted(path.name for path in (ROOT / "httpfixture").glob("*.py"))
        self.assertEqual(
            names,
            [
                "__init__.py",
                "__main__.py",
                "assertions.py",
                "blueprint.py",
                "cli.py",
                "errors.py",
                "files.py",
                "render.py",
                "server.py",
            ],
        )

    def test_tools_and_scripts_import_only_stdlib(self):
        allowed = {
            "__future__",
            "argparse",
            "json",
            "pathlib",
            "subprocess",
            "sys",
            "typing",
        }
        for directory in ("tools", "scripts"):
            for path in sorted((ROOT / directory).glob("*.py")):
                tree = ast.parse(path.read_text(encoding="utf-8"))
                for node in ast.walk(tree):
                    names = []
                    if isinstance(node, ast.Import):
                        names = [alias.name.split(".")[0] for alias in node.names]
                    elif isinstance(node, ast.ImportFrom) and node.module:
                        names = [node.module.split(".")[0]]
                    for name in names:
                        self.assertIn(name, allowed, "{} imports {}".format(path.name, name))

    def test_tests_import_only_stdlib_or_package(self):
        allowed = {
            "__future__",
            "ast",
            "contextlib",
            "copy",
            "http",
            "httpfixture",
            "io",
            "json",
            "os",
            "pathlib",
            "re",
            "shutil",
            "signal",
            "socket",
            "subprocess",
            "sys",
            "tempfile",
            "tests",
            "threading",
            "time",
            "typing",
            "unittest",
        }
        for path in sorted((ROOT / "tests").glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [alias.name.split(".")[0] for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    names = [node.module.split(".")[0]]
                for name in names:
                    self.assertIn(name, allowed, "{} imports {}".format(path.name, name))

    def test_version_is_consistent(self):
        self.assertEqual(__version__, "0.1.0")
        init = (ROOT / "httpfixture" / "__init__.py").read_text(encoding="utf-8")
        self.assertIn('__version__ = "0.1.0"', init)
        self.assertTrue((ROOT / "httpfixture" / "py.typed").is_file())
        self.assertEqual((ROOT / "httpfixture" / "py.typed").read_bytes(), b"")
        self.assertEqual((ROOT / "LICENSE").read_text(encoding="utf-8"), MIT_TEXT)


if __name__ == "__main__":
    unittest.main()
