# Log Persistence -- Change Spec

Status: proposal, step 2 of the changeSpecs workflow (detailed plan, awaiting human input on the open questions at the end).

Scope: `python/backend` (primarily), a one-line change in `frontend`, docs. No changes to `earthkit-workflows` (cascade) are required.

## 1. Goal

Make the logs of the backend and of everything it spawns survive a backend restart, such that `GET /api/v1/run/logs` returns a meaningful bundle for any run whose logs are still on disk, regardless of which backend process executed it. Bound disk usage via a periodic rotation task.

Concretely:

* one configured log root directory shared by all backend runs (no per-run temporary directory),
* the root is read from the config exactly once per backend process; the `FIAB_BACKEND_LOG_DIRECTORY` envvar is removed,
* file names carry enough identity (backend session, gateway launch, job id) that the bundle selection is a deterministic lookup, with a time-based fallback,
* a managed maintenance thread deletes old files by age (default 7 days) and by count (default 1024).

## 2. Current State

### 2.1 Where the log directory comes from

* `entrypoint/bootstrap/launchers.py::launch_backend` (runs in the forkserver child spawned by `entrypoint/main.py` or `entrypoint/bootstrap/service.py`) calls `entrypoint/bootstrap/config.py::init_logging_base(config)`.
* `init_logging_base` does `mkdtemp(prefix=f"fiabLogs-{YYYY-MM-DDTHH}")` in the system temp dir, or `mkdtemp(prefix=YYYY-MM-DDTHH, dir=cascade_logging_base)` when `config.cascade.gateway.startup_params.cascade_logging_base` is set. It exports the path as `os.environ["FIAB_BACKEND_LOG_DIRECTORY"]` (`utility/config.py::BACKEND_LOG_DIRECTORY_ENV`).
* A NOTE there explains why the directory is not put into the config: the config can be persisted at runtime (admin `PATCH /admin/settings` -> `config.save_to_file`), and a temp dir must not end up in `config.toml`.
* `launch_backend` then calls `setup_process(stdout=True, log_path=<dir>/backend.logs.txt)`.

Note: when `cascade_logging_base` is set, logs already persist under a fixed parent (one subdirectory per backend run). Only the lookup is missing.

### 2.2 Consumers of the directory (all in the backend process itself)

| Consumer | Code | What it does |
| --- | --- | --- |
| backend logger | `launchers.py::launch_backend` | `FileHandler` on `<dir>/backend.logs.txt` (+ stdout) |
| local gateway | `domain/gateway/service.py::launch_gateway` | `get_backend_log_directory()`, passes `path_base=<dir>/` to the gateway process (or `None` when `FIAB_LOGSTDOUT=yea`), stores `LogDirectory` in the `LocalProcess` connection |
| lens | `domain/lens/manager.py` (~L185) | `get_backend_log_directory()`, redirects skinnywms stdout/stderr to `<dir>/lens.<instance_id>.{stdout,stderr}.txt` |
| logs bundle | `domain/run/logs.py::build_logs_archive` | `get_logs_directory()` (only for `LocalProcess` gateway), zips `backend.logs.txt`, `gateway*`, `job_<id>*`, `lens*` |

The envvar is inherited by every child process (gateway, cascade processes, lens), but nothing outside the backend process reads it (checked: backend, plugins, cli, mcp server, scripts).

### 2.3 File naming per process (local gateway)

Cascade logging (`cascade/deployment/logging/__init__.py`) derives file names from `LoggingConfig.path_base` plus accumulated context (`withContext` appends `<ctx>.`) plus role, as `<path_base><role>.logs.txt` (and `.stdout.txt`/`.stderr.txt` for workers).

| Process | Spawned by | File(s) |
| --- | --- | --- |
| main launcher | user / fiab.sh / systemd | stdout only (`setup_process()`) |
| backend | main, forkserver | `backend.logs.txt` + stdout |
| gateway | backend, `_get_mp_ctx().Process` | `gateway.<local YYYY-MM-DD_HH-MM-SS>.logs.txt` (`cascade.gateway.server.roleLoggingStr`, gateway-host local time) |
| controller | gateway, `subprocess.Popen` (`spawning/local.py`) | `job_<jobId>.controller.logs.txt` |
| executor / shm / dsr | controller (fork) | `job_<jobId>.host_<i>.{executor,shm,dsr}.logs.txt` |
| worker | executor | `job_<jobId>.host_<i>.worker_<w>.{logs,stdout,stderr}.txt` |
| lens (skinnywms) | backend, `subprocess.Popen` | `lens.<uuid>.{stdout,stderr}.txt` |
| warmup | fiab.sh | stdout only |
| remote gateway + jobs | ssh on remote host | remote `<cascade_logging_base or /tmp/>fiabLogs<uuid>.` -- not reachable by the bundle today |

`jobId` is a `uuid4` (dashes, no dots). With a 1-host / 8-worker job this is `1 + 3 + 3*8 = 28` files per job.

