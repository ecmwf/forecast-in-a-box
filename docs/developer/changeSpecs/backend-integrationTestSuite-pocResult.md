# Backend Integration Test Suite -- Proof of Concept Result

Companion to [backend-integrationTestSuite.md](./backend-integrationTestSuite.md). Read that document first; this one records what the prototype
did, what it deliberately left out, what turned out to be missing from the spec, and how to continue.

## 1. What was built

An isolated prototype of option A2 (standalone scenario runner), with no change to the existing codebase and none to `backend/tests/integration`.

* Run with `just test-service` (in `backend/`), eg `just test-service -k platform_status --workers 2`. It is `uv run python -m tests.runner`.
  The recipe is not part of `just test` or `just val`, and CI does not run it yet.
* Runner code: `backend/tests/runner/`. Scenarios: `backend/tests/service/scenario_*.py`.
* One scenario exists: `platform_status` (Axis E). A full run takes about 9s, of which about 8s is backend startup and about 0.5s is shutdown.
* `uv run ty check` in `backend/` covers the new code and is clean. `ruff` and `prek` pass.

### Module map

| Module | Role | Dependencies |
|---|---|---|
| `spec.py` | `ScenarioSpec`, structured docstring header parsing (D1), consistency check of header against spec | stdlib |
| `discovery.py` | load `scenario_*.py` by path, validate, select with `-k` (substring or glob) and `--tag` | stdlib |
| `context.py` | `ScenarioContext`: own user (registered on first use), admin client if declared, tmpdir, logger, `ctx.step`, `ctx.wait_until` | httpx |
| `http.py`, `waits.py` | client construction (finite timeouts enforced by a request hook), deadline-based `retry_until` | httpx |
| `executor.py` | shared phase on worker threads, then exclusive phase serially, per-scenario deadline watchdog, `--repeat`, `--shuffle --seed` | stdlib |
| `results.py`, `report.py` | result types, summary table, failure details, junit xml | stdlib |
| `audit.py` | post-suite health audit (B5), reported as the result `health_audit` | httpx |
| `supervisor.py`, `guard.py` | backend lifecycle (B1, B2, B8), fake registry thread, leftover sweep | psutil, imports nothing from `forecastbox` |
| `fake_registry.py` | fake artifact registry in a runner thread | stdlib |
| `notifications.py` | websocket helper | websockets |
| `__main__.py` | CLI | |

### Choices made, per axis

* **A2.** Implemented: discovery, the shared-then-exclusive phases on threads, steps, per-scenario deadlines with a `faulthandler` stack dump
  (the thread is abandoned and a replacement worker started), the global suite deadline (`--suite-timeout`, kills the process group and `os._exit(3)`),
  `-k`, `--tag`, `--repeat`, `--shuffle --seed`, `--list`, junit XML (`--junit`), a summary table, attach mode (`--url`).
  Not implemented: the assertion-rewriting hook (assertions carry explicit messages instead), a notification helper bound to the context (it is a plain function).
* **B1.** The backend is `python -m forecastbox.entrypoint.main` in a new session, configured only by `FIAB_ROOT` and `fiab__*` environment variables
  built by the runner. Stop is: SIGTERM, bounded wait, SIGKILL of the whole group, verify the group is empty (with a 3s grace for descendants to exit).
* **B2.** One pipe-based lifeline for both Linux and macOS instead of `PR_SET_PDEATHSIG` (see 2.3). Plus a start-of-run sweep of leftovers of dead runners.
* **B5.** Without log line inspection. Checks: no monitored failures in `/status`, all managed threads alive and without uncaught exceptions, execution
  manager healthy, shutdown within 20s, exit code 0, process group empty afterwards.
* **B8.** `max_concurrent_jobs` equals `--workers`, `launch_browser=false`, test plugin and fake registry wiring, no external URLs reachable. The static
  directory part is not done (see 3).
* **C.** Shared in parallel, then exclusive serially, no lock. The runner derives the phase from `SPEC.exclusive`.
  Each scenario gets its own user `scn-<name>-<uuid>@somewhere.org`.
