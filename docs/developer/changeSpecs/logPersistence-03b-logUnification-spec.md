# Log Persistence, Stage 03b -- Log Unification (forecastbox)

Part of the log persistence series:

* 01 admin settings apply on restart only
* 02 gateway id instead of cascade proc
* 03a cascade logging path templates (earthkit-workflows)
* 03b log unification (this document)
* 04 log rotation

Open questions for all stages are collected in `logPersistence-openQuestions.md`.

Scope: `python/backend`, one line in `frontend`, docs.

Depends on: 01 (live config never mutated), 02 (`GatewayId` stored per run, time token helpers), 03a (released earthkit-workflows with logging path templates). Stage 04 builds on this one.

## 1. Goal

* All backend launches log into one root directory, `config.backend.logs.directory`, default `<fiab_home>/logs` (ie `~/.fiab/logs` or `$FIAB_ROOT/logs`), created by the backend at start.
* The root contains only top-level *log entities*: backend log files, gateway log files, one directory per job, one directory per lens instance. Entity names carry the ids needed to find them later.
* `GET /api/v1/run/logs` returns, for any run whose logs are still on disk and regardless of which backend launch executed it: the run's job directory, the run's gateway log, the backend log of the launch that submitted it, the current backend log, and the lens logs of those two backend launches.
* The `FIAB_BACKEND_LOG_DIRECTORY` envvar and the per-launch temporary directory disappear.

## 2. Non-goals

The implementer must not attempt any of these:

* bounding the size of the current backend log file (no `RotatingFileHandler`, no slicing in the bundle);
* bundling remote gateway logs (they stay on the remote host; the remote gateway branch is only adapted to the 03a API);
* migrating, cleaning or reading legacy log directories (`/tmp/fiabLogs-*`, subdirectories of `cascade_logging_base`); deployments are assumed to start clean;
* unifying the backend logging dict (`cascade.executor.config.logging_config`) with cascade's `cascade.deployment.logging.defaults`;
* anything about multi-host local-gateway infrastructure (executors on other hosts write to the same absolute path on their own hosts, unchanged);
* log rotation (stage 04);
* adding directory creation to install or start scripts (the backend creates the root itself).

## 3. Background (current state)

* `entrypoint/bootstrap/launchers.py::launch_backend` calls `entrypoint/bootstrap/config.py::init_logging_base`, which creates `mkdtemp("fiabLogs-<YYYY-MM-DDTHH>")` (or inside `cascade_logging_base`) and exports it as `FIAB_BACKEND_LOG_DIRECTORY`; then `setup_process(stdout=True, log_path=<dir>/backend.logs.txt)`.
* Consumers, all in the backend process: `domain/gateway/service.py::launch_gateway` (passes `LoggingConfig(path_base=<dir>/)` to the local gateway, or `None` with `FIAB_LOGSTDOUT=yea`; keeps a `LogDirectory` in `LocalProcess`), `domain/lens/manager.py` (`<dir>/lens.<instance>.{stdout,stderr}.txt`), `domain/run/logs.py::build_logs_archive` (zips `backend.logs.txt`, every `gateway*`, every `job_<id>*`, every `lens*`, only for a local gateway; a single failing file aborts the rest).
* The frontend (`frontend/src/features/executions/utils/run-logs.ts`) classifies archive entries by archive name: `^job_[^.]+\.(.+?)(?:\.logs)?\.txt$` is the run group; `db_entity.json`, `gw_state.json`, `logs_directory.error.txt` are details; everything else is "server".

## 4. Design

### 4.1 Ids

* `BackendId` (`NewType`, in `utility/logs.py`): UTC start time of the backend process, `YYYYmmddTHHMMSSZ` (`utility/time.py::log_token_timestamp`, stage 02). Uniqueness: `init_log_session` checks that `backend-<id>.logs.txt` does not yet exist; if it does, it sleeps until the next second and regenerates (at most 5 attempts, then raises).
* `GatewayId` (stage 02): `localhost:<launch time>` for the local gateway. On disk only the `<launch time>` token is used (`local_gateway_launch_token`); the full id is written into the backend log at launch (stage 02) and into the bundle manifest.
* Cascade job id: assigned by the gateway, stored as `run.cascade_job_id`.
* Lens instance id: uuid4 (`domain/lens/manager.py::LensInstanceId`).