### 2.4 Who assumes something about the directory content

* `domain/run/logs.py::build_logs_archive`: assumes the directory contains exactly one backend run, so it takes `backend.logs.txt`, *every* `gateway*` and *every* `lens*` file. In a shared directory this would bundle every historical gateway and lens log. It also assumes the fixed name `backend.logs.txt` -- in a shared directory consecutive backends would append to the same file (FileHandler default mode `a`), which breaks "one file per backend run".
* `build_logs_archive` wraps the whole listing loop in one `try`, so a single failing file (eg deleted by rotation between `listdir` and `zf.write`) aborts adding all remaining files.
* `build_logs_archive` returns no logs at all (not even the backend log) for remote/unmanaged gateways, because the directory is obtained via the gateway connection.
* frontend `frontend/src/features/executions/utils/run-logs.ts`: classifies archive entries by *archive name*: `^job_[^.]+\.(.+?)(?:\.logs)?\.txt$` is the "run" group, `db_entity.json`, `gw_state.json`, `logs_directory.error.txt` are "details", everything else is "server". So archive names of job files must keep starting with `job_`. Disk names are free.
* `tests/unit/domain/run/test_logs.py`, `tests/unit/entrypoint/test_config.py`, `tests/unit/domain/gateway/test_service.py`, `tests/integration/test_blueprint.py` (expects exactly 14 archive entries), frontend tests/mocks use `backend.logs.txt` as a fixture name (fine as fixture).
* `docs/troubleshooting.md`, `docs/userGuide.md`: describe `/tmp/fiabLogs<something>`.
* Nothing else lists or parses the directory. `cascade` never reads it either; it only writes into `path_base`, which "is expected to have been created beforehand".

### 2.5 Runtime config mutability

`routes/admin.py::update_settings` overwrites `config.backend`/`config.cascade` in place at runtime. Any code that reads a log-directory config field lazily (on gateway restart, on lens start, on bundle build) could therefore observe a different value than the one the backend file handler was opened with. This is the main hazard of "just read the static config field everywhere", see section 4.

### 2.6 Existing maintenance thread pattern

`domain/maintenance/garbage_collector.py` is a long-lived thread registered in `entrypoint/initializers.py::_register_garbage_collector` (`ConcurrentThreads.DatabaseGarbageCollector`, stage 2), with an immutable pydantic status model swapped on update, a `threading.Event` wake, a stop request hook, and an admin trigger (`routes/admin.py::trigger_cleanup_endpoint`). It never runs at startup; interval is 3h.

## 3. Target Design Overview

### 3.1 Concepts

* **Log root**: a single directory, resolved from config once per backend process.
* **Log session**: one backend process lifetime. Identified by `LogSessionId = "<YYYYmmddTHHMMSS>Z-<6 hex>"` (UTC start time + random suffix), eg `20260515T101112Z-3fa9c1`. Lexicographic order equals chronological order.
* **Gateway launch**: one local gateway process lifetime within a session (the gateway can be stopped/started via `routes/gateway.py`). Identified by `GatewayLaunchId = "gw<NN>-<YYYYmmddTHHMMSS>Z"` (per-session counter + UTC launch time), eg `gw01-20260515T101113Z`.

### 3.2 File naming in the root (flat, no subdirectories)

| File | Disk name |
| --- | --- |
| backend | `<sid>.backend.logs.txt` |
| lens | `<sid>.lens.<instance_uuid>.{stdout,stderr}.txt` |
| gateway | `<sid>.<gwid>.gateway.<cascade local ts>.logs.txt` |
| job files | `<sid>.<gwid>.job_<jobId>.<role...>.{logs,stdout,stderr}.txt` |

The gateway and job names come for free from cascade by passing `path_base = f"{root}/{sid}.{gwid}."` to the gateway -- no cascade change needed. Consequences:

* a job file's name tells exactly which backend session and which gateway launch ran it,
* a gateway file's name tells its session and its UTC launch time,
* session start time is encoded in every name; session end time is approximated by the mtime of `<sid>.backend.logs.txt`.

Parsing regex (single source of truth in `utility/logs.py`):

```
SID   = r"(?P<sid>\d{8}T\d{6}Z-[0-9a-f]{6})"
GWID  = r"(?P<gwid>gw\d{2,}-\d{8}T\d{6}Z)"
backend: ^{SID}\.backend\.logs\.txt$
lens:    ^{SID}\.lens\.(?P<lens>[^.]+)\.(stdout|stderr)\.txt$
gateway: ^{SID}\.{GWID}\.gateway\..+\.txt$
job:     ^{SID}\.{GWID}\.(?P<arc>job_(?P<job>[^.]+)\..+\.txt)$
```

Anything not matching is "foreign": never bundled, never counted, never deleted.

### 3.3 Config

New nested model on `BackendSettings` (all fields defaulted, backwards compatible):

