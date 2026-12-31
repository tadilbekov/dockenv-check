from __future__ import annotations

from pathlib import Path

import pytest

from dockenv.checks import CheckConfig, CheckResult, run_check
from dockenv.findings import DockenvError, Severity

from .conftest import Project
from .fakes import FAKE_GITHUB_TOKEN, FAKE_STRIPE_KEY


def check(**kwargs: object) -> CheckResult:
    return run_check(CheckConfig(**kwargs))  # type: ignore[arg-type]


def rules(result: CheckResult) -> list[tuple[str, str | None, int | None, str | None]]:
    return [(f.rule, f.path, f.line, f.key) for f in result.findings]


@pytest.mark.parametrize(
    "contents, warn",
    [
        (None, False),
        ("", True),
        ("# .env\n.env.example\n", True),
        (".env\n", False),
        ("/.env\n", False),
        ("*.env\n", False),
        (".env*\n!.env.example\n", False),
        (".env.*\n!.env.example\n", True),
        ("**/.env\n", False),
        ("*.env\n!.env\n", True),
    ],
)
def test_gitignore(project: Project, contents: str | None, warn: bool) -> None:
    project.write(".env.example", "DEBUG=false\n")
    if contents is not None:
        project.write(".gitignore", contents)
    result = check()
    assert rules(result) == ([("env-not-gitignored", ".gitignore", None, None)] if warn else [])
    assert result.warnings == int(warn)


def test_clean_project_has_no_findings(project: Project) -> None:
    project.write(".env.example", "DATABASE_URL=\nDEBUG=false\n")
    project.write(".env", "DATABASE_URL=postgres://app@db/app\nDEBUG=true\n")
    project.write(
        "compose.yaml",
        """
        services:
          web:
            image: app:${TAG:-latest}
            environment:
              DATABASE_URL: ${DATABASE_URL}
        """,
    )
    result = check()
    assert result.findings == []
    assert result.checked_files == [".env", ".env.example", "compose.yaml"]


def test_missing_empty_and_extra_keys(project: Project) -> None:
    project.write(".env.example", "A=\nB=\nC=\n")
    project.write(".env", "A=1\nB=\nEXTRA=1\n")
    assert rules(check()) == [
        ("missing-key", ".env", None, "C"),
        ("empty-value", ".env", 2, "B"),
        ("extra-key", ".env", 3, "EXTRA"),
    ]


def test_optional_keys_may_be_missing_or_empty(project: Project) -> None:
    project.write(".env.example", "SENTRY_DSN= # optional\nREDIS_URL=  # OPTIONAL\n")
    project.write(".env", "SENTRY_DSN=\n")
    assert check().findings == []


def test_syntax_and_duplicate_errors_from_both_files(project: Project) -> None:
    project.write(".env.example", "A=\nA=\n")
    project.write(".env", "A=1\nbroken line\n")
    assert rules(check()) == [
        ("syntax-error", ".env", 2, None),
        ("duplicate-key", ".env.example", 2, "A"),
    ]


def test_missing_example_is_a_warning(project: Project) -> None:
    project.write(".env", "A=1\n")
    result = check()
    assert rules(result) == [("missing-example", ".env.example", None, None)]
    assert result.findings[0].severity is Severity.WARNING


@pytest.mark.parametrize("name", [".env.example", ".env.sample", ".env.template", ".env.dist"])
def test_example_filename_autodetection(project: Project, name: str) -> None:
    project.write(name, "A=\nB=\n")
    project.write(".env", "A=1\n")
    result = check()
    assert result.example == name
    assert rules(result) == [("missing-key", ".env", None, "B")]


def test_example_filename_precedence(project: Project) -> None:
    project.write(".env.dist", "DIST_ONLY=\n")
    project.write(".env.template", "TEMPLATE_ONLY=\n")
    assert check().example == ".env.template"

    project.write(".env.sample", "SAMPLE_ONLY=\n")
    assert check().example == ".env.sample"

    project.write(".env.example", "EXAMPLE_ONLY=\n")
    assert check().example == ".env.example"