* **D1.** Header keys `Journey`, `Actors`, `Class`, `Covers`, `Not here` are required, and `Class` and `Actors` are checked against `SPEC`. `Covers` ids are
  free-form (no catalogue).
* **F1.** Only. The fresh backend per invocation. Attach mode exists as a by-product of the largeE2E requirement, but is untested.
* **P2.** Plain dicts and JSON, no `forecastbox` or `fiab_core` import anywhere in the runner or the scenario.
* **Tradeoffs.** Concurrency over determinism, few long scenarios, own runner over pytest similarity, no strict gate, contract fidelity.

## 2. Issues encountered that the spec did not describe

Worth addressing before treating this as a mature solution.

### 2.1 `previous_cleanup()` kills a process guard (new aspect of F4)

`launch_all` stops every process with the same executable and the same `FIAB_ROOT` that is not itself or its direct child. A supervising guard process
run by the same interpreter with `FIAB_ROOT` in its environment is therefore killed by the backend it started. The prototype works around it:
the guard receives the root as `FIAB_SERVICE_ROOT` and sets `FIAB_ROOT` only for its child. This is fragile and relies on the exact filter in
`procs.py`. Options: make `previous_cleanup` opt-out through an environment variable (a one-line product change), or skip it entirely when the
supervisor owns the lifecycle.

### 2.2 `forecastbox.entrypoint.main` is not a clean supervised unit

* It starts the real backend in a `forkserver` child and installs its SIGTERM handler only after `launch_all` returns, so a SIGTERM during startup
  is not handled gracefully.
* Startup failures are visible only in the backend log (exit code 241 was seen when the guard was killed). The runner reports the exit code and the
  log path, nothing more.
* The whole stdout and stderr of the backend goes to `backend.log` in the suite root. This was the minimum needed to avoid the pipe-hang problem and
  is not B4: no artifact directory, no tail on failure, the fake registry has no log.

### 2.3 Lifeline design differs from the spec

`PR_SET_PDEATHSIG` signals only the direct child, which would leave cascade orphans, and fires when the creating thread dies. The guard process owns
the group and sends SIGKILL to it on EOF of a pipe, which works the same on Linux and macOS. Verified on Linux: SIGKILL of the runner leaves no
process behind, SIGTERM of the runner stops the backend. Not verified on macOS.

### 2.4 Verified assumption: cascade does not leave the process group

On Linux, the entrypoint, forkserver, gateway, controller and workers all stay in the group of the guard. This removes one of the "assumptions not
fully verified". The check on macOS and for a job-running scenario (executor processes) still has to be done once job scenarios exist.

### 2.5 Descendants outlive the entrypoint briefly

Right after the entrypoint exits, the process group may still contain exiting descendants for a short time. One run without the grace period
reported a false "process group is not empty". The audit now waits up to 3s.

### 2.6 Side effects remaining on the developer environment

* `src/forecastbox/static` is symlinked to a placeholder when missing, as in the old suite (F9). Removed on a normal stop, but a SIGKILL of the runner
  leaves it behind. It is harmless (it is git-ignored) but shadows a real frontend build, since the real build also wants this path.
  The proper fix needs a product-side configuration for the static directory (B8).
* The test plugin install goes through the API as before, hence through `uv pip install -e` into the active venv.
* The unreachable `releases_endpoint_url` is pointed at the fake registry (which answers 404), and `model_repository` too. The `ecmwf` field of
  `/status` is therefore `down`. No scenario should rely on that field.

### 2.7 Typing friction

`ty 0.0.2` does not handle `Callable[[Any], T | None] -> T` helpers, so `retry_until` and `wait_until` are typed `Any`. Scenario code receives untyped JSON
anyway, but a typed variant would be preferable once `ty` is upgraded.

### 2.8 Things the new design makes visible

* A watchdog timeout abandons a stuck thread. Its client cleanup and tmpdir removal happen only if the thread ever returns. Because the process ends
  after the audit, this is acceptable, but `--repeat` with many hangs would exhaust memory.
