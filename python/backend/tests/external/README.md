# External contract checks

This folder checks that third party services which the backend depends on uphold their contract.
Nothing here tests code of this repository in isolation: the checks call real, external endpoints.

The integration tests (`tests/integration`) replace such services with fakes serving static data.
The checks here are what keeps those fakes honest: each one verifies that the real service still
returns data compatible with the static data used by the fake.

Checks are standalone python scripts, not pytest tests. They do not start the backend. They import the
relevant module of the installed `forecastbox` package and call it with the default configuration.

Run with `just test`. Requires the `forecastbox` package installed in the active environment and network access.
It is *NOT* run by `just val` in `backend/`, as some of these external services may be rate limited
or have response times unsuited to a matrix-based CI suite or agent eagerly awaiting test results.
It is only run before release, by the `cd-backend.yml` and `cd-major.yml` workflows, via the `test-release` recipe of the backend justfile.

## Contents

* `github_releases_snapshot.json` -- static response of the GitHub releases endpoint, served by the fake in
  `tests/integration/conftest.py`
* `check_github_releases.py` -- checks that the default `releases_endpoint_url` works with
  `forecastbox.domain.admin.get_most_recent_release` and returns data matching the snapshot
