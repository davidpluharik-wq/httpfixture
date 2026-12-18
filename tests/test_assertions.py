"""Replay plan validation, JSON paths, assertions and the run_plan driver."""

from __future__ import annotations

import json
import unittest
from typing import Any, Dict, List, Optional

from httpfixture.assertions import (
    ExpectRecord,
    Outcome,
    check_expectation,
    check_record,
    first_mismatch,
    load_plan,
    lookup_path,
    parse_json_path,
    parse_plan,
    run_plan,
    strict_equal,
)
from httpfixture.blueprint import MISSING
from httpfixture.errors import HttpFixtureError, PlanError
from tests.support import TempDir, blueprint


def plan_data(requests: List[Dict[str, Any]], **extra: Any) -> Dict[str, Any]:
    data: Dict[str, Any] = {"requests": requests}
    data.update(extra)
    return data


class JsonPathTests(unittest.TestCase):
    def test_parse_simple_key(self):
        self.assertEqual(parse_json_path("id"), [("key", "id")])

    def test_parse_nested_keys_and_indexes(self):
        self.assertEqual(
            parse_json_path("users[0].address.city"),
            [("key", "users"), ("index", 0), ("key", "address"), ("key", "city")],
        )
        self.assertEqual(
            parse_json_path("a[10][2].b"),
            [("key", "a"), ("index", 10), ("index", 2), ("key", "b")],
        )

    def test_parse_length_key(self):
        self.assertEqual(parse_json_path("items.length"), [("key", "items"), ("key", "length")])

    def test_invalid_paths(self):
        for path in ("", "1a", "a.", "a[x]", "a[-1]", "a[0]x", ".a", "a..b", "a[", "a b"):
            with self.subTest(path=path):
                with self.assertRaises(ValueError):
                    parse_json_path(path)

    def test_lookup_nested(self):
        document = {"users": [{"id": 1, "tags": ["a", "b"]}, {"id": 2}], "meta": {"n": 2}}
        found, value = lookup_path(document, parse_json_path("users[0].tags[1]"))
        self.assertEqual((found, value), (True, "b"))
        found, value = lookup_path(document, parse_json_path("meta.n"))
        self.assertEqual((found, value), (True, 2))

    def test_lookup_missing_key(self):
        self.assertEqual(lookup_path({"a": 1}, parse_json_path("b")), (False, None))
        self.assertEqual(lookup_path({"a": {"b": 1}}, parse_json_path("a.c.d")), (False, None))

    def test_lookup_index_out_of_range_or_wrong_type(self):
        document = {"items": [1], "obj": {"0": "x"}}
        self.assertEqual(lookup_path(document, parse_json_path("items[1]")), (False, None))
        self.assertEqual(lookup_path(document, parse_json_path("obj[0]")), (False, None))
        self.assertEqual(lookup_path(document, parse_json_path("items[0].x")), (False, None))
        self.assertEqual(lookup_path(None, parse_json_path("x")), (False, None))

    def test_lookup_length_pseudo_key(self):
        document = {"items": [1, 2, 3], "obj": {"a": 1, "b": 2}, "text": "abcd"}
        for path, expected in (("items.length", 3), ("obj.length", 2), ("text.length", 4)):
            with self.subTest(path=path):
                self.assertEqual(lookup_path(document, parse_json_path(path)), (True, expected))

    def test_lookup_real_length_key_wins(self):
        document = {"items": {"length": "custom", "other": 1}}
        self.assertEqual(lookup_path(document, parse_json_path("items.length")), (True, "custom"))

    def test_lookup_index_on_string_fails(self):
        self.assertEqual(lookup_path({"t": "abc"}, parse_json_path("t[0]")), (False, None))


