"""Command line behaviour, exit codes and the serve subcommand."""

from __future__ import annotations

import json
import signal
import socket
import subprocess
import sys
import unittest

from tests.support import ROOT, TempDir, run_cli, run_tool


class VersionAndUsageTests(unittest.TestCase):
    def test_version_flag(self):
        code, out, err = run_cli("--version")
        self.assertEqual((code, out, err), (0, "httpfixture 0.1.0\n", ""))

    def test_module_entry_point(self):
        proc = run_tool("-m", "httpfixture", "--version")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, "httpfixture 0.1.0\n")
        self.assertEqual(proc.stderr, "")

    def test_no_command_is_usage_error(self):
        code, out, err = run_cli()
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("usage: httpfixture", err)
        self.assertTrue(err.endswith("httpfixture: a command is required\n"))

    def test_unknown_command_is_usage_error(self):
        code, out, err = run_cli("explode")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("httpfixture: ", err)
        self.assertIn("invalid choice", err)

    def test_unknown_option_is_usage_error(self):
        code, out, err = run_cli("routes", "examples/api.json", "--nope")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertTrue(err.startswith("httpfixture: unrecognized arguments"))


class ValidateCommandTests(unittest.TestCase):
    def test_valid_blueprint_text(self):
        code, out, err = run_cli("validate", "examples/api.json")
        self.assertEqual(
            (code, out, err), (0, "valid blueprint: 7 routes (6 exact, 1 prefix)\n", "")
        )

    def test_valid_blueprint_json(self):
        code, out, err = run_cli("validate", "examples/limits.json", "--json")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out), {"valid": True, "routes": 3, "exact": 3, "prefix": 0})

    def test_json_flag_before_command(self):
        code, out, err = run_cli("--json", "validate", "examples/api.json")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out)["routes"], 7)

    def test_invalid_blueprint_text(self):
        code, out, err = run_cli("validate", "examples/broken.json")
        self.assertEqual(code, 1)
        self.assertEqual(err, "")
        lines = out.splitlines()
        self.assertEqual(lines[0], "invalid blueprint: 12 problems")
        self.assertEqual(lines[1], "  blueprint: unknown field 'extra'")
        self.assertIn("  version: must be 1", lines)
        self.assertIn("  routes[2].match: prefix routes must end the path with '*'", lines)
        self.assertEqual(len(lines), 13)

    def test_invalid_blueprint_json(self):
        code, out, err = run_cli("validate", "examples/broken.json", "--json")
        self.assertEqual((code, err), (1, ""))
        data = json.loads(out)
        self.assertEqual(list(data), ["valid", "problems"])
        self.assertFalse(data["valid"])
        self.assertEqual(len(data["problems"]), 12)

    def test_missing_file(self):
        code, out, err = run_cli("validate", "examples/does-not-exist.json")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertEqual(
            err,
            "httpfixture: examples/does-not-exist.json: cannot read blueprint: No such file or directory\n",
        )

    def test_missing_argument(self):
        code, out, err = run_cli("validate")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertTrue(
            err.startswith("httpfixture: the following arguments are required: BLUEPRINT")
        )


class RoutesCommandTests(unittest.TestCase):
    def test_routes_text(self):
        code, out, err = run_cli("routes", "examples/api.json")
        self.assertEqual((code, err), (0, ""))
        lines = out.splitlines()
        self.assertEqual(
            lines[0],
            "NAME           METHOD  PATH         STATUS  MATCH   LATENCY  TIMES",
        )
        self.assertEqual(
            lines[1],
            "health         GET     /health      200     exact   0ms      -",
        )
        self.assertEqual(
            lines[5],
            "flaky-once     GET     /flaky       503     exact   0ms      1",
        )
        self.assertEqual(
            lines[7],
            "legacy-prefix  *       /legacy/*    410     prefix  0ms      -",
        )
        self.assertEqual(lines[-1], "fallback: status 404 when no route matches")

    def test_routes_json(self):
        code, out, err = run_cli("routes", "--json", "examples/limits.json")
        self.assertEqual((code, err), (0, ""))
        data = json.loads(out)
        self.assertEqual(list(data), ["routes", "fallback"])
        self.assertEqual(data["fallback"], {"status": 404})
        self.assertEqual(
            data["routes"][0],
            {
                "name": "slow",
                "method": "GET",
                "path": "/slow",
                "match": "exact",
                "status": 200,
                "latency_ms": 120,
                "times": None,
                "response": "json",
            },
        )
        self.assertEqual([item["response"] for item in data["routes"]], ["json", "body", "empty"])

    def test_invalid_blueprint_exits_two(self):
        code, out, err = run_cli("routes", "examples/broken.json")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertTrue(
            err.startswith("httpfixture: examples/broken.json: blueprint: unknown field 'extra'; ")
        )
        self.assertIn("routes[0].path: must be a string starting with '/'", err)

    def test_missing_file_exits_two(self):
        code, out, err = run_cli("routes", "examples/does-not-exist.json")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertTrue(err.endswith("cannot read blueprint: No such file or directory\n"))


