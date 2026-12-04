# Repository layout restructure (Phase 1 / PR B1): implementation notes and PR summary

## Status

**Partly superseded.** The `python/workspace/` metapackage and the `UV_PROJECT` exports described below were removed in a later change: every package now has its own `uv.lock` and venv, and `backend`, `fiab-plugin-ecmwf`, `fiab-plugin-demo` and `fiab-plugin-test` reference the in-tree `fiab-core` via `[tool.uv.sources] fiab-core = { path = "../fiab-core", editable = true }`. CI exports `UV_PYTHON` from the matrix and runs `uvx prek --all-files` and the root `just val`. See [workspaceRemoval-review.md](workspaceRemoval-review.md) for the review of that change. Sections about the workspace, the two-lock setup and `UV_PROJECT` are kept as a record of Phase 1; follow-ups made obsolete by the removal are marked as such.

Implemented in PR #926, brought up to date with `main` as of #933 by a merge commit. Validated locally only (macOS/ARM64 and Linux/arm64, see "Validation"); CI has not run on the PR, see "CI fixes" and "Validation" below. Phase 1 is therefore not concluded: the plan's verification item "full `ci.yml` passes" is open, and `UV_NO_PROJECT=1` is still load-bearing in `scripts/cicd/prepareValVenv.sh` and `prepareBuildVenv.sh` (see follow-up 18).

Companion to:
- [ci-repoLayoutAndRelease-design.md](ci-repoLayoutAndRelease-design.md)
- [ci-repoLayoutAndRelease-plan.md](ci-repoLayoutAndRelease-plan.md)
- [deployment-runtimeAndDockerV3-plan.md](deployment-runtimeAndDockerV3-plan.md)

### Shape of the change

1. A rename-only commit: `backend/` -> `python/backend/`, `backend/packages/fiab-*` -> `python/fiab-*` (pure `git mv`, no content changes, so rename history is preserved).
2. Packages made standalone, `python/workspace/` metapackage added.
3. Path, CI/CD and lock updates for the new layout.
4. A merge commit with `main`, plus adaptation of files added on `main` in the meantime (see "Merging main").
5. Release lock, CI and developer-workflow changes (see "Changes after merging main").

---

## Key findings and deviations from initial plan

1. **Sibling `python/workspace/` metapackage instead of `python/pyproject.toml`:**
   - `uv` walks upwards from any package directory looking for a `[tool.uv.workspace]` root. Placing `pyproject.toml` at `python/pyproject.toml` would have pulled the workspace back into every `uv build` / `uv export` run inside `python/<pkg>/`, bringing back `UV_NO_PROJECT=1`.
   - Placing a non-packaged metapackage (`package = false`) in a sibling `python/workspace/` with editable path sources (`{ path = "../<pkg>", editable = true }`) keeps all six packages (`python/backend`, `python/fiab-core`, `python/fiab-plugin-ecmwf`, `python/fiab-plugin-demo`, `python/fiab-plugin-test`, `python/fiab-mcp-server`) 100% standalone by default.
   - Workspace mode for dev and CI opts in via `UV_PROJECT=<repo>/python/workspace`, exported by every justfile (see "Developer workflow: `UV_PROJECT`").
   - *(Note: the target-layout block and steps 1.1.3/1.1.4 of `ci-repoLayoutAndRelease-plan.md` were updated to reflect `python/workspace/`; other sections are still stale, see follow-up 12.)*

2. **`requires-python = ">=3.11,<3.15"` in `python/workspace/pyproject.toml`:**
   - `uv lock` resolves universal locks across all Python versions matching `requires-python` on `darwin` and `linux`. `eccodeslib` / `pymetkit` do not yet publish macOS wheels for Python 3.15, so an unbounded `>=3.11` fails resolution on the `python_full_version >= '3.15' and sys_platform == 'darwin'` split.
   - Capping `python/workspace/pyproject.toml` at `<3.15` unblocks universal locking until Python 3.15 wheels are available.

