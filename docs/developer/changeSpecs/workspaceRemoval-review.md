# Review: removal of the `python/workspace` metapackage

Scope: all commits on the branch since `main` (`77d56eef` .. `0ddaaa07`). Each Python package now has its own
`uv.lock` and venv, sibling dependencies on `fiab-core` are expressed via `[tool.uv.sources] fiab-core = { path = "../fiab-core", editable = true }`
in `backend`, `fiab-plugin-ecmwf`, `fiab-plugin-test` (and, already on `main`, `fiab-plugin-demo`), and every package justfile
runs `uv lock --check` as part of `val`.

Only things that crash, or are a clear nuisance or a plain untruth, are listed. Every item below was verified by running the
relevant commands, except where marked "not run".

## How this was checked

- `uv lock --check` for every package, with uv 0.13.12 (CI pin) and 0.12.23 (CD pin): all pass on both.
- The `ubuntu` CI job replayed verbatim on Linux/amd64 (fresh clone, `UV_PYTHON=3.11`, `uvx prek==0.3.6 --all-files`, the
  `static/index.html` step, root `just val`): passed. All packages ran on 3.11, `.python-version` files were restored.
- `cd-core`, `cd-plugins` and `cd-backend` replayed on Linux/amd64 with uv 0.12.23, using the workflow scripts minus clone,
  upload, commit, tag and push. Where a workflow installs released wheels from PyPI (`fiab-core==7.0.0`), locally built 7.0.99
  wheels were used instead; see the note on release ordering below.

## 1. Developer experience

Overall fine: `just val` (root and per package), `just test`, and `just dev` work. Every package gets its own venv, which
sync on first use, and the editable `fiab-core` source means local changes to `fiab-core` are picked up everywhere.

### 1.1 `python/backend/tests/adhoc/README.md`: the "directly" command does not work

`uv run python python/backend/tests/adhoc/run_scenarios.py` is meant to be run from the repository root. There is no
`pyproject.toml` at the root, so uv does not find the backend project, and `forecastbox` cannot be imported
(`ModuleNotFoundError`). On `main` this worked because of `--project python/workspace`. Fix: `uv run --project python/backend python python/backend/tests/adhoc/run_scenarios.py`,
or `cd python/backend && uv run python tests/adhoc/run_scenarios.py`. The `just val` route in that README still works.

### 1.2 `just pluginProf` in `python/backend` fails for plugins that are not installed in the backend venv

The recipe runs `uv run python -m performanceSuite.pluginProf ...` in the backend venv, and the tool requires that the plugin
"is importable in the current environment". The workspace venv used to contain `fiab-plugin-ecmwf` and `fiab-plugin-test`. The
backend venv does not, unless they were installed through the plugin API by `just dev` or by the integration tests (only
`fiab-plugin-test`). Example: `just pluginProf fiab-plugin-ecmwf/ifsOperational2select2mapAndGrib/source/validate` fails with
`ModuleNotFoundError: No module named 'fiab_plugin_ecmwf'`.

Simple fix (verified to work): add the plugin as an overlay, for example
```just
pluginProf target *args:
    #!/usr/bin/env bash
    set -euo pipefail
    plugin="{{target}}"; plugin="${plugin%%/*}"
    PYTHONPATH={{perfScripts}} uv run --with-editable "../$plugin" python -m performanceSuite.pluginProf {{target}} --packages-dir .. --artifacts {{perfArtifacts}} {{args}}
```
(`pluginPerf` is not affected, it already uses `--isolated --with-editable`.)

### 1.3 `deployment/v2/Dockerfile-dev` (`just buildDev`) is broken

It still `COPY`s `python/workspace/pyproject.toml` and `python/workspace/uv.lock`, runs `uv sync` in `python/workspace`, and sets
`UV_PROJECT=/home/fiab/python/workspace` for the warmup. The build fails at the first `COPY`. Simple fix (not run): copy
`python/backend/{pyproject.toml,uv.lock}` and `python/fiab-core/pyproject.toml`, run `cd python/backend && uv sync --frozen --no-install-project --no-install-local`
for the dependency layer, then `cd python/backend && uv sync --frozen` after copying the sources, and drop `UV_PROJECT=...`
from the warmup line. The image then no longer preinstalls `fiab-plugin-ecmwf[runtime]`. The warmup installs the plugins from
`config.toml-dev`, as in a production install.

