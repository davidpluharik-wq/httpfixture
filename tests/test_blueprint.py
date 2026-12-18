"""Blueprint validation, path compilation and route matching."""

from __future__ import annotations

import copy
import unittest
from typing import Any, Dict, List, Optional

from httpfixture.blueprint import (
    MISSING,
    Route,
    load_blueprint,
    parse_blueprint,
    substitute,
    substitute_json,
)
from httpfixture.errors import BlueprintError
from tests.support import TempDir, blueprint


def route(**fields: Any) -> Dict[str, Any]:
    data: Dict[str, Any] = {"name": "r", "method": "GET", "path": "/x"}
    data.update(fields)
    return data


class ParseDefaultsTests(unittest.TestCase):
    def test_minimal_blueprint_defaults(self):
        parsed = blueprint([route()])
        self.assertEqual(len(parsed.routes), 1)
        item = parsed.routes[0]
        self.assertEqual(item.name, "r")
        self.assertEqual(item.method, "GET")
        self.assertEqual(item.path, "/x")
        self.assertEqual(item.match, "exact")
        self.assertEqual(item.query, {})
        self.assertEqual(item.headers, {})
        self.assertEqual(item.status, 200)
        self.assertIsNone(item.body)
        self.assertIs(item.json_body, MISSING)
        self.assertEqual(item.latency_ms, 0)
        self.assertIsNone(item.times)
        self.assertEqual(item.param_names, [])
        self.assertEqual(item.prefix, None)

    def test_default_names_and_fallback(self):
        parsed = blueprint([{"method": "GET", "path": "/"}])
        self.assertEqual(parsed.route_names(), ["route-1"])
        self.assertEqual(parsed.fallback.status, 404)
        self.assertEqual(parsed.fallback.headers, {})
        self.assertIsNone(parsed.fallback.body)
        self.assertIs(parsed.fallback.json_body, MISSING)

    def test_empty_route_list_is_allowed(self):
        parsed = blueprint([])
        self.assertEqual(parsed.routes, [])
        self.assertEqual(parsed.count_by_match(), {"exact": 0, "prefix": 0})
        self.assertEqual(parsed.route_names(), [])

    def test_method_is_upper_cased(self):
        parsed = blueprint([route(method="post"), route(name="any", method="*", path="/y")])
        self.assertEqual(parsed.routes[0].method, "POST")
        self.assertEqual(parsed.routes[1].method, "*")

    def test_prefix_match_inferred_from_trailing_star(self):
        parsed = blueprint([route(path="/legacy/*")])
        self.assertEqual(parsed.routes[0].match, "prefix")
        self.assertEqual(parsed.routes[0].prefix, "/legacy/")

    def test_explicit_prefix_match(self):
        parsed = blueprint([route(path="/files/*", match="prefix")])
        self.assertEqual(parsed.routes[0].match, "prefix")
        self.assertEqual(parsed.count_by_match(), {"exact": 0, "prefix": 1})

    def test_fallback_fields(self):
        parsed = blueprint(
            [route()],
            fallback={"status": 503, "headers": {"Retry-After": "1"}, "json": {"down": True}},
        )
        self.assertEqual(parsed.fallback.status, 503)
        self.assertEqual(parsed.fallback.headers, {"Retry-After": "1"})
        self.assertEqual(parsed.fallback.json_body, {"down": True})

    def test_full_route_fields(self):
        parsed = blueprint(
            [
                route(
                    name="full",
                    path="/users/{id}",
                    match="exact",
                    query={"page": "1"},
                    headers={"X-Id": "{{id}}"},
                    status=201,
                    body="user {{id}}\n",
                    latency_ms=25,
                    times=3,
                )
            ]
        )
        item = parsed.routes[0]
        self.assertEqual(item.status, 201)
        self.assertEqual(item.body, "user {{id}}\n")
        self.assertEqual(item.latency_ms, 25)
        self.assertEqual(item.times, 3)
        self.assertEqual(item.param_names, ["id"])


