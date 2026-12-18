"""FixtureApp routing, the HTTP server wrapper and request recording."""

from __future__ import annotations

import http.client
import json
import os
import socket
import threading
import time
import unittest
from typing import Any, Dict, List, Optional

from httpfixture.errors import HttpFixtureError
from httpfixture.server import (
    DEFAULT_MAX_BODY_BYTES,
    FixtureApp,
    FixtureServer,
    Response,
    start_background,
    stop_background,
)
from tests.support import TempDir, blueprint


def make_app(
    routes: List[Dict[str, Any]],
    fallback: Optional[Dict[str, Any]] = None,
    max_body_bytes: int = DEFAULT_MAX_BODY_BYTES,
) -> FixtureApp:
    return FixtureApp(blueprint(routes, fallback), max_body_bytes=max_body_bytes)


def request(
    port: int,
    method: str,
    target: str,
    body: Optional[bytes] = None,
    headers: Optional[Dict[str, str]] = None,
) -> "tuple[int, Dict[str, str], bytes]":
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request(method, target, body=body, headers=headers or {})
        response = connection.getresponse()
        data = response.read()
        collected = {key.lower(): value for key, value in response.getheaders()}
        return response.status, collected, data
    finally:
        connection.close()


class AppResponseTests(unittest.TestCase):
    def test_json_response_defaults(self):
        app = make_app([{"method": "GET", "path": "/health", "json": {"status": "ok", "n": 2}}])
        response = app.handle("GET", "/health")
        self.assertIsInstance(response, Response)
        self.assertEqual(response.status, 200)
        self.assertEqual(response.body, b'{"status":"ok","n":2}')
        self.assertEqual(response.headers["Content-Type"], "application/json")
        self.assertEqual(response.headers["Content-Length"], str(len(response.body)))
        self.assertEqual(response.latency_ms, 0)
        self.assertEqual(response.route, "route-1")

    def test_json_response_keeps_unicode_and_key_order(self):
        app = make_app(
            [{"method": "GET", "path": "/u", "json": {"z": "žluťoučký", "a": [1, True]}}]
        )
        response = app.handle("GET", "/u")
        self.assertEqual(response.body.decode("utf-8"), '{"z":"žluťoučký","a":[1,true]}')

    def test_text_body_defaults(self):
        app = make_app([{"method": "GET", "path": "/t", "body": "hello\n"}])
        response = app.handle("GET", "/t")
        self.assertEqual(response.body, b"hello\n")
        self.assertEqual(response.headers["Content-Type"], "text/plain; charset=utf-8")
        self.assertEqual(response.headers["Content-Length"], "6")

    def test_empty_route_has_no_content_type(self):
        app = make_app([{"method": "GET", "path": "/empty", "status": 204}])
        response = app.handle("GET", "/empty")
        self.assertEqual(response.status, 204)
        self.assertEqual(response.body, b"")
        self.assertNotIn("Content-Type", response.headers)
        self.assertNotIn("Content-Length", response.headers)

    def test_204_and_304_drop_body_and_default_headers(self):
        for status in (204, 304):
            with self.subTest(status=status):
                app = make_app(
                    [{"method": "GET", "path": "/x", "status": status, "json": {"a": 1}}]
                )
                response = app.handle("GET", "/x")
                self.assertEqual(response.body, b"")
                self.assertNotIn("Content-Type", response.headers)
                self.assertNotIn("Content-Length", response.headers)

    def test_204_keeps_explicit_headers(self):
        app = make_app(
            [{"method": "DELETE", "path": "/x", "status": 204, "headers": {"X-Done": "1"}}]
        )
        response = app.handle("DELETE", "/x")
        self.assertEqual(response.headers, {"X-Done": "1"})

    def test_custom_content_type_overrides_default_case_insensitively(self):
        app = make_app(
            [
                {
                    "method": "GET",
                    "path": "/x",
                    "json": {"a": 1},
                    "headers": {"content-type": "application/problem+json"},
                }
            ]
        )
        response = app.handle("GET", "/x")
        self.assertEqual(
            response.headers, {"content-type": "application/problem+json", "Content-Length": "7"}
        )

    def test_custom_headers_are_preserved(self):
        app = make_app([{"method": "GET", "path": "/x", "headers": {"X-A": "1", "X-B": "2"}}])
        response = app.handle("GET", "/x")
        self.assertEqual(response.headers["X-A"], "1")
        self.assertEqual(response.headers["X-B"], "2")

    def test_status_codes_pass_through(self):
        app = make_app([{"method": "GET", "path": "/x", "status": 418, "body": "tea"}])
        self.assertEqual(app.handle("GET", "/x").status, 418)

    def test_placeholders_in_body_headers_and_json(self):
        app = make_app(
            [
                {
                    "method": "GET",
                    "path": "/users/{id}/files/{name}",
                    "headers": {"X-User": "u-{{id}}"},
                    "json": {
                        "id": "{{id}}",
                        "nested": ["file:{{name}}", {"owner": "{{id}}"}],
                        "count": 1,
                    },
                }
            ]
        )
        response = app.handle("GET", "/users/42/files/report.pdf")
        self.assertEqual(response.headers["X-User"], "u-42")
        self.assertEqual(
            json.loads(response.body.decode("utf-8")),
            {"id": "42", "nested": ["file:report.pdf", {"owner": "42"}], "count": 1},
        )

    def test_placeholders_in_text_body(self):
        app = make_app([{"method": "GET", "path": "/users/{id}", "body": "user {{id}}\n"}])
        self.assertEqual(app.handle("GET", "/users/9").body, b"user 9\n")

    def test_first_matching_route_wins(self):
        app = make_app(
            [
                {"name": "first", "method": "GET", "path": "/x", "body": "one"},
                {"name": "second", "method": "GET", "path": "/x", "body": "two"},
            ]
        )
        response = app.handle("GET", "/x")
        self.assertEqual(response.body, b"one")
        self.assertEqual(response.route, "first")

    def test_fallback_default_is_empty_404(self):
        app = make_app([{"method": "GET", "path": "/x"}])
        response = app.handle("GET", "/missing")
        self.assertEqual(response.status, 404)
        self.assertEqual(response.body, b"")
        self.assertEqual(response.headers, {"Content-Length": "0"})
        self.assertIsNone(response.route)

    def test_fallback_configured(self):
        app = make_app(
            [{"method": "GET", "path": "/x"}],
            fallback={"status": 410, "headers": {"X-Why": "gone"}, "json": {"error": "gone"}},
        )
        response = app.handle("GET", "/missing")
        self.assertEqual(response.status, 410)
        self.assertEqual(response.headers["X-Why"], "gone")
        self.assertEqual(response.body, b'{"error":"gone"}')
        self.assertIsNone(response.route)

    def test_times_exhausts_route(self):
        app = make_app(
            [
                {
                    "name": "once",
                    "method": "GET",
                    "path": "/x",
                    "times": 1,
                    "status": 503,
                    "body": "busy",
                },
                {"name": "then", "method": "GET", "path": "/x", "body": "ok"},
            ]
        )
        first = app.handle("GET", "/x")
        second = app.handle("GET", "/x")
        third = app.handle("GET", "/x")
        self.assertEqual((first.status, first.route), (503, "once"))
        self.assertEqual((second.status, second.route), (200, "then"))
        self.assertEqual((third.status, third.route), (200, "then"))
        self.assertEqual(app.hit_counts(), {"once": 1, "then": 2})

    def test_times_without_later_route_falls_back(self):
        app = make_app([{"name": "once", "method": "GET", "path": "/x", "times": 2, "body": "a"}])
        self.assertEqual(app.handle("GET", "/x").status, 200)
        self.assertEqual(app.handle("GET", "/x").status, 200)
        third = app.handle("GET", "/x")
        self.assertEqual(third.status, 404)
        self.assertIsNone(third.route)

    def test_route_latency_is_reported_not_slept(self):
        app = make_app([{"method": "GET", "path": "/slow", "latency_ms": 150}])
        started = time.monotonic()
        response = app.handle("GET", "/slow")
        elapsed = time.monotonic() - started
        self.assertEqual(response.latency_ms, 150)
        self.assertLess(elapsed, 0.1)

    def test_method_is_normalised(self):
        app = make_app([{"method": "POST", "path": "/x", "status": 201}])
        self.assertEqual(app.handle("post", "/x").status, 201)