* The step name of a timeout is the step that was active when the deadline passed, which is exact only for scenarios that use steps consistently.
* User emails embed the scenario name. Names with characters invalid in emails would fail the registration.
* Everything the scenarios do through the api counts as one user per scenario execution; with `--repeat` there are many users. Nothing cleans them up.
* Registration is not rate limited in the backend, but the first registered user becomes admin. In attach mode the admin must already exist
  and its credentials be given (`--admin-email`, `--admin-password`, or `FIAB_SERVICE_ADMIN_EMAIL` and `FIAB_SERVICE_ADMIN_PASSWORD`).

## 3. Deliberately not done

Out of scope by instruction:

* B4 (logs to files in an artifact directory, tail of failing scenario) and B6 (request attribution). See section 5.
* B5 log line inspection. See section 5.
* The Axis C lock. It is not expected to be implemented.
* Axis D capabilities (the catalogue and the `Covers` validation), D2 and D3. They are not currently planned at all.
* Axis F: F2 and F3 are not currently planned. F2 (attach) exists in the code only as the basis of largeE2E use.
* Migration of any other scenario, and any change of `backend/tests/integration`. The existing suite continues unchanged in `just test` and CI.

Avoided because they would require changing the existing codebase:

* A configurable static directory (B8). The symlink into `src/forecastbox/static` remains (2.6).
* Disabling `previous_cleanup` (2.1) and a cleaner supervised entrypoint (2.2).
* Pre-installed test plugin (3.6 startup tuning). The install through the API remains; startup stays at about 8s.
* A faked GitHub releases endpoint (F7). `/admin/release` is simply not exercised by any scenario; the endpoint URL is pointed at a local server so
  nothing leaves the machine.
* The OpenAPI snapshot unit test that accompanies P1. Not needed with P2.
* CI integration: no workflow was added or changed, and `just val` does not run `test-service`.

Not done for lack of need yet:

* A shared-phase check that a scenario honours its Class (for example detection of global state mutation by a shared scenario). The runner trusts the header.
* A macOS run of the runner.
* A test of attach mode against a manually started backend.

## 4. Sketch of unifying with largeE2E

largeE2E (`backend/tests/largeE2E`) already has the same shape: discovery of `case_*.py`, `run(client)`, plain dict payloads, `retry_until`, a
backend that it does not own, and `uvx --with httpx` as its environment. The prototype was written so that the core can serve it.

1. **Package placement.** The runner core (`spec`, `discovery`, `context`, `http`, `waits`, `executor`, `results`, `report`, `audit` live checks) needs
   only `httpx` and the standard library. `supervisor` (psutil, forecastbox on the path), `notifications` (websockets) and `fake_registry` are imported
   by their users only. The only place that must stay lazy is the supervisor import in `__main__.py`, which already is. To run it from `uvx --with httpx`,
   put `backend/tests` (the directory containing `runner`) on `PYTHONPATH` and run `python -m runner` from there; the relative imports inside the package
   make that work. This means scenarios currently import `tests.runner...` and would import `runner...` for largeE2E; decide one import root
   (suggest moving to `runner` as a top-level name with a one-line `sys.path` addition in the justfiles) before migrating.
2. **Scenario format.** Convert `case_*.py` to the `SPEC` plus `run(ctx)` plus header form. Use `--pattern 'case_*.py'` and `--scenarios` to point at
   the directory. Class is `shared` for all current cases, unless a case must not run concurrently with another.
3. **Backend ownership.** largeE2E runs with `--url` (attach mode, default `http://localhost:8000`; note the runner adds the `/api/v1` prefix itself, while
   largeE2E's `base_url()` includes it). `wait_for_backend_ready` becomes a runner step before the shared phase (a hook on `Environment`, or a
   `--wait-ready` flag using `plugins == ok` and `cascade == up`). The start and stop scripts in `largeE2E/scripts` remain separate; the supervisor is not used.
