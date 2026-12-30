"""Core result types shared by every check."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Severity(str, Enum):
    ERROR = "error"
    WARNING = "warning"


VALID_RULES = (
    "missing-example",
    "missing-key",
    "empty-value",
    "extra-key",
    "secret-detected",
    "compose-env-file-missing",
    "compose-undocumented-var",
    "compose-undefined-var",
    "syntax-error",
    "duplicate-key",
    "compose-parse-error",
    "compose-invalid-interpolation",
)


@dataclass(frozen=True)
class Finding:
    """A single problem reported by a check."""

    rule: str
    severity: Severity
    message: str
    path: str | None = None
    line: int | None = None
    key: str | None = None

    def sort_key(self) -> tuple[str, int, str, str]:
        return (self.path or "", self.line or 0, self.rule, self.key or "")


class DockenvError(Exception):
    """A fatal problem that prevents dockenv from running (exit code 2)."""
