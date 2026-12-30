"""Lightweight secret detection for files that are meant to be committed."""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

from dockenv.findings import Severity

IGNORE_RE = re.compile(r"#\s*dockenv:\s*ignore\b", re.IGNORECASE)

# High-confidence token formats. Order matters: more specific patterns come first.
TOKEN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private key", re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----")),
    ("AWS access key ID", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("GitHub token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,})")),
    ("Slack token", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}")),
    ("Stripe live secret key", re.compile(r"\b(?:sk|rk)_live_[A-Za-z0-9]{16,}")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}")),
    ("Anthropic API key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}")),
    ("OpenAI API key", re.compile(r"\bsk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_\-]{20,}")),
    ("SendGrid API key", re.compile(r"\bSG\.[A-Za-z0-9_\-]{22}\.[A-Za-z0-9_\-]{43}")),
    ("GitLab token", re.compile(r"\bglpat-[A-Za-z0-9_\-]{20,}")),
    ("Hugging Face token", re.compile(r"\bhf_[A-Za-z0-9]{34,}")),
    ("npm token", re.compile(r"\bnpm_[A-Za-z0-9]{36,}")),
    ("PyPI API token", re.compile(r"\bpypi-[A-Za-z0-9_\-]{32,}")),
    ("Telegram bot token", re.compile(r"\b\d{8,10}:[A-Za-z0-9_\-]{35}\b")),
    (
        "Discord webhook URL",
        re.compile(
            r"https://(?:ptb\.|canary\.)?discord(?:app)?\.com/api/webhooks/\d+/[A-Za-z0-9_\-]{30,}",
        ),
    ),
)

URL_CREDENTIALS_RE = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]*://([^:/@\s]+):([^@/\s]+)@")

SENSITIVE_LAST_TOKENS = frozenset(
    {
        "PASSWORD",
        "PASSWD",
        "PASS",
        "PWD",
        "PASSPHRASE",
        "SECRET",
        "TOKEN",
        "APIKEY",
        "CREDENTIAL",
        "CREDENTIALS",
    }
)
KEY_QUALIFIERS = frozenset(
    {"API", "SECRET", "PRIVATE", "ACCESS", "ENCRYPTION", "SIGNING", "MASTER", "CLIENT"}
)

PLACEHOLDER_WORDS = frozenset(
    {
        "changeme",
        "changethis",
        "example",
        "dummy",
        "placeholder",
        "todo",
        "tbd",
        "secret",
        "password",
        "passwd",
        "token",
        "none",
        "null",
        "test",
        "sample",
        "fake",
        "redacted",
    }
)
PLACEHOLDER_RE = re.compile(
    r"change[-_ ]?me|replace[-_ ]?me|placeholder|example|dummy|^(?:your|my)[-_ ]|"
    r"[-_](?:your|my)[-_]|x{4,}|\*{3,}|\.\.\.",
    re.IGNORECASE,
)
REFERENCE_RE = re.compile(r"\$\{|^\$[A-Za-z_][A-Za-z0-9_]*$")
BOOL_RE = re.compile(r"true|false|yes|no|on|off", re.IGNORECASE)
NUMBER_RE = re.compile(r"-?\d+(?:\.\d+)?")

MIN_ENTROPY_LENGTH = 16
ENTROPY_THRESHOLD = 3.5


@dataclass(frozen=True)
class SecretHit:
    severity: Severity
    reason: str


def scan_value(key: str | None, value: str) -> SecretHit | None:
    """Return a hit if `value` (optionally stored under `key`) looks like a real secret."""
    text = value.strip()
    if is_placeholder(text):
        return None

    for name, pattern in TOKEN_PATTERNS:
        if pattern.search(text):
            return SecretHit(Severity.ERROR, f"looks like a {name}")

    match = URL_CREDENTIALS_RE.search(text)
    if match:
        user, password = match.groups()
        if password != user and not is_placeholder(password):
            return SecretHit(Severity.WARNING, "contains a password embedded in a URL")

    if key is not None and is_sensitive_key(key) and not is_trivial_value(text):
        if len(text) >= MIN_ENTROPY_LENGTH and shannon_entropy(text) >= ENTROPY_THRESHOLD:
            return SecretHit(
                Severity.ERROR, "has a high-entropy value that looks like a real secret"
            )
        return SecretHit(
            Severity.WARNING, "has a hardcoded value; use an empty value or a placeholder"
        )
    return None


def is_sensitive_key(key: str) -> bool:
    """Match names such as DB_PASSWORD, API_TOKEN, SECRET_KEY or apiKey, but not PASSWORD_FILE."""
    normalized = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", key).upper()
    tokens = [token for token in re.split(r"[_.\-]+", normalized) if token]
    if not tokens:
        return False
    if tokens[-1] in SENSITIVE_LAST_TOKENS:
        return True
    return len(tokens) >= 2 and tokens[-1] == "KEY" and tokens[-2] in KEY_QUALIFIERS


def is_placeholder(value: str) -> bool:
    text = value.strip()
    if not text:
        return True
    if REFERENCE_RE.search(text):
        return True
    if text.startswith("<") and text.endswith(">"):
        return True
    if text.lower() in PLACEHOLDER_WORDS:
        return True
    return bool(PLACEHOLDER_RE.search(text))


def is_trivial_value(value: str) -> bool:
    """Booleans, numbers and file paths are never secrets on their own."""
    if BOOL_RE.fullmatch(value) or NUMBER_RE.fullmatch(value):
        return True
    return value.startswith(("/", "./", "../", "~/"))


def shannon_entropy(value: str) -> float:
    if not value:
        return 0.0
    length = len(value)
    return -sum(count / length * math.log2(count / length) for count in Counter(value).values())


def mask(value: str) -> str:
    """Show at most a short prefix so CI logs never contain the full secret."""
    text = value.strip()
    if len(text) >= MIN_ENTROPY_LENGTH:
        return text[:4] + "..."
    return "***"