class RunCommandTests(unittest.TestCase):
    def test_run_success_text(self):
        code, out, err = run_cli("run", "examples/api.json", "examples/plan.json")
        self.assertEqual((code, err), (0, ""))
        lines = out.splitlines()
        self.assertEqual(lines[0], "PASS  health         GET /health -> 200  (3 checks)")
        self.assertEqual(lines[2], "PASS  user 42        GET /users/42 -> 200  (1 check)")
        self.assertEqual(lines[3], "PASS  create user    POST /users -> 201  (3 checks)")
        self.assertEqual(lines[7], "PASS  record         recorded requests  (4 checks)")
        self.assertEqual(lines[8], "8 passed, 0 failed, 8 total")

    def test_run_failure_text(self):
        code, out, err = run_cli("run", "examples/limits.json", "examples/plan-fail.json")
        self.assertEqual((code, err), (1, ""))
        lines = out.splitlines()
        self.assertEqual(lines[0], "PASS  slow ok        GET /slow -> 200  (3 checks)")
        self.assertEqual(lines[1], "FAIL  missing route  GET /nope -> 404  (2 checks)")
        self.assertEqual(lines[2], "        status: expected 200, got 404")
        self.assertEqual(lines[-1], "4 passed, 1 failed, 5 total")

    def test_run_json_success(self):
        code, out, err = run_cli("--json", "run", "examples/api.json", "examples/plan.json")
        self.assertEqual((code, err), (0, ""))
        data = json.loads(out)
        self.assertEqual(list(data), ["passed", "failed", "total", "requests"])
        self.assertEqual((data["passed"], data["failed"], data["total"]), (8, 0, 8))
        self.assertEqual(
            list(data["requests"][0]),
            ["name", "method", "path", "status", "checks", "failures"],
        )
        self.assertEqual(data["requests"][6]["path"], "/legacy/v1/items")
        self.assertEqual(data["requests"][7]["name"], "record")

    def test_run_json_failure_exits_one(self):
        code, out, err = run_cli("run", "--json", "examples/limits.json", "examples/plan-fail.json")
        self.assertEqual((code, err), (1, ""))
        data = json.loads(out)
        self.assertEqual((data["passed"], data["failed"], data["total"]), (4, 1, 5))
        self.assertEqual(data["requests"][1]["failures"], ["status: expected 200, got 404"])

    def test_run_record_file(self):
        with TempDir() as tmp:
            path = "{}/record.json".format(tmp)
            code, _, _ = run_cli("run", "examples/api.json", "examples/plan.json", "--record", path)
            self.assertEqual(code, 0)
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
        self.assertEqual(data["count"], 7)
        self.assertEqual(data["requests"][3]["body"], '{"name":"linus"}')
        self.assertEqual(data["requests"][2]["params"], {"id": "42"})
        self.assertEqual(data["requests"][6]["status"], 410)

    def test_run_record_file_in_missing_directory(self):
        code, out, err = run_cli(
            "run", "examples/api.json", "examples/plan.json", "--record", "/no/such/dir/record.json"
        )
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("cannot write record file", err)

    def test_run_invalid_blueprint(self):
        code, out, err = run_cli("run", "examples/broken.json", "examples/plan.json")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertTrue(err.startswith("httpfixture: examples/broken.json: "))

    def test_run_missing_plan(self):
        code, out, err = run_cli("run", "examples/api.json", "examples/does-not-exist.json")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertEqual(
            err,
            "httpfixture: examples/does-not-exist.json: cannot read plan: No such file or directory\n",
        )

    def test_run_invalid_plan(self):
        with TempDir() as tmp:
            path = "{}/plan.json".format(tmp)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write('{"requests": [{"path": "x"}]}')
            code, out, err = run_cli("run", "examples/api.json", path)
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertEqual(
            err,
            "httpfixture: {}: requests[0].path: must be a string starting with '/'\n".format(path),
        )

    def test_run_plan_that_is_not_json(self):
        with TempDir() as tmp:
            path = "{}/plan.json".format(tmp)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("{")
            code, out, err = run_cli("run", "examples/api.json", path)
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("invalid JSON in plan", err)

    def test_run_invalid_timeout(self):
        code, out, err = run_cli("run", "examples/api.json", "examples/plan.json", "--timeout", "0")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertEqual(err, "httpfixture: timeout must be greater than zero\n")

    def test_run_missing_arguments(self):
        code, out, err = run_cli("run", "examples/api.json")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertTrue(err.startswith("httpfixture: the following arguments are required: PLAN"))


