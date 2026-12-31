"""Run every rule against a project directory and collect the findings."""

from __future__ import annotations

from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path

from dockenv.compose import ComposeFile, VarRef, discover_compose_files, load_compose_file
from dockenv.envfile import EnvFile, read_env_file
from dockenv.findings import DockenvError, Finding, Severity
from dockenv.secretscan import IGNORE_RE, mask, scan_value

# When the same variable is referenced several times, report the strongest usage.
_KIND_PRIORITY = {"plain": 2, "required": 2, "passthrough": 1}

EXAMPLE_FILENAMES = (".env.example", ".env.sample", ".env.template", ".env.dist")


@dataclass
class CheckConfig:
    directory: Path = Path(".")
    env_path: Path | None = None
    example_path: Path | None = None
    compose_paths: list[Path] | None = None
    scan_secrets: bool = True
    check_gitignore_file: bool = True


@dataclass
class CheckResult:
    findings: list[Finding] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    env: str | None = None
    example: str | None = None
    compose: list[str] = field(default_factory=list)

    @property
    def errors(self) -> int:
        return sum(1 for finding in self.findings if finding.severity is Severity.ERROR)

    @property
    def warnings(self) -> int:
        return sum(1 for finding in self.findings if finding.severity is Severity.WARNING)

    @property
    def checked_files(self) -> list[str]:
        files = [path for path in (self.env, self.example) if path is not None]
        return files + self.compose


def display_path(path: Path) -> str:
    """Show paths relative to the working directory when possible, always with '/'."""
    try:
        return path.resolve().relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def run_check(config: CheckConfig) -> CheckResult:
    directory = config.directory
    if not directory.is_dir():
        raise DockenvError(f"{display_path(directory)}: directory not found")

    env_path = _resolve(config.env_path, directory / ".env")
    example_path = _resolve_example(config.example_path, directory)
    if config.compose_paths:
        for path in config.compose_paths:
            if not path.is_file():
                raise DockenvError(f"{display_path(path)}: file not found")
        compose_paths = config.compose_paths
    else:
        compose_paths = discover_compose_files(directory)

    env = read_env_file(env_path, display_path(env_path)) if env_path.is_file() else None
    example = (
        read_env_file(example_path, display_path(example_path)) if example_path.is_file() else None
    )
    if env is None and example is None and not compose_paths:
        raise DockenvError(
            f"Nothing to check in {display_path(directory)}: "
            "no .env, .env.example or Compose file found"
        )

    result = CheckResult(
        env=env.source if env else None,
        example=example.source if example else None,
    )
    for env_file in (env, example):
        if env_file is not None:
            result.findings.extend(env_file.errors)

    if env is not None and example is not None:
        result.findings.extend(compare_env_files(env, example))
    elif env is not None:
        result.findings.append(
            Finding(
                "missing-example",
                Severity.WARNING,
                f"{env.source} exists but {display_path(example_path)} was not found; "
                "run 'dockenv init' to generate it",
                display_path(example_path),
            )
        )
    elif example is not None:
        result.notes.append(
            f"{display_path(env_path)} not found; skipped the .env vs .env.example comparison "
            f"and checked Compose variables against {example.source} only"
        )

    if example is not None and config.scan_secrets:
        result.findings.extend(scan_env_secrets(example))

    linted = {path.resolve() for path in (env_path, example_path) if path.is_file()}
    for path in compose_paths:
        compose = load_compose_file(path, display_path(path))
        result.compose.append(compose.source)
        result.findings.extend(compose.errors)
        if config.scan_secrets:
            result.findings.extend(scan_compose_secrets(compose))
        result.findings.extend(check_env_file_refs(compose, env_path, env is None, linted))
        result.findings.extend(check_compose_vars(compose, env, example))

    if config.check_gitignore_file:
        result.findings.extend(check_gitignore(directory / ".gitignore"))
    result.findings.sort(key=Finding.sort_key)
    return result


def check_gitignore(path: Path) -> list[Finding]:
    if not path.is_file():
        return []
    try:
        lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    except OSError as exc:
        raise DockenvError(f"{display_path(path)}: {exc}") from exc

    ignored = False
    for line in lines:
        pattern = line.rstrip()
        if not pattern or pattern.startswith("#"):
            continue
        # Only consider patterns matching the project-root file. Last match wins.
        glob = pattern.removeprefix("!").removeprefix("/").removeprefix("**/")
        if fnmatchcase(".env", glob):
            ignored = not pattern.startswith("!")
    if ignored:
        return []
    return [
        Finding(
            "env-not-gitignored",
            Severity.WARNING,
            "Add .env to .gitignore to avoid committing local secrets",
            display_path(path),
        )
    ]


def _resolve(explicit: Path | None, default: Path) -> Path:
    if explicit is None:
        return default
    if not explicit.is_file():
        raise DockenvError(f"{display_path(explicit)}: file not found")
    return explicit


def _resolve_example(explicit: Path | None, directory: Path) -> Path:
    if explicit is not None:
        return _resolve(explicit, directory / ".env.example")
    for name in EXAMPLE_FILENAMES:
        candidate = directory / name
        if candidate.is_file():
            return candidate
    return directory / ".env.example"


