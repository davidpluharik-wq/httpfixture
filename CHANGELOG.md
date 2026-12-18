# Changelog

## 0.1.0 — 2026-12-18

Initial release.

- `httpfixture validate BLUEPRINT` checks a blueprint and lists every problem
  with its location; `--json` prints `valid` and `problems`.
- `httpfixture routes BLUEPRINT` lists compiled routes in matching order with
  method, path, status, match mode, latency and times budget, plus the fallback.
- `httpfixture serve BLUEPRINT [--host HOST] [--port PORT] [--record FILE]`
  serves a blueprint until interrupted, prints one JSON line with the bound
  URL and optionally rewrites the request log after every request.
- `httpfixture run BLUEPRINT PLAN [--record FILE] [--json]` replays a plan on
  an ephemeral loopback port and checks status, headers, JSON subsets, JSON
  paths, body contents, latency bounds and the recorded requests.
- Ordered routing with exact paths, `{param}` segments, `*` prefix routes,
  query requirements, any-method `*` routes, per-route `times` budgets and
  `{{param}}` substitution in bodies, JSON strings and header values.
- Request recording with method, path, query, headers, body, matched route,
  captured parameters, status and configured latency.
- Response rules: compact UTF-8 JSON, plain text, empty bodies, 204/304
  handling, 1 MiB request body limit with a 413 response, no Server or Date
  headers.
- Exit codes: 0 clean or completed, 1 invalid blueprint from `validate` or
  failed checks from `run`, 2 usage, I/O, invalid plan, invalid port or bind
  errors with `httpfixture: <message>` on stderr and empty stdout.
- Five deterministic examples under `examples/`; CI runs the test matrix for
  Python 3.9, 3.11, 3.13 and 3.14 plus docs and lint jobs.
- Python 3.9+, zero runtime dependencies, 246 unit tests; MIT licensed.
- Loopback by default, no subprocesses, no outbound connections except the loopback requests made by `run`, and no environment variables read.