### 4.2 Layout of the root

| Entity | Kind | Name |
| --- | --- | --- |
| backend log | file | `backend-<backendId>.logs.txt` |
| gateway log | file | `gateway-<gatewayLaunchToken>-<backendId>.logs.txt` |
| job | directory | `job-<jobCreationTime>-<jobId>-<backendId>/` |
| lens instance | directory | `lens-<lensInstanceId>-<backendId>/` |

* `jobCreationTime` is cascade's `createdAt` for jobs: the gateway's UTC enqueue time, `YYYYmmddTHHMMSSZ`.
* `backendId` in gateway and job names is the backend that launched the gateway, which is the backend that submitted the job.
* Job directory content (names from cascade, template `{host}.{role}`): `controller.logs.txt`, `host_<i>.executor.logs.txt`, `host_<i>.shm.logs.txt`, `host_<i>.dsr.logs.txt`, `host_<i>.worker_<w>.{logs,stdout,stderr}.txt`. Bounded by hosts x workers.
* Lens directory content: `stdout.txt`, `stderr.txt`.

Parsing (single source of truth in `utility/logs.py`; `TS = LOG_TOKEN_TIMESTAMP_PATTERN`):

```
backend: ^backend-(?P<backend>TS)\.logs\.txt$                         (regular file)
gateway: ^gateway-(?P<gateway>TS)-(?P<backend>TS)\.logs\.txt$         (regular file)
job:     ^job-(?P<created>TS)-(?P<job>.+)-(?P<backend>TS)$           (directory)
lens:    ^lens-(?P<lens>.+)-(?P<backend>TS)$                         (directory)
```

The trailing fixed-format backend id makes the job and lens patterns unambiguous. Anything not matching, or matching with the wrong entry type, is *foreign*: never bundled, never counted, never deleted. Symlinks are never followed.

### 4.3 Config and root creation

```python
class LogSettings(FiabBaseModel):
    directory: str = str(fiab_home / "logs")
    """Root directory for the logs of all backend launches, gateways, jobs and lenses. Created at backend start if missing. Changes apply on backend restart."""

class BackendSettings(FiabBaseModel):
    ...
    logs: LogSettings = Field(default_factory=LogSettings)
```

* Env form `fiab__backend__logs__directory`. Stage 04 adds rotation fields to `LogSettings`.
* `LogSettings.validate_runtime()` (collected by `utility/config.py::validate_runtime`, which runs in the main launcher before forking and in warmup), without side effects: `directory` is absolute; if it exists it is a directory with `os.access(W_OK | X_OK)`; if it does not exist, its nearest existing ancestor is writable.
* Creation: `init_log_session` (in `launch_backend`) does `root.mkdir(parents=True, exist_ok=True)` and a write probe (create and delete a temporary file via `tempfile.NamedTemporaryFile(dir=root)`), raising `LogDirectoryUnusable` (new, `utility/logs.py`) with the underlying error. The backend process then exits with the stacktrace, before uvicorn starts.
* `cascade_logging_base` is no longer used for local logging; its docstring is reduced to the remote gateway meaning.

### 4.4 Single resolution point and process consistency

* The root is read from config exactly once per backend process, in `launch_backend`, and frozen with the backend id into a process-global immutable `LogSession` (`utility/logs.py`). All other code uses `get_log_session()`.
* Main launcher and backend resolve the same value: `main` exports its config via `export_recursive` before forking, and both share `fiab_home`.
* Per process:

