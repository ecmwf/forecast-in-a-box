# Repository layout restructure (Phase 1 / PR B1): prototype notes and PR summary

## Status

Prototyped and validated on branch `proto/b1-repo-layout` (worktree `/Users/ecm7748/src/forecast-in-a-box-b1`, branched off `spec/deploy-design` at `2dd0ea8a`).

Companion to:
- [ci-repoLayoutAndRelease-design.md](ci-repoLayoutAndRelease-design.md)
- [ci-repoLayoutAndRelease-plan.md](ci-repoLayoutAndRelease-plan.md)
- [deployment-runtimeAndDockerV3-plan.md](deployment-runtimeAndDockerV3-plan.md)

### Commits on `proto/b1-repo-layout`

1. `f3a13007` -- `chore: move Python packages under python/ (pure git mv)` (425 renames, 0 content changes, preserving full git rename history).
2. `9bb50607` -- `build: make Python packages standalone and add python/workspace metapackage`.
3. `5240e90f` -- `chore: update paths, CI/CD, lock pins, and local fiab-core worker spec for python/ layout`.

---

## Key findings and deviations from initial plan

1. **Sibling `python/workspace/` metapackage instead of `python/pyproject.toml`:**
   - `uv` walks upwards from any package directory looking for a `[tool.uv.workspace]` root. Placing `pyproject.toml` at `python/pyproject.toml` would have pulled the workspace back into every `uv build` / `uv export` run inside `python/<pkg>/`, bringing back `UV_NO_PROJECT=1`.
   - Placing a non-packaged metapackage (`package = false`) in a sibling `python/workspace/` with editable path sources (`{ path = "../<pkg>", editable = true }`) keeps all six packages (`python/backend`, `python/fiab-core`, `python/fiab-plugin-ecmwf`, `python/fiab-plugin-demo`, `python/fiab-plugin-test`, `python/fiab-mcp-server`) 100% standalone by default.
   - Workspace mode for dev and CI opts in via `UV_PROJECT=<repo>/python/workspace` (exported in root `justfile` for `just val` and `just dev`).
   - *(Note: `ci-repoLayoutAndRelease-plan.md` was updated on `proto/b1-repo-layout` to reflect `python/workspace/`.)*

2. **`requires-python = ">=3.11,<3.15"` in `python/workspace/pyproject.toml`:**
   - `uv lock` resolves universal locks across all Python versions matching `requires-python` on `darwin` and `linux`. `eccodeslib` / `pymetkit` do not yet publish macOS wheels for Python 3.15, so an unbounded `>=3.11` fails resolution on the `python_full_version >= '3.15' and sys_platform == 'darwin'` split.
   - Capping `python/workspace/pyproject.toml` at `<3.15` unblocks universal locking until Python 3.15 wheels are available.

3. **Preserving third-party pins in `python/workspace/uv.lock`:**
   - Generating a fresh `uv.lock` from scratch upgraded `mcp` from `1.30.0` to `2.3.0`, which broke `fiab-mcp-server` type checks.
   - Seeding `python/workspace/uv.lock` from the previous `backend/uv.lock` before running `uv lock` preserved all 222 existing third-party pins while adding `fiab-workspace`.

4. **`setuptools_scm` `root` in sibling packages:**
   - `python/backend/pyproject.toml` uses `root = "../.."` (repo git root).
   - `python/fiab-*/pyproject.toml` keep `root = ".."` (pointing to `python/`, where there is no `.git`). Changing them to `"../.."` caused `fiab-core` to pick up backend `v*` tags (`7.0.1.dev34`), breaking `test_get_artifacts_catalog_from_git_tag`. Keeping `root = ".."` preserves their prior behavior (`fallback_version` in dev, `SETUPTOOLS_SCM_PRETEND_VERSION` in CD).

5. **Cascade worker fix in `fiab-plugin-test` (`_environment_spec`):**
   - When `fiab-plugin-test` was installed editably from `python/fiab-plugin-test`, `_environment_spec()` only passed `-e .../fiab-plugin-test` to Cascade workers, causing workers to install the older released `fiab-core` from PyPI (missing in-tree `UrlDataFormat` from `#904`/`#905`).
   - Updated `_environment_spec()` in `python/fiab-plugin-test/src/fiab_plugin_test/__init__.py` to also pass `fiab-core`'s local path whenever `fiab-core` is locally installed (detected via `direct_url.json`).

6. **`.gitignore` build directories:**
   - Generalized `backend/build` -> `python/*/build` and `backend/MANIFEST.in` -> `python/backend/MANIFEST.in` so isolated `uv build` runs do not leave untracked setuptools `build/` directories.

