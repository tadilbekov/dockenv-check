"""A line-based parser for .env files that keeps comments, blank lines and line numbers."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from dockenv.findings import DockenvError, Finding, Severity

KEY_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.\-]*")
EXPORT_RE = re.compile(r"export[ \t]+")
OPTIONAL_RE = re.compile(r"^#\s*optional\b", re.IGNORECASE)

_ESCAPES = {"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\", "$": "$"}


@dataclass(frozen=True)
class EnvEntry:
    key: str
    value: str
    line: int
    end_line: int
    quote: str | None = None
    exported: bool = False
    inline_comment: str | None = None

    @property
    def optional(self) -> bool:
        """True when the entry carries an inline `# optional` marker."""
        return self.inline_comment is not None and bool(OPTIONAL_RE.match(self.inline_comment))


@dataclass(frozen=True)
class Comment:
    line: int
    text: str


@dataclass(frozen=True)
class Blank:
    line: int


Node = EnvEntry | Comment | Blank


@dataclass
class EnvFile:
    source: str
    nodes: list[Node] = field(default_factory=list)
    errors: list[Finding] = field(default_factory=list)

    @property
    def entries(self) -> list[EnvEntry]:
        return [node for node in self.nodes if isinstance(node, EnvEntry)]

    def as_dict(self) -> dict[str, EnvEntry]:
        """Map keys to entries. Like Docker Compose, the last definition wins."""
        return {entry.key: entry for entry in self.entries}

    @property
    def has_syntax_errors(self) -> bool:
        return any(error.rule == "syntax-error" for error in self.errors)


class _ParseError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.message = message
        self.line = line


def read_env_file(path: Path, source: str) -> EnvFile:
    """Read and parse an env file. `source` is the path shown in messages."""
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise DockenvError(f"{source}: cannot read file ({exc.strerror or exc})") from exc
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        error = Finding(
            "syntax-error",
            Severity.ERROR,
            f"File is not valid UTF-8 (invalid byte at offset {exc.start})",
            source,
        )
        return EnvFile(source, errors=[error])
    return parse_env_text(text, source)


def parse_env_text(text: str, source: str) -> EnvFile:
    """Parse the contents of an env file."""
    text = text.removeprefix("\ufeff")
    lines = split_lines(text)
    env = EnvFile(source)
    first_seen: dict[str, int] = {}

    index = 0
    while index < len(lines):
        raw = lines[index]
        stripped = raw.strip()
        if not stripped:
            env.nodes.append(Blank(index + 1))
            index += 1
            continue
        if stripped.startswith("#"):
            env.nodes.append(Comment(index + 1, raw))
            index += 1
            continue
        try:
            entry, consumed = _parse_entry(lines, index)
        except _ParseError as exc:
            env.errors.append(
                Finding("syntax-error", Severity.ERROR, exc.message, source, exc.line)
            )
            index += 1
            continue

        env.nodes.append(entry)
        if entry.quote is None and entry.inline_comment is None and entry.value:
            after_eq = raw.split("=", 1)[1]
            if after_eq != after_eq.rstrip(" \t"):
                env.errors.append(
                    Finding(
                        "trailing-whitespace",
                        Severity.WARNING,
                        f"Value for '{entry.key}' has trailing whitespace",
                        source,
                        entry.line,
                        entry.key,
                    )
                )
        if entry.key in first_seen:
            env.errors.append(
                Finding(
                    "duplicate-key",
                    Severity.ERROR,
                    f"Duplicate key '{entry.key}' (first defined on line {first_seen[entry.key]})",
                    source,
                    entry.line,
                    entry.key,
                )
            )
        else:
            first_seen[entry.key] = entry.line
        index += consumed
    return env


def split_lines(text: str) -> list[str]:
    """Split on \\n, \\r\\n and \\r only (str.splitlines also splits on form feeds etc.)."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def _parse_entry(lines: list[str], index: int) -> tuple[EnvEntry, int]:
    lineno = index + 1
    rest = lines[index].lstrip()
    exported = False
    match = EXPORT_RE.match(rest)
    if match:
        rest = rest[match.end() :]
        exported = True

    eq = rest.find("=")
    if eq == -1:
        candidate = rest.split("#", 1)[0].strip()
        if KEY_RE.fullmatch(candidate):
            raise _ParseError(f"Missing '=' after key '{candidate}'", lineno)
        raise _ParseError("Expected a 'KEY=VALUE' assignment", lineno)

    key = rest[:eq].strip()
    if not key:
        raise _ParseError("Missing key before '='", lineno)
    if not KEY_RE.fullmatch(key):
        raise _ParseError(
            f"Invalid key '{key}': keys must start with a letter or underscore and contain "
            "only letters, digits, '_', '.' or '-'",
            lineno,
        )

    after_eq = rest[eq + 1 :]
    value_text = after_eq.lstrip(" \t")
    if value_text[:1] in ("'", '"'):
        return _parse_quoted(lines, index, key, value_text, exported)

    comment = None
    comment_at = _find_inline_comment(after_eq)
    if comment_at != -1:
        comment = after_eq[comment_at:].strip()
        after_eq = after_eq[:comment_at]
    entry = EnvEntry(key, after_eq.strip(), lineno, lineno, None, exported, comment)
    return entry, 1


def _parse_quoted(
    lines: list[str], index: int, key: str, value_text: str, exported: bool
) -> tuple[EnvEntry, int]:
    quote = value_text[0]
    name = "double" if quote == '"' else "single"
    parts: list[str] = []
    buffer = value_text[1:]
    current = index
    while True:
        end = _find_closing_quote(buffer, quote)
        if end != -1:
            parts.append(buffer[:end])
            trailing = buffer[end + 1 :].strip()
            break
        parts.append(buffer)
        current += 1
        if current >= len(lines):
            raise _ParseError(f"Unterminated {name}-quoted value for '{key}'", index + 1)
        buffer = lines[current]

    comment = None
    if trailing:
        if not trailing.startswith("#"):
            raise _ParseError(
                f"Unexpected characters after the closing quote of '{key}'", current + 1
            )
        comment = trailing

    body = "\n".join(parts)
    value = _unescape(body) if quote == '"' else body
    entry = EnvEntry(key, value, index + 1, current + 1, quote, exported, comment)
    return entry, current - index + 1


def _find_closing_quote(text: str, quote: str) -> int:
    position = 0
    while position < len(text):
        char = text[position]
        if quote == '"' and char == "\\":
            position += 2
            continue
        if char == quote:
            return position
        position += 1
    return -1


def _find_inline_comment(text: str) -> int:
    """A '#' starts a comment in an unquoted value only when preceded by whitespace."""
    for position in range(1, len(text)):
        if text[position] == "#" and text[position - 1] in " \t":
            return position
    return -1


def _unescape(text: str) -> str:
    result: list[str] = []
    position = 0
    while position < len(text):
        char = text[position]
        if char == "\\" and position + 1 < len(text):
            nxt = text[position + 1]
            if nxt in _ESCAPES:
                result.append(_ESCAPES[nxt])
                position += 2
                continue
        result.append(char)
        position += 1
    return "".join(result)