class EqualityTests(unittest.TestCase):
    def test_strict_equal_scalars(self):
        self.assertTrue(strict_equal(1, 1))
        self.assertTrue(strict_equal(1, 1.0))
        self.assertTrue(strict_equal("a", "a"))
        self.assertTrue(strict_equal(None, None))
        self.assertFalse(strict_equal(True, 1))
        self.assertFalse(strict_equal(1, True))
        self.assertFalse(strict_equal(False, 0))
        self.assertFalse(strict_equal("1", 1))
        self.assertFalse(strict_equal(None, False))

    def test_strict_equal_containers(self):
        self.assertTrue(strict_equal({"a": [1, {"b": True}]}, {"a": [1.0, {"b": True}]}))
        self.assertFalse(strict_equal({"a": 1}, {"a": 1, "b": 2}))
        self.assertFalse(strict_equal([1, 2], [1, 2, 3]))
        self.assertFalse(strict_equal([True], [1]))
        self.assertFalse(strict_equal({"a": 1}, [1]))

    def test_first_mismatch_accepts_subsets(self):
        self.assertIsNone(first_mismatch({"a": 1}, {"a": 1, "b": 2}, "json"))
        self.assertIsNone(
            first_mismatch(
                {"a": {"b": [1, {"c": 2}]}}, {"a": {"b": [1, {"c": 2, "d": 3}], "x": 1}}, "json"
            )
        )

    def test_first_mismatch_messages(self):
        self.assertEqual(first_mismatch({"a": 1}, {"a": 2}, "json"), "json.a: expected 1, got 2")
        self.assertEqual(first_mismatch({"a": 1}, {}, "json"), "json: missing key 'a'")
        self.assertEqual(
            first_mismatch({"a": {"b": 1}}, {"a": [1]}, "json"),
            "json.a: expected object, got array",
        )
        self.assertEqual(first_mismatch([1, 2], [1], "json"), "json: expected 2 items, got 1")
        self.assertEqual(
            first_mismatch({"a": [1, 2]}, {"a": [1, 3]}, "json"),
            "json.a[1]: expected 2, got 3",
        )
        self.assertEqual(
            first_mismatch({"a": 1}, {"a": True}, "json"), "json.a: expected 1, got true"
        )
        self.assertEqual(
            first_mismatch({"a": [1]}, {"a": {"k": 1}}, "json"),
            "json.a: expected array, got object",
        )


