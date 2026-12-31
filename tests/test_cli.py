from __future__ import annotations

import json
import subprocess
import sys

import pytest

from dockenv import __version__
from dockenv.cli import main

from .conftest import Project
from .fakes import FAKE_STRIPE_KEY

COMPOSE = """
services:
  web:
    image: app:${TAG:-latest}
    environment:
      DATABASE_URL: ${DATABASE_URL}
"""


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    code = main(list(argv))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_clean_project_exits_zero(project: Project, capsys: pytest.CaptureFixture[str]) -> None:
    project.write(".env.example", "DATABASE_URL=\n")
    project.write(".env", "DATABASE_URL=postgres://db/app\n")
    project.write("compose.yaml", COMPOSE)
    code, out, _ = run(capsys, "check")
    assert code == 0
    assert out.splitlines() == ["Checked .env, .env.example, compose.yaml", "No problems found."]


def test_errors_exit_one(project: Project, capsys: pytest.CaptureFixture[str]) -> None:
    project.write(".env.example", "DATABASE_URL=\nSECRET_KEY=\n")
    project.write(".env", "DATABASE_URL=x\n")
    code, out, _ = run(capsys, "check", "--no-color")
    assert code == 1
    assert ".env: error [missing-key] 'SECRET_KEY'" in out
    assert out.rstrip().endswith("Found 1 error and 0 warnings.")


def test_warnings_pass_unless_strict(project: Project, capsys: pytest.CaptureFixture[str]) -> None:
    project.write(".env.example", "A=\n")
    project.write(".env", "A=1\nB=2\n")
    assert run(capsys, "check")[0] == 0
    assert run(capsys, "check", "--strict")[0] == 1


def test_json_format(project: Project, capsys: pytest.CaptureFixture[str]) -> None:
    project.write(".env.example", f"DATABASE_URL=\nSTRIPE_KEY={FAKE_STRIPE_KEY}\n")
    project.write("compose.yaml", COMPOSE)
    code, out, _ = run(capsys, "check", "--format", "json")
    assert code == 1
    payload = json.loads(out)
    assert payload["summary"]["exit_code"] == 1
    assert payload["files"]["env"] is None
    assert [f["rule"] for f in payload["findings"]] == ["secret-detected"]
    assert FAKE_STRIPE_KEY not in out
    assert payload["notes"]


def test_ci_mode_prints_note(project: Project, capsys: pytest.CaptureFixture[str]) -> None:
    project.write(".env.example", "DATABASE_URL=\n")
    project.write("compose.yaml", COMPOSE)
    code, out, _ = run(capsys, "check")
    assert code == 0
    assert "note: .env not found" in out


def test_no_ansi_codes_when_not_a_tty(project: Project, capsys: pytest.CaptureFixture[str]) -> None:
    project.write(".env.example", "A=\n")
    project.write(".env", "\n")
    _, out, _ = run(capsys, "check")
    assert "\033[" not in out


@pytest.mark.parametrize(
    "argv",
    [
        ["check"],
        ["check", "--env", "missing.env"],
        ["check", "no-such-dir"],
        ["init"],
    ],
)
def test_usage_errors_exit_two(
    project: Project, capsys: pytest.CaptureFixture[str], argv: list[str]
) -> None:
    code, out, err = run(capsys, *argv)
    assert code == 2
    assert out == ""
    assert err.startswith("dockenv: error: ")


def test_argparse_errors_exit_two(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["check", "--format", "xml"])
    assert exc.value.code == 2
    with pytest.raises(SystemExit) as exc:
        main([])
    assert exc.value.code == 2


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == f"dockenv {__version__}"


def test_init_writes_example(project: Project, capsys: pytest.CaptureFixture[str]) -> None:
    project.write(".env", "# Settings\nDEBUG=true\nDB_PASSWORD=hunter2\n")
    code, out, _ = run(capsys, "init")
    assert code == 0
    assert out.strip() == "Wrote .env.example (2 keys) from .env"
    written = (project.root / ".env.example").read_bytes()
    assert written == b"# Settings\nDEBUG=true\nDB_PASSWORD=\n"
    # The generated file must pass `check` against the source .env.
    assert run(capsys, "check")[0] == 0