| Process | Destination | Channel |
| --- | --- | --- |
| main launcher, warmup | stdout | unchanged |
| backend | `<root>/backend-<backendId>.logs.txt` + stdout | `setup_process(log_path=...)` |
| local gateway | `<root>/gateway-<launchToken>-<backendId>.logs.txt` | gateway `LoggingConfig` serialized into the spawned process args (forkserver/spawn does not inherit module state) |
| controller, executors, shm, dsr, workers | `<root>/job-<createdAt>-<jobId>-<backendId>/<host>.<role>...` | job `LoggingConfig` passed to the gateway, propagated by cascade |
| lens (skinnywms) | `<root>/lens-<instance>-<backendId>/{stdout,stderr}.txt` | `Popen` stdout/stderr redirection in the backend |
| uv/pip, ssh tunnel, nvidia-smi | backend log | output captured by the backend |
| remote gateway and its jobs | remote host | adapted to templates, location unchanged |

* `FIAB_LOGSTDOUT=yea` keeps its meaning: both gateway configs get `path_template=None`; the backend still writes its file.

### 4.5 Cascade configs passed by the backend

For a local gateway with launch token `G`, session root `R` (braces in `R` escaped by doubling) and backend id `B`:

```python
gateway_logging = LoggingConfig(formatter="line", path_template=f"{R}{os.sep}gateway-{G}-{B}")
job_logging = LoggingConfig(formatter="line", path_template=f"{R}{os.sep}job-{{createdAt}}-{{jobId}}-{B}{os.sep}{{host}}.{{role}}")
```

The gateway template deliberately omits `{role}`: the gateway process has a single role, and the name already says `gateway`.

Remote gateway (location unchanged in spirit, adapted to the new API): with `prefix = f"{cascade_logging_base or '/tmp/'}fiabLogs{uuid4()}"`, a single config `path_template=f"{prefix}{os.sep}{{createdAt}}.{{jobId}}.{{host}}.{{role}}"`, the `mkdir -p` on the remote host targets `prefix`, and `gwstdouterr` goes to `f"{prefix}{os.sep}gwstdouterr"`.

### 4.6 Bundle selection

Inputs: `run.cascade_job_id` (non-null, else `RunNotSubmitted` as today), `run.cascade_gateway_id` (may be null for legacy rows), current `LogSession`.

```
entities = scan_log_root(session.root)                 # top-level only, parsed, foreign skipped
files, notes = [], []

# 1. job directory: exact match on the parsed job id
job_dirs = [e for e in entities if e.kind == job and e.job_id == run.cascade_job_id]
if len(job_dirs) > 1: notes.append("multiple job directories for the job id")      # defensive
if not job_dirs: notes.append("job directory not found (never spawned, stdout logging, remote gateway, or rotated)")
for d in job_dirs: files += all regular files under d (recursive, sorted)

# 2. gateway log: by the stored gateway id
token = local_gateway_launch_token(run.cascade_gateway_id) if run.cascade_gateway_id else None
if token is None: notes.append(f"gateway {run.cascade_gateway_id} is not a local gateway, its logs are not available")
gateways = [e for e in entities if e.kind == gateway and e.gateway_token == token] if token else []
if token and not gateways: notes.append("gateway log not found (stdout logging or rotated)")
files += gateways

# 3. submission backend: from the job directory name, else from the gateway log name
submission_backend = job_dirs[0].backend_id if job_dirs else (gateways[0].backend_id if gateways else None)
if submission_backend is None: notes.append("submission backend unknown")
backend_ids = {session.backend_id, submission_backend} - {None}

# 4. backend logs and lens directories of those backends
files += [e for e in entities if e.kind == backend and e.backend_id in backend_ids]     # missing -> note
for d in [e for e in entities if e.kind == lens and e.backend_id in backend_ids]: files += files under d
```

Archive names (flat; the frontend contract requires `job_` for run files):

| Source | Archive name |
| --- | --- |
| file `<rel>` in a job directory | `job_<jobId>.<rel with os.sep replaced by ".">` |
| backend / gateway file | disk basename |
| file `<rel>` in a lens directory | `<lens dir name>.<rel with os.sep replaced by ".">` |
| selection manifest | `logs_selection.json` |