def test_explicit_example_overrides_autodetection(project: Project) -> None:
    project.write(".env.example", "A=\n")
    project.write(".env.sample", "A=\n")
    project.write("custom.example", "B=\n")
    project.write(".env", "B=1\n")
    result = check(example_path=Path("custom.example"))
    assert result.example == "custom.example"
    assert result.findings == []


def test_ci_mode_without_env_file(project: Project) -> None:
    project.write(".env.example", "DATABASE_URL=\n")
    project.write(
        "compose.yaml",
        """
        services:
          web:
            env_file: .env
            environment:
              DATABASE_URL: ${DATABASE_URL}
              API_KEY: ${API_KEY}
        """,
    )
    result = check()
    assert rules(result) == [("compose-undefined-var", "compose.yaml", 6, "API_KEY")]
    assert "not defined in .env.example" in result.findings[0].message
    assert len(result.notes) == 1
    assert ".env not found" in result.notes[0]


def test_compose_variable_rules(project: Project) -> None:
    project.write(".env.example", "DOCUMENTED=\n")
    project.write(".env", "DOCUMENTED=1\nLOCAL_ONLY=1\n")
    project.write(
        "compose.yaml",
        """
        services:
          web:
            image: "app:${TAG:-latest}"
            command: echo ${DOCUMENTED} ${LOCAL_ONLY} ${MISSING} ${MISSING}
            healthcheck:
              test: ["CMD", "curl", "${HEALTH_URL:?set HEALTH_URL}"]
            labels:
              alt: ${MAYBE:+set}
            environment:
              - SHELL_VAR
        """,
    )
    result = check()
    by_key = {f.key: f for f in result.findings if f.path == "compose.yaml"}
    assert set(by_key) == {"LOCAL_ONLY", "MISSING", "HEALTH_URL", "SHELL_VAR"}
    assert by_key["LOCAL_ONLY"].rule == "compose-undocumented-var"
    assert by_key["LOCAL_ONLY"].severity is Severity.WARNING
    assert by_key["MISSING"].severity is Severity.ERROR
    assert by_key["MISSING"].line == 4
    assert by_key["HEALTH_URL"].severity is Severity.ERROR
    assert by_key["SHELL_VAR"].severity is Severity.WARNING
    # LOCAL_ONLY is also an undocumented extra key in .env
    assert ("extra-key", ".env", 2, "LOCAL_ONLY") in rules(result)


def test_variable_used_as_plain_and_passthrough_reports_strongest(project: Project) -> None:
    project.write(".env.example", "\n")
    project.write(
        "compose.yaml",
        """
        services:
          a:
            environment:
              - TOKEN_NAME
          b:
            image: ${TOKEN_NAME}
        """,
    )
    (finding,) = check().findings
    assert (finding.severity, finding.line) == (Severity.ERROR, 6)


def test_env_file_references(project: Project) -> None:
    project.write(".env.example", "\n")
    project.write("api.env", "A=1\nA=2\n")
    project.write(
        "compose.yaml",
        """
        services:
          api:
            env_file:
              - api.env
              - missing.env
              - path: optional.env
                required: false
              - ${ENV_DIR:-.}/dynamic.env
        """,
    )
    assert rules(check()) == [
        ("duplicate-key", "api.env", 2, "A"),
        ("compose-env-file-missing", "compose.yaml", 5, None),
    ]


def test_env_file_pointing_to_checked_file_is_not_linted_twice(project: Project) -> None:
    project.write(".env.example", "A=\n")
    project.write(".env", "A=1\nA=2\n")
    project.write("compose.yaml", "services:\n  web:\n    env_file: .env\n")
    assert rules(check()) == [("duplicate-key", ".env", 2, "A")]


