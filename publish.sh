#!/usr/bin/env bash
# Publish httpfixture 0.1.0 to github.com/davidpluharik-wq/httpfixture.
#
# Safe to run twice: each step checks whether it already happened. It never
# force-pushes and never touches any other repository.

set -euo pipefail

cd "$(dirname "$0")"

REPO="davidpluharik-wq/httpfixture"
DESCRIPTION="Local HTTP fixture server with deterministic routing, request recording, latency injection and JSON assertions for integration tests."
TOPICS='{"names":["cli","fixture","http","json","mock","server","stub","testing"]}'
TAG="v0.1.0"

say() { printf '\n\033[1m%s\033[0m\n' "$*"; }
ok()  { printf '  ok  %s\n' "$*"; }
skip() { printf '  --  %s\n' "$*"; }

say "Checking local repository"
if [ "$(git branch --show-current)" != "main" ] || [ -n "$(git status --porcelain)" ]; then
  echo "  Publish requires main with all changes committed." >&2
  exit 1
fi
EXPECTED_REMOTE="https://github.com/$REPO.git"
if [ "$(git remote get-url --push origin)" != "$EXPECTED_REMOTE" ]; then
  echo "  Expected origin push URL: $EXPECTED_REMOTE" >&2
  exit 1
fi
if git rev-parse -q --verify "refs/tags/$TAG" >/dev/null; then
  if [ "$(git rev-parse "$TAG^{commit}")" != "$(git rev-parse HEAD)" ]; then
    echo "  $TAG points to a different commit; review the release version before publishing." >&2
    exit 1
  fi
fi

say "Checking authentication"
LOGIN=$(gh api user --jq .login)
if [ "$LOGIN" != "davidpluharik-wq" ]; then
  echo "  Logged in as $LOGIN, expected davidpluharik-wq." >&2
  echo "  Run: gh auth login -h github.com" >&2
  exit 1
fi
ok "authenticated as $LOGIN"

say "Checking the repository exists"
if gh repo view "$REPO" >/dev/null 2>&1; then
  ok "repository exists"
else
  gh repo create "$REPO" --public --description "$DESCRIPTION"
  ok "created public repository $REPO"
fi

say "Pushing main"
git push -u origin main
ok "main pushed"

say "Setting repository metadata"
DESCRIPTION_JSON=${DESCRIPTION//\\/\\\\}
gh api -X PATCH "repos/$REPO" -f description="$DESCRIPTION_JSON" >/dev/null
ok "description set"
gh api -X PUT "repos/$REPO/topics" --input - <<<"$TOPICS" >/dev/null
ok "8 topics set"

say "Tagging $TAG"
if git rev-parse -q --verify "refs/tags/$TAG" >/dev/null; then
  skip "tag $TAG already exists locally"
else
  git tag -a "$TAG" -m "httpfixture 0.1.0"
  ok "tagged $TAG"
fi
git push origin "$TAG"
ok "tag pushed"

say "Creating the release"
if gh release view "$TAG" -R "$REPO" >/dev/null 2>&1; then
  skip "release $TAG already exists"
else
  gh release create "$TAG" --verify-tag -R "$REPO" --title "httpfixture 0.1.0" --notes-file - <<'NOTES'
First release. A local HTTP fixture server for integration tests: ordered
routing from a JSON blueprint, request recording, scripted latency and a replay
plan with JSON assertions; zero runtime dependencies.

### What it does

- `httpfixture validate BLUEPRINT` checks a blueprint and lists every problem
  with its location.
- `httpfixture routes BLUEPRINT` lists compiled routes in matching order with
  method, path, status, match mode, latency and times budget.
- `httpfixture serve BLUEPRINT [--host HOST] [--port PORT] [--record FILE]`
  serves until interrupted, printing one JSON line with the bound URL.
- `httpfixture run BLUEPRINT PLAN [--record FILE] [--json]` replays a plan on
  an ephemeral loopback port and checks status, headers, JSON subsets, JSON
  paths, body content, latency bounds and the recorded requests.
- Routes: first match wins; exact paths, `{param}` segments and `*` prefix
  routes; query requirements; `*` method wildcard; per-route `times` budget;
  `{{param}}` substitution in bodies, JSON strings and header values; compact
  JSON or plain text responses; 204/304 handling; 1 MiB body limit.
- Recorded requests carry seq, method, path, query, headers, body, matched
  route, captured parameters, status and configured latency.
- Assertions: `status`, `headers`, `json` (subset), `json_paths`,
  `body_contains`, `body_equals`, `latency_ms`, plus `expect_record` for count,
  routes, methods and bodies.
- Exit codes: 0 clean or completed, 1 invalid blueprint or failed checks,
  2 usage, I/O, invalid plan, invalid port or bind errors.

### Notes

- Python 3.9+, zero runtime dependencies, MIT licensed.
- Loopback only by default (127.0.0.1, port 0 picks a free port); plain HTTP
  for local tests.
- Five deterministic examples under `examples/`; the checked-in suite covers
  validation, routing, rendering, recording, real loopback HTTP round trips,
  latency timing, JSON paths, plan replay, every CLI command and exit code, the
  example generator and README drift on Python 3.9, 3.11, 3.13 and 3.14.
NOTES
  ok "release published"
fi

say "Done"
printf '  repo     https://github.com/%s\n' "$REPO"
printf '  release  https://github.com/%s/releases/tag/%s\n' "$REPO" "$TAG"
printf '  actions  https://github.com/%s/actions\n' "$REPO"
cat <<'NEXT'

Next: wait for CI to finish on Python 3.9, 3.11, 3.13 and 3.14. Once it is green,
add this line under the first heading in README.md and commit:

  [![CI](https://github.com/davidpluharik-wq/httpfixture/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/davidpluharik-wq/httpfixture/actions/workflows/ci.yml)

Only add the badge if the run passed; a red badge is worse than no badge.
NEXT
