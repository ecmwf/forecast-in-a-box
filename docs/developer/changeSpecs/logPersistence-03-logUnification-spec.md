# Log Persistence, Stage 03 -- Log Unification

Part of the log persistence series:

* 01 admin settings apply on restart only
* 02 gateway id instead of cascade proc
* 03 log unification (this document)
* 04 log rotation

Open questions for all stages are collected in `logPersistence-openQuestions.md`.

Scope: `python/backend`, a small change in `earthkit-workflows` (cascade), one line in `frontend`, install/dev scripts, docs.

Depends on: stage 01 (live config never mutated), stage 02 (`GatewayId` stored per run, id format helpers). Stage 04 builds on this one.

## 1. Goal

* All backend launches log into one configured root directory, `config.backend.logs.directory`, default `<fiab_home>/logs` (ie `~/.fiab/logs` or `$FIAB_ROOT/logs`).
* The root contains only top-level *log entities*: backend log files, gateway log files, one directory per job, one directory per lens instance. Entity names carry the ids needed to find them later.
* `GET /api/v1/run/logs` returns, for any run whose logs are still on disk and regardless of which backend launch executed it: the run's job directory, the run's gateway log, the backend log of the launch that submitted it, the current backend log, and the lens logs of those two backend launches.
* The `FIAB_BACKEND_LOG_DIRECTORY` envvar and the per-launch temporary directory disappear.

Out of scope: remote gateway logs (remain on the remote host), size of the current backend log file, unification of the backend and cascade logging dict configs, multi-host local-gateway infra, legacy log directories (deployments are assumed to start clean).

## 2. Background (current state)

* `entrypoint/bootstrap/launchers.py::launch_backend` calls `entrypoint/bootstrap/config.py::init_logging_base`, which creates `mkdtemp("fiabLogs-<YYYY-MM-DDTHH>")` (or inside `cascade_logging_base` when set) and exports it as `FIAB_BACKEND_LOG_DIRECTORY`. Then `setup_process(stdout=True, log_path=<dir>/backend.logs.txt)`.
* Consumers, all in the backend process: `domain/gateway/service.py::launch_gateway` (passes `path_base=<dir>/` to the local gateway process, or `None` with `FIAB_LOGSTDOUT=yea`; keeps a `LogDirectory` in `LocalProcess`), `domain/lens/manager.py` (redirects skinnywms stdout/stderr to `<dir>/lens.<instance>.{stdout,stderr}.txt`), `domain/run/logs.py::build_logs_archive` (zips `backend.logs.txt`, every `gateway*`, every `job_<id>*`, every `lens*`; only for a local gateway).
* Cascade (`cascade/deployment/logging/__init__.py`) derives file names by string concatenation: `withContext(ctx)` appends `"<ctx>."` to `path_base`, each process writes `<path_base><role>.logs.txt` (workers also `.stdout.txt`/`.stderr.txt`). The gateway writes `<path_base>gateway.<local YYYY-MM-DD_HH-MM-SS>.logs.txt`; each job spawner (`gateway/spawning/{local,ssh,slurm}.py`) uses `loggingConfig.withContext(f"job_{job_id}")`, so job files are `<path_base>job_<id>.controller.logs.txt`, `job_<id>.host_<i>.{executor,shm,dsr}.logs.txt`, `job_<id>.host_<i>.worker_<w>.{logs,stdout,stderr}.txt`. `path_base` is "expected to have been created beforehand". A per-job *directory* is therefore not expressible without a cascade change.
* The frontend (`frontend/src/features/executions/utils/run-logs.ts`) classifies archive entries by archive name: `^job_[^.]+\.(.+?)(?:\.logs)?\.txt$` is the run group; `db_entity.json`, `gw_state.json`, `logs_directory.error.txt` are details; everything else is "server".

## 3. Design

### 3.1 Ids

Both use the stage 02 format `<YYYYmmddTHHMMSS>Z_<6 hex>` (`new_time_token_id`, `TIME_TOKEN_ID_PATTERN`).

* `BackendId` (`NewType`, in `utility/logs.py`): generated once per backend launch.
* `GatewayId`: from stage 02, generated per gateway launch, stored in the run row.
* Cascade job id: uuid4 string assigned by the gateway, stored in the run row as `cascade_job_id`.
* Lens instance id: uuid4 string (`domain/lens/manager.py::LensInstanceId`).