* `logs_selection.json`: the full `cascade_gateway_id`, the backend ids included and which one is the submission backend, the job directory name, `{archive_name, source_path, size}` per file, notes, per-file errors.
* `logs_directory.error.txt` is still written when the scan itself fails (`LogSessionNotInitialized`, root unreadable), keeping the frontend detail-file contract.
* Each file is added in its own `try/except`; a file deleted concurrently (eg by rotation) is recorded in the manifest and the rest is still added.
* For remote and unmanaged gateways the backend and lens logs are still shipped.
* Cost: one `scandir` of the root plus walks of at most one job directory and a few lens directories, on the Io pool.

## 5. Implementation Steps

Each step should leave `just val` green.

### Step 1 -- dependency bump

Bump the `earthkit-workflows` lower bound in `python/backend/pyproject.toml` (and any other package depending on it) to the 03a release; `uv lock` in every affected package.

### Step 2 -- `utility/logs.py` (new)

Stdlib only.

```python
BackendId = NewType("BackendId", str)

@dataclass(frozen=True, eq=True, slots=True)
class LogSession:
    root: pathlib.Path
    backend_id: BackendId
    started_at: dt.datetime

class LogEntityKind(StrEnum):
    backend = "backend"
    gateway = "gateway"
    job = "job"
    lens = "lens"

@dataclass(frozen=True, eq=True, slots=True)
class LogEntity:
    path: pathlib.Path
    kind: LogEntityKind
    backend_id: BackendId
    gateway_token: str | None        # gateway entities only (launch time token)
    job_id: str | None               # job entities only
    lens_instance_id: str | None     # lens entities only
    created_at: dt.datetime | None   # job entities only
```

Functions (docstrings per guidelines):

* `init_log_session(root: pathlib.Path) -> LogSession` -- creates the root, write probe, backend id with the collision guard, stores the session in a module-level holder; raises `LogDirectoryUnusable`, or a `RuntimeError` if called twice in a process.
* `get_log_session() -> LogSession` -- raises `LogSessionNotInitialized`.
* `backend_log_path(session) -> pathlib.Path`
* `gateway_logging_template(session, launch_token: str) -> str` and `job_logging_template(session) -> str` -- 4.5, with brace escaping of the root.
* `lens_log_dir(session, instance_id: str) -> pathlib.Path`
* `parse_log_entity(entry: os.DirEntry) -> LogEntity | None` -- 4.2.
* `scan_log_root(root: pathlib.Path) -> list[LogEntity]` -- one `os.scandir`; entries vanishing during the scan are skipped.
* `entity_files(entity: LogEntity) -> list[pathlib.Path]` -- the file itself, or the sorted regular files under the directory.

### Step 3 -- config and entrypoint

* `utility/config.py`: `LogSettings`, `BackendSettings.logs`, `LogSettings.validate_runtime`; remove `BACKEND_LOG_DIRECTORY_ENV` and `get_backend_log_directory`; reduce the `cascade_logging_base` docstring to its remote meaning.
* `entrypoint/bootstrap/config.py`: delete `init_logging_base` and its imports.
* `utility/time.py`: delete `log_directory_timestamp`.
* `entrypoint/bootstrap/launchers.py::launch_backend`:
  ```python
  config = FIABConfig()
  session = init_log_session(pathlib.Path(config.backend.logs.directory))
  import forecastbox.entrypoint.app  # unchanged, see existing comment
  setup_process(stdout=True, log_path=str(backend_log_path(session)))
  logger.info(f"logging into {session.root} as backend {session.backend_id}")
  ```
* `tests/integration/conftest.py`: set `config.backend.logs.directory = f"{td.name}/logs"` (the default was computed from the unpatched `fiab_home` at import, as with the db paths the fixture already overrides). No mkdir needed.

### Step 4 -- gateway and lens

