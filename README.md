# httpfixture

[![CI](https://github.com/davidpluharik-wq/httpfixture/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/davidpluharik-wq/httpfixture/actions/workflows/ci.yml)

Local HTTP fixture server for integration tests: ordered routing from a JSON
blueprint, request recording, scripted latency, path and query matching, and a
replay plan with JSON assertions.

Python 3.9+, standard library only, no runtime dependencies, MIT licensed.

## Purpose

`httpfixture` gives a test suite a real HTTP server with deterministic
behaviour without a network service, a database, a container or a third-party
package. One JSON file describes the routes; one JSON file describes the
requests and the assertions; `httpfixture run` starts the server on an
ephemeral loopback port, replays the requests, checks the responses and the
recorded traffic, and exits 0 or 1.

## Problem

Waiting on a real or staging service makes integration tests slow, flaky and
hard to reproduce: responses change, rate limits appear, latency is whatever
the network gives, and nobody can inspect what the service actually received.
Hand-written stubs usually hard-code one response and cannot express "503 the
first time, 200 after that" or "this endpoint answers after 120 ms". And when
the mock misfires, the failure message rarely says which part of the response
was wrong.

`httpfixture` keeps the mock in files that can be reviewed and diffed:

- routes are matched in file order, so precedence is explicit, not implicit;
- synthetic failures (`times: 1`, `latency_ms`) are declared next to the route
  they belong to;
- every request is recorded (method, path, query, headers, body, matched route,
  status, captured parameters) so tests can assert on what was sent as well as
  what was returned;
- replay failures name the assertion, the expected value and the actual value;
- invalid blueprints and plans are rejected with every problem and its location
  before any socket is opened.

## Features

- Blueprint validation with precise problem locations for top-level keys,
  routes, response fields, path templates, placeholders and the fallback.
- Ordered routing: first matching route wins; exact paths, `{param}` segments
  and `*` prefix routes.
- Query parameter requirements, any method (`*`), per-route `times` budget.
- JSON and text bodies, custom headers, empty bodies, 204/304 handling,
  `{{param}}` substitution in bodies, JSON strings and header values.
- Configurable latency per route (`latency_ms`) applied by the server.
- Request recording in memory and to an atomically rewritten JSON file.
- Replay plans: methods, paths, query, headers, text or JSON bodies, repeats.
- Assertions: status, headers, JSON subset, JSON paths (`items[0].id`,
  `items.length`), body contains/equals, latency bounds.
- Record assertions: count, matched routes (including `null` for unmatched),
  methods and request bodies.
- Text and JSON output for every command; exit codes 0 (clean), 1 (findings or
  assertion failures), 2 (usage, I/O or invalid files).
- Binds to `127.0.0.1` by default on a free port (`--port 0`), rejects request
  bodies over 1 MiB, sends no `Server` or `Date` headers, and stays quiet on
  stderr while serving.

## Demo

```console
$ httpfixture --version
httpfixture 0.1.0
```

```console
$ httpfixture validate examples/api.json
valid blueprint: 7 routes (6 exact, 1 prefix)
```

```console
$ httpfixture routes examples/api.json
NAME           METHOD  PATH         STATUS  MATCH   LATENCY  TIMES
health         GET     /health      200     exact   0ms      -
users-page     GET     /users       200     exact   0ms      -
user-detail    GET     /users/{id}  200     exact   0ms      -
create-user    POST    /users       201     exact   0ms      -
flaky-once     GET     /flaky       503     exact   0ms      1
flaky-then-ok  GET     /flaky       200     exact   0ms      -
legacy-prefix  *       /legacy/*    410     prefix  0ms      -
fallback: status 404 when no route matches
```

Replaying a complete plan against `examples/api.json`:

```console
$ httpfixture run examples/api.json examples/plan.json
PASS  health         GET /health -> 200  (3 checks)
PASS  users page 1   GET /users?page=1 -> 200  (5 checks)
PASS  user 42        GET /users/42 -> 200  (1 check)
PASS  create user    POST /users -> 201  (3 checks)
PASS  flaky first    GET /flaky -> 503  (2 checks)
PASS  flaky second   GET /flaky -> 200  (2 checks)
PASS  legacy prefix  GET /legacy/v1/items -> 410  (2 checks)
PASS  record         recorded requests  (4 checks)
8 passed, 0 failed, 8 total
```

A failing plan against `examples/limits.json` exits 1 and names the failing
request, the assertion and both values:

```console
$ httpfixture run examples/limits.json examples/plan-fail.json
PASS  slow ok        GET /slow -> 200  (3 checks)
FAIL  missing route  GET /nope -> 404  (2 checks)
        status: expected 200, got 404
PASS  teapot         GET /teapot -> 418  (3 checks)
PASS  cache flush    DELETE /cache -> 204  (2 checks)
PASS  record         recorded requests  (2 checks)
4 passed, 1 failed, 5 total
```

Validation reports every problem at once:

```console
$ httpfixture validate examples/broken.json
invalid blueprint: 12 problems
  blueprint: unknown field 'extra'
  version: must be 1
  routes[0].path: must be a string starting with '/'
  routes[0]: unknown field 'colr'
  routes[0].status: must be an integer between 100 and 599
  routes[1].method: must be an HTTP method name or '*'
  routes[1].path: duplicate path parameter {id}
  routes[1].body: body and json are mutually exclusive
  routes[1].latency_ms: must be an integer between 0 and 60000
  routes[1].times: must be an integer of at least 1
  routes[2].match: prefix routes must end the path with '*'
  routes[3].body: placeholder {{name}} does not name a path parameter
```

Unreadable files and other errors exit 2 with a message on stderr and nothing
on stdout:

```console
$ httpfixture routes examples/does-not-exist.json
httpfixture: examples/does-not-exist.json: cannot read blueprint: No such file or directory
```

For a long-running server during manual testing:

```text
$ httpfixture serve examples/api.json --port 0
{"host": "127.0.0.1", "port": 41723, "url": "http://127.0.0.1:41723", "routes": 7, "record": null}
$ curl -s http://127.0.0.1:41723/users/42
{"id":"42","name":"user-42"}
```

The `serve` line is JSON on stdout with the bound port; the port number changes
on every run.

## Installation

From a checkout, in a virtual environment:

```text
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -e .
httpfixture --version
```

`python3 -m httpfixture` works from the checkout without installing. Once
installed, the `httpfixture` console script is available. Python 3.9 or newer
is required; there are no runtime dependencies.

## Quick start

1. Write a blueprint, for example `api.json`:

   ```json
   {
     "version": 1,
     "routes": [
       {"name": "health", "method": "GET", "path": "/health", "json": {"status": "ok"}},
       {"name": "user", "method": "GET", "path": "/users/{id}", "json": {"id": "{{id}}"}},
       {"name": "down-once", "method": "GET", "path": "/jobs", "times": 1, "status": 503,
        "json": {"error": "unavailable"}},
       {"name": "jobs", "method": "GET", "path": "/jobs", "json": {"jobs": [1, 2]}}
     ]
   }
   ```

2. Check it and list the compiled routes:

   ```text
   httpfixture validate api.json
   httpfixture routes api.json
   ```

3. Write a replay plan, for example `plan.json`:

   ```json
   {
     "requests": [
       {"name": "health", "method": "GET", "path": "/health",
        "assert": {"status": 200, "json": {"status": "ok"}}},
       {"name": "user", "path": "/users/7",
        "assert": {"json_paths": {"id": "7"}}},
       {"name": "first jobs call", "path": "/jobs", "assert": {"status": 503}},
       {"name": "second jobs call", "path": "/jobs",
        "assert": {"json_paths": {"jobs.length": 2}}}
     ],
     "expect_record": {"count": 4, "routes": ["health", "user", "down-once", "jobs"]}
   }
   ```

4. Replay it:

   ```text
   httpfixture run api.json plan.json
   ```

5. Or keep the server up for manual requests:

   ```text
   httpfixture serve api.json --port 8080 --record requests.json
   ```

### Blueprint format

The blueprint is a JSON object. Unknown fields are rejected so typos do not
silently change behaviour.

| Field | Type | Default | Meaning |
|---|---|---|---|
| `version` | integer | `1` | Must be `1`. |
| `routes` | array | required (may be empty) | Routes tried in file order. |
| `fallback` | object | empty `404` | Response when no route matches. |

Each route is an object:

| Field | Type | Default | Meaning |
|---|---|---|---|
| `name` | string | `route-N` | Unique label used in listings and records. |
| `method` | string or `"*"` | required | HTTP method; `"*"` matches any method. Case-insensitive. |
| `path` | string | required | Literal path, `{param}` segments, or a prefix ending in `*`. |
| `match` | `"exact"` or `"prefix"` | `"prefix"` if `path` ends in `*`, else `"exact"` | Matching mode. |
| `query` | object of strings | `{}` | Every key must be present with that exact value (any of its values). |
| `headers` | object of strings | `{}` | Extra response headers; `{{param}}` is substituted. |
| `status` | integer 100–599 | `200` | Response status. |
| `body` | string | none | Text body; `{{param}}` is substituted. Mutually exclusive with `json`. |
| `json` | any JSON value | none | Compact UTF-8 JSON body; `{{param}}` inside strings is substituted. |
| `latency_ms` | integer 0–60000 | `0` | Delay the server applies before sending the response. |
| `times` | integer ≥ 1 | unlimited | Number of requests this route may handle before it is skipped. |

Matching rules:

- The first route whose method, path and query requirements all match handles
  the request. Headers are not matched.
- Exact paths compare segment by segment. A `{param}` segment matches any
  non-empty segment (without URL decoding), and a trailing slash is
  significant. The root path is `/`.
- Prefix routes end their path with `*` and match any request path that
  starts with the text before the `*`; therefore `/legacy/*` matches
  `/legacy/` and `/legacy/v1/items` but not `/legacy` or `/legacyx`, while
  `/files*` matches `/files` and `/files-old`. Prefix routes cannot contain
  `{param}` segments.
- Query requirements are met when each required key has a value equal to the
  configured string. A request without query parameters never satisfies a
  route that declares `query`.
- `{{name}}` placeholders in `body`, `json` strings and header values are
  replaced with the captured path parameter of the same name; a placeholder
  that does not name a path parameter of the route is a validation error.

Response rules:

- `json` is serialised compactly (no spaces, keys in the given order) with
  UTF-8 encoding and defaults `Content-Type: application/json`.
- `body` is UTF-8 encoded and defaults `Content-Type: text/plain; charset=utf-8`.
- A route with neither has an empty body and no `Content-Type`.
- `Content-Length` is always set, except for `204` and `304` responses, which
  are sent without a body, without `Content-Length` and without a default
  `Content-Type`.
- A configured `Content-Type` header (in any letter case) wins over the default.
- The server adds no `Server` or `Date` header and writes no access log.
- Requests whose `Content-Length` exceeds 1 MiB receive `413` with
  `{"error":"request body exceeds limit","limit":1048576}` and are recorded
  with `"route": null`.

### Replay plans and assertions

A plan is a JSON object with `requests` (non-empty array) and an optional
`expect_record` object. Unknown fields are rejected.

| Request field | Type | Default | Meaning |
|---|---|---|---|
| `name` | string | `request-N` | Unique label shown in output. |
| `method` | string | `"GET"` | HTTP method. |
| `path` | string | required | Starts with `/`; a query string may be included. |
| `query` | object of strings | `{}` | Appended to the target with URL encoding. |
| `headers` | object of strings | `{}` | Sent as given. |
| `body` | string | none | UTF-8 request body. Mutually exclusive with `json`. |
| `json` | any JSON value | none | Compact JSON body; sets `Content-Type: application/json` unless a `Content-Type` header is given. |
| `repeat` | integer 1–1000 | `1` | Send the request this many times (each repetition is recorded and checked). |
| `assert` | object | `{}` | Assertions below; an empty object runs no checks. |

Assertion fields:

| Field | Meaning |
|---|---|
| `status` | Integer 100–599; must equal the response status. |
| `headers` | Object; each name (matched case-insensitively) must be present with exactly that value. |
| `json` | Expected JSON value. Objects may be a subset of the actual object; arrays must match in length and element-wise; scalars compare by value with booleans kept distinct from numbers. |
| `json_paths` | Object of JSON path to expected value, compared for exact equality. |
| `body_contains` | String, or non-empty list of strings; every string must occur in the response body. |
| `body_equals` | Exact response body text. |
| `latency_ms` | Object with `min` and/or `max` (non-negative integers, `min <= max`); the measured client-side request time must fall in the range. |

JSON paths are `key`, `key.subkey`, `array[0]` and combinations such as
`users[0].name`. The pseudo-key `length` yields the length of an array, object
or string when the current value has no key literally named `length`.

`expect_record` runs after all requests and compares the recorded traffic:

| Field | Meaning |
|---|---|
| `count` | Exact number of recorded requests. |
| `routes` | List of matched route names in order; `null` for requests that matched no route. |
| `methods` | List of recorded methods in order. |
| `bodies` | List of recorded request bodies as UTF-8 text in order. |

At least one field is required.

Recorded requests are objects with `seq` (1-based), `method`, `path` (without
the query string), `query` (key to list of values; blank values kept),
`headers` (lower-cased names), `body` (UTF-8 text, undecodable bytes replaced
with U+FFFD), `route` (name or `null`), `status`, `params` (captured path
parameters) and `latency_ms` (the configured delay).

### JSON output

`--json` is accepted before or after the subcommand for `validate`, `routes`
and `run`. `httpfixture --json run examples/limits.json
examples/plan-fail.json` prints (and still exits 1):

```json
{
  "passed": 4,
  "failed": 1,
  "total": 5,
  "requests": [
    {
      "name": "slow ok",
      "method": "GET",
      "path": "/slow",
      "status": 200,
      "checks": 3,
      "failures": []
    },
    {
      "name": "missing route",
      "method": "GET",
      "path": "/nope",
      "status": 404,
      "checks": 2,
      "failures": [
        "status: expected 200, got 404"
      ]
    },
    {
      "name": "teapot",
      "method": "GET",
      "path": "/teapot",
      "status": 418,
      "checks": 3,
      "failures": []
    },
    {
      "name": "cache flush",
      "method": "DELETE",
      "path": "/cache",
      "status": 204,
      "checks": 2,
      "failures": []
    },
    {
      "name": "record",
      "method": "",
      "path": "",
      "status": null,
      "checks": 2,
      "failures": []
    }
  ]
}
```

## Configuration

All behaviour comes from the blueprint, the plan and command line flags; no
environment variables are read.

| Command | Arguments | Options |
|---|---|---|
| `validate BLUEPRINT` | Path to a blueprint | `--json` |
| `routes BLUEPRINT` | Path to a blueprint | `--json` |
| `serve BLUEPRINT` | Path to a blueprint | `--host` (default `127.0.0.1`), `--port` (default `0`), `--record FILE` |
| `run BLUEPRINT PLAN` | Paths to a blueprint and a plan | `--host` (default `127.0.0.1`), `--timeout SECONDS` (default `10`), `--record FILE`, `--json` |

`httpfixture --version` prints `httpfixture 0.1.0`.

- `validate` exits 0 for a valid blueprint and 1 with the problem list for an
  invalid one; with `--json` it prints `{"valid": false, "problems": [...]}`.
- `routes` prints the compiled routes in matching order plus the fallback
  status.
- `serve` binds, prints one JSON line `{"host", "port", "url", "routes",
  "record"}` and serves until interrupted (Ctrl-C exits 0 after writing the
  record file).
- `run` starts a server on an ephemeral loopback port, replays the plan and
  stops it again. It exits 0 when every check passes and 1 when any fails,
  printing the report either way.
- Exit code 2 means a usage error, an unreadable or invalid file, an invalid
  port, or a failure to bind or to create the record file. The message goes to
  stderr as `httpfixture: <message>` and stdout stays empty.

The record file is JSON:

```json
{"version": 1, "count": 0, "requests": []}
```

written with 2-space indentation when the server starts and rewritten
atomically (temporary file plus rename) after every recorded request.

`--host` exists for containers and sandboxes; keep the default loopback
address on a workstation.

## Architecture

| Module | Responsibility |
|---|---|
| `httpfixture/blueprint.py` | Validate a blueprint, compile path templates, match methods, paths and query requirements, substitute `{{param}}` placeholders. |
| `httpfixture/server.py` | `FixtureApp.handle()` routes one request and records it without any I/O; `FixtureServer` and its handler apply latency, enforce the body limit and write the record file. |
| `httpfixture/assertions.py` | Validate a plan, parse and resolve JSON paths, compare JSON values, check responses and records, and drive a replay with `http.client`. |
| `httpfixture/render.py` | Text and JSON renderings for `validate`, `routes` and `run`. |
| `httpfixture/cli.py` | Argument parsing, command dispatch and exit codes. |
| `httpfixture/errors.py`, `httpfixture/files.py` | Error types and JSON file loading with clean messages. |

A request takes one straight path: the handler reads the body, calls
`FixtureApp.handle()`, which parses the query string, walks the routes in
order, renders the response (substituting captured parameters), and appends a
record under a lock. The handler then sleeps for the configured latency, writes
the response, and asks the server to rewrite the record file. `run` uses the
same server in a background thread and measures the latency from the client
side.

## Stack

Python 3.9+ and the standard library only: `argparse`, `dataclasses`,
`http.client`, `http.server`, `json`, `os`, `pathlib`, `re`, `sys`,
`threading`, `time`, `typing`, `urllib.parse`. Packaging uses setuptools;
tests use `unittest`; linting uses ruff. There are zero runtime dependencies.

## Testing

The checked-in test suite has 246 tests.

```text
python3 -m unittest discover -s tests -t .
python3 tools/make_demo.py --check
python3 scripts/check_readme.py
ruff check .
ruff format --check .
```

The suite covers blueprint validation and matching, response rendering,
recording, body limits, real HTTP round trips on loopback, latency timing, the
record file, JSON paths and comparisons, plan and assertion validation, replay
failures, every CLI command and exit code, the `serve` subprocess, the example
generator, README output drift, packaging metadata and a Python 3.9
compatibility guard.

`tools/make_demo.py` regenerates the five files under `examples/`
(`api.json`, `limits.json`, `plan.json`, `plan-fail.json`, `broken.json`) from
embedded data; `--check` fails if the directory differs or contains extra
files. `scripts/check_readme.py` reruns every console block in this README and
compares the terminal output byte for byte (stdout only, plus stderr for the
error block).

CI runs the suite on Python 3.9, 3.11, 3.13 and 3.14 with an installed console
script smoke test, plus a docs job (example and README drift) and a lint job
(ruff 0.17.7).

## Security notes

- The server binds to `127.0.0.1` by default, has no authentication and
  speaks plain HTTP; it is meant for local tests, not for exposure.
- Request bodies over 1 MiB (by `Content-Length`) are rejected with 413 and the
  connection is closed; the server never reads more than 1 MiB + 1 bytes into
  memory.
- `--record` stores request headers and bodies verbatim; do not send secrets to
  a server whose record file you keep.
- The package opens no outbound connections except the loopback requests made
  by `run`, starts no subprocesses, and reads only the blueprint and plan files
  named on the command line.

## Limitations

- HTTP/1.1 only, with `Content-Length` request bodies; chunked request bodies
  are not supported. Methods other than GET, HEAD, POST, PUT, PATCH, DELETE and
  OPTIONS receive `501`.
- No TLS, authentication, cookies, redirects or WebSockets.
- Response templating only substitutes captured path parameters; query values
  and request bodies cannot be echoed into responses.
- Query values are strings only, and duplicate request header names collapse
  to the last one.
- `times` and route matching are the only state; there are no callbacks or
  conditional responses based on request bodies.
- Replay requests run sequentially, one connection each; `run` does not follow
  redirects, and `latency_ms` assertions measure client-side elapsed time
  rounded to one decimal in failure messages.
- The record file is rewritten after each request without `fsync`.

## License

MIT — Copyright (c) 2026 David Pluhařík. See [LICENSE](LICENSE).