3. **Preserving third-party pins in `python/workspace/uv.lock`:**
   - Generating a fresh `uv.lock` from scratch upgraded `mcp` from `1.30.0` to `2.3.0`, which broke `fiab-mcp-server` type checks.
   - Seeding `python/workspace/uv.lock` from the previous `backend/uv.lock` before running `uv lock` preserved every existing third-party pin; the only delta is `-ecmwf-opendata`, `+fiab-workspace` (see "Merging main", item 3). The same seeding was repeated against `main`'s lock when merging `main`, and used for `python/backend/uv.lock`.

4. **`setuptools_scm` `root` in sibling packages:**
   - `python/backend/pyproject.toml` uses `root = "../.."` (repo git root).
   - `python/fiab-*/pyproject.toml` keep `root = ".."` (pointing to `python/`, where there is no `.git`). Changing them to `"../.."` caused `fiab-core` to pick up backend `v*` tags (`7.0.1.dev34`), breaking `test_get_artifacts_catalog_from_git_tag`. Keeping `root = ".."` preserves their prior behavior (`fallback_version` in dev, `SETUPTOOLS_SCM_PRETEND_VERSION` in CD).

5. **Cascade worker fix in `fiab-plugin-test` (`_environment_spec`):**
   - When `fiab-plugin-test` was installed editably from `python/fiab-plugin-test`, `_environment_spec()` only passed `-e .../fiab-plugin-test` to Cascade workers, causing workers to install the older released `fiab-core` from PyPI (missing in-tree `UrlDataFormat` from `#904`/`#905`).
   - Updated `_environment_spec()` in `python/fiab-plugin-test/src/fiab_plugin_test/__init__.py` to also pass `fiab-core`'s local path whenever `fiab-core` is locally installed (detected via `direct_url.json`).

6. **`.gitignore` build directories:**
   - Generalized `backend/build` -> `python/*/build` and `backend/MANIFEST.in` -> `python/backend/MANIFEST.in` so isolated `uv build` runs do not leave untracked setuptools `build/` directories. These stay in the root `.gitignore` for now (follow-up 13).

---

## Merging main

`main` is merged into the branch with a single merge commit. Its tree was not produced by `git merge`: the rename commit was redone with `git mv` on top of current `main`, the original commits were cherry-picked onto it, and the result was recorded as the merge of the previous branch head and `main`. `git show --remerge-diff <merge commit>` shows how it differs from git's automatic merge, i.e. the conflict resolution. Points worth knowing for anyone repeating this:

1. **Files added upstream under `backend/` do not follow a rename.** `git merge-tree` flagged only 4 of the 25 files `main` had added under `backend/` (those under directories that already existed at the merge base). The other 21 (`tests/runner/`, `tests/external/`, `tests/service/`) would have merged silently onto the old `backend/` path. Redoing the `git mv` on top of `main` avoids that by construction; check with `git ls-files backend` (must be empty).
2. **`exclude-newer` from #923 is two keys.** All packages carry `exclude-newer = "1 day"`; `backend` and the three plugins also carry `exclude-newer-package = { fiab-core = false }`. uv does not inherit `[tool.uv]` from path dependencies, so both keys were added to `python/workspace/pyproject.toml`. Neither can be hoisted to a root `uv.toml` (project commands do not read an ancestor `uv.toml`) and `exclude-newer-package` has no environment variable equivalent.
3. **Lock re-seeded, not hand-merged.** `python/workspace/uv.lock` was seeded from `main`'s `backend/uv.lock` and re-locked. Delta: `-ecmwf-opendata`, `+fiab-workspace`, nothing else. `ecmwf-opendata` was only locked because it is in `fiab-plugin-ecmwf`'s dev group, which the metapackage does not include (follow-up 6); it is used solely via a PEP 723 script header and as a worker requirement string, so nothing breaks. The lock header keeps `exclude-newer-span = "P1D"` and `[options.exclude-newer-package] fiab-core = false`.
4. **`ci.yml`** adopts `main`'s removal of the `CI_GITHUB_RATELIMIT` stanzas (#927 replaced them with the FakeGithub fixture). **`python/backend/justfile`** keeps `main`'s new `test-service` recipe.
5. `python/backend/tests/runner/supervisor.py` (#933) located `fiab-plugin-test` via `<backend>/packages/`; now `<backend>/../fiab-plugin-test`.
6. `python/backend/packages/.gitignore` was a leftover with no directory to ignore; removed.

## Changes after merging main

### Release lock provenance (`install/pylock.toml`)

Before this PR, `cd-backend` ran `uv export` in `backend/`, which reused the committed `backend/uv.lock`, i.e. the lock CI tested. After the move `python/backend/` had no lock, so the export would silently re-resolve at release time (measured before #923: 87 of 138 packages would have upgraded, e.g. `fastapi` 0.135.1 -> 0.165.0; `exclude-newer` narrows but does not remove this).

Adopted: commit `python/backend/uv.lock`, seeded from `python/workspace/uv.lock` so every third-party pin is identical (verified: same versions for all 153 shared packages; only `fiab-core` differs, PyPI instead of editable, and it is excluded from the export anyway).
- `cd-backend.yml` runs `uv lock --check --project python/backend` before `patchFiabCoreDep` edits the pyproject, then `uv export --frozen`. `--frozen` is required after the patch (`--locked` would fail on that deliberate edit), and is safe because the check ran first.
- Root `just val` runs `uv lock --check` for both `python/workspace` and `python/backend`, so a dependency edit that does not reach both locks fails validation.
- Verified locally: the resulting export has the same 140 packages and versions as `install/pylock.toml` except `dnspython` 2.8.0 -> 2.9.2, which matches what `main`'s own export produces today. `requires-python` stays `>=3.11`.

Rejected alternatives:
- Exporting from `python/workspace/uv.lock` (`--project ../workspace`): the five sibling packages leak in as editable path entries, `--no-emit-package` drops a package but keeps its dependencies (the lock grows from 140 to 201 packages, including the GPU stack from the metapackage's `runtime` extra), and `requires-python` becomes `>=3.11, <3.15`, which uv enforces at install time.
- Symlinking the two locks: they resolve different graphs; whichever project locks last rewrites the shared file for its own graph.

Remaining gap: the backend lock was seeded from the workspace lock once, and from now on each lock is only checked against its own pyproject. Nothing asserts that shared pins agree, and keeping both current relies on developers running `uv lock` twice (follow-ups 5 and 19).

Also observed: `install/pylock.toml` on `main` was produced by an older export command (`--no-emit-workspace`) and an older uv; current uv no longer writes the top-level `environments` key into exports (per-package `sys_platform` markers remain). Not caused by this PR.

### CI fixes

CI is broken on `main` independently of this PR:
1. **No workflow runs are being scheduled** since 2026-11-12 (a `workflow_dispatch` on this branch stays `queued` with 0 jobs). Needs an org admin; not addressed here.
2. **`UV_FROZEN=1` leaked into `just val`.** It was `export`ed before `popd`, so the per-package `uv sync --script` calls ran frozen, which since a recent uv release requires script lockfiles that were never committed (`error: uv sync --frozen requires a script lockfile`). It only surfaced because `setup-uv@v7` installs the latest uv. Fixed by passing `--frozen` to the two commands that need it, and pinning `setup-uv` to uv `0.12.23` in `ci.yml` and the `cd-*` workflows (see "Pinning uv" below).
3. `mkdir /tmp/tmpFiabHome` -> `mkdir -p`: on the self-hosted macOS runner `/tmp` persists across matrix cells, so the second cell failed at that line.

#### Pinning uv

Rationale:
- `setup-uv@v7` without `version` installs the latest uv on every run, so CI behaviour changed without any commit in this repo. That is how the `UV_FROZEN` defect above went from latent to fatal: the same workflow passed on uv 0.9.30 (observed in a Linux replay) and fails on 0.12.23.
- The workflows depend on uv behaviour that is not covered by a stable contract: the lockfile format (`revision` field, `exclude-newer-span` options written by #923), `uv export` output (current uv no longer writes the top-level `environments` key into `pylock.toml`), and `--frozen` semantics for scripts. `cd-backend` in particular publishes `install/pylock.toml` from a `--frozen` export of a committed lock, so the uv that reads the lock in CD should be one that was validated against it.
- Pinning makes CI and CD reproducible from the commit alone, and turns a uv upgrade into a reviewed change.

Why `0.12.23`:
- It is the version all local validation of this PR ran on (both locks generated and checked, the full `just val`, the `cd-backend` export replay), and the version that wrote the committed `uv.lock` files.
- It is not the latest: the 0.13 line started on 2026-10-09 (0.13.12 at the time of writing). Nothing here was tested on 0.13, so jumping to it inside a layout PR would add an untested variable.

Caveats:
- The self-hosted macOS job has `setup-uv` commented out, so it still uses whatever uv the runner has (follow-up 3).
- Developers' local uv is not pinned. A newer local uv may rewrite `uv.lock` (e.g. a revision bump) on `uv lock`; `just val` will catch a lock that no longer matches its pyproject, but not a purely cosmetic rewrite. A `required-version` in `[tool.uv]` of the locked projects would enforce a floor locally; not done here (part of follow-up 19).
- Bumping: change all five `version:` inputs together (each carries a one-line NOTE saying so), run `uv lock --check` for `python/workspace` and `python/backend` with the new version, and re-run the `cd-backend` export comparison against `install/pylock.toml`.

### Developer workflow: `UV_PROJECT`

*(Obsolete: `UV_PROJECT` is no longer exported anywhere; each package uses its own venv.)*

Without `UV_PROJECT`, `uv run` inside a package treats it as a standalone project and builds e.g. `python/backend/.venv` from `python/backend/uv.lock`, with the released `fiab-core` from PyPI. Before this change only the root `just val`/`just dev` exported it, so `cd python/backend && just test` silently used the wrong venv.
- Every justfile (root and per package) now has `export UV_PROJECT := env("UV_PROJECT", <path to python/workspace>)`, so recipes work from any directory and an externally set value wins. The CD scripts set `UV_NO_PROJECT=1`, which uv gives precedence over `UV_PROJECT` (verified), so CD keeps using its `valVenv`/`buildVenv`.
- `python/backend/README.md` documents the set-up (`uv sync --project python/workspace --extra runtime`) and `--project ../workspace` for direct `uv` invocations; `python/backend/development.md` additionally requires `uv lock` in both `python/workspace` and `python/backend` after a dependency edit, and the `export UV_PROJECT` line in new package justfiles.
- uv has no project-local way to delegate to another project: `[tool.uv]`/`uv.toml` have no such key, and project commands do not read an ancestor `uv.toml`. Direct `uv` invocations inside a package therefore always need `--project ../workspace` or `UV_PROJECT`; see follow-up 16 (direnv).

## Follow-ups (not in this PR)

Ordered roughly by priority.

1. **Org admin: why workflow runs are not scheduled.** Check Actions permissions, run-approval policy, runner availability and any org ruleset added around 2026-11. If a ruleset requires checks on `main`, its context names must match the `ci.yml` job names.
2. **The `python_version` CI matrix is inert.** *(Resolved: `ci.yml` now exports `UV_PYTHON`, and the `fiab-core`/`fiab-plugin-ecmwf` justfiles pin `.python-version` to it for the PEP 723 script checks.)* `python/workspace/.python-version` pins `3.13`, so the first `uv run` after `uv sync --python 3.11` recreates the venv on 3.13 (and drops the `runtime` extra). All CI tests effectively run on 3.13 only. Fix by exporting `UV_PYTHON` for the step; expect 3.11/3.12 failures to surface.
3. **Self-hosted macOS job has `setup-uv` commented out**, so its uv version is whatever the runner has.
4. **Org-level Dependabot / dependency-graph config** still lists `/backend` and `/backend/packages/*`.
5. **Lock pin consistency check** *(obsolete with the workspace removal; each package's lock is now its own source of truth)* between `python/workspace/uv.lock` and `python/backend/uv.lock` (see "Release lock provenance"), until Phase 4 replaces both with one generator. Overlaps with 19.
6. **Metapackage dev group is a hand-maintained copy.** *(Obsolete: the metapackage was removed; each package carries its own dev group.)* Add a check that it is a superset of the union of sibling dev groups; drop `pymetkit` (arrives via the backend). Add that rule to the "creating a new package" instructions in `python/backend/development.md`. The same applies to the other settings the metapackage duplicates by hand: `requires-python`, `environments`/`required-environments` and both `exclude-newer` keys (none of which can be shared via a root `uv.toml`); a check or a consolidation skill/prompt is the realistic route.
8. **`setuptools_scm` in the sibling packages never matches a tag** (`tag_regex` accepts `v`/`d`, component tags are `c`/`p`, and `root = ".."` is not a repo), so dev builds use `fallback_version` and releases rely on `SETUPTOOLS_SCM_PRETEND_VERSION`. Consider a static version owned by Phase 4's `versioning.py`.
9. **Local `fiab-core` on workers is fixed only for `fiab-plugin-test`.** `_local_dist_spec()` duplicates `_detect_editable_install()` from `fiab_core.tools.plugins`; `QubedPluginBuilder` users (`fiab-plugin-ecmwf`, `fiab-plugin-demo`) still install released `fiab-core` on workers. Move the helper into `fiab-core`. `import pathlib` in `fiab_plugin_test/__init__.py` is now unused.
10. **`--no-emit-package fiab-core` (OQ2 Option B) landed in Phase 1** as a bare workflow flag; the reversibility hook from plan step 4.0.1 does not exist yet.
11. **`deployment/v2/Dockerfile-dev` lost its layer caching.** *(Now broken outright: it still copies and syncs `python/workspace`, which no longer exists. See [workspaceRemoval-review.md](workspaceRemoval-review.md), item 1.3.)* There is no `[tool.uv.workspace]`, so `--no-install-workspace` skips nothing: the "deps-only" layer builds all six local packages from a tree without `src/` (non-importable editables), and only the second `uv sync` fixes it. Use explicit `--no-install-package` for the six names and correct the comment. Low priority, A5 deletes v2.
12. **Stale docs.** `ci-repoLayoutAndRelease-plan.md` lines describing `python/pyproject.toml` / `--all-packages` from `python/` (OQ1 decision, Goal, CI step, verification); `deployment-runtimeAndDockerV3-{design,plan}.md` references to `python/.venv` and `backend/.venv` (A1 must use `python/workspace/.venv`). Other change specs in this folder reference `backend/...` paths as of their writing and were not swept. `docs/developer/changeSpecs/README.md` still says `backend/development.md`, and could gain a rule against recording local worktree paths and commit hashes in these docs. `docs/developer/guidelines/launching.md` is linked but does not exist (pre-existing). Most relevant of the unswept specs, because they are active and describe code that moved: `backend-integrationTestSuite.md` and `backend-integrationTestSuite-pocResult.md` (merged with #928/#933, both still say `backend/tests/...`).
13. **Gitignore placement.** Move `python/*/build` and `python/backend/MANIFEST.in` from the root `.gitignore` into per-package gitignores.
14. **Leftovers.** `sed`-stripping of `[tool.uv.sources]`/`[tool.uv.workspace]` in `deployment/ewc/Dockerfile` and `DockerfileMARSRocky` is now a no-op; `mkdir packagesDist` in `cd-core.yml`/`cd-plugins.yml` is a stale name; `PY_ROOT="python"` is inline shell (five places in `ci.yml`, `cd-backend.yml`, `cd-core.yml`, `cd-plugins.yml`) instead of an `env:` block; root `just val` globs `python/fiab-*` and would skip a package with another prefix; `prepareValVenv.sh` exports `UV_PROJECT_ENVIRONMENT` pointing at `buildVenv` while using `valVenv`; `deployment/v2/Dockerfile-dev` hardcodes `UV_PROJECT=/home/fiab/python/workspace`.
15. **Committing PEP 723 script lockfiles** (`uv lock --script`) would make the script checks reproducible; not needed once `UV_FROZEN` no longer leaks.
16. **Explore a committed direnv `.envrc` for developer experience.** *(Largely obsolete: plain `uv run` inside a package now uses that package's venv without any `UV_PROJECT`.)* It could export `UV_PROJECT` and `PATH_add python/workspace/.venv/bin`, so plain `uv run`, `pytest`, `ty` and console scripts (such as the `fiab` CLI planned in A2) work in any shell inside the repo without `just`. Opt-in per developer (`direnv allow`); the justfile exports stay as the baseline that works without it. Points to settle: whether to also create the venv on entry (`uv sync` is slow with `--extra runtime`), interaction with the `FIAB_ROOT`/`.fiab` defaults of `just dev`, and keeping it free of anything CI depends on. Activating the venv manually is the no-tool alternative, but does not help bare `uv run`.
17. **Ignored build artefacts survive branch switches.** Switching from this branch to an older one leaves ignored files (`.venv`, `__pycache__`, `_version.py`, `.fiab`, the `static` symlink) under `python/`, and switching back leaves them under `backend/`. Worth a line in the PR description for other developers, along with `just clean` and removing the leftover (untracked) `backend/` directory after switching to this branch. The same leftovers made `git mv backend python/backend` nest into `python/backend/backend` when redoing the rename in a used checkout, which is why the merge was prepared in a fresh worktree.
18. **CD validation venv vs justfile `UV_PROJECT`.** *(Obsolete: the justfiles no longer export `UV_PROJECT`. Note that `UV_NO_PROJECT=1` in CD is still needed for `uv run` to use the `valVenv`.)* CD relies on `UV_NO_PROJECT=1` taking precedence over the justfile export. When the plan's next step removes `UV_NO_PROJECT=1` from `scripts/cicd`, CD must set `UV_PROJECT` (or use `--active`) explicitly, otherwise `just test` in CD would sync the workspace venv instead of testing the built wheels.
19. **Updating the lock files must not rely on developer memory.** *(Partly obsolete: there is no workspace lock any more, but a dependency edit in one package still needs `uv lock` there, and `just val` only detects a stale lock afterwards.)* Any dependency edit now needs `uv lock` in both `python/workspace` and `python/backend` (seeded consistently, see 5), and `just val` only detects a stale lock after the fact; it does not fix it, and nothing runs it before push. Two locks to remember is worse than the one before this PR. Options to evaluate, possibly combined:
    - a single `just lock` recipe that updates both locks in the right order (workspace first, then backend reusing its pins), so there is one command to remember;
    - a prek hook on changes to any `python/*/pyproject.toml` that runs that recipe (or at least `uv lock --check` for both), so a commit cannot carry a stale lock;
    - dependency update tooling (Dependabot/Renovate) configured for both directories, or for the single generator below;
    - Phase 4's `build_lock.py` owning generation of both locks from one resolution, which removes the second lock as a separately maintained artifact.
    Whatever is chosen should also cover 5 (shared pins agree) and the uv version used to write the locks (see "Pinning uv").
20. **`install/pylock.toml` freshness is not asserted anywhere.** The committed file is only regenerated by `cd-backend` at release time and is already behind the current export command. Also, `.pre-commit-config.yaml` excludes `*pylock.toml` from `check-added-large-files`, so a lock that silently widens (e.g. pulling in the GPU stack) would commit unnoticed. A CI step comparing a fresh `--frozen` export against the committed file (package set and `requires-python`) would catch both.
21. **Missing upper bounds surface per package now.** With standalone packages, a dependency without an upper bound (as in 7) is no longer held in place by one shared lock, so `cd-minor-*` candidate resolution can drift from what CI tested. Add a note to the design's "Lockfile and constraints mechanics" and decide on a bounds policy alongside OQ4 (`constraints.txt`).
22. **CD scripts should be runnable locally** (review comment on the design): too much state is passed via `export` in `scripts/cicd`; the reviewer prefers self-contained just recipes run in sub-shells. Ties in with removing `UV_NO_PROJECT=1` (18) and the `UV_PROJECT_ENVIRONMENT` mismatch (14).
23. **Split `python/backend/development.md`** (review comment on `AGENTS.md`): backend-specific rules vs rules for all Python packages, the latter one level up in `python/`.
24. **Release tags: keep `v`/`c`/`p`** (review comment on the design, answers OQ5): the reviewer expects the per-component tags to remain necessary for standalone version management, which matches the plan's default. Record it as the OQ5 decision.
25. **Answer the open review threads on #926.** All 13 threads from the approving review are unresolved. Mapping: metapackage dev group / `pymetkit` -> 6; root `.gitignore` entries -> 13; splitting `development.md` -> 23; `cd-backend.yml` export flags -> "Release lock provenance" and 10; dropping `UV_NO_PROJECT=1` -> Status, 18 and 22; `{v,c,p}` tags -> 24; locally runnable CD scripts -> 22; leaked worktree paths and commit hashes -> removed here, rule in 12; keeping the metapackage pyproject in sync -> 6; `setuptools_scm` -> 8; "does this conclude Phase 1" -> Status (no); `python/workspace/` placement -> no action.
26. **`cd-core` fails at `fiab-core`'s `just val`.** *(Still open; verified again in [workspaceRemoval-review.md](workspaceRemoval-review.md), item 3.2, where the `env -u UV_NO_PROJECT` fix was verified.)* The PEP 723 script checks from #898 call `uv python find --script`, which uv rejects under the `UV_NO_PROJECT=1` set by `prepareValVenv.sh` (`the argument '--script <SCRIPT>' cannot be used with '--no-project'`, on uv 0.12.23 and 0.13.12 alike). Pre-existing on `main`: #898 landed after the last core release (`c7.0.0.0`), so the next core release fails regardless of this PR. Fix either in the justfile (unset `UV_NO_PROJECT` for that call) or by dropping `UV_NO_PROJECT=1` from the CD scripts (18, 22).

## Validation

### Final branch state (after merging main)

Run on the final code of the branch (everything up to the follow-ups 20-25 commit; later commits only touch this document), from a fresh checkout, uv 0.12.23.

macOS/ARM64, the `ci.yml` `macos` job replayed verbatim for each matrix entry (3.11, 3.12, 3.13):
- `uv sync --frozen --extra runtime --python <v>` and `uv run --frozen prek --all-files` in `python/workspace`, then root `just val`: passed in all three cells, and prek left the tree unmodified. Both `uv lock --check` calls pass; `fiab-core` 415 unit tests plus types conformance (83 valid / 57 invalid cases), `fiab-mcp-server`, `fiab-plugin-demo`, `fiab-plugin-ecmwf`, `fiab-plugin-test`, backend 850 unit and 53 integration tests.
- Every cell ended up running on Python 3.13, confirming follow-up 2.
- `just test-service` in `python/backend`: passed (`platform_status` and the health audit).
- `just dev`: frontend built, backend started, `/api/v1/status` reported all components up and `plugins: ok`, i.e. `localPluginTest`/`localPluginEcmwf` and the artifact catalog loaded via the new relative paths in `example_dev_config.toml`.
- The `cd-artifacts_update.yml` check command, run from the repo root with the in-tree `fiab-core`: passed.

Linux/arm64 (Debian bookworm container, node 24, uv 0.12.23), fresh clone per job:
- `frontend` and `cicd-scripts` jobs replayed verbatim: passed.
- `ubuntu` job: `uv sync --frozen --extra runtime` installed cleanly from the committed lock (Python 3.12, with GDAL headers added so `fiona`/`cartopy` could build from sdist; there are no Linux/arm64 wheels for them), prek passed, the `static/index.html` step ran, and `just val` passed the lock checks and the `fiab-core` and `fiab-mcp-server` suites before the container ran out of disk. The rest of `just val` is the same command sequence that passed on macOS.
- `cd-backend` dry run (the workflow script with clone, upload, commit, tag and push removed): `uv lock --check --project python/backend`, `patchFiabCoreDep`, the frontend and wheel build, and the frozen export passed. The export has the same 140 packages and versions as the committed `install/pylock.toml`, except `dnspython` 2.8.0 -> 2.9.2 and the formatting differences described in "Release lock provenance". The test stage stopped at the `fiona` sdist build (arm64 only, see above).
- `cd-core` dry run: the `fiab-core` wheel build passed; its `just val` runs in the CD `valVenv` without syncing `python/workspace`, which confirms `UV_NO_PROJECT=1` taking precedence over the justfile `UV_PROJECT` in CD. It then fails at the PEP 723 script checks, see follow-up 26 (pre-existing on `main`).
- `cd-plugins` dry run: the `fiab-plugin-ecmwf` wheel build passed; the test stage stopped at the `fiona` sdist build (arm64 only).

Static checks only: every `COPY` source in `deployment/ewc/Dockerfile`, `DockerfileMARSRocky` and `deployment/v2/Dockerfile-dev` exists (apart from the build output `frontend/dist`); the `bigtest.yml` working directory exists. The release image built by `cd-docker.yml` does not use any file changed here.

Not covered: Linux/amd64 (the platform of the GitHub-hosted `ubuntu` job and the CD workflows), the CD test stages after the build and export, `fiab-plugin-test`/`fiab-plugin-demo` in CD, the `cli` job (no changes under `cli/`), Docker image builds, `bigtest.yml`, and any actual CI run.

### Before merging main (on the original base)

- `uv run --project python/workspace prek --all-files`: passed (YAML, large-files, merge-conflict, `ruff check`, `ruff format`).
- Workspace `ty check` + unit tests across all 6 packages: passed (`backend`: 849 unit tests; `fiab-plugin-test`: 27 tests; plus `fiab-core`, `fiab-mcp-server`, `fiab-plugin-demo`, `fiab-plugin-ecmwf`).
- Backend integration tests: `test_blueprint.py` + `test_schedule.py` passed (46 passed), plus the remaining 7 integration tests passed in the full `just val` run.
- Isolated wheel builds (`uv build --wheel` with no `UV_NO_PROJECT=1`): succeeded for all 6 packages independently (`fiab_core`, `fiab_mcp_server`, `fiab_plugin_demo`, `fiab_plugin_ecmwf`, `fiab_plugin_test`, `forecast_in_a_box`).
- Linux/arm64 container replay (Debian bookworm, uv 0.9.30, Python 3.12): frozen workspace sync installed cleanly from the committed lock; `fiab-core` and `fiab-plugin-test` val and the `scripts/cicd` suite (79 tests) passed; no committed symlinks or case-only path differences. The backend suite, prek and amd64 were not covered.