* `domain/gateway/service.py`:
  * remove `LogDirectory`, `LocalProcess.logs_directory`, `get_logs_directory`;
  * local branch of `launch_gateway`: build `gateway_logging` and `job_logging` (4.5) after generating the gateway id (stage 02), or both with `path_template=None` under `FIAB_LOGSTDOUT=yea`; `_local_process_entrypoint(cascade_url, gateway_logging_ser, job_logging_ser, max_concurrent_jobs, shared_path)` forwards both to `serve(loggingConfigSer=..., jobLoggingConfigSer=...)`;
  * remote branch: adapt to templates per 4.5;
  * gateway domain docstring: depends on `utility.logs`.
* `domain/lens/manager.py`: `log_dir = lens_log_dir(get_log_session(), instance_id)`, `log_dir.mkdir()`, open `log_dir / "stdout.txt"` and `log_dir / "stderr.txt"`; errors flow into the existing `failed` handling (`LensStartFailed`).

### Step 5 -- bundle and route

* `domain/run/logs.py`:
  * pure `select_log_files(entities, cascade_job_id: JobId, cascade_gateway_id: GatewayId | None, session: LogSession) -> LogSelection` implementing 4.6; `LogSelection` is a frozen dataclass with `files: tuple[tuple[pathlib.Path, str], ...]` (source, archive name), `manifest: dict`, `notes: tuple[str, ...]`;
  * `build_logs_archive(cascade_job_id, cascade_gateway_id, db_entity_ser, gw_state)`: scan, select, zip per file with individual error handling, write `logs_selection.json`;
  * `get_run_logs_archive` passes `run.cascade_gateway_id`; pools unchanged;
  * module docstring updated.
* `routes/run.py::get_run_logs`: fix the missing `f` prefix in `logger.info("will fetch logs for {spec=}")`.
* `frontend/src/features/executions/utils/run-logs.ts`: add `'logs_selection.json'` to `DETAIL_FILES`.

### Step 6 -- docs

* `docs/troubleshooting.md`: logs live in `~/.fiab/logs` (or `backend.logs.directory`); layout table; finding a job directory (`ls ~/.fiab/logs | grep <jobId>`); the "logging into ... as backend ..." line.
* `docs/userGuide.md` logs row; config reference for `backend.logs.directory`.
* `python/backend/development.md`: "all log file and directory names are produced and parsed by `utility/logs.py`; do not write log files elsewhere".

## 6. Tests

Unit:
* `utility/logs.py`: name round trips for all four kinds; foreign names and wrong entry types rejected; symlinks ignored; templates with a root containing braces; `init_log_session` creates a missing nested root, raises `LogDirectoryUnusable` on an unwritable root, applies the collision guard (patch the clock and pre-create a backend file), raises when called twice.
* `select_log_files`, table-driven on synthetic entities: complete case; job directory missing but gateway present (submission backend from the gateway name); both missing; null gateway id; non-local gateway id (`host:unmanaged`, `host:<ts>`); submission backend equal to current (no duplicates); lens directories of both backends included, of a third excluded; job directory of another job excluded.
* `build_logs_archive` with a `tmp_path` root and initialised session: archive names per 4.6, manifest content, a file removed between scan and zip is reported and the rest archived.
* `tests/unit/entrypoint/test_config.py`: `LogSettings.validate_runtime` (relative, existing file instead of directory, unwritable existing directory, missing with writable ancestor, missing with unwritable ancestor).
* `tests/unit/domain/gateway/test_service.py`: the configs passed to the gateway process carry the expected templates; `FIAB_LOGSTDOUT=yea` yields `path_template=None`; remote branch template.
* Remove `get_logs_directory` patches from `tests/unit/domain/run/test_logs.py`.

Integration:
* `tests/integration/test_blueprint.py` (~L899): replace the total count assertion by presence assertions: `db_entity.json`, `gw_state.json`, `logs_selection.json`, `job_<id>.controller.logs.txt`, at least one `job_<id>.host_0.worker_*` entry, exactly one `backend-*.logs.txt`, exactly one `gateway-*` entry (unless `FIAB_LOGSTDOUT=yea`, as today).
* Stage 04 adds the rotation integration test, which also exercises the bundle after deletion.
