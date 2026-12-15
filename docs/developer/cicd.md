# CI/CD

Workflows are defined in [`.github/workflows/`](../../.github/workflows/). The `ci` workflow runs on pushes to `main` and pull requests that touch its configured paths (`install/`, `python/`, `frontend/`, `cli/`, `.github/` or `scripts/cicd/`), and can also be started manually. The `cd-*` and `bigtest` workflows are started by hand, except `cd-docker`, which also runs when a release is published.

## Workflows

| Workflow | Triggers | What it does |
|---|---|---|
| `ci.yml` | push, pull request, manual | Selects jobs by changed paths for pull requests; selects all validation areas for push and manual runs, subject to each job's condition. |
| `cd-core.yml` | manual | Releases `fiab-core` and `fiab-plugin-test` (tag `cX.Y.Z.0`). |
| `cd-plugins.yml` | manual | Releases the ECMWF and demo plugins (tag `pX.Y.Z`). |
| `cd-backend.yml` | manual | Releases the backend with the bundled frontend, and `install/pylock.toml` (tag `vX.Y.Z`). |
| `cd-major.yml` | manual | Releases all of the above together with a new major version. |
| `cd-docker.yml` | release, manual | Builds release images for x86 and ARM and pushes them to the registries. |
| `cd-artifacts_update.yml` | manual | Tags an update of the artifact catalogue (tag `cX.Y.Z.N`). |
| `bigtest.yml` | manual | Installs a released backend, starts it, and runs a forecast with a small model on dummy data. |

## Releases

Every `cd-*` workflow except `cd-docker` is a thin wrapper around [`scripts/cicd/release.sh`](../../scripts/cicd/release.sh) `<component> <mode> [version]`. The workflows take two inputs:

- `version` -- the `X.Y.Z` to release. By default, the current version with the patch incremented (the next major `X.0.0` for `cd-major`). `cd-core`, `cd-plugins` and `cd-backend` refuse to change the major version, use `cd-major` for that. For `cd-artifacts_update`, this is the base core tag `cX.Y.Z` and is required.
- `mode` -- `dry` builds and tests only, `testpypi` also uploads to TestPyPI, `publish` uploads to PyPI, commits the version bump (and `install/pylock.toml`), tags the commit and pushes. Only `publish` changes the repository. The default is `dry`.

### Versions

Each package has its version in a committed `src/<module>/_version.py`, which setuptools reads at build time. It holds the last released version, and only the release scripts change it. Packages released together share the version: `fiab-core` with `fiab-plugin-test`, and `fiab-plugin-ecmwf` with `fiab-plugin-demo`. The version is declared dynamic, so no `uv.lock` records it and bumping it does not invalidate any lock. A development checkout reports the last released version. Plugins must have the same major version as `fiab-core`, see [plugins.md](guidelines/plugins.md). The dependent packages declare `fiab-core>=X,<X+1` on a line marked `auto-updateable`, which `cd-major` rewrites.

### What a release does

1. Bumps the version files of the component and checks that the tag does not exist yet.
2. Checks each package's `uv.lock` and builds the sdist and wheel with `uv build --no-sources` into a temporary wheelhouse. For the backend, `just fiabwheel` builds the frontend first.
3. Tests each wheel in a fresh venv: installs the wheel and its runtime dependencies as a user would, plus the package's `dev` dependency group, and runs the package's `just test`, followed by `just test-release` if the package defines it. `uv run` is pointed at that venv with `UV_NO_SYNC=1` and `UV_NO_SOURCES=1`, so the tests import the installed wheels and not the source tree, and the plugin installs performed by the backend tests resolve against the installed `fiab-core`. CI is assumed to have passed, so the type checks and the scripts in the packages are not run again.
4. Uploads to PyPI, commits, tags and pushes.

Which `fiab-core` the tests use:

- `cd-core` -- the freshly built one.
- `cd-plugins` -- the highest one of the major version on PyPI.
- `cd-backend` -- the one pinned in `install/pylock.toml`. The pylock is exported from `python/backend/uv.lock` with `--no-sources`, which keeps every pin of the lock and replaces the local `fiab-core` with the highest version of the major on PyPI. Installations get exactly that `fiab-core`, so a new `fiab-core` reaches users only with a new backend release.
- `cd-major` -- the freshly built one, for all packages. The backend is tested against the pylock without `fiab-core`, and the final pylock with `fiab-core` is exported after the upload.

Because of that, a `cd-plugins` or `cd-backend` release which needs unreleased `fiab-core` changes fails in the tests. Releasing `cd-core` first would not be a fix: plugins and the backend declare `fiab-core>=X,<X+1`, ie, they promise to work with every `fiab-core` of the major version, also outside of an installation from `install/pylock.toml`. Depending on new `fiab-core` features therefore requires a new major version, released via `cd-major`.

### Rehearsing a release locally

`just release <component> [version]` runs `release.sh` in `dry` mode in a temporary git worktree of `HEAD` (commit your changes first). The working copy is not modified. This needs `uv`, `just`, and for the backend `npm`. The individual phases are functions in [`scripts/cicd/scripts.sh`](../../scripts/cicd/scripts.sh), which can be sourced and called on their own, for example `testDists python/fiab-plugin-demo "" path/to/fiab_plugin_demo-7.0.1-py3-none-any.whl`.

### Justfile conventions

Each package's justfile has:

- `test` -- the tests of the package, run with `uv run`. CD runs it against the installed wheel, so it must not depend on anything outside of the wheel and the `dev` dependency group.
- `val` -- the CI validation: `uv lock --check`, the type checks and the checks of the scripts in the package, plus `just test`.
- `test-release` -- optional, additional tests which only CD runs after `just test`, eg the checks against external services of the backend.

## Jobs in `ci.yml`

For pull requests, a `changes` job selects validation areas using the path filters in `ci.yml`; changes to shared workflow files can select multiple areas. For push and manual runs, all validation areas are selected. Each job's additional condition still applies.

| Job | Runs on | Runs when | What it does |
|---|---|---|---|
| `macos` | Self-hosted macOS ARM64, one job per Python version (3.11, 3.12, 3.13) | Backend validation is selected, and the pull request targets `ecmwf/forecast-in-a-box` or the run was started by hand | Runs `just val`. |
| `ubuntu` | GitHub-hosted Ubuntu | Backend changed | Runs `just val`. |
| `frontend` | GitHub-hosted Ubuntu | Frontend changed | Checks formatting and linting, runs the unit and integration tests, and checks that the build succeeds. Playwright end-to-end tests are not run here. |
| `cli` | Self-hosted macOS ARM64 | CLI changed | Runs the Cargo tests. |
| `CI/CD scripts` | GitHub-hosted Ubuntu | `scripts/cicd` changed | Runs `just val-cicd-scripts`. |

Pull requests targeting a fork do not run the `macos` job. Pull requests from forks targeting `ecmwf/forecast-in-a-box` can run it when backend validation is selected.

## Self-hosted runners

Several jobs need self-hosted runners, not GitHub-hosted ones. A fork without those runners will not run those jobs. The jobs that use them are `macos`, `cli`, `bigtest.yml` and the macOS part of `cd-docker.yml`. The `bigtest.yml` workflow runs on a Linux runner labelled `platform-builder-docker-xl`.

## Shell helpers

The scripts that the workflows call live in [`scripts/cicd/`](../../scripts/cicd/). The [README](../../scripts/cicd/README.md) file explains how to add a helper and how its tests work. Run the tests with `just val-cicd-scripts` from the repository root.

## Running the same checks locally

| Check | Command |
|---|---|
| Backend validation | `just val` in `python/backend/`, or `just val` at the root for all packages. |
| Frontend checks | `npm run check`, then `npm run test:run`, then `npm run build` in `frontend/`. |
| CLI | `cargo test` in `cli/`. |
| CI/CD scripts | `just val-cicd-scripts` at the root. |
| Release rehearsal | `just release <core\|plugins\|backend\|major>` at the root. |
| Pre-commit hooks | `uvx prek --all-files` at the root. |