### 3.2 Layout of the root

Flat set of top-level entities; nothing else is created by fiab in the root.

| Entity | Kind | Name |
| --- | --- | --- |
| backend log | file | `backend-<backendId>.logs.txt` |
| gateway log | file | `gateway-<gatewayId>-<backendId>.gateway.<cascade local ts>.logs.txt` |
| job | directory | `job-<jobCreationTime>-<jobId>-<backendId>/` |
| lens instance | directory | `lens-<lensInstanceId>-<backendId>/` |

Inside a job directory (names produced by cascade): `controller.logs.txt`, `host_<i>.executor.logs.txt`, `host_<i>.shm.logs.txt`, `host_<i>.dsr.logs.txt`, `host_<i>.worker_<w>.{logs,stdout,stderr}.txt`. The directory has a bounded number of files (proportional to hosts x workers).

Inside a lens directory: `stdout.txt`, `stderr.txt`.

`jobCreationTime` is the UTC time the gateway enqueued the job, formatted `YYYYmmddTHHMMSSZ`. `backendId` in the job and gateway names is the backend that launched the gateway, which is the backend that submitted the job.

Parsing regexes (single source of truth in `utility/logs.py`, `ID = TIME_TOKEN_ID_PATTERN`, `TS = \d{8}T\d{6}Z`):

```
backend: ^backend-(?P<backend>ID)\.logs\.txt$
gateway: ^gateway-(?P<gateway>ID)-(?P<backend>ID)\..+\.txt$
job:     ^job-(?P<created>TS)-(?P<job>.+)-(?P<backend>ID)$      (directory)
lens:    ^lens-(?P<lens>.+)-(?P<backend>ID)$                    (directory)
```

The job and lens patterns are unambiguous because the trailing backend id has a fixed format. Anything not matching (including files of the wrong type for a pattern) is *foreign*: never bundled, never counted, never deleted.

### 3.3 Config

```python
class LogSettings(FiabBaseModel):
    directory: str = str(fiab_home / "logs")
    """Root directory for the logs of all backend launches, gateways, jobs and lenses. Must exist and be writable. Changes apply on backend restart."""

class BackendSettings(FiabBaseModel):
    ...
    logs: LogSettings = Field(default_factory=LogSettings)
```

Env form `fiab__backend__logs__directory`. Stage 04 adds rotation fields to `LogSettings`.

`LogSettings.validate_runtime()` (collected by `pydantic_recursive_collect` in `utility/config.py::validate_runtime`, which runs in the main launcher before forking and in warmup): `directory` is absolute, exists, is a directory, and `os.access(directory, os.W_OK | os.X_OK)`. There is no fallback: `cascade_logging_base` is no longer used for local logging; its docstring is reduced to the remote-gateway meaning.

The directory is created by the same places that create `data_dir` today:
* `scripts/fiab.sh::ensureEnv`: `mkdir -p "${FIAB_ROOT}/logs"`,
* root `justfile` (~L116): `mkdir -p .fiab/data_dir .fiab/logs`,
* `deployment/v2/Dockerfile-dev` (~L57) and `deployment/ewc/docker-entrypoint.sh` (~L5),
* `python/backend/tests/integration/conftest.py`: `config.backend.logs.directory = f"{td.name}/logs"` plus mkdir (the default was computed from the unpatched `fiab_home` at import, same as the db paths which the fixture already overrides),
* `python/backend/tests/runner/supervisor.py::_backend_env`: `fiab__backend__logs__directory` pointing to `<workdir>/logs`, mkdir.

### 3.4 Single resolution point and process consistency

* The root is read from config exactly once per backend process, in `launch_backend`, and frozen with the backend id into a process-global immutable `LogSession` (`utility/logs.py`). All other code uses `get_log_session()`. With stage 01 the live config cannot change anyway, but the backend id is per process and must be held somewhere; the session is that place.
* The main launcher and the backend resolve the same value: `main` exports its config via `export_recursive` before forking the backend, and both share `fiab_home`.
* Per process:

| Process | Destination | Channel |
| --- | --- | --- |
| main launcher, warmup | stdout | unchanged |
| backend | `<root>/backend-<backendId>.logs.txt` + stdout | `setup_process(log_path=...)` |
| local gateway | `<root>/gateway-<gatewayId>-<backendId>.gateway.<ts>.logs.txt` | explicit `LoggingConfig` argument to the spawned process (forkserver/spawn does not inherit module state; this is the only channel, as today) |
| controller, executors, shm, dsr, workers | `<root>/job-<created>-<jobId>-<backendId>/...` | cascade propagates the gateway's `LoggingConfig` (new `job_path_template`) |
| lens (skinnywms) | `<root>/lens-<instance>-<backendId>/{stdout,stderr}.txt` | `Popen` stdout/stderr redirection in the backend |
| uv/pip, ssh tunnel, nvidia-smi | backend log | output captured by the backend |
| remote gateway and its jobs | remote host, `cascade_logging_base` | unchanged |

* `FIAB_LOGSTDOUT=yea` keeps its meaning: the local gateway gets `path_base=None` and `job_path_template=None` and everything cascade-side goes to stdout; the backend still writes its file.

### 3.5 Cascade change (earthkit-workflows)

Required for per-job directories. Backwards compatible on the cascade side.

1. `cascade/deployment/logging/__init__.py::LoggingConfig` gains
   ```python
   job_path_template: str | None = None
   """If set, jobs spawned by a gateway log into path_base = job_path_template.format(job_id=<job id>, created_at=<UTC YYYYmmddTHHMMSSZ of enqueue>) instead of path_base + 'job_<job id>.'. Must end with a path separator when a directory per job is desired."""

   def forJob(self, job_id: str, created_at: dt.datetime) -> Self:
       if self.job_path_template is None:
           return self.withContext(f"job_{job_id}")
       path_base = self.job_path_template.format(job_id=job_id, created_at=created_at.strftime("%Y%m%dT%H%M%SZ"))
       return self.model_copy(update={"path_base": path_base, "job_path_template": None})
   ```
   With `path_base is None` the template is ignored (stdout logging).
2. `cascade/gateway/router.py::JobRouter.enqueue_job` records the UTC enqueue time per job id; `maybe_spawn` passes it to the spawner.
3. `cascade/gateway/spawning/{local,ssh,slurm}.py` replace `loggingConfig.withContext(f"job_{job_id}")` with `loggingConfig.forJob(job_id, created_at)`.
4. Directory creation: `init_from_obj` (and any place that opens a log path directly, eg executor worker stdout/stderr in `executor/executor.py::_start_worker`) does `os.makedirs(os.path.dirname(path), exist_ok=True)` before opening, when `path_base` is set. This makes every process self-sufficient on whichever host it runs.
5. Unit tests in earthkit-workflows for `forJob` (template, no template, stdout) and directory creation. Release, then bump `earthkit-workflows` lower bound in `python/backend/pyproject.toml` and `uv lock` in every package that depends on it.

### 3.6 Bundle selection

Inputs: `run.cascade_job_id` (non-null, else `RunNotSubmitted` as today), `run.gateway_id` (may be null for legacy rows), current `LogSession`.

```
entities = scan_log_root(session.root)                     # top-level only, parsed, foreign skipped
selected_files, notes = [], []

# 1. job directory: exact match on the parsed job id
job_dirs = [e for e in entities if e.kind == job and e.job_id == run.cascade_job_id]
if len(job_dirs) > 1: notes.append("multiple job directories for the job id")   # defensive, uuid4
if not job_dirs: notes.append("job directory not found (never spawned, stdout logging, remote gateway, or rotated)")
for d in job_dirs: selected_files += all regular files under d (recursive walk, sorted)

# 2. gateway log: by stored gateway id
gateways = [e for e in entities if e.kind == gateway and run.gateway_id is not None and e.gateway_id == run.gateway_id]
if not gateways: notes.append("gateway log not found (remote/unmanaged gateway, stdout logging, or rotated)")
selected_files += gateways

# 3. submission backend: from the job directory name, else from the gateway log name
submission_backend = job_dirs[0].backend_id if job_dirs else (gateways[0].backend_id if gateways else None)
if submission_backend is None: notes.append("submission backend unknown")
backend_ids = {session.backend_id, submission_backend} - {None}

# 4. backend logs and lens directories of those backends
selected_files += [e for e in entities if e.kind == backend and e.backend_id in backend_ids]
missing backend files -> note
for d in [e for e in entities if e.kind == lens and e.backend_id in backend_ids]: selected_files += files under d
```