class AppRequestParsingTests(unittest.TestCase):
    def test_query_string_is_parsed_into_record(self):
        app = make_app([{"method": "GET", "path": "/search", "query": {"q": "x"}}])
        app.handle("GET", "/search?q=x&tag=a&tag=b&empty=")
        record = app.records()[0]
        self.assertEqual(record["path"], "/search")
        self.assertEqual(record["query"], {"q": ["x"], "tag": ["a", "b"], "empty": [""]})

    def test_query_requirement_uses_any_value(self):
        app = make_app([{"method": "GET", "path": "/s", "query": {"tag": "b"}, "body": "hit"}])
        self.assertEqual(app.handle("GET", "/s?tag=a&tag=b").body, b"hit")
        self.assertEqual(app.handle("GET", "/s?tag=a").status, 404)

    def test_root_target_and_empty_path(self):
        app = make_app([{"method": "GET", "path": "/", "body": "root"}])
        self.assertEqual(app.handle("GET", "/").body, b"root")
        self.assertEqual(app.handle("GET", "").body, b"root")
        self.assertEqual(app.handle("GET", "?x=1").body, b"root")

    def test_headers_are_recorded_lower_case(self):
        app = make_app([{"method": "GET", "path": "/x"}])
        app.handle("GET", "/x", headers={"X-Custom": "Value", "Accept": "*/*"})
        record = app.records()[0]
        self.assertEqual(record["headers"], {"x-custom": "Value", "accept": "*/*"})

    def test_body_is_recorded_as_text(self):
        app = make_app([{"method": "POST", "path": "/x"}])
        app.handle("POST", "/x", body='{"a":1}'.encode("utf-8"))
        self.assertEqual(app.records()[0]["body"], '{"a":1}')

    def test_invalid_utf8_body_is_replaced(self):
        app = make_app([{"method": "POST", "path": "/x"}])
        app.handle("POST", "/x", body=b"ok\xff")
        self.assertEqual(app.records()[0]["body"], "ok\ufffd")

    def test_default_headers_and_body_are_empty(self):
        app = make_app([{"method": "GET", "path": "/x"}])
        app.handle("GET", "/x")
        record = app.records()[0]
        self.assertEqual(record["headers"], {})
        self.assertEqual(record["body"], "")

    def test_record_fields(self):
        app = make_app(
            [
                {
                    "name": "post",
                    "method": "POST",
                    "path": "/items/{id}",
                    "latency_ms": 30,
                    "status": 201,
                }
            ]
        )
        app.handle("POST", "/items/5?dry=1", body=b"data")
        record = app.records()[0]
        self.assertEqual(
            record,
            {
                "seq": 1,
                "method": "POST",
                "path": "/items/5",
                "query": {"dry": ["1"]},
                "headers": {},
                "body": "data",
                "route": "post",
                "status": 201,
                "params": {"id": "5"},
                "latency_ms": 30,
            },
        )

    def test_records_are_numbered_and_isolated(self):
        app = make_app(
            [
                {"name": "a", "method": "GET", "path": "/a"},
                {"name": "b", "method": "GET", "path": "/b"},
            ]
        )
        app.handle("GET", "/a")
        app.handle("GET", "/missing")
        app.handle("GET", "/b")
        records = app.records()
        self.assertEqual([item["seq"] for item in records], [1, 2, 3])
        self.assertEqual([item["route"] for item in records], ["a", None, "b"])
        records[0]["route"] = "mutated"
        records.append({"seq": 99})
        self.assertEqual(len(app.records()), 3)
        self.assertEqual(app.records()[0]["route"], "a")

    def test_unmatched_request_records_empty_params(self):
        app = make_app([{"method": "GET", "path": "/x"}])
        app.handle("GET", "/no?x=1")
        record = app.records()[0]
        self.assertEqual(record["params"], {})
        self.assertEqual(record["status"], 404)

    def test_body_over_limit_returns_413(self):
        app = make_app([{"method": "POST", "path": "/x"}], max_body_bytes=4)
        response = app.handle("POST", "/x", body=b"12345")
        self.assertEqual(response.status, 413)
        self.assertIsNone(response.route)
        self.assertEqual(json.loads(response.body.decode("utf-8"))["limit"], 4)
        record = app.records()[0]
        self.assertEqual(record["status"], 413)
        self.assertIsNone(record["route"])

    def test_body_at_limit_is_accepted(self):
        app = make_app([{"method": "POST", "path": "/x"}], max_body_bytes=4)
        self.assertEqual(app.handle("POST", "/x", body=b"1234").status, 200)

    def test_hit_counts_copies(self):
        app = make_app([{"name": "a", "method": "GET", "path": "/a"}])
        app.handle("GET", "/a")
        counts = app.hit_counts()
        counts["a"] = 99
        self.assertEqual(app.hit_counts(), {"a": 1})

    def test_parallel_requests_are_recorded_consistently(self):
        app = make_app([{"method": "POST", "path": "/x"}])
        threads = [
            threading.Thread(
                target=app.handle, args=("POST", "/x"), kwargs={"body": str(i).encode()}
            )
            for i in range(20)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        records = app.records()
        self.assertEqual([item["seq"] for item in records], list(range(1, 21)))
        self.assertEqual(
            sorted(item["body"] for item in records), sorted(str(i) for i in range(20))
        )


class ServerTests(unittest.TestCase):
    def serve(
        self,
        routes: List[Dict[str, Any]],
        fallback: Optional[Dict[str, Any]] = None,
        record_path: Optional[str] = None,
        max_body_bytes: int = DEFAULT_MAX_BODY_BYTES,
    ) -> "tuple[FixtureApp, FixtureServer, threading.Thread]":
        app = make_app(routes, fallback, max_body_bytes)
        server, thread = start_background(app, record_path=record_path)
        self.addCleanup(stop_background, server, thread)
        self._port = server.port()
        return app, server, thread

    def test_get_json_round_trip(self):
        app, server, _ = self.serve([{"method": "GET", "path": "/health", "json": {"ok": True}}])
        status, headers, body = request(server.port(), "GET", "/health")
        self.assertEqual(status, 200)
        self.assertEqual(headers["content-type"], "application/json")
        self.assertEqual(headers["content-length"], "11")
        self.assertEqual(body, b'{"ok":true}')
        self.assertEqual(server.server_address[0], "127.0.0.1")
        self.assertEqual(len(app.records()), 1)

    def test_post_body_and_query_round_trip(self):
        app, server, _ = self.serve(
            [
                {
                    "method": "POST",
                    "path": "/items/{id}",
                    "query": {"q": "1"},
                    "status": 201,
                    "body": "made",
                }
            ]
        )
        status, _, body = request(
            server.port(),
            "POST",
            "/items/7?q=1",
            body=b'{"name":"x"}',
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 201)
        self.assertEqual(body, b"made")
        record = app.records()[0]
        self.assertEqual(record["method"], "POST")
        self.assertEqual(record["params"], {"id": "7"})
        self.assertEqual(record["body"], '{"name":"x"}')
        self.assertEqual(record["headers"]["content-type"], "application/json")

    def test_head_sends_headers_without_body(self):
        self.serve([{"method": "HEAD", "path": "/x", "body": "hello"}])
        status, headers, body = request(self.server_port(), "HEAD", "/x")
        self.assertEqual(status, 200)
        self.assertEqual(headers["content-length"], "5")
        self.assertEqual(body, b"")

    def test_204_response_has_no_body(self):
        self.serve([{"method": "DELETE", "path": "/x", "status": 204}])
        status, headers, body = request(self.server_port(), "DELETE", "/x")
        self.assertEqual(status, 204)
        self.assertEqual(body, b"")
        self.assertNotIn("content-length", headers)
        self.assertNotIn("content-type", headers)

    def test_latency_is_applied_by_the_server(self):
        self.serve([{"method": "GET", "path": "/slow", "latency_ms": 80, "body": "z"}])
        started = time.monotonic()
        status, _, _ = request(self.server_port(), "GET", "/slow")
        elapsed = time.monotonic() - started
        self.assertEqual(status, 200)
        self.assertGreaterEqual(elapsed, 0.07)
        self.assertLess(elapsed, 2.0)

    def test_keep_alive_reuses_connection(self):
        app, server, _ = self.serve([{"method": "GET", "path": "/x", "body": "a"}])
        connection = http.client.HTTPConnection("127.0.0.1", server.port(), timeout=5)
        try:
            for _ in range(3):
                connection.request("GET", "/x")
                response = connection.getresponse()
                self.assertEqual(response.read(), b"a")
                self.assertEqual(response.status, 200)
        finally:
            connection.close()
        self.assertEqual(len(app.records()), 3)

    def test_no_server_or_date_headers_are_added(self):
        self.serve([{"method": "GET", "path": "/x"}])
        connection = http.client.HTTPConnection("127.0.0.1", self.server_port(), timeout=5)
        try:
            connection.request("GET", "/x")
            response = connection.getresponse()
            response.read()
            names = {name.lower() for name, _ in response.getheaders()}
        finally:
            connection.close()
        self.assertEqual(names, {"content-length"})

    def test_unknown_method_gets_501(self):
        self.serve([{"method": "*", "path": "/x"}])
        status, _, _ = request(self.server_port(), "TRACE", "/x")
        self.assertEqual(status, 501)

    def test_oversized_body_gets_413(self):
        self.serve([{"method": "POST", "path": "/x"}], max_body_bytes=8)
        status, _, body = request(self.server_port(), "POST", "/x", body=b"x" * 100)
        self.assertEqual(status, 413)
        self.assertEqual(json.loads(body.decode("utf-8"))["limit"], 8)

    def test_record_file_lifecycle(self):
        with TempDir() as tmp:
            path = "{}/record.json".format(tmp)
            app, server, _ = self.serve(
                [{"name": "a", "method": "GET", "path": "/a", "body": "A"}], record_path=path
            )
            with open(path, encoding="utf-8") as handle:
                initial = json.load(handle)
            self.assertEqual(initial, {"version": 1, "count": 0, "requests": []})
            request(server.port(), "GET", "/a")
            request(server.port(), "GET", "/missing")
            with open(path, encoding="utf-8") as handle:
                written = json.load(handle)
            self.assertEqual(written["count"], 2)
            self.assertEqual([item["route"] for item in written["requests"]], ["a", None])
            self.assertEqual([item["status"] for item in written["requests"]], [200, 404])
            self.assertEqual(app.records(), written["requests"])
            self.assertFalse(os.path.exists(path + ".tmp"))

    def test_record_file_requires_existing_directory(self):
        with TempDir() as tmp:
            path = "{}/missing-dir/record.json".format(tmp)
            with self.assertRaises(HttpFixtureError) as caught:
                FixtureServer(("127.0.0.1", 0), make_app([]), record_path=path)
            self.assertIn("does not exist", str(caught.exception))

    def test_start_background_reports_bind_failure(self):
        with self.assertRaises(HttpFixtureError) as caught:
            start_background(make_app([]), host="256.256.256.256")
        self.assertIn("cannot listen on 256.256.256.256", str(caught.exception))

    def test_port_conflict_reports_bind_failure(self):
        holder = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        holder.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        holder.bind(("127.0.0.1", 0))
        holder.listen(1)
        try:
            port = holder.getsockname()[1]
            with self.assertRaises(HttpFixtureError) as caught:
                FixtureServer(("127.0.0.1", port), make_app([]))
            self.assertIn("cannot listen on 127.0.0.1:{}".format(port), str(caught.exception))
        finally:
            holder.close()

    def server_port(self) -> int:
        return self._port


if __name__ == "__main__":
    unittest.main()
