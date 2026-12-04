# Backend Development

The backend is the `forecastbox` Python package. It serves the HTTP API and the bundled frontend, and runs forecasts through plugins. It is managed with [uv](https://docs.astral.sh/uv/).

For more information about the project, see the top-level [README](../../README.md).

## Set up

Each Python package has its own development venv, prescribed by the uv.lock in the package's directory.
When there is a dependency between packages, the respective `pyproject.toml` already points to the neighbouring dependency package, so that local editable installs are the default.

Common commands (type checking, running tests) are captured in a `justfile` in each package, with one root `justfile` that handles cross-package concern such as building bundles or running tests for all packages at once.

## Run

From the repository root, run:
```bash
just dev
```
It starts the backend from your checkout with editable installs. More details are given in [launching](../../docs/developer/guidelines/launching.md).

## Validate

| Command | What it runs |
|---|---|
| `just val` | Type checking with `ty`, then `just test`. Run this before a final push. |
| `just test` | Unit tests in `tests/unit`, then integration tests in `tests/integration`. |
| `uv run pytest tests/unit -n4` | Quick unit tests while you work. |

`tests/largeE2E` is for releases and is not part of normal work.

## Layout

The sibling directories `../fiab-*` hold `fiab-core` (the plugin contract), the bundled plugins, and the MCP server.
A FiaB [System Context Diagram](../../docs/developer/c4diagrams.md) is available for consultation.
- `src/forecastbox/`: the application, it is split into `entrypoint`, `routes`, `domain`, `schemata` and `utility`.
- `tests/`: unit, integration and release-only end-to-end tests.
Please refer to [CI/CD](../../docs/developer/cicd.md) for workflows, runners and local run checks.

## Rules and configuration

- Coding rules, import order, concurrency and compatibility requirements are in [development.md](development.md).
- Configuration keys and where they come from are in [configuration](../../docs/tuningAndConfiguration.md#configuration).
