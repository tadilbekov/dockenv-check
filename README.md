# dockenv

[![CI](https://github.com/tadilbekov/dockenv-check/actions/workflows/ci.yml/badge.svg)](https://github.com/tadilbekov/dockenv-check/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/dockenv-check)](https://pypi.org/project/dockenv-check/)
[![Python](https://img.shields.io/badge/python-3.10%20%7C%203.11%20%7C%203.12-blue)](https://github.com/tadilbekov/dockenv-check/blob/main/pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

Catch missing variables, `.env` drift, duplicate keys and committed secrets in `.env`, `.env.example` and Docker Compose files before you deploy.

![dockenv check terminal demo](https://raw.githubusercontent.com/tadilbekov/dockenv-check/main/docs/demo.svg)

> **Package name vs. command:** the PyPI package is **`dockenv-check`**, the command it installs is **`dockenv`**.
>
> ```bash
> pip install dockenv-check
> dockenv check
> ```

## Why this exists

- A teammate adds `REDIS_URL` to their `.env` and `compose.yaml` but forgets `.env.example`. The next deploy fails with an empty variable.
- Docker Compose silently substitutes an empty string for an unset `${VAR}`, so the container starts and only breaks later at runtime.
- A real API key gets pasted into `.env.example` or `compose.yaml` "just for testing" and ends up in git history.

`dockenv` checks all of this in well under a second, with exact file paths and line numbers, and exits with `1` so CI can stop the deploy.

## Install

```bash
pip install dockenv-check
```

Requires Python 3.10+. The only runtime dependency is PyYAML.

From source:

```bash
git clone https://github.com/tadilbekov/dockenv-check.git
cd dockenv-check
pip install -e ".[dev]"
```

## Usage

### `dockenv check`

Run it in the project directory. It picks up `.env`, the example file (the first existing of `.env.example`, `.env.sample`, `.env.template`, `.env.dist`) and the Compose file (`compose.yaml`, `compose.yml`, `docker-compose.yaml` or `docker-compose.yml`, plus a matching `*.override.*` file) automatically.

```console
$ dockenv check
.env: error [missing-key] 'STRIPE_SECRET_KEY' is defined in .env.example (line 11) but missing from .env
.env:9: error [duplicate-key] Duplicate key 'DEBUG' (first defined on line 3)
.env:11: warning [extra-key] 'CELERY_CONCURRENCY' is not documented in .env.example
.env.example:11: error [secret-detected] 'STRIPE_SECRET_KEY' looks like a Stripe live secret key (sk_l...)
compose.yaml:10: error [compose-undefined-var] '${IMAGE_TAG}' is used without a default but not defined in .env or .env.example
compose.yaml:11: warning [compose-undocumented-var] 'CELERY_CONCURRENCY' is only defined in .env; document it in .env.example
compose.yaml:15: warning [secret-detected] 'POSTGRES_PASSWORD' has a hardcoded value; use an empty value or a placeholder (***)

Checked .env, .env.example, compose.yaml
Found 4 errors and 3 warnings.
```

Options:

```text
dockenv check [DIR] [--env PATH] [--example PATH] [--compose PATH]...
                    [--format {text,json}] [--no-secret-scan] [--no-gitignore-check]
                    [--strict] [--no-color]
```

| Option | Description |
| --- | --- |
| `DIR` | Project directory (default: current directory) |
| `--env PATH` | Path to the `.env` file (default: `DIR/.env`) |
| `--example PATH` | Path to the example env file (default: first of `.env.example`, `.env.sample`, `.env.template`, `.env.dist` in `DIR`) |
| `--compose PATH` | Compose file to check. Repeat it for several files. Disables auto-detection |
| `--format json` | Machine-readable output |
| `--no-secret-scan` | Skip scanning `.env.example` and Compose files for secrets (for teams running a dedicated secret scanner); all other checks still run |
| `--no-gitignore-check` | Skip the `env-not-gitignored` check (for projects that exclude `.env` via a global gitignore or rules outside the project directory); all other checks still run |
| `--strict` | Treat warnings as errors |
| `--no-color` | Disable colors. Colors are also off when `NO_COLOR` is set or output is not a terminal |

### In CI, without a `.env`

`.env` is usually git-ignored, so CI does not have one. That is fine: `dockenv` skips the `.env` vs `.env.example` comparison and validates Compose variables against `.env.example` alone.

```console
$ dockenv check
.env.example:11: error [secret-detected] 'STRIPE_SECRET_KEY' looks like a Stripe live secret key (sk_l...)
compose.yaml:10: error [compose-undefined-var] '${IMAGE_TAG}' is used without a default but not defined in .env.example
compose.yaml:11: error [compose-undefined-var] '${CELERY_CONCURRENCY}' is used without a default but not defined in .env.example
compose.yaml:15: warning [secret-detected] 'POSTGRES_PASSWORD' has a hardcoded value; use an empty value or a placeholder (***)

note: .env not found; skipped the .env vs .env.example comparison and checked Compose variables against .env.example only
Checked .env.example, compose.yaml
Found 3 errors and 1 warning.
```

### JSON output

```console
$ dockenv check --format json
{
  "schema_version": 1,
  "files": {
    "env": null,
    "example": ".env.example",
    "compose": [
      "compose.yaml"
    ]
  },
  "summary": {
    "errors": 3,
    "warnings": 1,
    "exit_code": 1
  },
  "notes": [
    ".env not found; skipped the .env vs .env.example comparison and checked Compose variables against .env.example only"
  ],
  "findings": [
    {
      "rule": "compose-undefined-var",
      "severity": "error",
      "path": "compose.yaml",
      "line": 10,
      "key": "IMAGE_TAG",
      "message": "'${IMAGE_TAG}' is used without a default but not defined in .env.example"
    }
  ]
}
```

The output above is shortened to one finding. Real output lists every finding.

### `dockenv init`

Generates `.env.example` from your `.env`. Comments, blank lines and key order are kept. Values that could be sensitive are cleared.

```console
$ cat .env
# Django
DJANGO_SECRET_KEY="x7#kq9!vT2mZ8rLp4wN6yB1cH3dF5gJ0"
DEBUG=true
ALLOWED_HOSTS=localhost,api.myapp.dev

# Database
DATABASE_URL=postgres://app:devpass@localhost:5432/app
REDIS_URL=redis://localhost:6379/0

$ dockenv init
Wrote .env.example (5 keys) from .env

$ cat .env.example
# Django
DJANGO_SECRET_KEY=
DEBUG=true
ALLOWED_HOSTS=

# Database
DATABASE_URL=postgres://<user>:<password>@<host>:5432/<path>
REDIS_URL=redis://<host>:6379/<path>
```

How each value is handled:

- Values of keys that look sensitive (`*_PASSWORD`, `*_SECRET`, `*_TOKEN`, `*_API_KEY`, ...) and values that look like secrets are cleared.
- Booleans, numbers and short single words (`true`, `8000`, `info`) are kept.
- URLs keep their shape (scheme, port), but credentials, host and path become placeholders.
- Everything else (hostnames, free text) is cleared.
- Commented-out assignments like `# API_KEY=...` are cleaned up the same way.

`init` will not overwrite an existing file unless you pass `--force`. Use `--check` to compare the generated result with `.env.example` without writing anything. It exits 0 when the output is up to date and 1 when it is missing or differs. Use `--stdout` to print the result, or `-o PATH` to write or check another file. If `.env` has syntax errors, `init` stops and lists them instead of writing a file.

## What it checks

| Rule | Severity | Meaning |
| --- | --- | --- |
| `syntax-error` | error | A line in an env file cannot be parsed |
| `duplicate-key` | error | A key is defined more than once in the same file |
| `trailing-whitespace` | warning | An unquoted value has trailing spaces or tabs |
| `missing-key` | error | Key is in `.env.example` but not in `.env` |
| `empty-value` | error | Required key is empty in `.env` |
| `env-not-gitignored` | warning | An existing project `.gitignore` lacks a matching rule for `.env`. Checks simple patterns and negations in order, not Git's index or global excludes. |
| `extra-key` | warning | Key is in `.env` but not documented in `.env.example` |
| `missing-example` | warning | `.env` exists but `.env.example` does not |
| `compose-undefined-var` | error | `${VAR}` without a default is used in Compose but defined nowhere. Bare `environment: [VAR]` entries are only a warning |
| `compose-undocumented-var` | warning | Compose variable is defined in `.env` only, not in `.env.example` |
| `compose-invalid-interpolation` | error | Malformed expression such as `${VAR` or `${}` |
| `compose-env-file-missing` | warning | A file listed in `env_file:` does not exist (skipped for `required: false`) |
| `compose-parse-error` | error | The Compose file is not valid YAML |
| `secret-detected` | error / warning | A committed file appears to contain a real secret |

Compose interpolation follows the [Compose specification](https://docs.docker.com/reference/compose-file/interpolation/): `$VAR`, `${VAR}`, `${VAR:-default}`, `${VAR-default}`, `${VAR:?error}`, `${VAR?error}`, `${VAR:+alt}`, `${VAR+alt}`, nested defaults like `${A:-${B}}`, and `$$` escapes. Variables with a default or alternate value are never reported.

### Secret detection

Only files that are meant to be committed are scanned: `.env.example` and Compose files. Your real `.env` is expected to hold secrets and is not scanned.

- **error**: known token formats (private key blocks, AWS access key IDs, GitHub, GitLab, Slack, Stripe live, Google, OpenAI, Anthropic, SendGrid, Hugging Face, npm and PyPI keys, Telegram bot tokens and Discord webhook URLs), or a high-entropy value under a sensitive key name.
- **warning**: a hardcoded literal under a sensitive key name (`POSTGRES_PASSWORD: hunter2`), or a password embedded in a URL.
- Placeholders such as empty values, `${VAR}`, `changeme`, `<your-token>` or `xxxx` are ignored, as are booleans, numbers and file paths (`POSTGRES_PASSWORD_FILE=/run/secrets/db`).
- Matched values are always masked in the output, so CI logs never contain the secret.

These are heuristics. `dockenv` is a quick pre-deploy guard, not a replacement for a full history scanner such as gitleaks or trufflehog.

## Annotations

Two inline comments change how a line is treated:

```bash
# .env.example
SENTRY_DSN=             # optional
DEMO_TOKEN=sk-demo-123  # dockenv: ignore
```

- `# optional` (any letter case) marks a key that may be empty or missing from `.env`.
- `# dockenv: ignore` suppresses secret findings on that line. It works in `.env.example` and in Compose files.

## Exit codes

| Code | Meaning |
| --- | --- |
| `0` | No errors (warnings allowed unless `--strict`) |
| `1` | At least one error, or a warning with `--strict` |
| `2` | Usage problem: bad option, a file you passed does not exist, or nothing to check |

## GitHub Actions

```yaml
name: env-check

on: [push, pull_request]

jobs:
  dockenv:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v5
      - uses: actions/setup-python@v6
        with:
          python-version: "3.12"
      - run: pip install dockenv-check
      - run: dockenv check --strict
```

## pre-commit

Add the hook to `.pre-commit-config.yaml`:

```yaml
repos:
  - repo: https://github.com/tadilbekov/dockenv-check
    rev: v0.2.0
    hooks:
      - id: dockenv
```

Run `pre-commit install` to enable the hook. When you stage a change to an example env file (`.env.example`, `.env.sample`, `.env.template`, `.env.dist`) or a Compose file, pre-commit runs `dockenv check` from the repository root. It installs `dockenv` in its own Python environment.

## Design decisions

- **The shell environment is ignored on purpose.** If Compose uses `${POSTGRES_PASSWORD}`, it should be documented in `.env.example`, even if CI injects it as a secret. This keeps results the same on every machine.
- **`env_file:` does not define interpolation variables.** Docker Compose reads `${VAR}` from the project `.env` and the shell, not from `env_file:` (those values only go into the container). `dockenv` follows the same rule. Files listed in `env_file:` are still checked for existence, syntax errors and duplicate keys.
- **The `.env` parser follows Docker Compose behavior:** `export` prefixes, single quotes (literal), double quotes (escapes, multi-line values), and inline comments (` #` after unquoted values). When a key is defined twice, the last definition wins, but `dockenv` still reports it.

## Contributing

Bug reports and pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE)
