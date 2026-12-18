"""Blueprint parsing, validation and route matching.

A blueprint is a JSON object with ``version``, ``routes`` and an optional
``fallback``. Routes are matched in file order; the first route whose method,
path and required query parameters match wins.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from httpfixture.errors import BlueprintError

VERSION = 1

METHOD_RE = re.compile(r"^[A-Za-z]+$")
PARAM_SEGMENT_RE = re.compile(r"^\{([A-Za-z_][A-Za-z0-9_]*)\}$")
HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9!#$%&'*+.^_`|~-]+$")
PLACEHOLDER_RE = re.compile(r"\{\{([A-Za-z_][A-Za-z0-9_]*)\}\}")

TOP_KEYS = frozenset({"version", "routes", "fallback"})
ROUTE_KEYS = frozenset(
    {
        "name",
        "method",
        "path",
        "match",
        "query",
        "headers",
        "status",
        "body",
        "json",
        "latency_ms",
        "times",
    }
)
RESPONSE_KEYS = frozenset({"status", "headers", "body", "json"})

MISSING = object()


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def substitute(text: str, params: Dict[str, str]) -> str:
    """Replace every ``{{name}}`` placeholder in ``text`` with its captured value."""

    def replace(match: "re.Match[str]") -> str:
        return params.get(match.group(1), match.group(0))

    return PLACEHOLDER_RE.sub(replace, text)


def substitute_json(value: Any, params: Dict[str, str]) -> Any:
    """Recursively apply :func:`substitute` to strings inside a JSON value."""
    if isinstance(value, str):
        return substitute(value, params)
    if isinstance(value, list):
        return [substitute_json(item, params) for item in value]
    if isinstance(value, dict):
        return {key: substitute_json(item, params) for key, item in value.items()}
    return value


def _placeholders(text: str) -> List[str]:
    return PLACEHOLDER_RE.findall(text)


def _check_placeholders(text: str, params: List[str], location: str, problems: List[str]) -> None:
    for name in _placeholders(text):
        if name not in params:
            problems.append(
                "{}: placeholder {{{{{}}}}} does not name a path parameter".format(location, name)
            )


@dataclass
class Route:
    name: str
    method: str
    path: str
    match: str
    query: Dict[str, str]
    headers: Dict[str, str]
    status: int
    body: Optional[str]
    json_body: Any
    latency_ms: int
    times: Optional[int]
    segments: List[Tuple[str, str]] = field(default_factory=list)
    param_names: List[str] = field(default_factory=list)

    @property
    def prefix(self) -> Optional[str]:
        if self.match != "prefix":
            return None
        return self.path[: -len("*")]

    def match_request(
        self, method: str, path: str, query: Dict[str, List[str]]
    ) -> Optional[Dict[str, str]]:
        """Return captured path parameters when this route handles the request."""
        if self.method != "*" and self.method != method:
            return None
        for key, wanted in self.query.items():
            if wanted not in query.get(key, []):
                return None
        if self.match == "prefix":
            assert self.prefix is not None
            if not path.startswith(self.prefix):
                return None
            return {}
        parts = path.split("/")
        if len(parts) != len(self.segments):
            return None
        params: Dict[str, str] = {}
        for (kind, value), part in zip(self.segments, parts):
            if kind == "lit":
                if part != value:
                    return None
            else:
                if not part:
                    return None
                params[value] = part
        return params


@dataclass
class Fallback:
    status: int
    headers: Dict[str, str]
    body: Optional[str]
    json_body: Any


@dataclass
class Blueprint:
    routes: List[Route]
    fallback: Fallback

    def route_names(self) -> List[str]:
        return [route.name for route in self.routes]

    def count_by_match(self) -> Dict[str, int]:
        counts = {"exact": 0, "prefix": 0}
        for route in self.routes:
            counts[route.match] += 1
        return counts


def _response_from_dict(
    raw: Dict[str, Any],
    location: str,
    allowed: frozenset,
    problems: List[str],
    default_status: int,
    params: Optional[List[str]] = None,
) -> Tuple[int, Dict[str, str], Optional[str], Any]:
    for key in sorted(raw):
        if key not in allowed:
            problems.append("{}: unknown field {!r}".format(location, key))

    status = raw.get("status", default_status)
    if not _is_int(status) or not 100 <= status <= 599:
        problems.append("{}.status: must be an integer between 100 and 599".format(location))
        status = default_status

    headers_raw = raw.get("headers", {})
    headers: Dict[str, str] = {}
    if not isinstance(headers_raw, dict):
        problems.append("{}.headers: must be an object of header names to strings".format(location))
    else:
        for key, value in headers_raw.items():
            if not isinstance(key, str) or not HEADER_NAME_RE.match(key):
                problems.append("{}.headers: invalid header name {!r}".format(location, key))
                continue
            if not isinstance(value, str):
                problems.append("{}.headers.{}: value must be a string".format(location, key))
                continue
            if params is not None:
                _check_placeholders(value, params, "{}.headers.{}".format(location, key), problems)
            headers[key] = value

    has_body = "body" in raw
    has_json = "json" in raw
    body: Optional[str] = None
    json_body: Any = MISSING
    if has_body and has_json:
        problems.append("{}.body: body and json are mutually exclusive".format(location))
    elif has_body:
        candidate = raw["body"]
        if not isinstance(candidate, str):
            problems.append("{}.body: must be a string".format(location))
        else:
            if params is not None:
                _check_placeholders(candidate, params, "{}.body".format(location), problems)
            body = candidate
    elif has_json:
        candidate_json = raw["json"]
        try:
            json.dumps(candidate_json, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError) as exc:
            problems.append("{}.json: not valid JSON ({})".format(location, exc))
        else:
            json_body = candidate_json
            if params is not None:
                _check_json_placeholders(
                    candidate_json, params, "{}.json".format(location), problems
                )
    return status, headers, body, json_body


def _check_json_placeholders(
    value: Any, params: List[str], location: str, problems: List[str]
) -> None:
    if isinstance(value, str):
        _check_placeholders(value, params, location, problems)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _check_json_placeholders(item, params, "{}[{}]".format(location, index), problems)
    elif isinstance(value, dict):
        for key, item in value.items():
            _check_json_placeholders(item, params, "{}.{}".format(location, key), problems)


def _compile_path(
    path: str, match: str, location: str, problems: List[str]
) -> Tuple[List[Tuple[str, str]], List[str]]:
    segments: List[Tuple[str, str]] = []
    names: List[str] = []
    if match == "prefix":
        if not path.endswith("*"):
            problems.append("{}.match: prefix routes must end the path with '*'".format(location))
        elif "*" in path[:-1]:
            problems.append("{}.path: '*' is only allowed at the end".format(location))
        if "{" in path or "}" in path:
            problems.append(
                "{}.path: prefix routes cannot contain path parameters".format(location)
            )
        return segments, names
    if "*" in path:
        problems.append("{}.path: '*' requires match 'prefix'".format(location))
        return segments, names
    parts = path.split("/")
    segments.append(("lit", ""))
    for part in parts[1:]:
        param = PARAM_SEGMENT_RE.match(part)
        if param:
            name = param.group(1)
            if name in names:
                problems.append("{}.path: duplicate path parameter {{{}}}".format(location, name))
            names.append(name)
            segments.append(("param", name))
        elif "{" in part or "}" in part:
            problems.append(
                "{}.path: parameter segment {!r} must be a whole segment like {{id}}".format(
                    location, part
                )
            )
        else:
            segments.append(("lit", part))
    return segments, names


def _parse_route(raw: Any, index: int, problems: List[str]) -> Optional[Route]:
    location = "routes[{}]".format(index)
    if not isinstance(raw, dict):
        problems.append("{}: must be an object".format(location))
        return None
    before = len(problems)
    name = raw.get("name", "route-{}".format(index + 1))
    if not isinstance(name, str) or not name.strip():
        problems.append("{}.name: must be a non-empty string".format(location))
        name = "route-{}".format(index + 1)

    method = raw.get("method")
    if not isinstance(method, str) or not (METHOD_RE.match(method) or method == "*"):
        problems.append("{}.method: must be an HTTP method name or '*'".format(location))
        method = "GET"
    else:
        method = method.upper()

    path = raw.get("path")
    if not isinstance(path, str) or not path.startswith("/"):
        problems.append("{}.path: must be a string starting with '/'".format(location))
        path = "/"
    elif any(ch.isspace() for ch in path):
        problems.append("{}.path: must not contain whitespace".format(location))

    match = raw.get("match", "prefix" if path.endswith("*") else "exact")
    if match not in ("exact", "prefix"):
        problems.append("{}.match: must be 'exact' or 'prefix'".format(location))
        match = "exact"

    segments, param_names = _compile_path(path, match, location, problems)

    query_raw = raw.get("query", {})
    query: Dict[str, str] = {}
    if not isinstance(query_raw, dict):
        problems.append("{}.query: must be an object of strings".format(location))
    else:
        for key, value in query_raw.items():
            if not isinstance(value, str):
                problems.append("{}.query.{}: value must be a string".format(location, key))
                continue
            query[key] = value

    status, headers, body, json_body = _response_from_dict(
        raw, location, ROUTE_KEYS, problems, 200, param_names
    )

    latency_ms = raw.get("latency_ms", 0)
    if not _is_int(latency_ms) or not 0 <= latency_ms <= 60000:
        problems.append("{}.latency_ms: must be an integer between 0 and 60000".format(location))
        latency_ms = 0

    times = raw.get("times", None)
    if times is not None and (not _is_int(times) or times < 1):
        problems.append("{}.times: must be an integer of at least 1".format(location))
        times = None

    if len(problems) != before:
        return None
    return Route(
        name=name,
        method=method,
        path=path,
        match=match,
        query=query,
        headers=headers,
        status=status,
        body=body,
        json_body=json_body,
        latency_ms=latency_ms,
        times=times,
        segments=segments,
        param_names=param_names,
    )


def parse_blueprint(data: Any) -> Blueprint:
    """Validate a decoded JSON value and return a :class:`Blueprint`."""
    problems: List[str] = []
    if not isinstance(data, dict):
        raise BlueprintError(["blueprint must be a JSON object"])

    for key in sorted(data):
        if key not in TOP_KEYS:
            problems.append("blueprint: unknown field {!r}".format(key))

    version = data.get("version", VERSION)
    if not _is_int(version) or version != VERSION:
        problems.append("version: must be {}".format(VERSION))

    routes: List[Route] = []
    routes_raw = data.get("routes")
    if not isinstance(routes_raw, list):
        problems.append("routes: must be a list")
    else:
        seen = set()
        for index, raw_route in enumerate(routes_raw):
            route = _parse_route(raw_route, index, problems)
            if route is None:
                continue
            if route.name in seen:
                problems.append(
                    "routes[{}].name: duplicate route name {!r}".format(index, route.name)
                )
                continue
            seen.add(route.name)
            routes.append(route)

    fallback_raw = data.get("fallback", {})
    if not isinstance(fallback_raw, dict):
        problems.append("fallback: must be an object")
        fallback_raw = {}
    status, headers, body, json_body = _response_from_dict(
        fallback_raw, "fallback", RESPONSE_KEYS, problems, 404, params=[]
    )
    fallback = Fallback(status=status, headers=headers, body=body, json_body=json_body)

    if problems:
        raise BlueprintError(problems)
    return Blueprint(routes=routes, fallback=fallback)


def load_blueprint(path: str) -> Blueprint:
    """Read and validate a blueprint file."""
    from httpfixture.files import read_json_file

    data = read_json_file(path, "blueprint")
    return parse_blueprint(data)
