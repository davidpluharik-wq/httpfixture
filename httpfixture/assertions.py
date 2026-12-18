"""Replay plans, JSON-path lookups and assertions for httpfixture."""

from __future__ import annotations

import http.client
import json
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

from httpfixture.blueprint import MISSING, Blueprint
from httpfixture.errors import PlanError
from httpfixture.files import read_json_file
from httpfixture.server import (
    FixtureApp,
    FixtureServer,
    start_background,
    stop_background,
)

PLAN_KEYS = frozenset({"requests", "expect_record"})
REQUEST_KEYS = frozenset(
    {"name", "method", "path", "headers", "query", "body", "json", "repeat", "assert"}
)
ASSERT_KEYS = frozenset(
    {"status", "headers", "json", "json_paths", "body_contains", "body_equals", "latency_ms"}
)
RECORD_KEYS = frozenset({"count", "routes", "methods", "bodies"})

NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*")
REST_RE = re.compile(r"^(?:\.([A-Za-z_][A-Za-z0-9_]*)|\[([0-9]+)\])")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def parse_json_path(path: str) -> List[Tuple[str, Any]]:
    """Turn ``users[0].name`` into ``[("key", "users"), ("index", 0), ("key", "name")]``."""
    match = NAME_RE.match(path)
    if not match:
        raise ValueError("path must start with a key name")
    tokens: List[Tuple[str, Any]] = [("key", match.group(0))]
    position = match.end()
    while position < len(path):
        rest = REST_RE.match(path[position:])
        if not rest:
            raise ValueError("unexpected text at position {}".format(position))
        if rest.group(1) is not None:
            tokens.append(("key", rest.group(1)))
        else:
            tokens.append(("index", int(rest.group(2))))
        position += rest.end()
    return tokens


def lookup_path(document: Any, tokens: List[Tuple[str, Any]]) -> Tuple[bool, Any]:
    """Resolve parsed tokens in ``document``; ``.length`` yields len() as a fallback."""
    current = document
    for kind, value in tokens:
        if kind == "key":
            if isinstance(current, dict):
                if value in current:
                    current = current[value]
                elif value == "length":
                    current = len(current)
                else:
                    return False, None
            elif isinstance(current, (list, str)) and value == "length":
                current = len(current)
            else:
                return False, None
        else:
            if not isinstance(current, list) or value >= len(current):
                return False, None
            current = current[value]
    return True, current


def _json_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    return "object"