Archive names (flat; the frontend contract requires `job_` for run files):

| Source | Archive name |
| --- | --- |
| file `<rel>` in a job directory | `job_<jobId>.<rel with os.sep replaced by ".">` |
| backend / gateway file | disk basename |
| file `<rel>` in a lens directory | `<lens dir name>.<rel with os.sep replaced by ".">` |
| selection manifest | `logs_selection.json` |

`logs_selection.json`: backend ids included, submission backend, gateway id, job directory name, list of `{archive_name, source_path, size}`, notes, per-file errors. `logs_directory.error.txt` is still written when the scan itself fails (eg `LogSessionNotInitialized`, root unreadable), keeping the existing frontend detail-file contract.

Properties:
* Fully deterministic, no time heuristics. The time-based "latest backend started before submission" search is unnecessary: the backend id is in the job directory name and in the gateway file name.
* For remote and unmanaged gateways the backend and lens logs are still shipped (previously nothing was).
* Each file is added in its own `try/except` (a file deleted concurrently by rotation is recorded in the manifest and skipped, the rest is still added).
* Cost: one `scandir` of the root (at most a few thousand entries with stage 04 defaults) plus walks of at most one job directory and a few lens directories, on the Io pool.

## 4. Implementation Steps

Each step should leave `just val` green.

### Step 1 -- cascade change and dependency bump

As in 3.5. Until the released cascade is available, steps 2-4 can be developed against an editable earthkit-workflows checkout.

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
    gateway_id: str | None      # gateway entities only; typed as GatewayId by domain callers
    job_id: str | None          # job entities only
    lens_instance_id: str | None
    created_at: dt.datetime | None   # job entities only, parsed from the name
