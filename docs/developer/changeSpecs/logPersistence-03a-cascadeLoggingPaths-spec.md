# Log Persistence, Stage 03a -- Cascade Logging Paths (earthkit-workflows)

Part of the log persistence series:

* 01 admin settings apply on restart only
* 02 gateway id instead of cascade proc
* 03a cascade logging paths (this document, earthkit-workflows repository)
* 03b log unification (forecastbox)
* 04 log rotation

Open questions for all stages are collected in `logPersistence-openQuestions.md`.

Scope: the `cascade` package of the `earthkit-workflows` repository, including its tests. Independently shippable (01, 02 and 03a have no mutual dependencies). Prerequisite of 03b, which bumps the dependency and adapts forecastbox.

File paths below are relative to `src/cascade/` of earthkit-workflows (in the forecastbox venv: `.venv/lib/python3.13/site-packages/cascade/`).

## 1. Goal

Replace the string-prefix based `LoggingConfig.path_base` with two path templates: one for the gateway's own log, and one for all processes of a job, resolved per process. This lets a deployment (forecastbox) place the gateway log and each job's logs wherever it wants, eg a directory per job.

## 2. Non-goals

* Changing the log record format, formatters, logger levels, or the handler setup (`deployment/logging/defaults.py`).
* Changing the split into three files per process (`.logs.txt`, `.stdout.txt`, `.stderr.txt`).
* Cleaning up `/tmp/<job_id>.json` written by `gateway/spawning/local.py`; only a TODO is added (step 7).
* Log rotation or retention on the cascade side.
* Backwards compatibility of the serialized `LoggingConfig`: `path_base` is removed, and there are no other deployments relying on it.

## 3. Design

### 3.1 Current state

* `deployment/logging/__init__.py::LoggingConfig(formatter, path_base, disable, ignore)`; `withContext(ctx)` appends `f"{ctx}."` to `path_base`; `process_log_paths(cfg, hostAndRole)` returns `f"{path_base}{hostAndRole}.{logs,stdout,stderr}.txt"`; `path_base` "is expected to have been created beforehand".
* Context accumulation: the gateway spawners (`gateway/spawning/{local,ssh,slurm}.py`) use `withContext(f"job_{job_id}")`; `main.py::run_locally` uses `withContext(f"host_{i}")` for each executor.
* Roles: gateway `roleLoggingStr()` = `gateway.<local %Y-%m-%d_%H-%M-%S>` (`gateway/server.py`), `controller`, `executor`, `executor_<idx>` (`main.py::main_dist`), `shm`, `dsr` (`executor/executor.py`), `worker_<w>` (`executor/executor.py::_start_worker` for stdout/stderr, `executor/runner/entrypoint.py` for the logger).
* The gateway propagates its own `LoggingConfig` to the jobs it spawns, so gateway and job logs necessarily share one prefix.

### 3.2 New `LoggingConfig`

```python
class LoggingConfig(CascadeBaseModel):
    formatter: Literal["line", "json"] = "line"
    gateway_path_template: str | None = None
    """Path prefix template of the gateway's own log files, with the key createdAt (gateway start); .logs.txt is appended.
    If None the gateway logs to stdout. Parent directories are created as needed."""
    job_path_template: str | None = None
    """Path prefix template for every process of every job, with the keys jobId, createdAt and hostAndRole.
    If None job processes log to stdout. Parent directories are created as needed."""
    context: dict[str, str] = Field(default_factory=dict)
    """Values accumulated while the config propagates (jobId, createdAt, host). Not intended to be set by the deployer."""
    disable: bool = False
    ignore: bool = False

    def withContext(self, **values: str) -> Self: ...
```

* Template validation (pydantic validator, via `string.Formatter().parse`), no positional fields, format specs or conversions in either template:
  * `gateway_path_template`: only the key `createdAt`, optional (a template without it is a fixed path);
  * `job_path_template`: only the keys `jobId`, `createdAt`, `hostAndRole`; `{hostAndRole}` must be present (otherwise all processes of a job would write into the same files).
* `withContext` accepts only `jobId`, `createdAt`, `host`; returns a copy with `context` updated. It records values even when the paths are None (keeps call sites uniform).
* The gateway passes the whole config on to its jobs; `gateway_path_template` is simply unused there. The spawner's `withContext(createdAt=...)` overwrites the gateway's own `createdAt` in the propagated context.

