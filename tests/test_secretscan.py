from __future__ import annotations

import pytest

from dockenv.findings import Severity
from dockenv.secretscan import (
    is_placeholder,
    is_sensitive_key,
    mask,
    scan_value,
    shannon_entropy,
)

from .fakes import (
    FAKE_AWS_KEY_ID,
    FAKE_GITHUB_TOKEN,
    FAKE_PRIVATE_KEY_HEADER,
    FAKE_STRIPE_KEY,
)


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        (FAKE_PRIVATE_KEY_HEADER + "\nMIIEowIBAAKCAQEAu1SU1LfVLPHCozMxH2Mo", "private key"),
        (FAKE_AWS_KEY_ID, "AWS access key ID"),
        (FAKE_GITHUB_TOKEN, "GitHub token"),
        (FAKE_STRIPE_KEY, "Stripe live secret key"),
        ("xox" + "b-1234567890-abcdefghij", "Slack token"),
        ("AI" + "za" + "SyD4k3Jx9mN2pQ7rT5vW8yZ1aB3cE6fH0iL", "Google API key"),
        ("sk-" + "ant-" + "api03-Zx8Qw2Lm9Rt4Yu7Io1Pa", "Anthropic API key"),
        ("sk-" + "proj-" + "Zx8Qw2Lm9Rt4Yu7Io1PaSd5F", "OpenAI API key"),
    ],
)
def test_known_token_formats_are_errors_regardless_of_key(value: str, reason: str) -> None:
    hit = scan_value("SOME_SETTING", value)
    assert hit is not None
    assert hit.severity is Severity.ERROR
    assert reason in hit.reason


def test_high_entropy_value_under_sensitive_key_is_error() -> None:
    hit = scan_value("JWT_SECRET", "9f8Kq2LmZ7xR4tVb1NcW6yHd")
    assert hit is not None
    assert hit.severity is Severity.ERROR


def test_low_entropy_value_under_sensitive_key_is_warning() -> None:
    hit = scan_value("POSTGRES_PASSWORD", "supersecret")
    assert hit is not None
    assert hit.severity is Severity.WARNING


def test_credentials_in_url_are_warning() -> None:
    hit = scan_value("DATABASE_URL", "postgres://app:s3cr3t-pw@db:5432/app")
    assert hit is not None
    assert hit.severity is Severity.WARNING
    assert "URL" in hit.reason


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("DATABASE_URL", "postgres://postgres:postgres@localhost:5432/app"),
        ("DATABASE_URL", "postgres://app:${DB_PASSWORD}@db/app"),
        ("DATABASE_URL", "postgres://app:<password>@db/app"),
        ("SECRET_KEY", ""),
        ("SECRET_KEY", "change-me"),
        ("SECRET_KEY", "changeme"),
        ("API_TOKEN", "<your-token>"),
        ("API_TOKEN", "your-api-token"),
        ("API_TOKEN", "xxxxxxxxxxxxxxxxxxxx"),
        ("API_KEY", "${API_KEY}"),
        ("API_KEY", "$API_KEY"),
        ("STRIPE_KEY", "sk_live_" + "x" * 24),
        ("PASSWORD_MIN_LENGTH", "8"),
        ("TOKEN_TTL", "3600"),
        ("AUTH_ENABLED", "true"),
        ("POSTGRES_PASSWORD_FILE", "/run/secrets/db_password"),
        ("GOOGLE_APPLICATION_CREDENTIALS", "/secrets/gcp.json"),
        ("IMAGE_DIGEST", "sha256:9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08"),
        ("REQUEST_ID", "3f2b8c1e-7d4a-4e9b-a6c5-0f1e2d3c4b5a"),
        (None, "nginx:1.27-alpine"),
    ],
)
def test_no_false_positives(key: str | None, value: str) -> None:
    assert scan_value(key, value) is None


@pytest.mark.parametrize(
    "key",
    [
        "DB_PASSWORD",
        "SMTP_PASS",
        "API_TOKEN",
        "JWT_SECRET",
        "CLIENT_SECRET",
        "SECRET_KEY",
        "AWS_SECRET_ACCESS_KEY",
        "STRIPE_API_KEY",
        "apiKey",
        "db.password",
    ],
)
def test_sensitive_keys(key: str) -> None:
    assert is_sensitive_key(key)


@pytest.mark.parametrize(
    "key",
    ["PASSWORD_FILE", "TOKEN_EXPIRY", "KEYBOARD_LAYOUT", "CACHE_KEY_PREFIX", "PUBLIC_URL", "KEY"],
)
def test_non_sensitive_keys(key: str) -> None:
    assert not is_sensitive_key(key)


@pytest.mark.parametrize("value", ["", "  ", "<db-host>", "changeme", "replace_me", "TODO", "${X}"])
def test_placeholders(value: str) -> None:
    assert is_placeholder(value)


def test_mask_never_reveals_short_values() -> None:
    assert mask("hunter2") == "***"
    assert mask(FAKE_STRIPE_KEY) == "sk_l..."
    assert FAKE_STRIPE_KEY not in mask(FAKE_STRIPE_KEY)


def test_shannon_entropy() -> None:
    assert shannon_entropy("") == 0.0
    assert shannon_entropy("aaaa") == 0.0
    assert shannon_entropy("abcd") == pytest.approx(2.0)


@pytest.mark.parametrize(
    ("token", "name"),
    [
        ("glpat-" + "a1B2" * 5, "GitLab token"),
        ("hf_" + "aB" * 17, "Hugging Face token"),
        ("npm_" + "a1B2" * 9, "npm token"),
    ],
)
def test_detects_gitlab_hugging_face_and_npm_tokens(token, name):
    hit = scan_value(None, token)

    assert hit is not None
    assert hit.reason == f"looks like a {name}"


@pytest.mark.parametrize(
    ("token", "name"),
    [
        ("pypi-" + "a1B2" * 8, "PyPI API token"),
        ("123456789" + ":" + "AA" + "aB3dE6gH9jK2mN5pQ8sT1vW4yZ7cF0hJk", "Telegram bot token"),
        (
            "https://discord.com/api/webhooks/" + "123456789012345678" + "/" + "a1B2" * 8,
            "Discord webhook URL",
        ),
        (
            "https://canary.discordapp.com/api/webhooks/" + "123456789012345678" + "/" + "a1B2" * 8,
            "Discord webhook URL",
        ),
    ],
)
def test_detects_pypi_telegram_and_discord_tokens(token, name):
    hit = scan_value(None, token)

    assert hit is not None
    assert hit.severity is Severity.ERROR
    assert hit.reason == f"looks like a {name}"


@pytest.mark.parametrize(
    "value",
    [
        "pypi-xxxx",
        "pypi-" + "a1B2" * 4,
        "123456789" + ":" + "short",
        "1234567" + ":" + "AA" + "aB3dE6gH9jK2mN5pQ8sT1vW4yZ7cF0hJk",
        "https://discord.com/api/webhooks/123/your-token",
        "https://discord.com/api/webhooks/" + "123456789012345678" + "/" + "a1B2" * 4,
    ],
)
def test_pypi_telegram_and_discord_placeholders_do_not_match(value):
    assert scan_value(None, value) is None