class PlanParsingTests(unittest.TestCase):
    def problems(self, data: Any) -> List[str]:
        with self.assertRaises(PlanError) as caught:
            parse_plan(data)
        return caught.exception.problems

    def test_minimal_plan_defaults(self):
        parsed = parse_plan(plan_data([{"path": "/health"}]))
        spec = parsed.requests[0]
        self.assertEqual(spec.name, "request-1")
        self.assertEqual(spec.method, "GET")
        self.assertEqual(spec.path, "/health")
        self.assertEqual(spec.headers, {})
        self.assertEqual(spec.query, [])
        self.assertIsNone(spec.body)
        self.assertEqual(spec.repeat, 1)
        self.assertEqual(spec.expect.status, None)
        self.assertIs(spec.expect.json_body, MISSING)
        self.assertIsNone(parsed.expect_record)

    def test_method_is_upper_cased(self):
        parsed = parse_plan(plan_data([{"path": "/x", "method": "post"}]))
        self.assertEqual(parsed.requests[0].method, "POST")

    def test_json_body_sets_content_type(self):
        parsed = parse_plan(plan_data([{"path": "/x", "method": "POST", "json": {"a": 1}}]))
        spec = parsed.requests[0]
        self.assertEqual(spec.body, b'{"a":1}')
        self.assertEqual(spec.headers, {"Content-Type": "application/json"})

    def test_json_body_keeps_custom_content_type(self):
        parsed = parse_plan(
            plan_data(
                [
                    {
                        "path": "/x",
                        "method": "POST",
                        "json": {"a": 1},
                        "headers": {"content-type": "application/vnd+json"},
                    }
                ]
            )
        )
        self.assertEqual(parsed.requests[0].headers, {"content-type": "application/vnd+json"})

    def test_text_body_is_encoded(self):
        parsed = parse_plan(
            plan_data(
                [{"path": "/x", "method": "POST", "body": "ž"}],
            )
        )
        self.assertEqual(parsed.requests[0].body, "ž".encode("utf-8"))
        self.assertEqual(parsed.requests[0].headers, {})

    def test_target_builds_query_string(self):
        parsed = parse_plan(
            plan_data([{"path": "/s", "query": {"q": "a b", "tag": "ž", "empty": ""}}])
        )
        self.assertEqual(parsed.requests[0].target(), "/s?q=a+b&tag=%C5%BE&empty=")

    def test_target_with_existing_query_string(self):
        parsed = parse_plan(plan_data([{"path": "/s?x=1", "query": {"y": "2"}}]))
        self.assertEqual(parsed.requests[0].target(), "/s?x=1&y=2")

    def test_target_without_query(self):
        parsed = parse_plan(plan_data([{"path": "/s"}]))
        self.assertEqual(parsed.requests[0].target(), "/s")

    def test_full_expectation_fields(self):
        parsed = parse_plan(
            plan_data(
                [
                    {
                        "path": "/x",
                        "assert": {
                            "status": 201,
                            "headers": {"X-A": "1"},
                            "json": {"ok": True},
                            "json_paths": {"a[0].b": 2, "items.length": 3},
                            "body_contains": ["x"],
                            "body_equals": "raw",
                            "latency_ms": {"min": 1, "max": 50},
                        },
                    }
                ]
            )
        )
        expect = parsed.requests[0].expect
        self.assertEqual(expect.status, 201)
        self.assertEqual(expect.headers, {"x-a": "1"})
        self.assertEqual(expect.json_body, {"ok": True})
        self.assertEqual([item[0] for item in expect.json_paths], ["a[0].b", "items.length"])
        self.assertEqual(expect.body_contains, ["x"])
        self.assertEqual(expect.body_equals, "raw")
        self.assertEqual((expect.latency_min, expect.latency_max), (1, 50))

    def test_body_contains_accepts_string_or_list(self):
        self.assertEqual(
            parse_plan(plan_data([{"path": "/x", "assert": {"body_contains": "a"}}]))
            .requests[0]
            .expect.body_contains,
            ["a"],
        )
        self.assertEqual(
            parse_plan(plan_data([{"path": "/x", "assert": {"body_contains": ["a", "b"]}}]))
            .requests[0]
            .expect.body_contains,
            ["a", "b"],
        )

    def test_plan_must_be_object(self):
        self.assertEqual(self.problems([]), ["plan must be a JSON object"])

    def test_unknown_plan_field(self):
        self.assertEqual(
            self.problems(plan_data([{"path": "/x"}], extra=1)), ["plan: unknown field 'extra'"]
        )

    def test_requests_must_be_non_empty_list(self):
        for value in ([], {}, None, "x"):
            with self.subTest(value=value):
                self.assertEqual(
                    self.problems({"requests": value}), ["requests: must be a non-empty list"]
                )

    def test_request_must_be_object(self):
        self.assertEqual(self.problems(plan_data(["x"])), ["requests[0]: must be an object"])

    def test_unknown_request_field(self):
        self.assertEqual(
            self.problems(plan_data([{"path": "/x", "timeout": 1}])),
            ["requests[0]: unknown field 'timeout'"],
        )

    def test_duplicate_request_names(self):
        self.assertEqual(
            self.problems(plan_data([{"name": "a", "path": "/x"}, {"name": "a", "path": "/y"}])),
            ["requests[1].name: duplicate request name 'a'"],
        )

    def test_name_must_be_non_empty(self):
        self.assertEqual(
            self.problems(plan_data([{"name": " ", "path": "/x"}])),
            ["requests[0].name: must be a non-empty string"],
        )

    def test_invalid_method(self):
        for value in ("GET POST", "", 5, None, "G3T"):
            with self.subTest(value=value):
                self.assertEqual(
                    self.problems(plan_data([{"path": "/x", "method": value}])),
                    ["requests[0].method: must be an HTTP method name"],
                )

    def test_invalid_path(self):
        for value in ("x", "", None, 5):
            with self.subTest(value=value):
                self.assertEqual(
                    self.problems(plan_data([{"path": value}])),
                    ["requests[0].path: must be a string starting with '/'"],
                )
        self.assertEqual(
            self.problems(plan_data([{"path": "/a b"}])),
            ["requests[0].path: must not contain whitespace"],
        )

    def test_headers_validation(self):
        self.assertEqual(
            self.problems(plan_data([{"path": "/x", "headers": []}])),
            ["requests[0].headers: must be an object of strings"],
        )
        self.assertEqual(
            self.problems(plan_data([{"path": "/x", "headers": {"X-A": 1}}])),
            ["requests[0].headers.X-A: value must be a string"],
        )

    def test_query_validation(self):
        self.assertEqual(
            self.problems(plan_data([{"path": "/x", "query": []}])),
            ["requests[0].query: must be an object of strings"],
        )
        self.assertEqual(
            self.problems(plan_data([{"path": "/x", "query": {"a": 1}}])),
            ["requests[0].query.a: value must be a string"],
        )

    def test_body_and_json_are_mutually_exclusive(self):
        self.assertEqual(
            self.problems(plan_data([{"path": "/x", "body": "a", "json": {}}])),
            ["requests[0].body: body and json are mutually exclusive"],
        )

    def test_body_must_be_string(self):
        self.assertEqual(
            self.problems(plan_data([{"path": "/x", "body": 5}])),
            ["requests[0].body: must be a string"],
        )

    def test_json_must_be_serialisable(self):
        problems = self.problems(plan_data([{"path": "/x", "json": {"n": float("nan")}}]))
        self.assertEqual(len(problems), 1)
        self.assertTrue(problems[0].startswith("requests[0].json: not valid JSON"))

    def test_repeat_validation(self):
        for value in (0, 1001, "2", True, 1.5):
            with self.subTest(value=value):
                self.assertEqual(
                    self.problems(plan_data([{"path": "/x", "repeat": value}])),
                    ["requests[0].repeat: must be an integer between 1 and 1000"],
                )
        self.assertEqual(parse_plan(plan_data([{"path": "/x", "repeat": 3}])).requests[0].repeat, 3)

    def test_assert_must_be_object(self):
        self.assertEqual(
            self.problems(plan_data([{"path": "/x", "assert": []}])),
            ["requests[0].assert: must be an object"],
        )

    def test_unknown_assert_field(self):
        self.assertEqual(
            self.problems(plan_data([{"path": "/x", "assert": {"code": 200}}])),
            ["requests[0].assert: unknown field 'code'"],
        )

    def test_assert_status_validation(self):
        for value in (99, 600, "200", True, None):
            with self.subTest(value=value):
                self.assertEqual(
                    self.problems(plan_data([{"path": "/x", "assert": {"status": value}}])),
                    ["requests[0].assert.status: must be an integer between 100 and 599"],
                )

    def test_assert_headers_validation(self):
        self.assertEqual(
            self.problems(plan_data([{"path": "/x", "assert": {"headers": []}}])),
            ["requests[0].assert.headers: must be an object of strings"],
        )
        self.assertEqual(
            self.problems(plan_data([{"path": "/x", "assert": {"headers": {"X-A": 1}}}])),
            ["requests[0].assert.headers.X-A: value must be a string"],
        )

    def test_assert_json_validation(self):
        problems = self.problems(
            plan_data([{"path": "/x", "assert": {"json": {"n": float("nan")}}}])
        )
        self.assertEqual(len(problems), 1)
        self.assertTrue(problems[0].startswith("requests[0].assert.json: not valid JSON"))

    def test_assert_json_paths_validation(self):
        self.assertEqual(
            self.problems(plan_data([{"path": "/x", "assert": {"json_paths": []}}])),
            ["requests[0].assert.json_paths: must be an object of path to value"],
        )
        self.assertEqual(
            self.problems(plan_data([{"path": "/x", "assert": {"json_paths": {"a..b": 1}}}]))[
                0
            ].split(" (")[0],
            "requests[0].assert.json_paths.a..b: invalid path",
        )

    def test_assert_body_contains_validation(self):
        for value in ([], [1], 5, None, {}):
            with self.subTest(value=value):
                self.assertEqual(
                    self.problems(plan_data([{"path": "/x", "assert": {"body_contains": value}}])),
                    [
                        "requests[0].assert.body_contains: must be a string or a non-empty list of strings"
                    ],
                )

    def test_assert_body_equals_validation(self):
        self.assertEqual(
            self.problems(plan_data([{"path": "/x", "assert": {"body_equals": 5}}])),
            ["requests[0].assert.body_equals: must be a string"],
        )

    def test_assert_latency_validation(self):
        cases = [
            ([], "requests[0].assert.latency_ms: must be an object with min and/or max"),
            ({}, "requests[0].assert.latency_ms: needs min and/or max"),
            ({"min": -1}, "requests[0].assert.latency_ms.min: must be a non-negative integer"),
            ({"max": "5"}, "requests[0].assert.latency_ms.max: must be a non-negative integer"),
            ({"min": 10, "max": 5}, "requests[0].assert.latency_ms: min is greater than max"),
            ({"avg": 5}, "requests[0].assert.latency_ms: unknown field 'avg'"),
        ]
        for bounds, wanted in cases:
            with self.subTest(bounds=bounds):
                problems = self.problems(
                    plan_data([{"path": "/x", "assert": {"latency_ms": bounds}}])
                )
                self.assertIn(wanted, problems)

    def test_expect_record_validation(self):
        cases = [
            ([], "expect_record: must be an object"),
            ({}, "expect_record: needs at least one of count, routes, methods, bodies"),
            ({"count": -1}, "expect_record.count: must be a non-negative integer"),
            ({"count": True}, "expect_record.count: must be a non-negative integer"),
            ({"routes": "a"}, "expect_record.routes: must be a list of route names or null"),
            ({"routes": [1]}, "expect_record.routes: must be a list of route names or null"),
            ({"methods": [1]}, "expect_record.methods: must be a list of method names"),
            ({"bodies": "a"}, "expect_record.bodies: must be a list of strings"),
            ({"count": 1, "extra": 1}, "expect_record: unknown field 'extra'"),
        ]
        for value, wanted in cases:
            with self.subTest(value=value):
                problems = self.problems(plan_data([{"path": "/x"}], expect_record=value))
                self.assertIn(wanted, problems)

    def test_expect_record_parsed(self):
        parsed = parse_plan(
            plan_data(
                [{"path": "/x"}],
                expect_record={
                    "count": 1,
                    "routes": ["a", None],
                    "methods": ["get"],
                    "bodies": [""],
                },
            )
        )
        self.assertEqual(parsed.expect_record.count, 1)
        self.assertEqual(parsed.expect_record.routes, ["a", None])
        self.assertEqual(parsed.expect_record.methods, ["GET"])
        self.assertEqual(parsed.expect_record.bodies, [""])

    def test_assert_none_is_allowed(self):
        parsed = parse_plan(plan_data([{"path": "/x", "assert": None}]))
        self.assertIsNone(parsed.requests[0].expect.status)

    def test_plan_errors_collect_everything(self):
        problems = self.problems(
            {
                "requests": [{"path": "x", "assert": {"status": 0}}],
                "expect_record": {"count": -1},
                "unknown": True,
            }
        )
        self.assertEqual(
            problems,
            [
                "plan: unknown field 'unknown'",
                "requests[0].path: must be a string starting with '/'",
                "requests[0].assert.status: must be an integer between 100 and 599",
                "expect_record.count: must be a non-negative integer",
            ],
        )

    def test_load_plan_file_errors(self):
        with self.assertRaises(HttpFixtureError):
            load_plan("examples/does-not-exist-plan.json")
        with TempDir() as tmp:
            path = "{}/plan.json".format(tmp)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write('{"requests": []}')
            with self.assertRaises(PlanError):
                load_plan(path)

    def test_load_plan_valid_file(self):
        with TempDir() as tmp:
            path = "{}/plan.json".format(tmp)
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"requests": [{"path": "/a"}]}, handle)
            parsed = load_plan(path)
            self.assertEqual(parsed.requests[0].path, "/a")