Key semantics:

| Key | Value | Source |
| --- | --- | --- |
| `jobId` | the gateway job id | context, set by the gateway spawner for all processes of the job |
| `createdAt` | UTC `YYYYmmddTHHMMSSZ`: the gateway start for the gateway template, the job's enqueue at the gateway for the job template | context, set by `serve` at gateway start and overwritten by the gateway spawner per job |
| `hostAndRole` | `<host>.<role>` when a host is in context, else `<role>` | computed from the context `host` (`host_<i>`, set by `run_locally` / `main_dist`) and the process role (`controller`, `executor`, `shm`, `dsr`, `worker_<w>`) |

### 3.3 Resolution

```python
def gateway_log_paths(loggingConfig: LoggingConfig) -> ProcessLogPaths | None:
    if loggingConfig.gateway_path_template is None:
        return None
    values = {k: v for k, v in loggingConfig.context.items() if k == "createdAt"}
    try:
        prefix = loggingConfig.gateway_path_template.format_map(values)
    except KeyError as e:
        raise LoggingContextMissing(f"gateway logging template requires {e.args[0]} which is not set") from e
    return _paths_for(pathlib.Path(prefix))

def process_log_paths(loggingConfig: LoggingConfig, role: str) -> ProcessLogPaths | None:
    if loggingConfig.job_path_template is None:
        return None
    host = loggingConfig.context.get("host")
    values = {k: v for k, v in loggingConfig.context.items() if k in ("jobId", "createdAt")}
    values["hostAndRole"] = f"{host}.{role}" if host else role
    try:
        prefix = loggingConfig.job_path_template.format_map(values)
    except KeyError as e:
        raise LoggingContextMissing(f"logging template requires {e.args[0]} which is not set for role {role}") from e
    return _paths_for(pathlib.Path(prefix))

def _paths_for(prefix: pathlib.Path) -> ProcessLogPaths:
    prefix.parent.mkdir(parents=True, exist_ok=True)
    return ProcessLogPaths(logs=f"{prefix}.logs.txt", stdout=f"{prefix}.stdout.txt", stderr=f"{prefix}.stderr.txt")
```

* Strict: a key referenced by the template without a value is an error (`LoggingContextMissing`, a `ValueError`), raised when the process sets up logging. Eg running `cascade.main local` standalone with a template referencing `{jobId}` fails fast; standalone users use a template with `{hostAndRole}` only.
* Directory creation happens in the path functions as the single place every process goes through before opening a log file, so every process is self-sufficient on whichever host it runs.
* `as_dict_config(loggingConfig, paths: ProcessLogPaths | None)` and `init_from_obj(loggingConfig, paths: ProcessLogPaths | None)` take the already resolved paths (None meaning stdout); the gateway passes `gateway_log_paths(cfg)`, every job process `process_log_paths(cfg, role)`. `init_from_cliparam` gets the same split: `init_gateway_from_cliparam(cliparam)` and `init_from_cliparam(cliparam, role)`. The parameter formerly called `hostAndRole` is renamed `role` everywhere it denotes the bare role.

Examples:

| Config | Process | Resulting log file |
| --- | --- | --- |
| `gateway_path_template="/logs/gateway-{createdAt}"` | gateway started at 10:10:00 UTC | `/logs/gateway-20260515T101000Z.logs.txt` |
| `job_path_template="/logs/job-{createdAt}-{jobId}/{hostAndRole}"` | controller of job `abc` | `/logs/job-20260515T101113Z-abc/controller.logs.txt` |
| same | worker 1 on host 0 of job `abc` | `/logs/job-20260515T101113Z-abc/host_0.worker_1.logs.txt` (+ `.stdout.txt`, `.stderr.txt`) |
| `job_path_template="/logs/{createdAt}.{jobId}.{hostAndRole}"` | executor on host 1 of job `abc` | `/logs/20260515T101113Z.abc.host_1.executor.logs.txt` |

### 3.4 Gateway and propagation