4. **Helpers.** `largeE2E/common.py` helpers keep their domain role (`find_plugin_id`, `resolve_checkpoint`, `ensure_model_downloaded`, `create_and_submit_run`,
   `ensure_run_completed`, ...). Move the generic ones (`retry_until`, logging setup) to the runner, switch the attempts-times-sleep signature to the
   deadline-based one (the largeE2E deadlines in seconds are `attempts * sleep`, eg 900 * 2s), and have the domain helpers take a context or a client.
   The domain helpers that service scenarios will need too (run creation, run completion, download) should live in a shared module of the runner package
   (suggested `runner/helpers`), not in either suite.
5. **Users and auth.** largeE2E assumes a backend with `passthrough` or an existing user. Add a `ctx` mode "use this account" (credentials by option)
   in addition to registering a fresh user, and decide the same for `domain_allowlist_registry`.
6. **Timeouts.** Scenario timeouts of hours (model downloads) fit the per-scenario deadline. The suite deadline default of 600s has to be raised there.
   The finite-timeout hook on clients must be kept: largeE2E requests use explicit timeouts already.
7. **Concurrency and result handling.** largeE2E cases are slow and I/O-bound, hence suited to the shared phase. Workers default to 4, which may
   be too high for a backend running real forecasts, so the largeE2E recipe should pass `--workers` explicitly.
8. **Reporting.** `case_*` results use the same summary and junit output. The health audit applies with `--url` but only its live part.
9. **Migration order.** Keep both runners until one case (suggest `case_scheduledJob`, a placeholder) runs on the new runner against the CI backend, then
   move the others, then delete `run_scenarios.py`.

## 5. Decisions and open questions

### 5.1 Deferred on dependencies in the backend

* **B6 (request attribution)** requires that the backend first supports trace ids in the Open Telemetry style. That is not yet specified but is going to
  happen. The runner will then send a trace id per scenario and step. Until then no header is sent.
* **B4 (logs to files, per-scenario extraction)** requires integration with Open Telemetry log collection. The same applies to the log line inspection
  of B5, which needs structured, filterable backend logs. Both build on the B6 trace ids. Until then the backend log is a plain file in the suite root.

### 5.2 Open questions and future concerns

* **Exit code for a failing audit.** The audit currently shares the failure exit code with scenarios. Whether a failing shutdown should block a merge
  while scenarios are green is a policy question (compare "Gate strictness" in the spec).
* **Startup time.** About 8s of fixed cost dominates a one-scenario run. The spec's 3.6 ideas (pre-installed plugin) need product configuration.
  The per-phase costs of the 8s were not profiled.
* **Concurrent runs on one host.** Two runners at once use separate roots and ports, so they do not collide. The static symlink and the shared venv
  installation of the test plugin do. The sweep deliberately only touches roots of dead runners.
* **Window of the sweep.** It reads the environment of other processes, which fails for other users and for most processes on macOS
  without privileges; those are skipped silently.
* **Worker abandonment.** See 2.8; a hard-hung thread keeps its HTTP connections. If it becomes common, run scenarios in processes instead of threads
  (the spec's note about CPU-bound scenarios points the same way).
* **Scenario import root.** Scenarios import `tests.runner...`, which works because `backend/` is the working directory and `tests` is a namespace
  package. Moving scenarios or the runner makes this the first thing to break (see 4.1).
* **Assertion messages.** Without pytest's assertion rewriting, a bare `assert a == b` reports only the failing line in the traceback. Either
  enable the rewrite hook for scenario modules or require messages in review.
* **Per-scenario process isolation of global module state** is not needed today, since scenarios share nothing but the runner and the `httpx` library.
* **Websocket authentication.** `connect_notifications` passes the client's cookies; whether the notification endpoint requires or ignores them was not
  checked, the old suite connected without credentials.
* **Gateway concurrency.** `max_concurrent_jobs` is set to the worker count, which was not validated since `platform_status` runs no jobs.
* **Review rule E4 and the E1 placement rules** were not added to `backend/development.md`; this should be done once the suite replaces the old one.