```python
class LogSettings(FiabBaseModel):
    directory: str | None = None
    """Root directory for all log files of all backend runs. When unset, ... (see resolution below)"""
    max_age_days: int | None = Field(default=7, ge=1)
    """Log groups not modified for longer than this are deleted. None disables age-based rotation."""
    max_file_count: int | None = Field(default=1024, ge=1)
    """Upper bound on the number of fiab log files in the directory. None disables count-based rotation."""
    rotation_interval_seconds: float = Field(default=3600, gt=0)

class BackendSettings(FiabBaseModel):
    ...
    logs: LogSettings = Field(default_factory=LogSettings)
```

Env form: `fiab__backend__logs__directory=/var/log/fiab`.

Resolution of the root (function `resolve_log_root(config) -> pathlib.Path` in `utility/config.py`, next to the settings):

1. `config.backend.logs.directory` if set,
2. else, if the gateway is `LocalGateway` and `startup_params.cascade_logging_base` is set, that (legacy behaviour: admins who set it keep their logs where they expect them; for `RemoteGateway` this field is a *remote* path and must not be used locally),
3. else the default. This spec proposes `fiab_home / "logs"` instead of `/tmp/fiabLogs` -- see the first open question for the reasoning. If you decide for `/tmp/fiabLogs`, only this line changes.

The doc of `GatewayStartupParams.cascade_logging_base` is updated: for local gateway it is a legacy fallback for the root; for remote gateway its meaning is unchanged.

`LogSettings.validate_runtime()` (picked up by `pydantic_recursive_collect`): if `directory` is set it must be absolute, and either exist as a writable directory or have an existing parent. This gives a readable error in the main process before forking, instead of a `FileHandler` crash in the backend child.

## 4. Consistency of the Logging Configuration Across Processes

Question: after the refactor, do all processes launched by this backend still log consistently?

Answer: yes, provided the following discipline, which is the core of the design:

* The root is read from config **exactly once**, in `launch_backend`, and frozen into a process-global immutable `LogSession` (`utility/logs.py`). No code other than `init_log_session` reads `config.backend.logs.directory` or `cascade_logging_base` for local logging. Everything else asks `get_log_session()`. This replaces the envvar with a process-local constant and keeps the property the envvar had: a runtime admin `PATCH` of the config cannot split the logs of one backend run across two directories. A changed directory takes effect on the next backend start (documented in the field docstring).
  * Rotation parameters (`max_age_days`, `max_file_count`, interval) are read live on every pass; changing them at runtime is harmless.
* The config value itself is consistent between main and backend: `main` exports the config via `export_recursive` before forking, and both use the same `fiab_home` (inherited `FIAB_ROOT`), so the default resolves identically.

Per process:

| Process | How it gets its destination | Change |
| --- | --- | --- |
| main launcher, warmup | stdout only | none |
| backend | `LogSession.backend_log_path()` | name changes to `<sid>.backend.logs.txt` |
| local gateway | explicit `path_base` arg to the spawned process (forkserver/spawn, so module globals are *not* inherited -- the arg is the only channel, as today) | `path_base` gains `<sid>.<gwid>.` |
| controller/executors/workers | cascade propagates `path_base` + `withContext` | none (names inherit the prefix) |
| lens | `LogSession.lens_log_paths(instance_id)` in-process | name gains `<sid>.` |
| uv/pip, ssh tunnel, nvidia-smi | output captured and logged by the backend logger | none |
| remote gateway | remote path from `cascade_logging_base` | none (out of scope) |

`FIAB_LOGSTDOUT=yea` keeps its meaning (gateway and cascade log to stdout; backend still also writes its file).

Pre-existing inconsistency, unchanged by this refactor: the backend uses the older `cascade.executor.config.logging_config` dict while cascade processes use `cascade.deployment.logging.defaults`; the line format is identical, the logger levels differ slightly (eg `cascade.ygg`). Optional follow-up: build the backend dict via `cascade.deployment.logging.as_dict_config` plus our file handler.

Multi-host local-gateway infra (ssh cluster / slurm via local gateway): remote executors write to `path_base` on their own host. Same as today (today the temp dir does not exist there either); with a fixed root an admin can at least pre-create it or use a shared FS.

## 5. What Could Go Wrong (and the mitigation in this plan)