* `gateway/server.py::serve`: signature unchanged; at start it does `loggingConfig = loggingConfig.withContext(createdAt=created_at_token(<now UTC>))`, then initialises its own logging from `gateway_log_paths` (role `gateway`). `roleLoggingStr()` and its local-time suffix are removed; the gateway imputes its start time via `{createdAt}` instead. A deployer reusing a template without `{createdAt}` gets one appended file across restarts, which is acceptable (log lines carry the pid).
* `gateway/router.py::JobRouter` records the UTC enqueue time per job in `enqueue_job` (dropped together with the job on eviction); `maybe_spawn` passes it to `spawn_subprocess`.
* Spawners (`gateway/spawning/__init__.py`, `local.py`, `ssh.py`, `slurm.py`): `loggingConfig.withContext(jobId=job_id, createdAt=created_at_token(enqueued_at))` replaces `withContext(f"job_{job_id}")`.
* `main.py`: `run_locally` uses `withContext(host=f"host_{i}")`; `main_dist` executor branch uses `withContext(host=f"host_{idx}")` and role `executor` (instead of role `executor_<idx>`), consistent with local mode.
* `path_base` is removed outright; serialized configs containing it fail validation. Breaking change of the logging CLI parameter; release as such (version bump, changelog entry).

## 4. Implementation Steps

1. `deployment/logging/__init__.py`: model, validator, `withContext`, `gateway_log_paths`, `process_log_paths`, `LoggingContextMissing`, `created_at_token(value: datetime) -> str` (UTC `%Y%m%dT%H%M%SZ`), adapted `as_dict_config`/`init_from_obj`/`init_from_cliparam`; module docstring updated (propagation accumulates keyed context; gateway path vs job template).
2. `gateway/server.py`: gateway logging via `gateway_log_paths`, remove `roleLoggingStr`.
3. `gateway/router.py`: enqueue times.
4. `gateway/spawning/*`: job context.
5. `main.py`: host context, `main_dist` role change.
6. `executor/executor.py`: `_start_worker` keeps calling `process_log_paths(self.loggingConfig, f"worker_{worker.worker}")` (now resolving the template and creating the directory); `shm`/`dsr` setup via the adapted `as_dict_config`.
7. `gateway/spawning/local.py`: above the `/tmp/{job_id}.json` write add `# TODO remove the json at job collection time or earlier`. Do not change the behaviour.
8. Docs: the logging section of `docs/cascade/architecture.md` (and anywhere else `path_base` is described): the two fields, template keys, strict resolution, directory creation.

## 5. Tests (earthkit-workflows)

Unit:
* Template validation: unknown key (for each template), positional field, format spec, missing `{hostAndRole}` in the job template rejected; valid templates accepted.
* `process_log_paths`: each example of 3.3; `hostAndRole` with and without host context; referenced but unset key raises `LoggingContextMissing`; parent directories created (nested, already existing); `job_path_template=None` returns None.
* `gateway_log_paths`: `{createdAt}` resolved from the gateway start; template without keys; directory creation; None returns None.
* `withContext`: rejects unknown keys; accumulates; does not mutate the original.
* Enqueue time: two jobs enqueued at different times get different `createdAt`; evicted jobs drop their entry.

Integration -- the repository's integration tests need an overall review in the context of this change, not just mechanical fixes:
* Find every test that constructs `LoggingConfig`, passes `--loggingConfigSer`/`loggingConfigSer`, or asserts on log file names or locations (grep the test tree for `path_base`, `LoggingConfig(`, `loggingConfigSer`, `logs.txt`, `roleLoggingStr`, `job_`, `gateway.`). Migrate each to the new fields, and re-check that what it asserts still makes sense with the new layout (eg tests that list a log directory and expect flat `job_<id>.*` files).
* Add an integration test: a gateway with `gateway_path_template` containing `{createdAt}` and a directory-per-job `job_path_template` runs a small local job with 1 host and 2 workers; assert the gateway log file exists at the expected path, and the job directory contains exactly `controller`, `host_0.executor`, `host_0.shm`, `host_0.dsr` and `host_0.worker_<w>` (logs, stdout, stderr) files.
* Add an integration test for stdout mode (both fields None): no files are created.

## 6. Release

Release a new earthkit-workflows version; stage 03b bumps the forecastbox lower bound to it.
