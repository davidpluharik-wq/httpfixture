"""Exceptions raised by httpfixture."""

from __future__ import annotations

from typing import List


class HttpFixtureError(Exception):
    """Base class for errors that should be reported without a traceback."""


class BlueprintError(HttpFixtureError):
    """A blueprint or replay plan failed validation."""

    def __init__(self, problems: List[str]) -> None:
        self.problems = list(problems)
        super().__init__("; ".join(self.problems))


class PlanError(HttpFixtureError):
    """A replay plan failed validation."""

    def __init__(self, problems: List[str]) -> None:
        self.problems = list(problems)
        super().__init__("; ".join(self.problems))