class ParseProblemTests(unittest.TestCase):
    def problems(self, data: Any) -> List[str]:
        with self.assertRaises(BlueprintError) as caught:
            parse_blueprint(data)
        return caught.exception.problems

    def test_non_object_blueprint(self):
        for value in ([], "x", 1, None, True):
            with self.subTest(value=value):
                self.assertEqual(self.problems(value), ["blueprint must be a JSON object"])

    def test_unknown_top_level_field(self):
        data: Dict[str, Any] = {"version": 1, "routes": [route()], "extra": True}
        self.assertEqual(self.problems(data), ["blueprint: unknown field 'extra'"])

    def test_version_must_be_one(self):
        for value in (2, 0, "1", True, None, 1.5):
            with self.subTest(value=value):
                data = {"version": value, "routes": [route()]}
                self.assertEqual(self.problems(data), ["version: must be 1"])

    def test_missing_version_defaults_to_one(self):
        parsed = parse_blueprint({"routes": [route()]})
        self.assertEqual(len(parsed.routes), 1)

    def test_routes_must_be_a_list(self):
        for value in ({}, "x", None, 5):
            with self.subTest(value=value):
                self.assertEqual(
                    self.problems({"version": 1, "routes": value}), ["routes: must be a list"]
                )

    def test_route_must_be_object(self):
        self.assertEqual(
            self.problems({"version": 1, "routes": ["x"]}), ["routes[0]: must be an object"]
        )

    def test_unknown_route_field(self):
        data = {"version": 1, "routes": [route(colr="red")]}
        self.assertEqual(self.problems(data), ["routes[0]: unknown field 'colr'"])

    def test_name_must_be_non_empty(self):
        data = {"version": 1, "routes": [route(name=""), route(name="ok", path="/ok")]}
        self.assertEqual(self.problems(data), ["routes[0].name: must be a non-empty string"])

    def test_duplicate_route_names(self):
        data = {"version": 1, "routes": [route(), route(path="/y")]}
        self.assertEqual(self.problems(data), ["routes[1].name: duplicate route name 'r'"])

    def test_method_validation(self):
        for value in ("GET POST", "", "G3T", 5, None, "FETCH ALL"):
            with self.subTest(value=value):
                data = {"version": 1, "routes": [route(method=value)]}
                self.assertEqual(
                    self.problems(data), ["routes[0].method: must be an HTTP method name or '*'"]
                )

    def test_path_must_start_with_slash(self):
        for value in ("x", "", None, 5):
            with self.subTest(value=value):
                data = {"version": 1, "routes": [route(path=value)]}
                self.assertEqual(
                    self.problems(data), ["routes[0].path: must be a string starting with '/'"]
                )

    def test_path_must_not_contain_whitespace(self):
        data = {"version": 1, "routes": [route(path="/a b")]}
        self.assertEqual(self.problems(data), ["routes[0].path: must not contain whitespace"])

    def test_match_validation(self):
        data = {"version": 1, "routes": [route(match="regex")]}
        self.assertEqual(self.problems(data), ["routes[0].match: must be 'exact' or 'prefix'"])

    def test_star_requires_prefix_match(self):
        data = {"version": 1, "routes": [route(path="/a/*", match="exact")]}
        self.assertEqual(self.problems(data), ["routes[0].path: '*' requires match 'prefix'"])

    def test_star_only_allowed_at_end(self):
        data = {"version": 1, "routes": [route(path="/a/*/b/*", match="prefix")]}
        self.assertEqual(self.problems(data), ["routes[0].path: '*' is only allowed at the end"])

    def test_prefix_requires_trailing_star(self):
        data = {"version": 1, "routes": [route(path="/files", match="prefix")]}
        self.assertEqual(
            self.problems(data),
            ["routes[0].match: prefix routes must end the path with '*'"],
        )

    def test_prefix_rejects_path_parameters(self):
        data = {"version": 1, "routes": [route(path="/files/{id}/*", match="prefix")]}
        self.assertEqual(
            self.problems(data),
            ["routes[0].path: prefix routes cannot contain path parameters"],
        )

    def test_duplicate_path_parameter(self):
        data = {"version": 1, "routes": [route(path="/items/{id}/{id}")]}
        self.assertEqual(self.problems(data), ["routes[0].path: duplicate path parameter {id}"])

    def test_partial_parameter_segment(self):
        data = {"version": 1, "routes": [route(path="/items/pre{id}")]}
        self.assertEqual(
            self.problems(data),
            ["routes[0].path: parameter segment 'pre{id}' must be a whole segment like {id}"],
        )

    def test_query_validation(self):
        data = {"version": 1, "routes": [route(query=["a"]), route(name="b", query={"a": 1})]}
        self.assertEqual(
            self.problems(data),
            [
                "routes[0].query: must be an object of strings",
                "routes[1].query.a: value must be a string",
            ],
        )

    def test_header_validation(self):
        data = {"version": 1, "routes": [route(headers={"Bad Header": "x", "X-Ok": 1})]}
        self.assertEqual(
            self.problems(data),
            [
                "routes[0].headers: invalid header name 'Bad Header'",
                "routes[0].headers.X-Ok: value must be a string",
            ],
        )

    def test_body_and_json_are_mutually_exclusive(self):
        data = {"version": 1, "routes": [route(body="x", json={"a": 1})]}
        self.assertEqual(
            self.problems(data), ["routes[0].body: body and json are mutually exclusive"]
        )

    def test_body_must_be_string(self):
        data = {"version": 1, "routes": [route(body=5)]}
        self.assertEqual(self.problems(data), ["routes[0].body: must be a string"])

    def test_json_must_be_serialisable(self):
        data = {"version": 1, "routes": [route(json={"n": float("nan")})]}
        problems = self.problems(data)
        self.assertEqual(len(problems), 1)
        self.assertTrue(problems[0].startswith("routes[0].json: not valid JSON"))

    def test_status_range_and_type(self):
        for value in (99, 600, "200", True, 200.0, None):
            with self.subTest(value=value):
                data = {"version": 1, "routes": [route(status=value)]}
                self.assertEqual(
                    self.problems(data),
                    ["routes[0].status: must be an integer between 100 and 599"],
                )

    def test_status_bounds_are_inclusive(self):
        parsed = blueprint([route(status=100), route(name="b", status=599)])
        self.assertEqual([item.status for item in parsed.routes], [100, 599])

    def test_latency_validation(self):
        for value in (-1, 60001, "5", True, 1.5):
            with self.subTest(value=value):
                data = {"version": 1, "routes": [route(latency_ms=value)]}
                self.assertEqual(
                    self.problems(data),
                    ["routes[0].latency_ms: must be an integer between 0 and 60000"],
                )

    def test_times_validation(self):
        for value in (0, -1, "1", True, 1.0):
            with self.subTest(value=value):
                data = {"version": 1, "routes": [route(times=value)]}
                self.assertEqual(
                    self.problems(data), ["routes[0].times: must be an integer of at least 1"]
                )

    def test_placeholder_must_reference_path_parameter(self):
        data = {
            "version": 1,
            "routes": [
                route(path="/users/{id}", body="hello {{name}}"),
                route(name="b", path="/users/{id}", headers={"X-Who": "{{nope}}"}),
                route(name="c", path="/users/{id}", json={"who": "{{missing}}"}),
            ],
        }
        self.assertEqual(
            self.problems(data),
            [
                "routes[0].body: placeholder {{name}} does not name a path parameter",
                "routes[1].headers.X-Who: placeholder {{nope}} does not name a path parameter",
                "routes[2].json.who: placeholder {{missing}} does not name a path parameter",
            ],
        )

    def test_placeholders_are_rejected_on_routes_without_parameters(self):
        data = {"version": 1, "routes": [route(json={"id": "{{id}}"})]}
        self.assertEqual(
            self.problems(data),
            ["routes[0].json.id: placeholder {{id}} does not name a path parameter"],
        )

    def test_fallback_validation(self):
        data = {
            "version": 1,
            "routes": [route()],
            "fallback": {"status": 99, "path": "/x", "body": "{{id}}"},
        }
        self.assertEqual(
            self.problems(data),
            [
                "fallback: unknown field 'path'",
                "fallback.status: must be an integer between 100 and 599",
                "fallback.body: placeholder {{id}} does not name a path parameter",
            ],
        )

    def test_fallback_must_be_object(self):
        data = {"version": 1, "routes": [route()], "fallback": []}
        self.assertEqual(self.problems(data), ["fallback: must be an object"])

    def test_all_problems_are_reported_together(self):
        data = {"version": 2, "routes": [route(path="x", status=99, latency_ms=-1)], "extra": 1}
        problems = self.problems(data)
        self.assertEqual(
            problems,
            [
                "blueprint: unknown field 'extra'",
                "version: must be 1",
                "routes[0].path: must be a string starting with '/'",
                "routes[0].status: must be an integer between 100 and 599",
                "routes[0].latency_ms: must be an integer between 0 and 60000",
            ],
        )

    def test_invalid_route_does_not_take_part_in_duplicate_check(self):
        data = {"version": 1, "routes": [route(status=99), route(), route(path="/y")]}
        self.assertEqual(
            self.problems(data),
            [
                "routes[0].status: must be an integer between 100 and 599",
                "routes[2].name: duplicate route name 'r'",
            ],
        )