### 1.4 Stale path in `frontend/scripts/gen-geodomain-data.py`

The docstring says to run it with `python/workspace/.venv/bin/python`. It needs cartopy and earthkit-plots, which are now in the
`fiab-plugin-ecmwf` venv with the `runtime` extra: `(cd python/fiab-plugin-ecmwf && uv sync --extra runtime)`, then
`python/fiab-plugin-ecmwf/.venv/bin/python frontend/scripts/gen-geodomain-data.py`.

### 1.5 Minor: a plain `uv sync` in `python/backend` removes plugins installed by `just dev`

`just dev` installs `fiab-plugin-test` and `fiab-plugin-ecmwf` into `python/backend/.venv` through the plugin API. `uv sync` is
exact by default, so a manual `uv sync` in `python/backend` uninstalls them while the dev database still records them as
installed. Previously they were members of the workspace venv and survived. `uv run` (and therefore all `just` recipes) syncs
inexactly and is not affected, and `just dev reinstall` drops the database as well, so it stays consistent. Worth one line in
`python/backend/README.md`: use `uv sync --inexact`, or re-install the plugins.

## 2. CI (`ci.yml`)

No crashing issues found. The `ubuntu` job passes as is (replayed, see above). The `macos` job runs the same commands with
the runner's uv. The removal of `actions/setup-node` from both jobs is harmless, since nothing in `just val` uses node. Exporting
`UV_PYTHON` now actually makes the `python_version` matrix effective (previously every cell ended up on 3.13), so 3.11/3.12-only
failures may appear in CI that were never seen before. In the replay on 3.11 there were none.

Not crashing, but inconsistent: `ci.yml` was bumped to uv `0.13.12`, while all `cd-*.yml` still pin `0.12.23`, despite the
NOTE "bump in all workflows together". The committed locks pass `uv lock --check` on both versions, so either bump the `cd-*`
pins or leave them, but the NOTE is currently not followed.

## 3. CD (`cd-*.yml`)

Two crashing lines found, one of them caused by this branch. With both fixed, the replays of `cd-core`, `cd-plugins` and
`cd-backend` pass up to (excluding) upload/tag/push.

### 3.1 `cd-backend.yml`: backend integration tests fail (caused by this branch)

Failing line: `just test` (the second recipe line, `uv run pytest tests/integration`). All 53 integration tests error with
`AssertionError: default plugin install did not settle`. The backend log shows:
```
stage=dry-run: dry-run resolution failed for ['-e', 'file:///.../python/fiab-plugin-test']
error: Failed to resolve dependencies for package `fiab-plugin-test==...`
  cause: Requirements contain conflicting URLs for package `fiab-core`: ...
```
Cause: the integration tests install the test plugin through the plugin API from the source tree (`-e file://.../fiab-plugin-test`,
see `tests/integration/conftest.py`). `uv pip install` honours `[tool.uv.sources]` of a local project, and `fiab-plugin-test` now
points `fiab-core` at the editable `../fiab-core`. In the CD `valVenv`, `fiab-core` is the released wheel, which the backend pins
via its constraints file, so the resolution conflicts. (Even without the conflict, the plugin install would swap the released `fiab-core`
for the source tree, which defeats the purpose of the CD test.) In CI and `just dev` this does not happen, because the backend venv
itself has the same editable `fiab-core`.

Simple fix (verified): in `cd-backend.yml`, in the `# test` block, add `export UV_NO_SOURCES=1` before `just test`. The backend
passes its environment to the `uv pip` subprocesses, so the plugin then resolves `fiab-core` against the installed wheel. Do
**not** put it into `prepareValVenv.sh`: `UV_NO_SOURCES=1` makes `uv lock --check` fail in every package with an editable source,
and `cd-core` runs `just val` (which includes `uv lock --check`) in the `valVenv`.

The same applies to a developer pointing a `fiab.sh` (production) install at a local `fiab-plugin-ecmwf`/`-test`/`-demo` checkout as a
`localSingle` plugin store: the install fails the same way. The same environment variable works around it. Not a CI/CD problem, but
it only became visible because `fiab-plugin-ecmwf` gained the source in this branch.

### 3.2 `cd-core.yml`: `fiab-core`'s `just val` fails (pre-existing on `main`)