def outcome(
    status: Optional[int] = 200,
    body: str = "",
    headers: "Optional[Dict[str, str]]" = None,
    elapsed: float = 5.0,
) -> Outcome:
    return Outcome(status=status, headers=headers or {}, body_text=body, elapsed_ms=elapsed)


def expect(**fields: Any) -> Any:
    assertion = {key: value for key, value in fields.items() if value is not None}
    parsed = parse_plan(plan_data([{"path": "/x", "assert": assertion}]))
    return parsed.requests[0].expect


class ExpectationCheckTests(unittest.TestCase):
    def test_empty_expectation_runs_no_checks(self):
        checks, failures = check_expectation(expect(), outcome())
        self.assertEqual((checks, failures), (0, []))

    def test_status_pass_and_fail(self):
        checks, failures = check_expectation(expect(status=200), outcome(status=200))
        self.assertEqual((checks, failures), (1, []))
        checks, failures = check_expectation(expect(status=200), outcome(status=404))
        self.assertEqual((checks, failures), (1, ["status: expected 200, got 404"]))

    def test_headers(self):
        checks, failures = check_expectation(
            expect(status=None, headers={"content-type": "application/json"}),
            outcome(headers={"content-type": "application/json"}),
        )
        self.assertEqual((checks, failures), (1, []))
        checks, failures = check_expectation(
            expect(status=None, headers={"content-type": "application/json"}),
            outcome(headers={"content-type": "text/plain"}),
        )
        self.assertEqual(
            failures, ['headers.content-type: expected "application/json", got "text/plain"']
        )
        checks, failures = check_expectation(
            expect(status=None, headers={"x-a": "1"}), outcome(headers={})
        )
        self.assertEqual(failures, ["headers.x-a: missing header"])

    def test_json_subset(self):
        checks, failures = check_expectation(
            expect(status=None, json={"user": {"id": 1}}),
            outcome(body='{"user": {"id": 1, "name": "ada"}}'),
        )
        self.assertEqual((checks, failures), (1, []))
        checks, failures = check_expectation(
            expect(status=None, json={"user": {"id": 2}}),
            outcome(body='{"user": {"id": 1}}'),
        )
        self.assertEqual(failures, ["json.user.id: expected 2, got 1"])

    def test_json_requires_valid_json_body(self):
        checks, failures = check_expectation(
            expect(status=None, json={"a": 1}), outcome(body="nope")
        )
        self.assertEqual(checks, 1)
        self.assertEqual(failures, ["json: response body is not valid JSON"])
        checks, failures = check_expectation(
            expect(status=None, json_paths={"a": 1}), outcome(body="nope")
        )
        self.assertEqual(checks, 1)
        self.assertEqual(failures, ["json_paths: response body is not valid JSON"])

    def test_json_paths_pass_fail_and_missing(self):
        checks, failures = check_expectation(
            expect(status=None, json_paths={"items[0].id": 7, "items.length": 2}),
            outcome(body='{"items": [{"id": 7}, {"id": 8}]}'),
        )
        self.assertEqual((checks, failures), (2, []))
        checks, failures = check_expectation(
            expect(status=None, json_paths={"items[0].id": 9, "items[5].id": 1}),
            outcome(body='{"items": [{"id": 7}]}'),
        )
        self.assertEqual(checks, 2)
        self.assertEqual(
            failures,
            [
                "json_paths.items[0].id: expected 9, got 7",
                "json_paths.items[5].id: path not found",
            ],
        )

    def test_no_response_fails_json_assertions(self):
        checks, failures = check_expectation(
            expect(status=None, json={"a": 1}, json_paths={"a": 1}), outcome(status=None)
        )
        self.assertEqual(checks, 2)
        self.assertEqual(failures, ["json: no response to inspect", "json: no response to inspect"])

    def test_body_contains(self):
        checks, failures = check_expectation(
            expect(status=None, body_contains=["alpha", "beta"]), outcome(body="alpha beta")
        )
        self.assertEqual((checks, failures), (2, []))
        checks, failures = check_expectation(
            expect(status=None, body_contains=["alpha", "gamma"]), outcome(body="alpha beta")
        )
        self.assertEqual(checks, 2)
        self.assertEqual(failures, ["body_contains: 'gamma' not found in response body"])

    def test_body_equals(self):
        checks, failures = check_expectation(
            expect(status=None, body_equals="short and stout\n"), outcome(body="short and stout\n")
        )
        self.assertEqual((checks, failures), (1, []))
        checks, failures = check_expectation(
            expect(status=None, body_equals="a\n"), outcome(body="b\n")
        )
        self.assertEqual(failures, ['body_equals: expected "a\\n", got "b\\n"'])

    def test_latency_bounds(self):
        checks, failures = check_expectation(
            expect(status=None, latency_ms={"min": 50, "max": 200}), outcome(elapsed=120.0)
        )
        self.assertEqual((checks, failures), (1, []))
        checks, failures = check_expectation(
            expect(status=None, latency_ms={"min": 50}), outcome(elapsed=120.0)
        )
        self.assertEqual(failures, [])
        checks, failures = check_expectation(
            expect(status=None, latency_ms={"min": 50}), outcome(elapsed=10.5)
        )
        self.assertEqual(failures, ["latency_ms: expected min 50, measured 10.5ms"])
        checks, failures = check_expectation(
            expect(status=None, latency_ms={"max": 100}), outcome(elapsed=250.25)
        )
        self.assertEqual(failures, ["latency_ms: expected max 100, measured 250.2ms"])
        checks, failures = check_expectation(
            expect(status=None, latency_ms={"min": 10, "max": 100}), outcome(elapsed=150.0)
        )
        self.assertEqual(failures, ["latency_ms: expected 10..100, measured 150.0ms"])

    def test_checks_are_counted_together(self):
        checks, failures = check_expectation(
            expect(
                status=200,
                headers={"x-a": "1", "x-b": "2"},
                json={"ok": True},
                json_paths={"a": 1},
                body_contains="ok",
                body_equals='{"ok": true, "a": 1}',
                latency_ms={"min": 0},
            ),
            outcome(
                status=200,
                headers={"x-a": "1", "x-b": "2"},
                body='{"ok": true, "a": 1}',
                elapsed=1.0,
            ),
        )
        self.assertEqual(checks, 8)
        self.assertEqual(failures, [])