1. **Name collisions in a shared root** -- `backend.logs.txt` and `lens.*` currently rely on directory isolation. Mitigation: `<sid>` prefix on everything we name; cascade names inherit the prefix through `path_base`.
2. **Bundle over-inclusion** -- current `startswith("gateway")`/`startswith("lens")` would ship all history. Mitigation: new selection algorithm (section 7).
3. **Runtime config mutation** -- see section 4. Mitigation: `LogSession` snapshot.
4. **Rotation deleting files that are being written** -- on Linux unlink of an open file succeeds and the writer keeps writing into an orphan inode, silently losing logs. Mitigation: never delete the current session's files; never delete a group modified within a grace period (covers orphaned processes from a previous unclean run, and other backends sharing the root).
5. **Rotation deleting foreign files** -- the root is admin-configurable (could be pointed at `$HOME` or `/var/log`). Mitigation: only files fully matching the fiab regexes, only directly in the root (no recursion), only regular files (`DirEntry.is_file(follow_symlinks=False)`).
6. **Shared root across OS users / FIAB_ROOTs** (relevant if the default is `/tmp/fiabLogs`) -- first user creates the directory with their umask; a second user's backend fails to open its `FileHandler` and does not start. Parallel integration-test backends (each with its own `FIAB_ROOT`) would share and rotate each other's files. Mitigation: default under `fiab_home` (see open questions); grace-period protection otherwise.
7. **Race between bundle and rotation** -- a file disappears between scan and zip. Mitigation: per-file try/except in the bundle, recorded in the selection manifest.
8. **Unbounded current-session backend log** -- an operational backend running for weeks has one ever-growing `FileHandler` file that rotation must not touch, and that the bundle ships whole (frontend refuses files > 100 MiB). Not solved by this plan, see open questions.
9. **Legacy directories** -- `fiabLogs-*` / `<YYYY-MM-DDTHH>*` subdirectories from older versions (and inside a legacy `cascade_logging_base`) are left untouched. See open questions.
10. **Frontend coupling** -- archive names for job files must keep the `job_` prefix. Mitigation: strip `<sid>.<gwid>.` in the archive name for job files.
11. **Clock/timezone** -- all our tokens are UTC (`current_time`), DB timestamps are UTC (`UTCDateTime`); the cascade gateway's own local-time token is ignored.
12. **Startup without a session** -- code paths that run outside `launch_backend` (warmup, unit tests, cli) must not need the session. Gateway and lens are only used inside the running backend; `get_log_session()` raises a dedicated `LogSessionNotInitialized`, which in lens start surfaces as a `LensStartFailed` (already the behaviour for any startup exception there).

## 6. Implementation Steps

Order matters for keeping `just val` green after each step; each step is a reasonable commit.

### Step 1 -- time helpers (`utility/time.py`)

* Add `log_token_timestamp(value: datetime) -> str` producing `YYYYmmddTHHMMSSZ` (UTC) and `parse_log_token_timestamp(token: str) -> datetime` (tz-aware UTC). Replace `log_directory_timestamp` (only used by `init_logging_base`, which is removed in step 3).

### Step 2 -- `utility/logs.py` (new module)

Pure, stdlib-only, unit-testable. Contents:

```python
LogSessionId = NewType("LogSessionId", str)
GatewayLaunchId = NewType("GatewayLaunchId", str)

@dataclass(frozen=True, eq=True, slots=True)
class LogSession:
    root: pathlib.Path
    session_id: LogSessionId
    started_at: dt.datetime

class LogFileKind(StrEnum):
    backend = "backend"
    gateway = "gateway"
    job = "job"
    lens = "lens"

@dataclass(frozen=True, eq=True, slots=True)
class LogFileInfo:
    path: pathlib.Path
    kind: LogFileKind
    session_id: LogSessionId
    session_started_at: dt.datetime
    gateway_launch_id: GatewayLaunchId | None
    gateway_started_at: dt.datetime | None
    job_id: str | None
    archive_name: str      # job files: "job_<id>...", others: disk basename
    mtime: dt.datetime
    size: int
```

Functions (docstrings per guidelines):

* `init_log_session(root: pathlib.Path) -> LogSession` -- `root.mkdir(parents=True, exist_ok=True)`, generate id from `current_time` + `secrets.token_hex(3)`, store in a module-level holder, return. Raises if called twice in one process.
* `get_log_session() -> LogSession` -- raises `LogSessionNotInitialized` (define in `utility/exceptions.py` or locally in the module).
* `backend_log_path(session) -> pathlib.Path`
* `lens_log_paths(session, instance_id: str) -> tuple[pathlib.Path, pathlib.Path]`
* `gateway_launch_id(index: int, launched_at: dt.datetime) -> GatewayLaunchId`
* `gateway_path_base(session, launch_id) -> str` -- `f"{root}{os.sep}{sid}.{launch_id}."`
* `parse_log_filename(name: str) -> ParsedLogName | None` -- the regexes of 3.2.
* `scan_log_directory(root: pathlib.Path) -> list[LogFileInfo]` -- one `os.scandir`, regular files only, foreign names skipped, `stat` errors (file vanished) skipped.

Remove `BACKEND_LOG_DIRECTORY_ENV` and `get_backend_log_directory` from `utility/config.py`.

### Step 3 -- config and entrypoint wiring