Failing line: `just val` in the `pushd fiab-core` block, inside the recipe at
`uv run ty check --python "$(uv python find --script "$1")" ...`:
```
error: the argument '--script <SCRIPT>' cannot be used with '--no-project'
```
`prepareValVenv.sh` exports `UV_NO_PROJECT=1`, which uv rejects in combination with `uv python find --script` (on 0.12.23 and
0.13.12 alike). This came in with #898, after the last core release, so it is not caused by this branch (already recorded as
follow-up 26 in `ci-repoLayoutAndRelease-phase1-result.md`), but the next `cd-core` run fails on it.

Simple fix (verified): `"$(env -u UV_NO_PROJECT uv python find --script "$1")"` in `python/fiab-core/justfile`, and the same in
`python/fiab-plugin-ecmwf/justfile` for consistency (`cd-plugins` only runs `just test` there, so it is not hit in CD today).

### 3.3 Things that look suspicious but work

- `uv lock --check` (now in every package's `val`, so it runs in `cd-core` for `fiab-core` and `fiab-plugin-test`) works under
  `UV_NO_PROJECT=1`, and keeps passing after `patchFiabCoreDep` rewrites the `fiab-core` constraint, even across a major bump.
  With an editable path source, uv records the dependency without the version specifier.
- `uv export --frozen ... --no-emit-package fiab-core` in `cd-backend` now runs against a lock in which `fiab-core` is an editable
  path. The export has no path entries, and contains `fiab-core`'s dependencies as resolved for the in-tree `fiab-core`.
- `uv run --extra runtime` in `fiab-plugin-ecmwf`'s `just test` only warns under `UV_NO_PROJECT=1`. The runtime extras come
  from `prepareValVenv.sh "$whl"[runtime]`.
- `cd-artifacts_update.yml` and `cd-docker.yml` do not touch anything changed here.
- The comment above `uv export` in `cd-backend.yml` ("once we migrate out of the workspace") is now outdated, but the command is
  correct as is.

### 3.4 Release ordering (not a bug, but it will look like one)

`cd-plugins` and `cd-backend` test against the highest released `c<major>.*` `fiab-core` from PyPI. The current tree already uses
`fiab-core` features that are not in `fiab-core==7.0.0` (for example `UrlDataFormat`). Running `cd-plugins` before a new `cd-core`
fails with `ImportError: cannot import name 'UrlDataFormat' from 'fiab_core.fable'`. Run `cd-core` first.

## 4. Docs

- `docs/installation.md`, `docs/userGuide.md`, `AGENTS.md`, `docs/developer/cicd.md`, `python/backend/README.md`,
  `python/backend/development.md`: accurate for the new layout.
- Wrong after this branch: `python/backend/tests/adhoc/README.md` (1.1), `frontend/scripts/gen-geodomain-data.py` (1.4).
- Noticed in passing, broken on `main` already: `docs/installation.md` links `example_dev_config.toml` relative to `docs/`
  (it lives in `docs/developer/guidelines/`), and `python/backend/README.md` links `docs/developer/guidelines/launching.md`,
  which does not exist.
- The change specs `ci-repoLayoutAndRelease-{design,plan,phase1-result}.md` and `deployment-runtimeAndDockerV3-{design,plan}.md`
  described the workspace as the current/target state. They were updated together with this review.

## Summary of suggested fixes

| Where | Change | Severity |
|---|---|---|
| `.github/workflows/cd-backend.yml`, `# test` block | `export UV_NO_SOURCES=1` before `just test` | CD crash, caused by this branch |
| `python/fiab-core/justfile` (and `fiab-plugin-ecmwf`) | `env -u UV_NO_PROJECT uv python find --script ...` | CD crash, pre-existing |
| `deployment/v2/Dockerfile-dev` | use `python/backend` instead of `python/workspace` | `just buildDev` crash |
| `python/backend/justfile` `pluginProf` | `uv run --with-editable ../<plugin>` | dev recipe crash |
| `python/backend/tests/adhoc/README.md` | `--project python/backend` | wrong doc |
| `frontend/scripts/gen-geodomain-data.py` | point at the `fiab-plugin-ecmwf` venv | wrong doc |
| `.github/workflows/cd-*.yml` | bump uv pin to `0.13.12`, as in `ci.yml` | consistency only |
