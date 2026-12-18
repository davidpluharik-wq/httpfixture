"""Command line interface for httpfixture."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict, Optional, Sequence

from httpfixture import __version__
from httpfixture.assertions import load_plan, run_plan
from httpfixture.blueprint import Blueprint, load_blueprint
from httpfixture.errors import BlueprintError, HttpFixtureError, PlanError
from httpfixture.render import (
    render_routes,
    render_run,
    render_validate,
    routes_to_dict,
    validate_to_dict,
)
from httpfixture.server import FixtureApp, FixtureServer


class CliParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        sys.stderr.write("httpfixture: {}\n".format(message))
        raise SystemExit(2)


def dump_json(data: Dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def _add_json(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="emit JSON instead of text",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = CliParser(
        prog="httpfixture",
        description="Local HTTP fixture server with ordered routing, "
        "request recording, latency injection and JSON assertions.",
    )
    parser.add_argument("--version", action="version", version="httpfixture {}".format(__version__))
    _add_json(parser)
    commands = parser.add_subparsers(dest="command", metavar="COMMAND")

    validate = commands.add_parser("validate", help="check a blueprint file")
    validate.add_argument("blueprint", metavar="BLUEPRINT")
    _add_json(validate)

    routes = commands.add_parser("routes", help="list compiled routes in file order")
    routes.add_argument("blueprint", metavar="BLUEPRINT")
    _add_json(routes)

    serve = commands.add_parser("serve", help="serve a blueprint until interrupted")
    serve.add_argument("blueprint", metavar="BLUEPRINT")
    serve.add_argument("--host", default="127.0.0.1", help="bind address (default 127.0.0.1)")
    serve.add_argument(
        "--port", type=int, default=0, help="bind port, 0 picks a free port (default 0)"
    )
    serve.add_argument("--record", metavar="FILE", help="write the request log to FILE as JSON")

    run = commands.add_parser("run", help="replay a request plan against a blueprint")
    run.add_argument("blueprint", metavar="BLUEPRINT")
    run.add_argument("plan", metavar="PLAN")
    run.add_argument("--host", default="127.0.0.1", help="bind address (default 127.0.0.1)")
    run.add_argument(
        "--timeout", type=float, default=10.0, help="per-request timeout in seconds (default 10)"
    )
    run.add_argument("--record", metavar="FILE", help="write the request log to FILE as JSON")
    _add_json(run)
    return parser


def _load_blueprint_for(path: str, as_json: bool) -> Optional[Blueprint]:
    try:
        return load_blueprint(path)
    except BlueprintError as exc:
        sys.stderr.write("httpfixture: {}: {}\n".format(path, "; ".join(exc.problems)))
        return None


def _validate(args: argparse.Namespace, as_json: bool) -> int:
    try:
        blueprint = load_blueprint(args.blueprint)
    except BlueprintError as exc:
        if as_json:
            dump_json({"valid": False, "problems": exc.problems})
        else:
            sys.stdout.write(
                "invalid blueprint: {} problem{}\n".format(
                    len(exc.problems), "" if len(exc.problems) == 1 else "s"
                )
            )
            for problem in exc.problems:
                sys.stdout.write("  {}\n".format(problem))
        return 1
    if as_json:
        dump_json(validate_to_dict(blueprint))
    else:
        sys.stdout.write(render_validate(blueprint) + "\n")
    return 0


def _routes(args: argparse.Namespace, as_json: bool) -> int:
    blueprint = _load_blueprint_for(args.blueprint, as_json)
    if blueprint is None:
        return 2
    if as_json:
        dump_json(routes_to_dict(blueprint))
    else:
        sys.stdout.write(render_routes(blueprint) + "\n")
    return 0


def _serve(args: argparse.Namespace, as_json: bool) -> int:
    blueprint = _load_blueprint_for(args.blueprint, as_json)
    if blueprint is None:
        return 2
    if not 0 <= args.port <= 65535:
        raise HttpFixtureError("port must be between 0 and 65535")
    app = FixtureApp(blueprint)
    try:
        server = FixtureServer((args.host, args.port), app, args.record)
    except OSError as exc:
        raise HttpFixtureError(
            "cannot listen on {}:{}: {}".format(args.host, args.port, exc.strerror or exc)
        ) from exc
    info: Dict[str, Any] = {
        "host": args.host,
        "port": server.port(),
        "url": "http://{}:{}".format(args.host, server.port()),
        "routes": len(blueprint.routes),
        "record": args.record,
    }
    sys.stdout.write(json.dumps(info) + "\n")
    sys.stdout.flush()
    try:
        server.serve_forever(poll_interval=0.1)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        server.write_record()
    return 0


def _run(args: argparse.Namespace, as_json: bool) -> int:
    blueprint = _load_blueprint_for(args.blueprint, as_json)
    if blueprint is None:
        return 2
    try:
        plan = load_plan(args.plan)
    except PlanError as exc:
        sys.stderr.write("httpfixture: {}: {}\n".format(args.plan, "; ".join(exc.problems)))
        return 2
    if args.timeout <= 0:
        raise HttpFixtureError("timeout must be greater than zero")
    report = run_plan(
        blueprint, plan, host=args.host, record_path=args.record, timeout=args.timeout
    )
    if as_json:
        dump_json(report)
    else:
        sys.stdout.write(render_run(report) + "\n")
    return 1 if report["failed"] else 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_usage(sys.stderr)
        sys.stderr.write("httpfixture: a command is required\n")
        return 2
    as_json = bool(getattr(args, "json", False))
    handlers = {
        "validate": _validate,
        "routes": _routes,
        "serve": _serve,
        "run": _run,
    }
    try:
        return handlers[args.command](args, as_json)
    except HttpFixtureError as exc:
        sys.stderr.write("httpfixture: {}\n".format(exc))
        return 2