def compare_env_files(env: EnvFile, example: EnvFile) -> list[Finding]:
    findings: list[Finding] = []
    env_entries = env.as_dict()
    example_entries = example.as_dict()

    for key, documented in example_entries.items():
        actual = env_entries.get(key)
        if documented.optional:
            continue
        if actual is None:
            findings.append(
                Finding(
                    "missing-key",
                    Severity.ERROR,
                    f"'{key}' is defined in {example.source} (line {documented.line}) "
                    f"but missing from {env.source}",
                    env.source,
                    key=key,
                )
            )
        elif actual.value == "":
            findings.append(
                Finding(
                    "empty-value",
                    Severity.ERROR,
                    f"Required key '{key}' has an empty value "
                    f"(add '# optional' to its line in {example.source} if empty is allowed)",
                    env.source,
                    actual.line,
                    key,
                )
            )

    for key, entry in env_entries.items():
        if key not in example_entries:
            findings.append(
                Finding(
                    "extra-key",
                    Severity.WARNING,
                    f"'{key}' is not documented in {example.source}",
                    env.source,
                    entry.line,
                    key,
                )
            )
    return findings


def scan_env_secrets(env: EnvFile) -> list[Finding]:
    findings: list[Finding] = []
    for entry in env.entries:
        if entry.inline_comment and IGNORE_RE.search(entry.inline_comment):
            continue
        hit = scan_value(entry.key, entry.value)
        if hit is not None:
            findings.append(
                Finding(
                    "secret-detected",
                    hit.severity,
                    f"'{entry.key}' {hit.reason} ({mask(entry.value)})",
                    env.source,
                    entry.line,
                    entry.key,
                )
            )
    return findings


def scan_compose_secrets(compose: ComposeFile) -> list[Finding]:
    findings: list[Finding] = []
    for scalar in compose.values:
        source_line = compose.lines[scalar.line - 1] if scalar.line <= len(compose.lines) else ""
        if IGNORE_RE.search(source_line):
            continue
        hit = scan_value(scalar.key, scalar.value)
        if hit is None:
            continue
        subject = f"'{scalar.key}'" if scalar.key else "Value"
        findings.append(
            Finding(
                "secret-detected",
                hit.severity,
                f"{subject} {hit.reason} ({mask(scalar.value)})",
                compose.source,
                scalar.line,
                scalar.key,
            )
        )
    return findings


def check_env_file_refs(
    compose: ComposeFile, env_path: Path, env_missing: bool, linted: set[Path]
) -> list[Finding]:
    findings: list[Finding] = []
    for ref in compose.env_files:
        if "$" in ref.raw:
            continue
        if not ref.path.is_file():
            # In CI the project .env is usually absent on purpose; that case is already noted.
            is_project_env = ref.path.resolve() == env_path.resolve()
            if ref.required and not (env_missing and is_project_env):
                findings.append(
                    Finding(
                        "compose-env-file-missing",
                        Severity.WARNING,
                        f"env_file '{ref.raw}' does not exist",
                        compose.source,
                        ref.line,
                    )
                )
            continue
        resolved = ref.path.resolve()
        if resolved in linted:
            continue
        linted.add(resolved)
        findings.extend(read_env_file(ref.path, display_path(ref.path)).errors)
    return findings


def check_compose_vars(
    compose: ComposeFile, env: EnvFile | None, example: EnvFile | None
) -> list[Finding]:
    documented = set(example.as_dict()) if example else set()
    defined = set(env.as_dict()) if env else set()
    sources = [f.source for f in (env, example) if f is not None]
    where = " or ".join(sources) if sources else "any .env file (none were found)"

    strongest: dict[str, VarRef] = {}
    for ref in compose.refs:
        priority = _KIND_PRIORITY.get(ref.kind)
        if priority is None:
            continue  # `${VAR:-default}` and `${VAR:+alt}` never fail
        current = strongest.get(ref.name)
        if current is None or priority > _KIND_PRIORITY[current.kind]:
            strongest[ref.name] = ref

    findings: list[Finding] = []
    for name, ref in strongest.items():
        if name in documented:
            continue
        if name in defined:
            target = example.source if example else ".env.example"
            findings.append(
                Finding(
                    "compose-undocumented-var",
                    Severity.WARNING,
                    f"'{name}' is only defined in {env.source if env else '.env'}; "
                    f"document it in {target}",
                    compose.source,
                    ref.line,
                    name,
                )
            )
        elif ref.kind == "passthrough":
            findings.append(
                Finding(
                    "compose-undefined-var",
                    Severity.WARNING,
                    f"'{name}' is passed through from the environment but not defined in {where}",
                    compose.source,
                    ref.line,
                    name,
                )
            )
        else:
            findings.append(
                Finding(
                    "compose-undefined-var",
                    Severity.ERROR,
                    f"'${{{name}}}' is used without a default but not defined in {where}",
                    compose.source,
                    ref.line,
                    name,
                )
            )
    return findings