class MatchingTests(unittest.TestCase):
    def match(
        self,
        route_spec: Dict[str, Any],
        method: str = "GET",
        path: str = "/x",
        query: "Optional[Dict[str, List[str]]]" = None,
    ) -> Any:
        parsed = blueprint([route_spec])
        return parsed.routes[0].match_request(method, path, query or {})

    def test_literal_exact_match(self):
        spec = route(path="/health")
        self.assertEqual(self.match(spec, path="/health"), {})
        self.assertIsNone(self.match(spec, path="/health/"))
        self.assertIsNone(self.match(spec, path="/Health"))
        self.assertIsNone(self.match(spec, path="/health/x"))

    def test_root_path(self):
        spec = route(path="/")
        self.assertEqual(self.match(spec, path="/"), {})
        self.assertIsNone(self.match(spec, path="/x"))

    def test_path_parameters_are_captured(self):
        spec = route(path="/users/{id}/posts/{post}")
        self.assertEqual(self.match(spec, path="/users/42/posts/7"), {"id": "42", "post": "7"})
        self.assertIsNone(self.match(spec, path="/users/42/posts"))
        self.assertIsNone(self.match(spec, path="/users//posts/7"))
        self.assertIsNone(self.match(spec, path="/users/42/posts/7/"))
        self.assertIsNone(self.match(spec, path="/users/42/comments/7"))

    def test_parameter_captures_arbitrary_non_empty_text(self):
        spec = route(path="/files/{name}")
        self.assertEqual(self.match(spec, path="/files/report.pdf"), {"name": "report.pdf"})
        self.assertEqual(self.match(spec, path="/files/a%20b"), {"name": "a%20b"})

    def test_method_mismatch_and_wildcard(self):
        spec = route(method="POST", path="/x")
        self.assertIsNone(self.match(spec, method="GET"))
        self.assertEqual(self.match(spec, method="POST"), {})
        wildcard = route(method="*", path="/x")
        for method in ("GET", "POST", "DELETE", "OPTIONS"):
            self.assertEqual(self.match(wildcard, method=method), {})

    def test_prefix_matching(self):
        spec = route(path="/legacy/*", match="prefix")
        for path in ("/legacy/", "/legacy/v1", "/legacy/v1/items"):
            with self.subTest(path=path):
                self.assertEqual(self.match(spec, path=path), {})
        for path in ("/legac", "/legacy", "/legacyx", "/other/legacy/v1", "/"):
            with self.subTest(path=path):
                self.assertIsNone(self.match(spec, path=path))

    def test_prefix_without_slash_matches_raw_prefix(self):
        spec = route(path="/api*", match="prefix")
        self.assertEqual(self.match(spec, path="/api"), {})
        self.assertEqual(self.match(spec, path="/apiv2"), {})
        self.assertIsNone(self.match(spec, path="/ap"))

    def test_query_requirements(self):
        spec = route(path="/users", query={"page": "1", "sort": "asc"})
        self.assertEqual(
            self.match(spec, path="/users", query={"page": ["1"], "sort": ["asc"]}), {}
        )
        self.assertEqual(
            self.match(spec, path="/users", query={"page": ["2", "1"], "sort": ["asc"]}), {}
        )
        self.assertIsNone(self.match(spec, path="/users", query={"page": ["1"]}))
        self.assertIsNone(self.match(spec, path="/users", query={"page": ["1"], "sort": ["desc"]}))
        self.assertEqual(
            self.match(spec, path="/users", query={"page": ["1"], "sort": ["asc"], "x": []}), {}
        )

    def test_route_without_query_ignores_request_query(self):
        spec = route(path="/users")
        self.assertEqual(self.match(spec, path="/users", query={"page": ["9"]}), {})

    def test_combined_method_path_and_query(self):
        spec = route(method="DELETE", path="/users/{id}", query={"force": "yes"})
        self.assertEqual(
            self.match(spec, method="DELETE", path="/users/9", query={"force": ["yes"]}),
            {"id": "9"},
        )
        self.assertIsNone(self.match(spec, method="GET", path="/users/9", query={"force": ["yes"]}))
        self.assertIsNone(self.match(spec, method="DELETE", path="/users/9", query={}))

    def test_route_objects_are_independent(self):
        spec = route(path="/users/{id}")
        first = blueprint([copy.deepcopy(spec)])
        second = blueprint([copy.deepcopy(spec)])
        self.assertIsInstance(first.routes[0], Route)
        self.assertEqual(first.routes[0].match_request("GET", "/users/1", {}), {"id": "1"})
        self.assertEqual(second.routes[0].match_request("GET", "/users/2", {}), {"id": "2"})


