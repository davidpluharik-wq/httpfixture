"""Text and JSON rendering for httpfixture command output."""

from __future__ import annotations

from typing import Any, Dict, List

from httpfixture.blueprint import MISSING, Blueprint


def validate_to_dict(blueprint: Blueprint) -> Dict[str, Any]:
    counts = blueprint.count_by_match()
    return {
        "valid": True,
        "routes": len(blueprint.routes),
        "exact": counts["exact"],
        "prefix": counts["prefix"],
    }


def render_validate(blueprint: Blueprint) -> str:
    counts = blueprint.count_by_match()
    return "valid blueprint: {} routes ({} exact, {} prefix)".format(
        len(blueprint.routes), counts["exact"], counts["prefix"]
    )


def routes_to_dict(blueprint: Blueprint) -> Dict[str, Any]:
    routes: List[Dict[str, Any]] = []
    for route in blueprint.routes:
        if route.json_body is not MISSING:
            kind = "json"
        elif route.body is not None:
            kind = "body"
        else:
            kind = "empty"
        routes.append(
            {
                "name": route.name,
                "method": route.method,
                "path": route.path,
                "match": route.match,
                "status": route.status,
                "latency_ms": route.latency_ms,
                "times": route.times,
                "response": kind,
            }
        )
    return {
        "routes": routes,
        "fallback": {"status": blueprint.fallback.status},
    }


def render_routes(blueprint: Blueprint) -> str:
    width_name = max([4] + [len(route.name) for route in blueprint.routes])
    width_method = max([6] + [len(route.method) for route in blueprint.routes])
    width_path = max([4] + [len(route.path) for route in blueprint.routes])
    lines = [
        "{}  {}  {}  STATUS  MATCH   LATENCY  TIMES".format(
            "NAME".ljust(width_name),
            "METHOD".ljust(width_method),
            "PATH".ljust(width_path),
        )
    ]
    for route in blueprint.routes:
        times = "-" if route.times is None else str(route.times)
        lines.append(
            "{}  {}  {}  {:<6}  {:<6}  {:<7}  {}".format(
                route.name.ljust(width_name),
                route.method.ljust(width_method),
                route.path.ljust(width_path),
                route.status,
                route.match,
                "{}ms".format(route.latency_ms),
                times,
            )
        )
    lines.append("fallback: status {} when no route matches".format(blueprint.fallback.status))
    return "\n".join(lines)


def render_run(report: Dict[str, Any]) -> str:
    entries = report["requests"]
    width_name = max([4] + [len(entry["name"]) for entry in entries])
    lines: List[str] = []
    for entry in entries:
        failures = entry["failures"]
        verdict = "PASS" if not failures else "FAIL"
        checks = entry["checks"]
        checks_label = "1 check" if checks == 1 else "{} checks".format(checks)
        if entry["method"]:
            status = entry["status"] if entry["status"] is not None else "no response"
            detail = "{} {} -> {}".format(entry["method"], entry["path"], status)
        else:
            detail = "recorded requests"
        lines.append(
            "{}  {}  {}  ({})".format(
                verdict, entry["name"].ljust(width_name), detail, checks_label
            )
        )
        for failure in failures:
            lines.append("        {}".format(failure))
    lines.append(
        "{} passed, {} failed, {} total".format(report["passed"], report["failed"], report["total"])
    )
    return "\n".join(lines)