def _compact(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def strict_equal(expected: Any, actual: Any) -> bool:
    """JSON equality that keeps booleans distinct from numbers."""
    if isinstance(expected, bool) or isinstance(actual, bool):
        return isinstance(expected, bool) and isinstance(actual, bool) and expected == actual
    if isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
        return expected == actual
    if isinstance(expected, list) and isinstance(actual, list):
        return len(expected) == len(actual) and all(
            strict_equal(left, right) for left, right in zip(expected, actual)
        )
    if isinstance(expected, dict) and isinstance(actual, dict):
        if set(expected) != set(actual):
            return False
        return all(strict_equal(expected[key], actual[key]) for key in expected)
    if type(expected) is not type(actual):
        return False
    return bool(expected == actual)


def first_mismatch(expected: Any, actual: Any, where: str) -> Optional[str]:
    """Compare with subset semantics for objects; return the first difference."""
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return "{}: expected object, got {}".format(where, _json_type(actual))
        for key, value in expected.items():
            if key not in actual:
                return "{}: missing key {!r}".format(where, key)
            message = first_mismatch(value, actual[key], "{}.{}".format(where, key))
            if message is not None:
                return message
        return None
    if isinstance(expected, list):
        if not isinstance(actual, list):
            return "{}: expected array, got {}".format(where, _json_type(actual))
        if len(expected) != len(actual):
            return "{}: expected {} items, got {}".format(where, len(expected), len(actual))
        for index, (left, right) in enumerate(zip(expected, actual)):
            message = first_mismatch(left, right, "{}[{}]".format(where, index))
            if message is not None:
                return message
        return None
    if not strict_equal(expected, actual):
        return "{}: expected {}, got {}".format(where, _compact(expected), _compact(actual))
    return None


@dataclass
class Expectation:
    status: Optional[int] = None
    headers: Dict[str, str] = field(default_factory=dict)
    json_body: Any = MISSING
    json_paths: List[Tuple[str, List[Tuple[str, Any]], Any]] = field(default_factory=list)
    body_contains: List[str] = field(default_factory=list)
    body_equals: Optional[str] = None
    latency_min: Optional[int] = None
    latency_max: Optional[int] = None


@dataclass
class RequestSpec:
    name: str
    method: str
    path: str
    headers: Dict[str, str]
    query: List[Tuple[str, str]]
    body: Optional[bytes]
    repeat: int
    expect: Expectation

    def target(self) -> str:
        if not self.query:
            return self.path
        encoded = urlencode(self.query)
        separator = "&" if "?" in self.path else "?"
        return self.path + separator + encoded


@dataclass
class ExpectRecord:
    count: Optional[int] = None
    routes: Optional[List[Optional[str]]] = None
    methods: Optional[List[str]] = None
    bodies: Optional[List[str]] = None


@dataclass
class Plan:
    requests: List[RequestSpec]
    expect_record: Optional[ExpectRecord]


def _parse_expectation(raw: Any, location: str, problems: List[str]) -> Expectation:
    expect = Expectation()
    if raw is None:
        return expect
    if not isinstance(raw, dict):
        problems.append("{}: must be an object".format(location))
        return expect
    for key in sorted(raw):
        if key not in ASSERT_KEYS:
            problems.append("{}: unknown field {!r}".format(location, key))

    if "status" in raw:
        status = raw["status"]
        if not _is_int(status) or not 100 <= status <= 599:
            problems.append("{}.status: must be an integer between 100 and 599".format(location))
        else:
            expect.status = status

    if "headers" in raw:
        headers = raw["headers"]
        if not isinstance(headers, dict):
            problems.append("{}.headers: must be an object of strings".format(location))
        else:
            for key, value in headers.items():
                if not isinstance(value, str):
                    problems.append("{}.headers.{}: value must be a string".format(location, key))
                    continue
                expect.headers[str(key).lower()] = value

    if "json" in raw:
        candidate = raw["json"]
        try:
            json.dumps(candidate, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError) as exc:
            problems.append("{}.json: not valid JSON ({})".format(location, exc))
        else:
            expect.json_body = candidate

    if "json_paths" in raw:
        paths = raw["json_paths"]
        if not isinstance(paths, dict):
            problems.append("{}.json_paths: must be an object of path to value".format(location))
        else:
            for path, value in paths.items():
                if not isinstance(path, str):
                    problems.append("{}.json_paths: path keys must be strings".format(location))
                    continue
                try:
                    tokens = parse_json_path(path)
                except ValueError as exc:
                    problems.append(
                        "{}.json_paths.{}: invalid path ({})".format(location, path, exc)
                    )
                    continue
                expect.json_paths.append((path, tokens, value))

    if "body_contains" in raw:
        contains = raw["body_contains"]
        if isinstance(contains, str):
            expect.body_contains = [contains]
        elif (
            isinstance(contains, list)
            and contains
            and all(isinstance(item, str) for item in contains)
        ):
            expect.body_contains = list(contains)
        else:
            problems.append(
                "{}.body_contains: must be a string or a non-empty list of strings".format(location)
            )

    if "body_equals" in raw:
        if not isinstance(raw["body_equals"], str):
            problems.append("{}.body_equals: must be a string".format(location))
        else:
            expect.body_equals = raw["body_equals"]

    if "latency_ms" in raw:
        bounds = raw["latency_ms"]
        if not isinstance(bounds, dict):
            problems.append("{}.latency_ms: must be an object with min and/or max".format(location))
        else:
            for key in sorted(bounds):
                if key not in ("min", "max"):
                    problems.append("{}.latency_ms: unknown field {!r}".format(location, key))
            for key in ("min", "max"):
                if key in bounds:
                    value = bounds[key]
                    if not _is_int(value) or value < 0:
                        problems.append(
                            "{}.latency_ms.{}: must be a non-negative integer".format(location, key)
                        )
                    else:
                        setattr(expect, "latency_" + key, value)
            if (
                expect.latency_min is not None
                and expect.latency_max is not None
                and expect.latency_min > expect.latency_max
            ):
                problems.append("{}.latency_ms: min is greater than max".format(location))
            if "min" not in bounds and "max" not in bounds:
                problems.append("{}.latency_ms: needs min and/or max".format(location))
    return expect


def _parse_request(raw: Any, index: int, problems: List[str]) -> Optional[RequestSpec]:
    location = "requests[{}]".format(index)
    if not isinstance(raw, dict):
        problems.append("{}: must be an object".format(location))
        return None
    before = len(problems)
    for key in sorted(raw):
        if key not in REQUEST_KEYS:
            problems.append("{}: unknown field {!r}".format(location, key))

    name = raw.get("name", "request-{}".format(index + 1))
    if not isinstance(name, str) or not name.strip():
        problems.append("{}.name: must be a non-empty string".format(location))
        name = "request-{}".format(index + 1)

    method = raw.get("method", "GET")
    if not isinstance(method, str) or not re.match(r"^[A-Za-z]+$", method):
        problems.append("{}.method: must be an HTTP method name".format(location))
        method = "GET"
    else:
        method = method.upper()

    path = raw.get("path")
    if not isinstance(path, str) or not path.startswith("/"):
        problems.append("{}.path: must be a string starting with '/'".format(location))
        path = "/"
    elif any(ch.isspace() for ch in path):
        problems.append("{}.path: must not contain whitespace".format(location))

    headers: Dict[str, str] = {}
    headers_raw = raw.get("headers", {})
    if not isinstance(headers_raw, dict):
        problems.append("{}.headers: must be an object of strings".format(location))
    else:
        for key, value in headers_raw.items():
            if not isinstance(value, str):
                problems.append("{}.headers.{}: value must be a string".format(location, key))
                continue
            headers[str(key)] = value

    query: List[Tuple[str, str]] = []
    query_raw = raw.get("query", {})
    if not isinstance(query_raw, dict):
        problems.append("{}.query: must be an object of strings".format(location))
    else:
        for key, value in query_raw.items():
            if not isinstance(value, str):
                problems.append("{}.query.{}: value must be a string".format(location, key))
                continue
            query.append((str(key), value))

    has_body = "body" in raw
    has_json = "json" in raw
    body: Optional[bytes] = None
    if has_body and has_json:
        problems.append("{}.body: body and json are mutually exclusive".format(location))
    elif has_body:
        if not isinstance(raw["body"], str):
            problems.append("{}.body: must be a string".format(location))
        else:
            body = raw["body"].encode("utf-8")
    elif has_json:
        try:
            body = json.dumps(
                raw["json"], ensure_ascii=False, separators=(",", ":"), allow_nan=False
            ).encode("utf-8")
        except (TypeError, ValueError) as exc:
            problems.append("{}.json: not valid JSON ({})".format(location, exc))
        else:
            if not any(key.lower() == "content-type" for key in headers):
                headers["Content-Type"] = "application/json"

    repeat = raw.get("repeat", 1)
    if not _is_int(repeat) or not 1 <= repeat <= 1000:
        problems.append("{}.repeat: must be an integer between 1 and 1000".format(location))
        repeat = 1

    expect = _parse_expectation(raw.get("assert"), location + ".assert", problems)
    if len(problems) != before:
        return None
    return RequestSpec(
        name=name,
        method=method,
        path=path,
        headers=headers,
        query=query,
        body=body,
        repeat=repeat,
        expect=expect,
    )


def _parse_expect_record(raw: Any, problems: List[str]) -> Optional[ExpectRecord]:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        problems.append("expect_record: must be an object")
        return None
    for key in sorted(raw):
        if key not in RECORD_KEYS:
            problems.append("expect_record: unknown field {!r}".format(key))
    expect = ExpectRecord()
    if "count" in raw:
        if not _is_int(raw["count"]) or raw["count"] < 0:
            problems.append("expect_record.count: must be a non-negative integer")
        else:
            expect.count = raw["count"]
    if "routes" in raw:
        routes = raw["routes"]
        if not isinstance(routes, list) or not all(
            item is None or isinstance(item, str) for item in routes
        ):
            problems.append("expect_record.routes: must be a list of route names or null")
        else:
            expect.routes = list(routes)
    if "methods" in raw:
        methods = raw["methods"]
        if not isinstance(methods, list) or not all(isinstance(item, str) for item in methods):
            problems.append("expect_record.methods: must be a list of method names")
        else:
            expect.methods = [item.upper() for item in methods]
    if "bodies" in raw:
        bodies = raw["bodies"]
        if not isinstance(bodies, list) or not all(isinstance(item, str) for item in bodies):
            problems.append("expect_record.bodies: must be a list of strings")
        else:
            expect.bodies = list(bodies)
    if not any(key in raw for key in ("count", "routes", "methods", "bodies")):
        problems.append("expect_record: needs at least one of count, routes, methods, bodies")
    return expect


def parse_plan(data: Any) -> Plan:
    """Validate a decoded replay plan."""
    problems: List[str] = []
    if not isinstance(data, dict):
        raise PlanError(["plan must be a JSON object"])
    for key in sorted(data):
        if key not in PLAN_KEYS:
            problems.append("plan: unknown field {!r}".format(key))

    requests: List[RequestSpec] = []
    requests_raw = data.get("requests")
    if not isinstance(requests_raw, list) or not requests_raw:
        problems.append("requests: must be a non-empty list")
    else:
        seen = set()
        for index, raw_request in enumerate(requests_raw):
            spec = _parse_request(raw_request, index, problems)
            if spec is None:
                continue
            if spec.name in seen:
                problems.append(
                    "requests[{}].name: duplicate request name {!r}".format(index, spec.name)
                )
                continue
            seen.add(spec.name)
            requests.append(spec)

    expect_record = _parse_expect_record(data.get("expect_record"), problems)
    if problems:
        raise PlanError(problems)
    return Plan(requests=requests, expect_record=expect_record)


def load_plan(path: str) -> Plan:
    data = read_json_file(path, "plan")
    return parse_plan(data)


@dataclass
class Outcome:
    status: Optional[int]
    headers: Dict[str, str]
    body_text: str
    elapsed_ms: float


def check_expectation(expect: Expectation, outcome: Outcome) -> Tuple[int, List[str]]:
    """Check one response against parsed expectations; return (checks, failures)."""
    checks = 0
    failures: List[str] = []

    if expect.status is not None:
        checks += 1
        if outcome.status != expect.status:
            failures.append("status: expected {}, got {}".format(expect.status, outcome.status))

    for name, wanted in expect.headers.items():
        checks += 1
        actual = outcome.headers.get(name, MISSING)
        if actual is MISSING:
            failures.append("headers.{}: missing header".format(name))
        elif actual != wanted:
            failures.append(
                "headers.{}: expected {}, got {}".format(name, _compact(wanted), _compact(actual))
            )

    if expect.json_body is not MISSING or expect.json_paths:
        if outcome.status is None:
            checks += (1 if expect.json_body is not MISSING else 0) + len(expect.json_paths)
            for _ in range((1 if expect.json_body is not MISSING else 0) + len(expect.json_paths)):
                failures.append("json: no response to inspect")
        else:
            document: Any = MISSING
            try:
                document = json.loads(outcome.body_text)
            except ValueError:
                document = MISSING
            if expect.json_body is not MISSING:
                checks += 1
                if document is MISSING:
                    failures.append("json: response body is not valid JSON")
                else:
                    mismatch = first_mismatch(expect.json_body, document, "json")
                    if mismatch is not None:
                        failures.append(mismatch)
            if expect.json_paths and document is MISSING:
                checks += len(expect.json_paths)
                failures.append("json_paths: response body is not valid JSON")
            elif document is not MISSING:
                for path, tokens, wanted in expect.json_paths:
                    checks += 1
                    found, value = lookup_path(document, tokens)
                    if not found:
                        failures.append("json_paths.{}: path not found".format(path))
                    elif not strict_equal(wanted, value):
                        failures.append(
                            "json_paths.{}: expected {}, got {}".format(
                                path, _compact(wanted), _compact(value)
                            )
                        )

    for needle in expect.body_contains:
        checks += 1
        if needle not in outcome.body_text:
            failures.append("body_contains: {!r} not found in response body".format(needle))

    if expect.body_equals is not None:
        checks += 1
        if outcome.body_text != expect.body_equals:
            failures.append(
                "body_equals: expected {}, got {}".format(
                    _compact(expect.body_equals), _compact(outcome.body_text)
                )
            )

    if expect.latency_min is not None or expect.latency_max is not None:
        checks += 1
        low = expect.latency_min if expect.latency_min is not None else 0
        high = expect.latency_max if expect.latency_max is not None else 10**9
        if not low <= outcome.elapsed_ms <= high:
            wanted = (
                "min {}".format(expect.latency_min)
                if expect.latency_max is None
                else (
                    "max {}".format(expect.latency_max)
                    if expect.latency_min is None
                    else "{}..{}".format(expect.latency_min, expect.latency_max)
                )
            )
            failures.append(
                "latency_ms: expected {}, measured {:.1f}ms".format(wanted, outcome.elapsed_ms)
            )
    return checks, failures


def check_record(expect: ExpectRecord, records: List[Dict[str, Any]]) -> Tuple[int, List[str]]:
    checks = 0
    failures: List[str] = []
    if expect.count is not None:
        checks += 1
        if len(records) != expect.count:
            failures.append(
                "record.count: expected {} recorded requests, got {}".format(
                    expect.count, len(records)
                )
            )
    if expect.routes is not None:
        checks += 1
        actual_routes = [record.get("route") for record in records]
        if actual_routes != expect.routes:
            failures.append(
                "record.routes: expected {}, got {}".format(
                    _compact(expect.routes), _compact(actual_routes)
                )
            )
    if expect.methods is not None:
        checks += 1
        actual_methods = [record.get("method") for record in records]
        if actual_methods != expect.methods:
            failures.append(
                "record.methods: expected {}, got {}".format(
                    _compact(expect.methods), _compact(actual_methods)
                )
            )
    if expect.bodies is not None:
        checks += 1
        actual_bodies = [record.get("body") for record in records]
        if actual_bodies != expect.bodies:
            failures.append(
                "record.bodies: expected {}, got {}".format(
                    _compact(expect.bodies), _compact(actual_bodies)
                )
            )
    return checks, failures


def _send(
    host: str, port: int, spec: RequestSpec, timeout: float
) -> Tuple[Optional[int], Dict[str, str], str]:
    connection = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        connection.request(spec.method, spec.target(), body=spec.body, headers=spec.headers)
        response = connection.getresponse()
        data = response.read()
        headers = {key.lower(): value for key, value in response.getheaders()}
        return response.status, headers, data.decode("utf-8", "replace")
    except (OSError, http.client.HTTPException):
        return None, {}, ""
    finally:
        connection.close()


def run_plan(
    blueprint: Blueprint,
    plan: Plan,
    host: str = "127.0.0.1",
    record_path: Optional[str] = None,
    timeout: float = 10.0,
) -> Dict[str, Any]:
    """Serve ``blueprint`` locally, replay ``plan`` and return a report."""
    app = FixtureApp(blueprint)
    server: FixtureServer
    thread: threading.Thread
    server, thread = start_background(app, host=host, record_path=record_path)
    results: List[Dict[str, Any]] = []
    try:
        for spec in plan.requests:
            for iteration in range(spec.repeat):
                label = spec.name if spec.repeat == 1 else "{} #{}".format(spec.name, iteration + 1)
                started = time.monotonic()
                status, headers, text = _send(host, server.port(), spec, timeout)
                elapsed_ms = (time.monotonic() - started) * 1000.0
                outcome = Outcome(
                    status=status, headers=headers, body_text=text, elapsed_ms=elapsed_ms
                )
                checks, failures = check_expectation(spec.expect, outcome)
                if status is None:
                    failures.insert(0, "request failed: no HTTP response")
                results.append(
                    {
                        "name": label,
                        "method": spec.method,
                        "path": spec.target(),
                        "status": status,
                        "checks": checks,
                        "failures": failures,
                    }
                )
    finally:
        stop_background(server, thread)

    if plan.expect_record is not None:
        checks, failures = check_record(plan.expect_record, app.records())
        results.append(
            {
                "name": "record",
                "method": "",
                "path": "",
                "status": None,
                "checks": checks,
                "failures": failures,
            }
        )

    passed = sum(1 for item in results if not item["failures"])
    return {
        "passed": passed,
        "failed": len(results) - passed,
        "total": len(results),
        "requests": results,
    }
