# Log Persistence, Stage 04 -- Log Rotation

Part of the log persistence series:

* 01 admin settings apply on restart only
* 02 gateway id instead of cascade proc
* 03a cascade logging paths (earthkit-workflows)
* 03b log unification (forecastbox)
* 04 log rotation (this document)

Open questions for all stages are collected in `logPersistence-openQuestions.md`.

Scope: `python/backend` only. Depends on stage 03b (root layout, `utility/logs.py`) and stage 02 (gateway ids).

## 1. Goal

A managed maintenance thread periodically deletes old log entities from the log root, bounded by age (default 7 days) and by entity count (default 1024), without deleting logs that are still being written. An admin endpoint triggers a pass on demand.

## 2. Non-goals

The implementer must not attempt any of these:

* bounding the size of the current backend log file (it is protected and may grow unbounded in a long-running backend);
* cleaning legacy log directories or anything outside the log root, or any foreign entry inside it;
* rotation of remote gateway logs or of anything cascade writes outside the root (eg `/tmp/<job_id>.json`);
* exposing rotation status beyond the generic `/status` concurrency section;
* making the initial delay or the interval configurable.

## 3. Background

* Stage 03b layout: the root contains only top-level entities -- backend log files, gateway log files, job directories, lens directories -- recognised by `utility/logs.py::scan_log_root`; anything else is foreign. Every directory holds a bounded number of files.
* `domain/maintenance/garbage_collector.py` is the template: long-lived thread owned by `ExecutionManager`, registered in `entrypoint/initializers.py::_register_garbage_collector` at stage 2, `threading.Event` wake, pydantic `StatusModel` swapped on update, `stop_request`, `trigger_cleanup` called from `routes/admin.py` `POST /admin/triggerCleanup`, integration test `tests/integration/test_maintenance.py` polling `/status` under `concurrency.threads.<name>`.

## 4. Design

### 4.1 Settings

Added to stage 03b's `LogSettings`:

```python
max_age_days: int | None = Field(default=7, ge=1)
"""Log entities not modified for longer than this are deleted. None disables age-based rotation."""
max_entity_count: int | None = Field(default=1024, ge=0)
"""Upper bound on the number of log entities (backend logs, gateway logs, job directories, lens directories) in the log directory. None disables count-based rotation."""
```

Read on every pass (no snapshot needed; with stage 01 they are constant per process anyway). The root and current backend id come from `get_log_session()`.

Hard-coded module constants: `INITIAL_DELAY_SECONDS = 20 * 60`, `ROTATION_INTERVAL_SECONDS = 6 * 60 * 60`, `FOREIGN_BACKEND_GRACE_SECONDS = 60 * 60`.

### 4.2 Schedule

Like the GC prototype: no pass at startup; first pass `INITIAL_DELAY_SECONDS` after thread start, then every `ROTATION_INTERVAL_SECONDS`, or when triggered. A trigger resets the wait (the next periodic pass is `ROTATION_INTERVAL_SECONDS` after the triggered one).

### 4.3 Entity age

* file entity: its mtime;
* directory entity: the max mtime of the regular files directly inside it, or the directory's own mtime when empty.

Using modification time (not the creation time in the job name) keeps long-running jobs alive and treats all kinds uniformly.

### 4.4 Protection

An entity is never deleted when any of these holds:

1. it is the current backend's log file (`kind == backend and backend_id == session.backend_id`);
2. it is the gateway log of the currently connected local gateway (`is_local_gateway_id(current)` and `gateway_token == gateway_launch_token(current)` with `current = get_current_gateway_id()`, if a gateway is running);
3. it is a job directory whose job id belongs to a run in a non-terminal status (anything other than `completed`, `failed`, `stopped`), per the jobs database. This explicitly includes `unknown`: it is not a final state, the backend is expected to eventually replace it with a final one, which then allows rotation;
4. it is a lens directory of a lens instance currently known to the lens manager;
5. it belongs to another backend (`backend_id != session.backend_id`) and its age is less than `FOREIGN_BACKEND_GRACE_SECONDS` -- protects processes of a previous, uncleanly terminated backend that may still be writing.

Entities of the current backend that are not covered by 1-4 (finished jobs, closed lenses, previous gateways) are deletable immediately; this keeps a long-running operational backend bounded.

### 4.5 Pass algorithm

`_rotate_once(root, now, protected: Callable[[LogEntity, float], bool], max_age_days, max_entity_count, stop_event) -> RotationResult` -- pure apart from deletion, unit-testable with an injected predicate.

```
entities = scan_log_root(root)                     # foreign entries never appear
aged = [(e, age(e)) for e in entities]
deletable = [(e, a) for e, a in aged if not protected(e, a)]

to_delete = []
if max_age_days is not None:
    to_delete += [e for e, a in deletable if a > max_age_days * 86400]
if max_entity_count is not None:
    remaining = len(entities) - len(to_delete)
    for e, a in sorted(deletable not in to_delete, by age descending):   # oldest first
        if remaining <= max_entity_count: break
        to_delete.append(e); remaining -= 1
    if remaining > max_entity_count: log warning "protected entities exceed max_entity_count"

for e in to_delete:
    if stop_event.is_set(): break
    file -> os.unlink; directory -> shutil.rmtree
    FileNotFoundError ignored; other OSError logged and counted, pass continues
```

