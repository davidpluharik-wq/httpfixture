"""Deterministic fixture application and its stdlib HTTP server wrapper."""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs

from httpfixture.blueprint import MISSING, Blueprint, Route, substitute, substitute_json
from httpfixture.errors import HttpFixtureError

DEFAULT_MAX_BODY_BYTES = 1024 * 1024


@dataclass
class Response:
    """A fully rendered response, independent of any socket."""

    status: int
    headers: Dict[str, str]
    body: bytes
    route: Optional[str]
    latency_ms: int


def _set_header(headers: Dict[str, str], name: str, value: str) -> None:
    """Set ``name`` unless a header with the same name (any case) already exists."""
    lowered = name.lower()
    for existing in headers:
        if existing.lower() == lowered:
            return
    headers[name] = value


def _render(
    status: int,
    headers: Dict[str, str],
    body: Optional[str],
    json_body: Any,
    route: Optional[str],
    params: Dict[str, str],
    latency_ms: int,
    method: str = "GET",
) -> Response:
    resolved_headers: Dict[str, str] = {}
    for key, value in headers.items():
        resolved_headers[key] = substitute(value, params)

    payload = b""
    if json_body is not MISSING:
        rendered = substitute_json(json_body, params)
        payload = json.dumps(rendered, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    elif body is not None:
        payload = substitute(body, params).encode("utf-8")

    if status in (204, 304):
        payload = b""
    else:
        if json_body is not MISSING:
            _set_header(resolved_headers, "Content-Type", "application/json")
        elif body is not None:
            _set_header(resolved_headers, "Content-Type", "text/plain; charset=utf-8")
        resolved_headers["Content-Length"] = str(len(payload))
    return Response(
        status=status,
        headers=resolved_headers,
        body=payload,
        route=route,
        latency_ms=latency_ms,
    )


class FixtureApp:
    """Routes requests against a blueprint, counts hits and records traffic.

    ``handle`` is thread-safe and does not perform I/O, which makes it usable
    directly in unit tests without opening a socket. The configured
    ``latency_ms`` is returned on the response for the server to apply.
    """

    def __init__(self, blueprint: Blueprint, max_body_bytes: int = DEFAULT_MAX_BODY_BYTES):
        self.blueprint = blueprint
        self.max_body_bytes = max_body_bytes
        self._lock = threading.Lock()
        self._hits = [0 for _ in blueprint.routes]
        self._records: List[Dict[str, Any]] = []

    def records(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(record) for record in self._records]

    def hit_counts(self) -> Dict[str, int]:
        with self._lock:
            return {route.name: hits for route, hits in zip(self.blueprint.routes, self._hits)}

    def handle(
        self,
        method: str,
        target: str,
        headers: Optional[Dict[str, str]] = None,
        body: bytes = b"",
    ) -> Response:
        method = method.upper()
        raw_path, _, raw_query = target.partition("?")
        raw_path = raw_path or "/"
        query = parse_qs(raw_query, keep_blank_values=True)
        header_map: Dict[str, str] = {}
        for key, value in (headers or {}).items():
            header_map[str(key).lower()] = str(value)
        record: Dict[str, Any] = {
            "seq": 0,
            "method": method,
            "path": raw_path,
            "query": query,
            "headers": header_map,
            "body": body.decode("utf-8", "replace"),
            "route": None,
            "status": 0,
            "params": {},
            "latency_ms": 0,
        }
        with self._lock:
            record["seq"] = len(self._records) + 1
            if len(body) > self.max_body_bytes:
                response = _render(
                    413,
                    {},
                    None,
                    {"error": "request body exceeds limit", "limit": self.max_body_bytes},
                    None,
                    {},
                    0,
                    method,
                )
            else:
                response = self._dispatch(method, raw_path, query, record)
            record["route"] = response.route
            record["status"] = response.status
            record["latency_ms"] = response.latency_ms
            self._records.append(record)
        return response

    def _dispatch(
        self,
        method: str,
        path: str,
        query: Dict[str, List[str]],
        record: Dict[str, Any],
    ) -> Response:
        for index, route in enumerate(self.blueprint.routes):
            if route.times is not None and self._hits[index] >= route.times:
                continue
            params = route.match_request(method, path, query)
            if params is None:
                continue
            self._hits[index] += 1
            record["params"] = dict(params)
            return self._route_response(route, params, method)
        fallback = self.blueprint.fallback
        return _render(
            fallback.status,
            fallback.headers,
            fallback.body,
            fallback.json_body,
            None,
            {},
            0,
            method,
        )

    def _route_response(self, route: Route, params: Dict[str, str], method: str) -> Response:
        return _render(
            route.status,
            route.headers,
            route.body,
            route.json_body,
            route.name,
            params,
            route.latency_ms,
            method,
        )


class FixtureServer(ThreadingHTTPServer):
    """``ThreadingHTTPServer`` that serves a :class:`FixtureApp`."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        address: Tuple[str, int],
        app: FixtureApp,
        record_path: Optional[str] = None,
    ):
        self.app = app
        self.record_path = record_path
        self._record_lock = threading.Lock()
        try:
            super().__init__(address, _FixtureHandler)
        except OSError as exc:
            raise HttpFixtureError(
                "cannot listen on {}:{}: {}".format(address[0], address[1], exc.strerror or exc)
            ) from exc
        if record_path is not None:
            parent = Path(record_path).resolve().parent
            if not parent.is_dir():
                self.server_close()
                raise HttpFixtureError(
                    "{}: cannot write record file: directory {} does not exist".format(
                        record_path, parent
                    )
                )
            self.write_record(strict=True)

    def port(self) -> int:
        return int(self.server_address[1])

    def write_record(self, strict: bool = False) -> None:
        if self.record_path is None:
            return
        records = self.app.records()
        payload = {"version": 1, "count": len(records), "requests": records}
        text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
        with self._record_lock:
            temporary = self.record_path + ".tmp"
            try:
                Path(temporary).write_text(text, encoding="utf-8")
                os.replace(temporary, self.record_path)
            except OSError as exc:
                if strict:
                    raise HttpFixtureError(
                        "{}: cannot write record file: {}".format(
                            self.record_path, exc.strerror or exc
                        )
                    ) from exc
                sys.stderr.write(
                    "httpfixture: cannot write record file {}: {}\n".format(
                        self.record_path, exc.strerror or exc
                    )
                )


class _FixtureHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "httpfixture"
    sys_version = ""

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _serve(self) -> None:
        length_header = self.headers.get("Content-Length")
        length = 0
        if length_header is not None:
            try:
                length = int(length_header)
            except ValueError:
                length = 0
            if length < 0:
                length = 0
        limit = self.server.app.max_body_bytes  # type: ignore[attr-defined]
        if length > limit:
            body = b"\x00" * (limit + 1)
            self.close_connection = True
        else:
            body = self.rfile.read(length) if length else b""
        server: FixtureServer = self.server  # type: ignore[assignment]
        response = server.app.handle(self.command, self.path, dict(self.headers.items()), body)
        server.write_record()
        if response.latency_ms > 0:
            time.sleep(response.latency_ms / 1000.0)
        try:
            self.send_response_only(response.status)
            for key, value in response.headers.items():
                self.send_header(key, value)
            self.end_headers()
            if self.command != "HEAD" and response.body:
                self.wfile.write(response.body)
        except OSError:
            self.close_connection = True

    do_GET = _serve
    do_HEAD = _serve
    do_POST = _serve
    do_PUT = _serve
    do_PATCH = _serve
    do_DELETE = _serve
    do_OPTIONS = _serve


def start_background(
    app: FixtureApp,
    host: str = "127.0.0.1",
    record_path: Optional[str] = None,
) -> Tuple[FixtureServer, threading.Thread]:
    """Bind ``app`` on an ephemeral port and serve it from a daemon thread."""
    server = FixtureServer((host, 0), app, record_path)
    thread = threading.Thread(
        target=server.serve_forever,
        kwargs={"poll_interval": 0.05},
        daemon=True,
    )
    thread.start()
    return server, thread


def stop_background(server: FixtureServer, thread: threading.Thread) -> None:
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)