* `utility/config.py`: add `LogSettings`, `BackendSettings.logs`, `resolve_log_root(config)`, `LogSettings.validate_runtime`; update `cascade_logging_base` docstring.
* `entrypoint/bootstrap/config.py`: delete `init_logging_base`. `setup_process` unchanged.
* `entrypoint/bootstrap/launchers.py::launch_backend`:
  ```python
  config = FIABConfig()
  session = init_log_session(resolve_log_root(config))
  import forecastbox.entrypoint.app  # unchanged, see existing comment
  setup_process(stdout=True, log_path=str(backend_log_path(session)))
  logger.info(f"logging into {session.root} with session {session.session_id}")
  ```
  The `info` line replaces the `debug` "logging base is at" line referenced by `docs/troubleshooting.md`.
* `entrypoint/main.py` / `bootstrap/service.py`: no change (they call `validate_runtime(config)`, which now includes the logs check).

### Step 4 -- gateway (`domain/gateway/service.py`)

* Drop `LogDirectory`, the `logs_directory` field of `LocalProcess`, and `get_logs_directory`.
* Add `launch_count: int = 0` on `GatewayConnectionManager` (mutated under `lock`).
* In the `LocalGateway` branch of `launch_gateway`:
  ```python
  GatewayConnectionManager.launch_count += 1
  launch_id = gateway_launch_id(GatewayConnectionManager.launch_count, current_time("dbref"))
  logs_base = None if os.getenv("FIAB_LOGSTDOUT", "nay") == "yea" else gateway_path_base(get_log_session(), launch_id)
  ```
  Log `launch_id` together with the gateway pid at debug.
* Remote branch unchanged.
* Update the domain docstring (gateway now depends on `utility.logs`).

### Step 5 -- lens (`domain/lens/manager.py`)

Replace `get_backend_log_directory()` + `os.path.join` with `lens_log_paths(get_log_session(), instance_id)`.

### Step 6 -- bundle (`domain/run/logs.py`), see section 7 for the algorithm

* New pure function `select_log_files(files: list[LogFileInfo], job_id: JobId, created_at: dt.datetime, updated_at: dt.datetime, current: LogSession) -> LogSelection`.
* `LogSelection` (frozen dataclass): `files: tuple[LogFileInfo, ...]`, `notes: tuple[str, ...]`, and the resolved `submission_session`, `gateway_launch` for the manifest.
* `build_logs_archive(run: RunRecord-derived inputs, db_entity_ser, gw_state)`: `scan_log_directory(get_log_session().root)` -> `select_log_files` -> zip each file under `info.archive_name` with a per-file `try/except` (failures appended to notes) -> write `logs_selection.json` (sessions, gateway, chosen files with sizes, notes). Keep writing `logs_directory.error.txt` only when the scan itself fails (eg session not initialized), so the frontend contract is kept.
* `get_run_logs_archive` passes `run.created_at`/`run.updated_at` in addition to the job id. Pools unchanged (gateway query on General, archive on Io).
* Archive-name collisions (two different selected files mapping to the same archive name) cannot happen for job files of one job id unless the same job id appears under two gateway launches (impossible with uuid4); still, guard by de-duplicating with a suffix and a note.

### Step 7 -- rotation (`domain/maintenance/log_rotation.py`), see section 8

* `ConcurrentThreads.LogRotation = "log-rotation"` in `utility/config.py`.
* Register in `entrypoint/initializers.py` next to `_register_garbage_collector`, stage 2.
* Admin trigger: `trigger_log_rotation()` + `POST /admin/logs/rotate` in `routes/admin.py`, mirroring `trigger_cleanup_endpoint` (consult the `routes/__init__.py` docstring; it is a new route, no contract change).
* Update `domain/maintenance/__init__.py` docstring (now also owns log rotation; depends on `utility.logs`).

### Step 8 -- frontend

* `frontend/src/features/executions/utils/run-logs.ts`: add `logs_selection.json` to `DETAIL_FILES`. Optionally update `mocks/handlers/job.handlers.ts` to use prefixed server-file names. No other change: job files keep `job_...` archive names; backend/gateway/lens names change but are classified as "server" generically.

### Step 9 -- tests

Unit:
* `utility/logs.py`: naming round trip (`parse_log_filename(name_of(x)) == x`) for every kind, foreign names rejected, scan skips dirs/symlinks/foreign files.
* `select_log_files`: table-driven over synthetic `LogFileInfo` lists -- exact path; job files missing -> time fallback; multiple sessions; run before any known session; current session == submission session (no duplicate); gateway restarted within a session; job files present under two gateways (defensive).
* `build_logs_archive`: replace the `get_logs_directory` patches with a `tmp_path` root and an initialized session; assert archive names (job files stripped, manifest present), and that a file deleted mid-way does not abort the rest.
* `log_rotation._rotate_once(root, now, current_sid, settings)`: age rule, count rule, current-session protection, grace protection, foreign files untouched, group-wise deletion, disabled limits.
* `test_config.py`: `resolve_log_root` precedence (explicit, legacy local `cascade_logging_base`, remote gateway ignores it, default), `validate_runtime` errors.
* `tests/unit/domain/gateway/test_service.py`: path base contains session and launch id; counter increments across launches.