class SubstitutionTests(unittest.TestCase):
    def test_substitute_replaces_known_placeholders(self):
        self.assertEqual(
            substitute("user-{{id}}-{{kind}}", {"id": "4", "kind": "admin"}), "user-4-admin"
        )

    def test_substitute_leaves_unknown_placeholders(self):
        self.assertEqual(substitute("{{id}} {{other}}", {"id": "4"}), "4 {{other}}")

    def test_substitute_handles_multiple_and_adjacent(self):
        self.assertEqual(substitute("{{a}}{{a}}", {"a": "x"}), "xx")

    def test_substitute_rejects_non_identifier_forms(self):
        self.assertEqual(substitute("{{ id }} {{1id}} {id}", {"id": "x"}), "{{ id }} {{1id}} {id}")

    def test_substitute_json_recurses(self):
        value = {"id": "{{id}}", "tags": ["{{id}}", 3, {"by": "u-{{id}}"}], "ok": True}
        self.assertEqual(
            substitute_json(value, {"id": "7"}),
            {"id": "7", "tags": ["7", 3, {"by": "u-7"}], "ok": True},
        )

    def test_substitute_json_preserves_non_strings(self):
        value = [None, 1, 1.5, False]
        self.assertEqual(substitute_json(value, {"id": "7"}), value)

    def test_substitute_json_replaces_whole_string_and_keeps_type(self):
        self.assertEqual(substitute_json("{{id}}", {"id": "7"}), "7")