class RecordCheckTests(unittest.TestCase):
    def record(self, route: str = "a", method: str = "GET", body: str = "") -> Dict[str, Any]:
        return {"route": route, "method": method, "body": body, "status": 200}

    def test_all_record_assertions_pass(self):
        expect_record = ExpectRecord(
            count=2, routes=["a", None], methods=["GET", "POST"], bodies=["", "x"]
        )
        checks, failures = check_record(
            expect_record, [self.record(), self.record(route=None, method="POST", body="x")]
        )
        self.assertEqual((checks, failures), (4, []))

    def test_record_assertion_failures(self):
        expect_record = ExpectRecord(count=3, routes=["b"], methods=["POST"], bodies=["y"])
        checks, failures = check_record(
            expect_record, [self.record(route="a", method="GET", body="")]
        )
        self.assertEqual(checks, 4)
        self.assertEqual(
            failures,
            [
                "record.count: expected 3 recorded requests, got 1",
                'record.routes: expected ["b"], got ["a"]',
                'record.methods: expected ["POST"], got ["GET"]',
                'record.bodies: expected ["y"], got [""]',
            ],
        )

    def test_empty_record_checks(self):
        checks, failures = check_record(ExpectRecord(count=0, routes=[], methods=[], bodies=[]), [])
        self.assertEqual((checks, failures), (4, []))