Integration:
* `test_blueprint.py`: expected archive entries become 15 (+ `logs_selection.json`); assert names include `job_<id>.controller.logs.txt` and exactly one backend file.
* New: restart persistence -- submit a run, stop the backend, start a new backend on the same `FIAB_ROOT`/root, fetch `/run/logs` for the old run, assert it contains the old job files, the old gateway, the old backend file and the current backend file. Feasibility depends on the fixture's ability to restart the backend in-test (the `tests/runner` `BackendSupervisor` can, the pytest `conftest.py` fixture is session-scoped); see open questions.

### Step 10 -- docs

`docs/troubleshooting.md` (location and naming, how to find the session), `docs/userGuide.md` (logs row), config reference for `backend.logs.*`, `python/backend/development.md` only if conventions change (eg "log files must be named via `utility/logs.py`").

## 7. Bundle Selection Algorithm

Inputs: `files` (scan of the root), `job_id`, `created_at` (this attempt's row creation, UTC, effectively the submission time -- submission runs in the same backend process right after creation; a backend restart in between yields a new attempt row), `updated_at` (last status update), `current` session.

```
sessions = sorted({f.session_id: f.session_started_at for f in files} | {current.session_id: current.started_at}, by start)
def session_active_at(t):              # latest session that started at or before t
    i = bisect_right(starts, t) - 1
    return sessions[i] if i >= 0 else None

selected, notes = [], []

# 1. job files: exact match on the parsed job id (not a prefix match)
job_files = [f for f in files if f.kind == job and f.job_id == job_id]
selected += job_files

# 2. submission session and gateway launch
if job_files:
    pairs = {(f.session_id, f.gateway_launch_id) for f in job_files}
    if len(pairs) > 1: notes.append("job files found under multiple gateway launches")
    submission_sid, gw = pick the pair with the earliest gateway_started_at
else:
    notes.append("no job files found, falling back to time-based selection")
    submission_sid = session_active_at(created_at)
    gw = latest gateway launch of submission_sid with gateway_started_at <= created_at (None if none)

# 3. gateway log(s) of that launch
selected += [f for f in files if f.kind == gateway and (f.session_id, f.gateway_launch_id) == (submission_sid, gw)]
if gw is None: notes.append("no gateway launch found for the run")

# 4. backend logs
backend_sids = {current.session_id, submission_sid, session_active_at(updated_at)} - {None}
selected += [f for f in files if f.kind == backend and f.session_id in backend_sids]
missing backend files -> note (eg rotated away, or run predates the log root)

# 5. lens logs: only those of the current session (preserves today's behaviour, see open questions)
selected += [f for f in files if f.kind == lens and f.session_id == current.session_id]

dedupe by path, keep deterministic order (job, gateway, backend, lens)
```

Notes on the choices:

* The deterministic path (step 2, job files present) covers every run that reached the controller. The fallback covers runs that failed before cascade spawned anything (queue, spawn failure, gateway death) -- exactly the cases where the gateway log is most useful.
* `session_active_at(updated_at)` adds the backend that recorded the terminal status; usually equal to the submission session, it differs when the run outlived a backend restart. This is beyond the original ask -- see open questions.
* The time fallback uses only our UTC tokens. The `cascade_proc` DB column (gateway pid for local gateway) is not used: pids are reused across reboots and we can do without it. It could disambiguate further if we also logged the pid into a session journal; not proposed.
* With `FIAB_LOGSTDOUT=yea` there are no job/gateway files; the fallback finds nothing and notes it; backend files are still shipped.
* For remote/unmanaged gateways the backend files are now shipped (improvement), job/gateway files are not available (unchanged).
* Complexity: one `scandir` of at most a few thousand entries per request, on the Io pool. Fine.

## 8. Rotation Algorithm

Thread `domain/maintenance/log_rotation.py`, structured like `garbage_collector.py` (status model `LogRotationStatus(StatusModel)` with `state`, `last_attempt_at`, `last_success_at`, `next_wake_at`, `last_deleted_files`, `last_deleted_bytes`, `remaining_files`, `last_failure`; `wake` event; `entrypoint(stop_event)`; `stop_request`; `status`; `trigger`).

Differences from the GC prototype:

* **Runs a first pass right at thread start**, then every `rotation_interval_seconds`. Desktop backends are often up for less than an hour; with "never at startup" they would never rotate.
* Reads `config.backend.logs.{max_age_days,max_file_count,rotation_interval_seconds}` on every pass; takes the root and current session id from `get_log_session()`.
* Checks `stop_event` between deletions to keep shutdown fast.

One pass, `_rotate_once(root, now, current_sid, max_age, max_count) -> RotationResult` (pure apart from `os.unlink`, unit-testable):

```
files = scan_log_directory(root)                  # fiab files only, foreign ignored
groups = group files by key:
    job file      -> (session_id, gateway_launch_id, job_id)
    anything else -> (session_id,)                # backend + gateways + lens of a session
group.mtime = max(f.mtime for f in group)

protected(group) = group.session_id == current_sid
                   or group.mtime > now - GRACE   # GRACE = 1h, module constant

to_delete = []
if max_age: to_delete += [g for g in groups if not protected(g) and g.mtime < now - max_age]
if max_count:
    remaining = total_files - files_in(to_delete)
    for g in sorted(unprotected groups not in to_delete, by mtime asc):
        if remaining <= max_count: break
        to_delete.append(g); remaining -= len(g)
    if remaining > max_count: log warning "count limit not reachable, protected files exceed it"

for g in to_delete, for f in g: unlink, ignore FileNotFoundError, log+count other OSErrors
```

Rationale:

* Group-wise deletion avoids half-deleted jobs (bundle would ship eg a controller log without worker logs). The count limit stays a per-file limit as requested; it is just satisfied by removing whole groups, so it may undershoot by at most one group.
* Session files are a separate group from that session's job groups, so an old busy session can lose old jobs first while its backend log stays until it is itself the oldest.
* `GRACE` protects processes still writing from a previous session (orphans, another backend sharing the root).
* Only regular files in the root matching our regexes are ever touched.

Expected magnitude with defaults: about 28 files per 1x8 job, so `max_file_count=1024` retains roughly 35 such jobs. See open questions.

## 9. Backwards Compatibility and Rollout

* Config: only additions with defaults. Existing `config.toml` keeps working. Admins who set local `cascade_logging_base` keep their location (flat files instead of per-run subdirectories).
* No DB schema change.
* API: `/run/logs` response stays a zip with the same detail files; one new detail file; server-file archive names change. The frontend only needs the `DETAIL_FILES` addition, and even without it the manifest would merely show up as a server log.
* Runs executed before the upgrade: their logs live in old temp dirs, not in the root; the bundle simply notes their absence. No migration.
* The `FIAB_BACKEND_LOG_DIRECTORY` envvar disappears; nothing external reads it.

## 10. Side Findings (not part of this change)

* `routes/run.py::get_run_logs` logs `"will fetch logs for {spec=}"` without the `f` prefix.
* cascade `spawning/local.py` writes `/tmp/<job_id>.json` per job and never removes it -- unbounded `/tmp` growth independent of logs; belongs to cascade.
* `Run.cascade_proc` is an `Integer` column but `get_current_cascade_proc` returns a `str` for remote/unmanaged gateways (sqlite tolerates it).

# Open Questions, Trade Offs, Unknowns, Potential Issues

* **Default root: `/tmp/fiabLogs` vs `<fiab_home>/logs`.** You suggested `/tmp/fiabLogs`. I propose `fiab_home / "logs"` (ie `~/.fiab/logs`, or `$FIAB_ROOT/logs`): (a) a shared `/tmp/fiabLogs` created by one OS user blocks other users' backends from starting (FileHandler permission error); (b) backends with different `FIAB_ROOT` (parallel integration tests, multiple installs) would share and rotate each other's files; (c) `/tmp` is often tmpfs or cleaned by `systemd-tmpfiles`, defeating "persistent"; (d) in Docker, `fiab_home` is the persisted volume. Downside: logs now consume space in the user's home, and the location is less discoverable than `/tmp`. Which do you want?

Response: ok, lets go with .fiab/logs. Either way, make sure you check for the location existing and being writable -- a good place for that is the runtime validation of the config object

* **Flat directory vs per-session subdirectories.** You asked for one flat directory; I followed that and encode the session in the file name. An equally valid alternative is `<root>/<sid>/...` (today's layout, just under a fixed root): simpler rotation (delete whole dirs) and simpler names, but the count limit then needs to recurse and the job->session lookup needs a glob over subdirectories. Is flat a hard requirement?

Response: actually subdirectory per job sounds like a good idea, would that work? Subdirectory per backend launch is undesired -- the `/logs` for jobId X would be complicated, we would need to first search which session owned X. And subdirectory per gateway session would also be odd -- we will need to later generalize for long lived unmanaged gateways (but dont worry about that now). The name of the dir would be (jobCreationTime)-(jobId)-(backendId). The log deletion can operate on dirs (time-based rotation deletes the dir based on it, count-based deletion would not operate on files but top level entities, ie, backend logs, lens directories (ie lens would also become directories keyed by lens id + backend id), job directories; not on individual file counts. This assumes no directory has unbound file count -- but that is our case.

* **Prefixing cascade files via `path_base`.** Job/gateway files get `<sid>.<gwid>.` on disk, which is what makes the lookup exact. Anyone grepping the disk for `job_<id>*` must now use `*job_<id>*`. Acceptable?

Response: in general acceptable, but I dont think we should put the gateway id into the job name, backend id would be sufficient. We should instead utilize gateway id from the db (currently we have gateway proc there, but I think we should refactor that into gateway id -- investigate that, the proc has always been quite dubious). 

* **Count limit unit.** 1024 files is about 35 jobs of 1 host x 8 workers (28 files each), fewer with more workers. Options: raise the default (eg 10000), count jobs/groups instead of files, or add a byte-size limit (`max_total_bytes`) which is what actually protects the disk. Preference?

Response: since the limit would now apply not to files but to directories we should be fine with 1024

* **Unbounded current backend log.** A long-running operational backend writes one ever-growing file that rotation never deletes (it is the current session) and that the bundle ships whole (the frontend refuses > 100 MiB per file). Options: size/time-based rotation of the backend file itself (`RotatingFileHandler` -> extra `.N` suffix in the naming scheme), or slicing the backend log in the bundle to a time window around the run. In scope now or follow-up?

Response: to be addressed later, ignore completely for now

* **Which backend sessions to bundle.** Plan includes current + submission session + session active at `updated_at`. The third is beyond your list; it helps when a run outlived a backend restart but may add one more large file. Keep it?

Response: only current + submission for now

* **Lens logs in the bundle.** Today all lens logs of the (only) session are shipped; lens instances are not tied to runs. Plan ships only the current session's lens logs. Alternatively ship none, or wait for lens files to be keyed by run (the existing TODO). Preference?

Response: discovery via backend -- for each backend that is included in the bundle, include all lenses that are tied to that backend's id

* **Legacy directories.** Old `fiabLogs-*` temp dirs and per-run subdirectories inside a legacy `cascade_logging_base` are never touched by rotation. Should rotation also clean those (one-off, by name pattern and age), or leave them to the OS / admin?

Response: dont worry about legacy, simply assume that every deployment would start in a clean state

* **Legacy `cascade_logging_base` fallback for the local root.** Plan honours it when `backend.logs.directory` is unset and the gateway is local. Alternatively ignore it for local logging entirely (simpler, but admins who set it would see their logs move). Which?

Response: backend.logs.directory must resolve to some value, to be enforced by runtime validate of that config. No need for any fallabck

* **Rotation grace period.** Hard-coded 1h protection for recently modified groups of other sessions. Should it be configurable, or is a constant fine?

Response: Hard-coded 1h is ok

* **Rotation at startup.** Plan runs a pass immediately when the thread starts (unlike the GC prototype). A large backlog on first start after upgrade could mean thousands of unlinks at startup; it runs in its own thread, so it does not block startup, but it does add IO. OK?

Response: make it similar to the GC prototype, I want the first run to be delayed (say, by 20 minutes, hardcoded), then every 6 hours

* **Admin trigger route.** Plan adds `POST /admin/logs/rotate`. Needed, or is the periodic thread enough? Should rotation status be exposed beyond the generic `/status` concurrency section?

Response: yes, good idea to include the endpoint, that way we will be able to verify via integration tests (for similar reason the gc prototype exposes an endpoint too I believe). No need for any involved rotation status exposure

* **Remote gateway logs.** Still not bundled (they live on the remote host). Out of scope for now, or should we at least fetch the remote gateway's `gwstdouterr` via the tunnel?

Response: out of scope now

* **Runtime change of `backend.logs.directory`.** Plan applies it only at next backend start (snapshot). It is visible and editable in the admin settings UI; should it be hidden from `ExposedSettings` to avoid confusion, or documented as restart-required?

Response: actually, we should first handle the admin route which is overall unfortunate. Do it as follows: the admin route changes the settings on disk but not on live backend. And leave there a "# TODO restart the backend automatically"

* **Integration test for restart persistence.** The pytest integration fixture is session-scoped; a real "restart the backend and fetch old logs" test either needs a dedicated fixture or belongs in the `tests/runner` scenario suite (which can restart via `BackendSupervisor`). Where do you want it?

Response: the tests/runner is not ready yet for this. It should go to tests/integration, in a similar manner like the GC prototype is done. We can do it as follows: the integration scenario would run a job, fetch its logs bundle, then run the logrotation, and ensure the /logs result is empty. You can start globally the backend with the entity count 0 to ensure it would always be deleted. Leave there a `# TODO very fragile and affecting others -- pay exclusive care and attention when migratitng to tests/runner` at that integration tests' beginning.

* **Unifying backend vs cascade logging dict.** The backend uses `cascade.executor.config.logging_config`, cascade processes use `cascade.deployment.logging.defaults` (slightly different logger levels). Fold into this change or leave?

Response: leave

* **Multi-host local-gateway infra.** Remote executors write to the same absolute root path on their own hosts; unchanged from today, but with a fixed root it now makes sense to document "pre-create on all hosts or use a shared FS". Worth addressing?

Response: leave
