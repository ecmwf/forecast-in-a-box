# Log Persistence, Stage 03a -- Cascade Logging Path Templates (earthkit-workflows)

Part of the log persistence series:

* 01 admin settings apply on restart only
* 02 gateway id instead of cascade proc
* 03a cascade logging path templates (this document, earthkit-workflows repository)
* 03b log unification (forecastbox)
* 04 log rotation

Open questions for all stages are collected in `logPersistence-openQuestions.md`.

Scope: the `cascade` package of the `earthkit-workflows` repository only. Independently shippable (01, 02 and 03a have no mutual dependencies). Prerequisite of 03b, which bumps the dependency and adapts forecastbox.

File paths below are relative to `src/cascade/` of earthkit-workflows (in the forecastbox venv: `.venv/lib/python3.13/site-packages/cascade/`).

## 1. Goal

Replace the string-prefix based `LoggingConfig.path_base` with a `path_template` whose placeholders are resolved per process, so that a deployment (forecastbox) can place each job's logs into its own directory with a name of its choosing, and the gateway's own log elsewhere.

## 2. Non-goals

* Changing the log record format, formatters, logger levels, or the handler setup (`deployment/logging/defaults.py`).
* Changing the split into three files per process (`.logs.txt`, `.stdout.txt`, `.stderr.txt`).
* Cleaning up `/tmp/<job_id>.json` written by `gateway/spawning/local.py`; only a TODO is added (4.6).
* Log rotation or retention on the cascade side.
* Backwards compatibility of the serialized `LoggingConfig` (`path_base` is removed, see 3.4).

## 3. Design

### 3.1 Current state

* `deployment/logging/__init__.py::LoggingConfig(formatter, path_base, disable, ignore)`; `withContext(ctx)` appends `f"{ctx}."` to `path_base`; `process_log_paths(cfg, hostAndRole)` returns `f"{path_base}{hostAndRole}.{logs,stdout,stderr}.txt"`; `path_base` "is expected to have been created beforehand".
* Context accumulation: the gateway spawners (`gateway/spawning/{local,ssh,slurm}.py`) use `withContext(f"job_{job_id}")`; `main.py::run_locally` uses `withContext(f"host_{i}")` for each executor.
* Roles: gateway `roleLoggingStr()` = `gateway.<local %Y-%m-%d_%H-%M-%S>` (`gateway/server.py`), `controller`, `executor`, `executor_<idx>` (`main.py::main_dist`), `shm`, `dsr` (`executor/executor.py`), `worker_<w>` (`executor/executor.py::_start_worker` for stdout/stderr, `executor/runner/entrypoint.py` for the logger).
* The gateway propagates its own `LoggingConfig` to the jobs it spawns, so gateway and job logs necessarily share one prefix.

### 3.2 New `LoggingConfig`

```python
LoggingTemplateKey = Literal["jobId", "createdAt", "host", "role"]

class LoggingConfig(CascadeBaseModel):
    formatter: Literal["line", "json"] = "line"
    path_template: str | None = None
    """If None log to stdout. Otherwise each process logs into files whose path is this template resolved
    with the keys jobId, createdAt, host and role, suffixed by .logs.txt, .stdout.txt or .stderr.txt.
    Parent directories are created as needed."""
    context: dict[str, str] = Field(default_factory=dict)
    """Accumulated values for jobId, createdAt and host. Not intended to be set by the deployer."""
    disable: bool = False
    ignore: bool = False

    def withContext(self, **values: str) -> Self: ...
```

* A validator rejects templates that reference keys other than the four (parse with `string.Formatter().parse`), positional fields, or format specs/conversions.
* `withContext` accepts only `jobId`, `createdAt`, `host`; returns a copy with `context` updated. With `path_template is None` it still records the context (harmless, keeps call sites uniform).

Key semantics:

| Key | Value | Set by |
| --- | --- | --- |
| `jobId` | the gateway job id | gateway spawner, for all processes of the job |
| `createdAt` | UTC `YYYYmmddTHHMMSSZ`: job enqueue time for job processes, gateway start time for the gateway process | gateway |
| `host` | `host_<i>` for processes bound to an executor host (executor, shm, dsr, workers) | `run_locally` / `main_dist` |
| `role` | process role: `gateway`, `controller`, `executor`, `shm`, `dsr`, `worker_<w>` | the process itself (argument of `init_from_obj` etc) |

### 3.3 Resolution (`process_log_paths`)

```python
def process_log_paths(loggingConfig: LoggingConfig, role: str) -> ProcessLogPaths | None:
    if loggingConfig.path_template is None:
        return None
    values = {"jobId": "", "createdAt": "", "host": "", **loggingConfig.context, "role": role}
    resolved = pathlib.Path(loggingConfig.path_template.format_map(values))
    name = ".".join(segment for segment in resolved.name.split(".") if segment)
    prefix = resolved.with_name(name)
    prefix.parent.mkdir(parents=True, exist_ok=True)
    return ProcessLogPaths(logs=f"{prefix}.logs.txt", stdout=f"{prefix}.stdout.txt", stderr=f"{prefix}.stderr.txt")
```