Safety rules: only entries returned by `scan_log_root` are touched (top-level, fully matching names, correct entry type, symlinks never followed); `shutil.rmtree` is only called on such directories.

### 4.6 Status and trigger

```python
class LogRotationState(StrEnum):
    idle = "idle"
    rotating = "rotating"
    stopped = "stopped"

class LogRotationStatus(StatusModel):
    state: LogRotationState
    last_attempt_at: dt.datetime | None = None
    last_success_at: dt.datetime | None = None
    next_wake_at: dt.datetime | None = None
    last_deleted_count: int | None = None
    last_failure: str | None = None
```

Exposed only through the generic `/status` concurrency section (`concurrency.threads.log-rotation`). Trigger: `POST /api/v1/admin/triggerLogRotation`, admin only, returns once requested; 409 when the thread is not running.

## 5. Implementation Steps

1. `utility/config.py`: `ConcurrentThreads.LogRotation = "log-rotation"`; the two `LogSettings` fields.
2. `domain/run/db.py`: `list_active_cascade_job_ids() -> frozenset[JobId]` -- synchronous, takes the jobs-db lock via `dbRetry` like every helper, returns cascade job ids of non-deleted runs in a non-terminal status. Reuse the terminal set from `domain/run/stop.py` (move `_TERMINAL_STATUSES` to a shared place in the run domain, eg `domain/run/types.py`, if needed to avoid importing a private name).
3. `domain/lens/manager.py`: `list_live_lens_instance_ids() -> frozenset[LensInstanceId]` reading the pyrsistent `LensInstanceManager.instances` lock-free.
4. `domain/maintenance/log_rotation.py` (new), structured like `garbage_collector.py`: `LogRotationRuntime` (wake event, status), `_publish`, `_protection_predicate()` (gathers session, current local gateway launch token via `gateway_launch_token(get_current_gateway_id())` when `is_local_gateway_id` holds with gateway exceptions mapped to "no current gateway", active job ids, live lens ids -- once per pass), `_rotate_once`, `log_rotation_entrypoint(stop_event)` (wait `INITIAL_DELAY_SECONDS` on the wake event, then loop), `log_rotation_stop_request`, `log_rotation_status`, `trigger_log_rotation` raising `LogRotationNotRunning` (add to `domain/maintenance/exceptions.py`). The thread calls the db helper directly on its own thread (allowed for background threads).
5. `entrypoint/initializers.py`: `_register_log_rotation()` next to `_register_garbage_collector`, `stage=2`, called from `_start_execution_runtime`.
6. `routes/admin.py`: `POST /triggerLogRotation` mirroring `trigger_cleanup_endpoint` (consult the `routes/__init__.py` docstring; new route, no contract change elsewhere).
7. Docstrings: `domain/maintenance/__init__.py` (now also log rotation; depends on Run, Lens and Gateway domains and `utility.logs`); `domain/lens/__init__.py` ("depended on by Maintenance"); run and gateway domain docstrings ("depended on by Maintenance"). Check acyclicity: none of run, lens, gateway depend on maintenance.
8. Docs: `docs/troubleshooting.md` / config reference: retention settings, the trigger endpoint.

## 6. Tests

Unit (`tests/unit/domain/maintenance/test_log_rotation.py`), on a `tmp_path` root with entities created via the `utility/logs.py` helpers and mtimes set with `os.utime`:
* age rule deletes only entities older than `max_age_days`;
* count rule deletes oldest first down to the limit; `max_entity_count=0` deletes every unprotected entity;
* each protection rule 1-5 in isolation;
* `None` disables each rule;
* foreign files and directories, symlinks to directories, and files inside the root that look like entities but have the wrong type are untouched;
* a vanished entity does not fail the pass; an `OSError` is counted and the pass continues;
* `stop_event` set mid-pass stops deleting;
* entrypoint: no pass before the initial delay (use a short patched delay), trigger wakes it, status transitions.

Unit for `list_active_cascade_job_ids` and `list_live_lens_instance_ids`.

Integration (`tests/integration/test_log_rotation.py`, new), modelled on `test_maintenance.py`:

```python
# TODO very fragile and affecting others -- pay exclusive care and attention when migratitng to tests/runner
```

* `tests/integration/conftest.py` starts the backend with `config.backend.logs.max_entity_count = 0` (global for the whole session).
* Scenario: submit a run (reuse the simplest blueprint helper used by existing run tests), wait for `completed`, fetch `/run/logs` and assert it contains `job_<id>.*` entries; `POST /admin/triggerLogRotation`; poll `/status` until `concurrency.threads.log-rotation.component_status.last_success_at` advances; fetch `/run/logs` again and assert it contains no `job_` entries (the meaning of an "empty" bundle here) and that `logs_selection.json` notes the missing job directory.
* The protected entities must *always* be present, both before and after the rotation: assert exactly one `backend-<id>.logs.txt` (the current backend) and exactly one `gateway-*` entry (the current gateway) in both bundles, and that the corresponding files still exist in the log root after the pass.
* The 20 minute initial delay means an automatic pass with `max_entity_count = 0` could fire during the session and delete job directories other tests inspect. Accepted: an integration session running 20 minutes or longer is considered broken anyway; the move to `tests/runner` will make this robust.
* `test_trigger_log_rotation_forbidden_for_user` with the user client, mirroring the GC test.