def test_secrets_in_example_and_compose(project: Project) -> None:
    project.write(
        ".env.example",
        f"""
        STRIPE_KEY={FAKE_STRIPE_KEY}
        DB_PASSWORD=hunter2
        IGNORED_TOKEN={FAKE_GITHUB_TOKEN} # dockenv: ignore
        SECRET_KEY=
        """,
    )
    project.write(
        "compose.yaml",
        f"""
        services:
          db:
            environment:
              POSTGRES_PASSWORD: supersecret
              GH: {FAKE_GITHUB_TOKEN}
              OTHER: {FAKE_GITHUB_TOKEN}  # dockenv: ignore
        """,
    )
    result = check()
    secrets = [(f.path, f.line, f.severity) for f in result.findings if f.rule == "secret-detected"]
    assert secrets == [
        (".env.example", 1, Severity.ERROR),
        (".env.example", 2, Severity.WARNING),
        ("compose.yaml", 4, Severity.WARNING),
        ("compose.yaml", 5, Severity.ERROR),
    ]
    for finding in result.findings:
        assert FAKE_STRIPE_KEY not in finding.message
        assert FAKE_GITHUB_TOKEN not in finding.message


def test_real_env_is_not_scanned_for_secrets(project: Project) -> None:
    project.write(".env.example", "STRIPE_KEY=\n")
    project.write(".env", f"STRIPE_KEY={FAKE_STRIPE_KEY}\n")
    assert check().findings == []


def test_compose_errors_are_reported(project: Project) -> None:
    project.write(".env.example", "\n")
    project.write("compose.yaml", "services:\n  web:\n    image: ${\n")
    assert rules(check()) == [("compose-invalid-interpolation", "compose.yaml", 3, None)]


def test_override_file_is_checked(project: Project) -> None:
    project.write(".env.example", "\n")
    project.write("compose.yaml", "services:\n  web:\n    image: app\n")
    project.write("compose.override.yaml", "services:\n  web:\n    command: ${DEV_CMD}\n")
    result = check()
    assert result.compose == ["compose.yaml", "compose.override.yaml"]
    assert rules(result) == [("compose-undefined-var", "compose.override.yaml", 3, "DEV_CMD")]


def test_explicit_paths(project: Project) -> None:
    project.write("config/prod.env", "A=1\n")
    project.write("config/prod.env.example", "A=\nB=\n")
    project.write("deploy/stack.yml", "services:\n  web:\n    image: ${A}\n")
    result = check(
        env_path=Path("config/prod.env"),
        example_path=Path("config/prod.env.example"),
        compose_paths=[Path("deploy/stack.yml")],
    )
    assert rules(result) == [("missing-key", "config/prod.env", None, "B")]
    assert result.checked_files == [
        "config/prod.env",
        "config/prod.env.example",
        "deploy/stack.yml",
    ]


def test_directory_argument(project: Project) -> None:
    project.write("services/api/.env.example", "A=\n")
    project.write("services/api/.env", "\n")
    assert rules(check(directory=Path("services/api"))) == [
        ("missing-key", "services/api/.env", None, "A")
    ]


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({}, "Nothing to check"),
        ({"env_path": Path("nope.env")}, "nope.env: file not found"),
        ({"example_path": Path("nope.example")}, "nope.example: file not found"),
        ({"compose_paths": [Path("nope.yml")]}, "nope.yml: file not found"),
        ({"directory": Path("missing-dir")}, "missing-dir: directory not found"),
    ],
)
def test_fatal_errors(project: Project, kwargs: dict[str, object], message: str) -> None:
    with pytest.raises(DockenvError, match=message):
        check(**kwargs)


def test_no_secret_scan_skips_example_and_compose_secrets(project: Project) -> None:
    project.write(".env.example", f"STRIPE_KEY={FAKE_STRIPE_KEY}\n")
    project.write(
        "compose.yaml",
        f"services:\n  db:\n    environment:\n      GH: {FAKE_GITHUB_TOKEN}\n",
    )
    scanned = check()
    assert [f.rule for f in scanned.findings].count("secret-detected") == 2
    skipped = check(scan_secrets=False)
    assert [f for f in skipped.findings if f.rule == "secret-detected"] == []


def test_no_gitignore_check_skips_only_that_warning(project: Project) -> None:
    project.write(".env.example", "DEBUG=false\n")
    project.write(".gitignore", "node_modules/\n")
    assert [f.rule for f in check().findings] == ["env-not-gitignored"]
    assert check(check_gitignore_file=False).findings == []