```

Functions (docstrings per guidelines):

* `init_log_session(root: pathlib.Path) -> LogSession` -- generates `BackendId(new_time_token_id())`, stores the session in a module-level holder, raises if called twice in a process. Does not create the root (validated by config).
* `get_log_session() -> LogSession` -- raises `LogSessionNotInitialized`.
* `backend_log_path(session) -> pathlib.Path`
* `gateway_logging_path_base(session, gateway_id: str) -> str` -- `f"{root}{os.sep}gateway-{gateway_id}-{backend_id}."`
* `job_path_template(session) -> str` -- `f"{escaped_root}{os.sep}job-{{created_at}}-{{job_id}}-{backend_id}{os.sep}"`, where `escaped_root` doubles `{` and `}` in the root path so that `str.format` in cascade leaves it intact.
* `lens_log_dir(session, instance_id: str) -> pathlib.Path`
* `parse_log_entity(entry: os.DirEntry) -> LogEntity | None` -- regexes of 3.2; requires file for backend/gateway, directory for job/lens, never follows symlinks.
* `scan_log_root(root: pathlib.Path) -> list[LogEntity]` -- one `os.scandir`, entries that vanish during the scan are skipped.
* `walk_entity_files(entity: LogEntity) -> list[pathlib.Path]` -- the file itself, or the sorted regular files under the directory.

### Step 3 -- config and entrypoint

* `utility/config.py`: `LogSettings`, `BackendSettings.logs`, `LogSettings.validate_runtime`; remove `BACKEND_LOG_DIRECTORY_ENV`, `get_backend_log_directory`; update the `cascade_logging_base` docstring (remote gateway only).
* `entrypoint/bootstrap/config.py`: delete `init_logging_base` and its imports.
* `utility/time.py`: delete `log_directory_timestamp` (replaced by stage 02's `log_token_timestamp`).
* `entrypoint/bootstrap/launchers.py::launch_backend`:
  ```python
  config = FIABConfig()
  session = init_log_session(pathlib.Path(config.backend.logs.directory))
  import forecastbox.entrypoint.app  # unchanged, see existing comment
  setup_process(stdout=True, log_path=str(backend_log_path(session)))
  logger.info(f"logging into {session.root} as backend {session.backend_id}")
  ```
* Creation of the default directory in the scripts listed in 3.3.

### Step 4 -- gateway and lens

* `domain/gateway/service.py`:
  * remove `LogDirectory`, `LocalProcess.logs_directory`, `get_logs_directory`;
  * local branch of `launch_gateway`: after generating the gateway id (stage 02),
    ```python
    if os.getenv("FIAB_LOGSTDOUT", "nay") == "yea":
        logging_config = LoggingConfig(path_base=None, formatter="line")
    else:
        session = get_log_session()
        logging_config = LoggingConfig(path_base=gateway_logging_path_base(session, gateway_id), job_path_template=job_path_template(session), formatter="line")
    ```
    and pass `logging_config.ser_cliparam()` to `_local_process_entrypoint` instead of the raw `log_base` (the entrypoint then just forwards the serialized config to `serve`);
  * remote branch unchanged.
  * Update the gateway domain docstring (depends on `utility.logs`).
* `domain/lens/manager.py`: `log_dir = lens_log_dir(get_log_session(), instance_id)`, `log_dir.mkdir(exist_ok=False)` (instance ids are unique), open `log_dir / "stdout.txt"` and `log_dir / "stderr.txt"`. Errors flow into the existing `failed` handling (`LensStartFailed`).

### Step 5 -- bundle

* `domain/run/logs.py`:
  * pure `select_log_files(entities: list[LogEntity], cascade_job_id: JobId, gateway_id: GatewayId | None, session: LogSession) -> LogSelection` implementing 3.6; `LogSelection` is a frozen dataclass with `files: tuple[tuple[pathlib.Path, str], ...]` (source path, archive name), `manifest: dict`, `notes: tuple[str, ...]`;
  * `build_logs_archive(cascade_job_id, gateway_id, db_entity_ser, gw_state)`: scan, select, zip per file with individual error handling, write `logs_selection.json`;
  * `get_run_logs_archive` passes `run.gateway_id`. Pools unchanged (General for the gateway query, Io for the archive).
  * Update the module docstring.
* `frontend/src/features/executions/utils/run-logs.ts`: add `'logs_selection.json'` to `DETAIL_FILES`. Optionally rename fixture names in `frontend/mocks/handlers/job.handlers.ts` to the new backend file naming; not required.

### Step 6 -- docs

* `docs/troubleshooting.md`: logs live in `~/.fiab/logs` (or `backend.logs.directory`); layout table; how to find a job directory (`ls ~/.fiab/logs | grep <jobId>`); the "logging into ... as backend ..." line.
* `docs/userGuide.md` logs row; config reference for `backend.logs.directory`.
* `python/backend/development.md`: "all log file and directory names are produced and parsed by `utility/logs.py`; do not write log files elsewhere".

## 5. Tests

Unit:
* `utility/logs.py`: name round trips for all four kinds (build via the helpers, then `parse_log_entity`); foreign names rejected; kind/type mismatch rejected (a file named like a job directory); symlinks ignored; `job_path_template` with a root containing braces formats correctly; `init_log_session` twice raises.
* `select_log_files`: table-driven on synthetic entities: complete case; job dir missing but gateway present (submission backend from the gateway name); both missing; legacy null `gateway_id`; submission backend equal to the current one (no duplicates); lens dirs of both backends included, of a third backend excluded; job dir of another job excluded.
* `build_logs_archive` with a `tmp_path` root and an initialised session: archive names as in 3.6, manifest present, a file removed between scan and zip is reported and the rest still archived.
* `tests/unit/entrypoint/test_config.py`: `LogSettings.validate_runtime` (relative path, missing, not a directory, not writable).
* `tests/unit/domain/gateway/test_service.py`: the serialized logging config passed to the gateway process carries the expected `path_base` and `job_path_template`; `FIAB_LOGSTDOUT=yea` yields `path_base=None`.
* Remove `get_logs_directory` patches from `tests/unit/domain/run/test_logs.py`.

Integration:
* `tests/integration/test_blueprint.py` (~L899): the archive now has `logs_selection.json` in addition; assert presence of `job_<id>.controller.logs.txt`, exactly one `backend-*.logs.txt`, one `gateway-*` entry, rather than only a total count (keep the count check updated to 15 if it stays).
* Stage 04 adds the rotation integration test which also exercises the bundle after deletion.
