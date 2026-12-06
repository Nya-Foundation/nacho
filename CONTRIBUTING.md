# Contributing

## Scope

Nacho is feature-complete and in maintenance mode. Bug fixes, security fixes,
dependency updates, and documentation improvements are welcome. Please open
an issue before starting on a new feature: it will usually be declined, so
that the project stays small enough to keep maintained.

## Setup

```bash
git clone https://github.com/Nya-Foundation/nacho.git
cd nacho
uv sync --all-extras
```

[uv](https://docs.astral.sh/uv/) creates the virtual environment and installs
every extra and development tool. Run project commands through it, for
example `uv run nacho --help`.

## Checks

Run these before opening a pull request. CI runs the same ones.

```bash
uv run ruff format .
uv run ruff check .
uv run mypy
uv run pytest
```

## Tests

Tests are grouped by folder under `tests/`, and each folder is a pytest
marker. A plain `pytest` runs the fast suites and enforces 95% coverage; the
slower suites are opt-in:

| Command | Runs |
|---|---|
| `uv run pytest` | `unit` and `smoke` |
| `uv run pytest -m "integration or e2e" --no-cov` | Real server processes |
| `uv run pytest -m ui --no-cov` | The web UI in a browser. Needs `uv run playwright install chromium` once |
| `uv run pytest -m docker --no-cov` | Builds and exercises the container image |

A bug fix should come with a test that fails without it. In asynchronous
tests, wait on a condition rather than sleeping for a fixed time.

## Pull requests

1. Branch from `dev`, which is where changes are integrated before they are
   promoted to `staging` and then `main`.
2. Keep the pull request to one change, and say what changed and why.
3. Open it against `dev`. It needs passing CI and one maintainer approval.

Commit messages follow [Conventional Commits](https://www.conventionalcommits.org/),
because they decide the next version number:

| Prefix | Release |
|---|---|
| `fix:` | Patch |
| `feat:` | Minor |
| A `BREAKING CHANGE:` footer | Major |
| `docs:`, `refactor:`, `test:`, `chore:` | None |

## Releases

Merging to `main` releases automatically. The pipeline runs every test suite,
computes the version from the commit messages, publishes to PyPI, creates a
GitHub release with a changelog, and builds, scans, and pushes the container
images to Docker Hub and GHCR.

## Reporting bugs

Open an [issue](https://github.com/Nya-Foundation/nacho/issues) with the steps
to reproduce, what you expected, what happened, and your environment:
operating system, Python version, and installed extras.
