# Backend Development

The backend is the `forecastbox` Python package. It serves the HTTP API and the bundled frontend, and runs forecasts through plugins. It is managed with [uv](https://docs.astral.sh/uv/).

For more information about the project, see the top-level [README](../../README.md).

## Set up

All Python packages share one development venv, owned by the `python/workspace` metapackage. From the repository root:
```bash
uv sync --project python/workspace --extra runtime
```
The `just` recipes, both at the root and in each package, export `UV_PROJECT` pointing at `python/workspace`, so they use that venv. When running `uv` directly inside a package, pass `--project ../workspace` (or export `UV_PROJECT`), otherwise uv treats the package as a standalone project and builds a separate venv with the released `fiab-core`.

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