def test_init_refuses_to_overwrite(project: Project, capsys: pytest.CaptureFixture[str]) -> None:
    project.write(".env", "A=1\n")
    project.write(".env.example", "KEEP=me\n")
    code, _, err = run(capsys, "init")
    assert code == 2
    assert "already exists; use --force" in err
    assert (project.root / ".env.example").read_text() == "KEEP=me\n"
    assert run(capsys, "init", "--force")[0] == 0
    assert (project.root / ".env.example").read_text() == "A=1\n"


def test_init_stdout_and_output(project: Project, capsys: pytest.CaptureFixture[str]) -> None:
    project.write("prod.env", "TOKEN=abc\nWORKERS=4\n")
    code, out, _ = run(capsys, "init", "--env", "prod.env", "--stdout")
    assert (code, out) == (0, "TOKEN=\nWORKERS=4\n")
    assert not (project.root / ".env.example").exists()
    assert run(capsys, "init", "--env", "prod.env", "-o", "out/prod.env.example")[0] == 0
    assert (project.root / "out" / "prod.env.example").is_file()


def test_init_check_accepts_up_to_date_example(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    project.write(".env", "DEBUG=true\n")
    project.write(".env.example", "DEBUG=true\n")

    code, out, err = run(capsys, "init", "--check")

    assert code == 0
    assert out.strip() == ".env.example is up to date"
    assert err == ""
    assert (project.root / ".env.example").read_text() == "DEBUG=true\n"


def test_init_check_reports_out_of_date_output(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    project.write(".env", "DEBUG=true\n")
    project.write("out/example.env", "DEBUG=false\n")

    code, out, err = run(capsys, "init", "--check", "-o", "out/example.env")

    assert code == 1
    assert out.strip() == "out/example.env is out of date; run 'dockenv init --force' to update it"
    assert err == ""
    assert (project.root / "out" / "example.env").read_text() == "DEBUG=false\n"


def test_init_check_reports_missing_output_without_creating_it(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    project.write(".env", "DEBUG=true\n")

    code, out, err = run(capsys, "init", "--check")

    assert code == 1
    assert out.strip() == ".env.example is missing; run 'dockenv init' to create it"
    assert err == ""
    assert not (project.root / ".env.example").exists()


def test_init_refuses_on_syntax_errors(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    project.write(".env", "A=1\nnot valid\n")
    code, out, err = run(capsys, "init")
    assert code == 1
    assert out == ""
    assert ".env:2: error [syntax-error]" in err
    assert not (project.root / ".env.example").exists()


def test_python_dash_m_entry_point() -> None:
    completed = subprocess.run(
        [sys.executable, "-m", "dockenv", "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0
    assert completed.stdout.strip() == f"dockenv {__version__}"


def test_no_secret_scan_flag(project: Project, capsys: pytest.CaptureFixture[str]) -> None:
    project.write(".env.example", f"STRIPE_KEY={FAKE_STRIPE_KEY}\n")
    project.write(".env", "STRIPE_KEY=local-dev-value\n")
    project.write(".gitignore", ".env\n")
    assert run(capsys, "check", "--no-color")[0] == 1
    code, out, _ = run(capsys, "check", "--no-color", "--no-secret-scan")
    assert code == 0
    assert "secret-detected" not in out


def test_no_gitignore_check_flag(project: Project, capsys: pytest.CaptureFixture[str]) -> None:
    project.write(".env.example", "DEBUG=false\n")
    project.write(".gitignore", "node_modules/\n")
    code, out, _ = run(capsys, "check", "--no-color", "--strict")
    assert code == 1
    assert "env-not-gitignored" in out
    code, out, _ = run(capsys, "check", "--no-color", "--strict", "--no-gitignore-check")
    assert code == 0
    assert "env-not-gitignored" not in out
