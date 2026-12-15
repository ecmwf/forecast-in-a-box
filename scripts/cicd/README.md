# scripts/cicd

Shell helpers for the release workflows in `.github/workflows/cd-*.yml`. All scripts are bash. See
[docs/developer/cicd.md](../../docs/developer/cicd.md) for what a release does.

## Structure

- `release.sh` -- the entrypoint, `release.sh <component> <mode> [version]`. Each workflow invokes it once, and
  `just release <component>` invokes it locally in `dry` mode. It defines the components (which packages, tags and
  test dependencies) as compositions of the functions from `scripts.sh`.
- `scripts.sh` -- pure bash functions, no side effects at source time. Add new reusable logic here. The phases are:
  - versions and tags: `readVersion`, `nextVersion`, `setVersion`, `validateTagFree`, `nextArtifactsTag`,
    `patchFiabCoreDep`
  - build and test: `buildDists`, `exportPylock`, `pylockVersion`, `wheelPath`, `testDists`
  - publish: `uploadPypi`, `commitTagPush`
- `test_scripts.sh` -- the test suite. Run with `just val-cicd-scripts`.
- `test_mocks/` -- mock executables (`git`, `uvx`) prepended to PATH during tests. Each mock records every call to
  `$MOCK_CALLS_FILE` and returns data controlled by `MOCK_*` environment variables (see each mock for details).

## Design principles

- Functions in `scripts.sh` must be pure (no side effects when the file is sourced), take package directories and
  versions as explicit arguments, and must not export anything into the caller's environment. `testDists` runs in a
  subshell for that reason.
- No `UV_NO_PROJECT`: the tests of a released wheel use the package's own justfile (`test`, and `test-release` if
  defined), with `uv run` pointed at a prepared venv via `UV_PROJECT_ENVIRONMENT`, `UV_NO_SYNC` and `UV_NO_SOURCES`.
- Functions which change files stage them in git, so that the release commit contains exactly the staged changes.
- Only the `publish` mode uploads to PyPI or changes the remote repository.

## How to add a function

1. Add it to `scripts.sh` with a comment block explaining args and behaviour.
2. If it is pure logic (no uv), add a `test_<function_name>()` block in `test_scripts.sh` using the existing
   assertion helpers (`assert_eq`, `assert_contains`, `assert_fails`, `assert_succeeds`, etc.), and call it in the
   "Run all tests" section at the bottom. Functions which build, test or export via uv are exercised end to end by
   `just release <component>` instead.
3. Run `just val-cicd-scripts` and confirm all tests pass.

## Caveats

- `git tag -l <pattern>` in the mock returns `$MOCK_GIT_TAGS_LIST` verbatim without filtering. Set the variable to
  only the tags that the real git would return for the given pattern.
- `set -uo pipefail` is active in the test runner, functions under test inherit it.
- `just release` works on a worktree of `HEAD`, uncommitted changes are not part of the rehearsal.