class RunPlanTests(unittest.TestCase):
    def test_successful_run_and_record_file(self):
        bp = blueprint(
            [
                {
                    "name": "post",
                    "method": "POST",
                    "path": "/items/{id}",
                    "status": 201,
                    "json": {"id": "{{id}}"},
                },
                {"name": "get", "method": "GET", "path": "/items/{id}", "json": {"id": "{{id}}"}},
            ]
        )
        plan = parse_plan(
            plan_data(
                [
                    {
                        "name": "create",
                        "method": "POST",
                        "path": "/items/5",
                        "json": {"name": "ž"},
                        "repeat": 2,
                        "assert": {"status": 201, "json": {"id": "5"}, "json_paths": {"id": "5"}},
                    },
                    {
                        "name": "read",
                        "path": "/items/5",
                        "query": {"view": "full", "x": "a b"},
                        "assert": {
                            "status": 200,
                            "headers": {"content-type": "application/json"},
                            "json": {"id": "5"},
                        },
                    },
                    {"name": "missing", "path": "/nope", "assert": {"status": 404}},
                ],
                expect_record={
                    "count": 4,
                    "routes": ["post", "post", "get", None],
                    "methods": ["POST", "POST", "GET", "GET"],
                    "bodies": ['{"name":"ž"}', '{"name":"ž"}', "", ""],
                },
            )
        )
        with TempDir() as tmp:
            record_path = "{}/record.json".format(tmp)
            report = run_plan(bp, plan, record_path=record_path)
            with open(record_path, encoding="utf-8") as handle:
                written = json.load(handle)
        self.assertEqual(report["passed"], 5)
        self.assertEqual(report["failed"], 0)
        self.assertEqual(report["total"], 5)
        self.assertEqual(
            [item["name"] for item in report["requests"]],
            ["create #1", "create #2", "read", "missing", "record"],
        )
        self.assertEqual(
            [item["status"] for item in report["requests"]], [201, 201, 200, 404, None]
        )
        self.assertEqual([item["checks"] for item in report["requests"]], [3, 3, 3, 1, 4])
        for item in report["requests"]:
            self.assertEqual(item["failures"], [])
        self.assertEqual(report["requests"][2]["path"], "/items/5?view=full&x=a+b")
        self.assertEqual(written["count"], 4)
        self.assertEqual(written["requests"][2]["query"], {"view": ["full"], "x": ["a b"]})
        self.assertEqual(written["requests"][0]["params"], {"id": "5"})

    def test_failures_are_reported(self):
        bp = blueprint([{"name": "ok", "method": "GET", "path": "/ok", "body": "fine"}])
        plan = parse_plan(
            plan_data(
                [
                    {
                        "name": "wrong status",
                        "path": "/ok",
                        "assert": {"status": 201, "body_equals": "other"},
                    },
                    {
                        "name": "json on text",
                        "path": "/ok",
                        "assert": {"json": {"a": 1}},
                    },
                ],
                expect_record={"count": 5},
            )
        )
        report = run_plan(bp, plan)
        self.assertEqual(report["passed"], 0)
        self.assertEqual(report["failed"], 3)
        self.assertEqual(report["total"], 3)
        self.assertEqual(
            report["requests"][0]["failures"],
            ["status: expected 201, got 200", 'body_equals: expected "other", got "fine"'],
        )
        self.assertEqual(
            report["requests"][1]["failures"], ["json: response body is not valid JSON"]
        )
        self.assertEqual(
            report["requests"][2]["failures"],
            ["record.count: expected 5 recorded requests, got 2"],
        )

    def test_latency_assertion_uses_measured_time(self):
        bp = blueprint(
            [
                {
                    "name": "slow",
                    "method": "GET",
                    "path": "/slow",
                    "latency_ms": 60,
                    "json": {"ok": True},
                }
            ]
        )
        plan = parse_plan(
            plan_data(
                [
                    {
                        "name": "slow",
                        "path": "/slow",
                        "assert": {"latency_ms": {"min": 40, "max": 5000}},
                    }
                ]
            )
        )
        report = run_plan(bp, plan)
        self.assertEqual(report["failed"], 0)
        self.assertEqual(report["requests"][0]["checks"], 1)

    def test_empty_plan_requests_are_rejected_before_running(self):
        with self.assertRaises(PlanError):
            parse_plan({"requests": []})


if __name__ == "__main__":
    unittest.main()