class LoadTests(unittest.TestCase):
    def test_missing_file(self):
        from httpfixture.errors import HttpFixtureError

        with self.assertRaises(HttpFixtureError) as caught:
            load_blueprint("examples/does-not-exist.json")
        self.assertEqual(
            str(caught.exception),
            "examples/does-not-exist.json: cannot read blueprint: No such file or directory",
        )

    def test_invalid_json(self):
        from httpfixture.errors import HttpFixtureError

        with TempDir() as tmp:
            path = "{}/broken.json".format(tmp)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("{not json")
            with self.assertRaises(HttpFixtureError) as caught:
                load_blueprint(path)
            self.assertTrue(
                str(caught.exception).startswith("{}: invalid JSON in blueprint: ".format(path))
            )

    def test_non_utf8_file(self):
        from httpfixture.errors import HttpFixtureError

        with TempDir() as tmp:
            path = "{}/binary.json".format(tmp)
            with open(path, "wb") as handle:
                handle.write(b"\xff\xfe")
            with self.assertRaises(HttpFixtureError) as caught:
                load_blueprint(path)
            self.assertIn("is not valid UTF-8", str(caught.exception))

    def test_load_valid_file(self):
        with TempDir() as tmp:
            path = "{}/bp.json".format(tmp)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write('{"version": 1, "routes": [{"method": "GET", "path": "/a"}]}')
            parsed = load_blueprint(path)
            self.assertEqual(parsed.route_names(), ["route-1"])


if __name__ == "__main__":
    unittest.main()