* Keys without a value resolve to the empty string; empty dot-separated segments of the final path component are dropped. So `".../{host}.{role}"` gives `host_0.executor` for an executor and `controller` for the controller.
* `process_log_paths` now has a side effect (directory creation). It is the single place every process goes through before opening a log file (`as_dict_config` calls it; `executor/executor.py::_start_worker` calls it directly), so every process is self-sufficient on whichever host it runs.
* `as_dict_config(cfg, role)` and `init_from_obj(cfg, role)` keep their shape; the parameter formerly called `hostAndRole` is renamed `role`.

Examples:

| Template | Process | Resulting log file |
| --- | --- | --- |
| `/logs/{createdAt}.{jobId}.{host}.{role}` | worker 1 on host 0 of job `abc` | `/logs/20260515T101113Z.abc.host_0.worker_1.logs.txt` |
| `/logs/job-{createdAt}-{jobId}/{host}.{role}` | controller of job `abc` | `/logs/job-20260515T101113Z-abc/controller.logs.txt` |
| `/logs/gateway-{createdAt}.{role}` | gateway | `/logs/gateway-20260515T101000Z.gateway.logs.txt` |

### 3.4 Gateway: separate configs for itself and for jobs

* `gateway/server.py::serve(url, loggingConfigSer=None, jobLoggingConfigSer=None, ...)`; CLI via `fire` gains `--jobLoggingConfigSer`. When `jobLoggingConfigSer` is None, jobs use the gateway's own config (single-template deployments keep working).
* The gateway resolves its own config with `withContext(createdAt=<gateway start>)` and role `gateway` (replaces `roleLoggingStr()` and its local-time suffix; uniqueness across gateway restarts is now the template author's responsibility, eg via `{createdAt}`).
* `gateway/router.py::JobRouter` receives the job config, records the UTC enqueue time per job in `enqueue_job` (dropped together with the job on eviction), and `maybe_spawn` passes it to `spawn_subprocess`.
* Spawners (`gateway/spawning/__init__.py`, `local.py`, `ssh.py`, `slurm.py`): `jobLoggingConfig.withContext(jobId=job_id, createdAt=<enqueue token>)` replaces `withContext(f"job_{job_id}")`.
* `path_base` is removed outright; serialized configs containing it fail validation. This is a breaking change of the logging CLI parameter; release it as such (minor version bump, changelog entry).

## 4. Implementation Steps

1. `deployment/logging/__init__.py`: model, validator, `withContext`, `process_log_paths`, renames; module docstring updated (cascading propagation now accumulates keyed context instead of a string prefix).
2. A small helper `deployment/logging/__init__.py::created_at_token(value: datetime) -> str` producing UTC `%Y%m%dT%H%M%SZ`.
3. `gateway/server.py`: `serve` signature, own-config context, remove `roleLoggingStr`.
4. `gateway/router.py`, `gateway/spawning/*`: job config propagation and enqueue times.
5. `main.py`: `run_locally` uses `withContext(host=f"host_{i}")`; `main_dist` executor branch uses `withContext(host=f"host_{idx}")` and role `executor` (instead of role `executor_<idx>`); `launch_executor` unchanged.
6. `gateway/spawning/local.py`: above the `/tmp/{job_id}.json` write add `# TODO remove the json at job collection time or earlier`. Do not change the behaviour.
7. `executor/executor.py`: `_start_worker` keeps calling `process_log_paths(self.loggingConfig, f"worker_{worker.worker}")` (now creating the directory as a side effect).
8. Docs: the logging section of `docs/cascade/architecture.md` (or wherever `path_base` is described): template keys, resolution rules, separate gateway/job configs.

## 5. Tests (earthkit-workflows)

* Template validation: unknown key, positional field, format spec rejected; valid templates accepted.
* `process_log_paths`: each example of 3.3; missing keys collapse cleanly; parent directories are created (nested, already existing); `path_template=None` returns None.
* `withContext`: rejects unknown keys; accumulates; does not mutate the original.
* Gateway: with a `jobLoggingConfigSer`, a spawned local job's controller log appears under the job template, the gateway log under the gateway template; without it, both use the single config.
* Enqueue time: two jobs enqueued at different times get different `createdAt`; evicted jobs drop their entry.
* Existing tests that construct `LoggingConfig(path_base=...)` are migrated to templates.

## 6. Release

Release a new earthkit-workflows version; stage 03b bumps the forecastbox lower bound to it.
