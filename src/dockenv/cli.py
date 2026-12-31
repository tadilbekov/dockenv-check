"""Command-line interface: `dockenv check` and `dockenv init`."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from dockenv import __version__
from dockenv.checks import CheckConfig, display_path, run_check
from dockenv.envfile import read_env_file
from dockenv.findings import DockenvError
from dockenv.report import Style, format_finding, render_json, render_text, should_use_color
from dockenv.template import render_example

EXIT_OK = 0
EXIT_FINDINGS = 1
EXIT_USAGE = 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dockenv",
        description="Audit .env, .env.example and Docker Compose files before deployment.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="COMMAND", required=True)

    check = commands.add_parser(
        "check",
        help="check env and Compose files for problems",
        description=(
            "Compare .env with .env.example, validate variables used in Compose files, "
            "and scan committed files for secrets. Exits with 1 when errors are found."
        ),
    )
    check.add_argument(
        "directory",
        nargs="?",
        default=Path("."),
        type=Path,
        metavar="DIR",
        help="project directory (default: current directory)",
    )
    check.add_argument(
        "--env", type=Path, metavar="PATH", help="path to the .env file (default: DIR/.env)"
    )
    check.add_argument(
        "--example",
        type=Path,
        metavar="PATH",
        help="path to the example env file (default: first of .env.example, "
        ".env.sample, .env.template, .env.dist in DIR)",
    )
    check.add_argument(
        "--compose",
        type=Path,
        action="append",
        metavar="PATH",
        help="Compose file to check; repeatable (default: auto-detect compose.yaml, "
        "docker-compose.yml and their override files in DIR)",
    )
    check.add_argument(
        "--format", choices=("text", "json"), default="text", help="output format (default: text)"
    )
    check.add_argument(
        "--no-secret-scan",
        action="store_true",
        help="skip scanning .env.example and Compose files for secrets "
        "(for teams running a dedicated secret scanner)",
    )
    check.add_argument(
        "--no-gitignore-check",
        action="store_true",
        help="skip the env-not-gitignored check (for projects that exclude "
        ".env via a global gitignore or rules outside the project directory)",
    )
    check.add_argument("--strict", action="store_true", help="treat warnings as errors")
    check.add_argument("--no-color", action="store_true", help="disable colored output")

    init = commands.add_parser(
        "init",
        help="generate .env.example from .env",
        description=(
            "Generate .env.example from .env. Comments and layout are kept; secrets, hostnames "
            "and other sensitive values are replaced with empty values or placeholders."
        ),
    )
    init.add_argument(
        "directory",
        nargs="?",
        default=Path("."),
        type=Path,
        metavar="DIR",
        help="project directory (default: current directory)",
    )
    init.add_argument(
        "--env", type=Path, metavar="PATH", help="source .env file (default: DIR/.env)"
    )
    init.add_argument(
        "-o",
        "--output",
        type=Path,
        metavar="PATH",
        help="where to write the result (default: DIR/.env.example)",
    )
    init.add_argument("--force", action="store_true", help="overwrite an existing output file")
    init.add_argument(
        "--check",
        action="store_true",
        help="check whether the output file matches the generated example without writing it",
    )
    init.add_argument(
        "--stdout", action="store_true", help="print the result instead of writing a file"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "check":
            return _check(args)
        return _init(args)
    except DockenvError as exc:
        print(f"dockenv: error: {exc}", file=sys.stderr)
        return EXIT_USAGE


def _check(args: argparse.Namespace) -> int:
    config = CheckConfig(
        directory=args.directory,
        env_path=args.env,
        example_path=args.example,
        compose_paths=args.compose,
        scan_secrets=not args.no_secret_scan,
        check_gitignore_file=not args.no_gitignore_check,
    )
    result = run_check(config)
    failed = result.errors > 0 or (args.strict and result.warnings > 0)
    exit_code = EXIT_FINDINGS if failed else EXIT_OK

    if args.format == "json":
        print(render_json(result, exit_code=exit_code))
    else:
        color = should_use_color(args.no_color, sys.stdout)
        print(render_text(result, strict=args.strict, color=color))
    return exit_code


def _init(args: argparse.Namespace) -> int:
    env_path: Path = args.env or args.directory / ".env"
    if not env_path.is_file():
        raise DockenvError(f"{display_path(env_path)}: file not found")

    env = read_env_file(env_path, display_path(env_path))
    if env.has_syntax_errors:
        style = Style(should_use_color(False, sys.stderr))
        for error in env.errors:
            if error.rule == "syntax-error":
                print(format_finding(error, style), file=sys.stderr)
        print(
            f"dockenv: error: fix the syntax errors in {env.source} before generating an example",
            file=sys.stderr,
        )
        return EXIT_FINDINGS

    content = render_example(env)
    output: Path = args.output or args.directory / ".env.example"
    if args.check:
        if not output.exists():
            print(f"{display_path(output)} is missing; run 'dockenv init' to create it")
            return EXIT_FINDINGS
        try:
            up_to_date = output.read_text(encoding="utf-8") == content
        except (OSError, UnicodeError):
            up_to_date = False
        if up_to_date:
            print(f"{display_path(output)} is up to date")
            return EXIT_OK
        print(f"{display_path(output)} is out of date; run 'dockenv init --force' to update it")
        return EXIT_FINDINGS

    if args.stdout:
        sys.stdout.write(content)
        return EXIT_OK

    if output.exists() and not args.force:
        raise DockenvError(f"{display_path(output)} already exists; use --force to overwrite it")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(content, encoding="utf-8", newline="\n")
    keys = len({entry.key for entry in env.entries})
    print(f"Wrote {display_path(output)} ({keys} keys) from {env.source}")
    return EXIT_OK