class ServeCommandTests(unittest.TestCase):
    def start_serve(self, *args: str) -> subprocess.Popen:
        process = subprocess.Popen(
            [sys.executable, "-m", "httpfixture", "serve", *args],
            cwd=str(ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(self.stop, process)
        return process

    def stop(self, process: subprocess.Popen) -> None:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        for stream in (process.stdout, process.stderr):
            if stream is not None:
                stream.close()

    def test_serve_prints_bind_info_and_records_requests(self):
        import http.client

        with TempDir() as tmp:
            record_path = "{}/record.json".format(tmp)
            process = self.start_serve("examples/api.json", "--record", record_path)
            assert process.stdout is not None
            line = process.stdout.readline()
            info = json.loads(line)
            self.assertEqual(list(info), ["host", "port", "url", "routes", "record"])
            self.assertEqual(info["host"], "127.0.0.1")
            self.assertEqual(info["routes"], 7)
            self.assertEqual(info["record"], record_path)
            self.assertEqual(info["url"], "http://127.0.0.1:{}".format(info["port"]))
            connection = http.client.HTTPConnection("127.0.0.1", info["port"], timeout=5)
            try:
                connection.request("GET", "/health")
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(response.read(), b'{"status":"ok"}')
            finally:
                connection.close()
            with open(record_path, encoding="utf-8") as handle:
                recorded = json.load(handle)
            self.assertEqual(recorded["count"], 1)
            self.assertEqual(recorded["requests"][0]["route"], "health")
            process.send_signal(signal.SIGINT)
            out, err = process.communicate(timeout=10)
            self.assertEqual(process.returncode, 0, err)
            self.assertEqual(out, "")
            self.assertEqual(err, "")
            with open(record_path, encoding="utf-8") as handle:
                self.assertEqual(json.load(handle)["count"], 1)

    def test_serve_rejects_invalid_blueprint(self):
        proc = run_tool("-m", "httpfixture", "serve", "examples/broken.json")
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")
        self.assertTrue(proc.stderr.startswith("httpfixture: examples/broken.json: "))

    def test_serve_rejects_invalid_port(self):
        for port in ("-1", "70000"):
            with self.subTest(port=port):
                proc = run_tool("-m", "httpfixture", "serve", "examples/api.json", "--port", port)
                self.assertEqual(proc.returncode, 2)
                self.assertEqual(proc.stdout, "")
                self.assertEqual(proc.stderr, "httpfixture: port must be between 0 and 65535\n")

    def test_serve_reports_busy_port(self):
        holder = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        holder.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        holder.bind(("127.0.0.1", 0))
        holder.listen(1)
        try:
            port = holder.getsockname()[1]
            proc = run_tool("-m", "httpfixture", "serve", "examples/api.json", "--port", str(port))
        finally:
            holder.close()
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")
        self.assertIn("cannot listen on 127.0.0.1:{}".format(port), proc.stderr)

    def test_serve_reports_unwritable_record_path(self):
        proc = run_tool(
            "-m",
            "httpfixture",
            "serve",
            "examples/api.json",
            "--record",
            "/no/such/dir/record.json",
        )
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")
        self.assertIn("cannot write record file", proc.stderr)


if __name__ == "__main__":
    unittest.main()
