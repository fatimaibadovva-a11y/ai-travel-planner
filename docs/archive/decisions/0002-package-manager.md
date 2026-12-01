# 0002 — Package manager: pip + venv + pyproject.toml

- **Status:** Accepted (2026-11-30)
- **Decision ID:** D1

## Context
The project needs a reproducible way to install dependencies on macOS. The developer is learning while building.

## Decision
Use the standard library `venv`, `pip`, and a PEP 621 `pyproject.toml` (setuptools backend, `src/` layout),
with dev tools in the `[dev]` optional-dependency group.

## Consequences
- No extra tooling to install, and it works the same on every machine.
- Installs are slower than `uv`, and there is no lock file yet. We can add a lock file (`pip-tools` or `uv`) later
  without changing the project layout.