---

## Validation performed on `proto/b1-repo-layout`

- `uv run --project python/workspace prek --all-files`: passed (YAML, large-files, merge-conflict, `ruff check`, `ruff format`).
- Workspace `ty check` + unit tests across all 6 packages: passed (`backend`: 849 unit tests; `fiab-plugin-test`: 27 tests; plus `fiab-core`, `fiab-mcp-server`, `fiab-plugin-demo`, `fiab-plugin-ecmwf`).
- Backend integration tests: `test_blueprint.py` + `test_schedule.py` passed (46 passed), plus the remaining 7 integration tests passed in the full `just val` run.
- Isolated wheel builds (`uv build --wheel` with no `UV_NO_PROJECT=1`): succeeded for all 6 packages independently (`fiab_core`, `fiab_mcp_server`, `fiab_plugin_demo`, `fiab_plugin_ecmwf`, `fiab_plugin_test`, `forecast_in_a_box`).

---

## Open-PR merge impact check (snapshot 2026-11-25)

- Ready-for-review PRs `#912`, `#913`: `[frontend]`-only -- no conflict.
- Draft PRs `#893`, `#895`: `docs/`-only -- no conflict.
- Draft PRs touching `backend/` / `backend/packages/`: `#871` (Aviso triggers), `#865` (WeeklyStatistics in `fiab-plugin-ecmwf`), `#538` (Python 3.14 CI), `#517` (qubed), `#221` (localization). Pure `git mv` in commit 1 preserves rename tracking during rebases.

---

## Follow-up checklist before landing B1 PR

- [ ] Update developer/repo docs for `python/backend` and `python/workspace`: `AGENTS.md`, `python/backend/development.md`, `frontend/README.md`, `frontend/scripts/gen-geodomain-data.py` comment.
- [ ] Smoke-test `just dev` interactively with a built frontend.
- [ ] Coordinate short PR freeze/drain window with the team before merging.
- [ ] After merging, remove the temporary worktree (`/Users/ecm7748/src/forecast-in-a-box-b1`) and branch.

---

## Draft PR description for PR B1

```markdown
## Summary

Implements Phase 1 (B1) of `docs/developer/changeSpecs/ci-repoLayoutAndRelease-plan.md`: moves all Python packages into standalone sibling directories under `python/` with a dedicated `python/workspace/` metapackage for editable development and CI.

## What changed

- **Standalone sibling packages under `python/`:**
  - Moved `backend/` -> `python/backend/` and `backend/packages/*` -> `python/*` in a dedicated pure `git mv` commit (`f3a13007`) to preserve rename history.
  - Removed `[tool.uv.workspace]` and `[tool.uv.sources]` from `python/backend/pyproject.toml` so every package builds and exports in isolation with no `UV_NO_PROJECT=1` workarounds.
  - Kept `setuptools_scm` `root = "../.."` on `python/backend` and `root = ".."` on `python/fiab-*` so sibling packages retain `fallback_version` in dev and `SETUPTOOLS_SCM_PRETEND_VERSION` in CD.
- **Sibling workspace metapackage (`python/workspace/`):**
  - Added non-packaged `python/workspace/pyproject.toml` (`package = false`) with editable `[tool.uv.sources]` pointing to all 6 sibling packages, so `uv` run inside any `python/<pkg>/` does not walk upwards into the workspace.
  - Seeded `python/workspace/uv.lock` from the previous `backend/uv.lock` to preserve all existing third-party pins (capped at `requires-python = ">=3.11,<3.15"` until `eccodeslib`/`pymetkit` publish macOS 3.15 wheels).
- **Tooling, CI/CD, and tests:**
  - Parameterized `py_root := "python"` in root `justfile` (`UV_PROJECT` pointing at `python/workspace` for `just val` and `just dev`).
  - Updated `.pre-commit-config.yaml`, `.gitignore`, `.github/workflows/{ci,bigtest,cd-core,cd-plugins,cd-backend,cd-artifacts_update}.yml`, `deployment/`, `docs/developer/guidelines/example_dev_config.toml`, and test paths (`conftest.py`, `run_scenarios.py`).
  - Fixed `fiab-plugin-test`'s `_environment_spec()` to also pass `fiab-core`'s local path to Cascade workers when `fiab-core` is locally installed.

## Verification

- `uv run --project python/workspace prek --all-files` -- passed.
- `just val` (`ty check`, unit tests across all 6 packages, backend integration tests) -- passed.
- Isolated wheel builds (`uv build --wheel` without `UV_NO_PROJECT=1`) -- succeeded for all 6 packages.
```
