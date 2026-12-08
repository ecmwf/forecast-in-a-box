# Log Persistence, Stage 02 -- Gateway Id Instead of Cascade Proc

Part of the log persistence series:

* 01 admin settings apply on restart only
* 02 gateway id instead of cascade proc (this document)
* 03a cascade logging path templates (earthkit-workflows)
* 03b log unification (forecastbox)
* 04 log rotation

Open questions for all stages are collected in `logPersistence-openQuestions.md`.

Scope: `python/backend` only. Independently shippable (01, 02 and 03a have no mutual dependencies). Prerequisite of 03b: the logs bundle finds the run's gateway log via the stored gateway id.

Design-phase exception: this stage deliberately changes an existing schemata class and renames a database column, including a one-off in-place migration (section 3.3). These are the only breaches of the "do not change existing schemata classes" / database compatibility guidelines allowed for this stage; the implementer must not introduce any further ones.

## 1. Goal

Replace the "cascade proc" value stored per run (gateway pid or ad hoc string) with a **gateway id** that identifies the gateway the run was submitted to. Rename the column, ORM attribute and `RunRecord` field to `cascade_gateway_id`.

## 2. Non-goals

* An API for externally managed (unmanaged) gateways to report their own id. Unmanaged gateways get a derived placeholder id (3.1) until such an API exists.
* Any change to the run polling semantics beyond replacing the compared value.
* Changing the user-visible lost-output reason `"Gateway Proc changed"`: it is part of the `lost_task_ids` API response and asserted by `tests/integration/test_blueprint.py`.
* Handling of legacy rows beyond the type conversion described in 3.3 (deployments are assumed to start clean).

## 3. Design

### 3.1 Gateway id

`GatewayId = NewType("GatewayId", str)` in a new `domain/gateway/types.py`, format `<host>:<qualifier>`:

| Gateway | Id | Example |
| --- | --- | --- |
| local (self-managed process) | `localhost:<launch time>` | `localhost:20260515T101113Z` |
| remote (self-managed over ssh) | `<ssh hostname from cascade_url>:<launch time>` | `hpc-login1:20260515T101113Z` |
| unmanaged | `<hostname from cascade_url>:unmanaged` | `gw.example.org:unmanaged` |

* `<launch time>` is the UTC time of `launch_gateway`, formatted `YYYYmmddTHHMMSSZ` (no randomness).
* Uniqueness within a backend process: launches are serialized by `GatewayConnectionManager.lock`; the service remembers the last generated timestamp and, if the new one is equal, sleeps until the next second and regenerates. Across backend restarts the timestamps differ by construction (a backend start takes seconds).
* Ids always contain `:` and letters, so they are never numeric (relevant for sqlite type affinity, 3.3).
* Unmanaged ids are constant per configured URL -- the same semantics as today's `"unmanaged"` (outputs of completed runs are assumed to stay available), plus the host for diagnostics.

Helpers in `domain/gateway/types.py`:

* `local_gateway_id(launched_at: datetime) -> GatewayId`
* `remote_gateway_id(host: str, launched_at: datetime) -> GatewayId`
* `unmanaged_gateway_id(cascade_url: str) -> GatewayId`
* `local_gateway_launch_token(gateway_id: GatewayId) -> str | None` -- the `<launch time>` part for `localhost:` ids, else `None`. Used by 03b to map the stored id to the gateway log file name.

Time helpers in `utility/time.py` (shared with 03b): `log_token_timestamp(value: datetime) -> str` (UTC `%Y%m%dT%H%M%SZ`), `parse_log_token_timestamp(token: str) -> datetime`, `LOG_TOKEN_TIMESTAMP_PATTERN = r"\d{8}T\d{6}Z"`. They replace `log_directory_timestamp` once 03b removes its last user; until then both coexist.

### 3.2 Current state being replaced

* `schemata/run.py::Run.cascade_proc = Column(Integer, nullable=True)`; `domain/run/db.py::RunRecord.cascade_proc: int | None`.
* `domain/gateway/service.py::get_current_cascade_proc() -> int | str`: pid for local, `uuid5(NAMESPACE_OID, repr(handle)).hex[:8]` for remote (coerced to an integer by sqlite when all digits), `"unmanaged"` for unmanaged.
* Written in `domain/run/background.py` after a successful submission; read in `domain/run/service.py::_poll_and_update_once` to decide whether outputs of a completed run are still held by the live gateway. Pids are reused, so this comparison can give false positives today.
* Not exposed in any API response, frontend, cli or mcp server.

### 3.3 Database

* ORM: `cascade_gateway_id = Column(String(255), nullable=True)` replaces `cascade_proc`. The `RunRecord` field and all keyword arguments to `update_run_runtime` use the same name.
* One-off migration of existing databases, in `schemata/jobs.py::create_db_and_tables`, before `Base.metadata.create_all(sync_engine)`:
  ```python
  inspector = sqlalchemy.inspect(sync_engine)
  if inspector.has_table("run"):
      columns = {column["name"] for column in inspector.get_columns("run")}
      if "cascade_proc" in columns and "cascade_gateway_id" not in columns:
          with sync_engine.begin() as connection:
              connection.execute(text("ALTER TABLE run RENAME COLUMN cascade_proc TO cascade_gateway_id"))
  ```
  Idempotent, runs at every startup (including warmup), needs SQLite >= 3.25 (bundled with all supported Pythons). Log at info when it fires.
* Migrated databases keep the column's INTEGER affinity; the new ids are non-numeric, so sqlite stores them as TEXT unchanged. New databases get `VARCHAR(255)`.
* Legacy values (pids, uuid5 fragments) are read as `GatewayId(str(value))` in `_to_run_record`; they never equal a new id, so legacy completed runs are treated as "gateway changed".

## 4. Implementation

1. `utility/time.py`: the helpers from 3.1.
2. `domain/gateway/types.py`: `GatewayId` and helpers from 3.1.
3. `domain/gateway/service.py`:
   * add `gateway_id: GatewayId` to `LocalProcess` and `RemoteTunnel`;
   * `RemoteUrl` gets `gateway_id: GatewayId` too, built in `_initial_connection` via `unmanaged_gateway_id(config.cascade.gateway.cascade_url)`;
   * `launch_gateway`: generate the id (with the same-second guard, state kept on `GatewayConnectionManager.last_launch_token`) for local and remote; log at info `launched gateway {gateway_id}` with the pid (local) or tunnel target (remote);
   * replace `get_current_cascade_proc() -> int | str` with `get_current_gateway_id() -> GatewayId`, identical raising semantics (`GatewayNotStarted`, `GatewayExited`), returning `connection.gateway_id`. Drop the `uuid5` derivation.
4. `schemata/run.py`: the column from 3.3; update the class docstring if it mentions cascade identifiers.
5. `schemata/jobs.py`: the migration from 3.3 (imports `sqlalchemy.inspect`, `sqlalchemy.text`).
6. `domain/run/db.py`: `RunRecord.cascade_gateway_id: GatewayId | None`, conversion in `_to_run_record`.
7. `domain/run/background.py`: `cascade_gateway_id=get_current_gateway_id()`.
8. `domain/run/service.py`: `_current_cascade_proc_or_none` -> `_current_gateway_id_or_none`, `stored_cascade_proc` -> `stored_gateway_id`; reword the TODO near L392 ("jobs with inactive cascade_proc_id") to the gateway id. Keep the `"Gateway Proc changed"` string.
9. Docstrings: gateway domain `__init__.py` (owns gateway ids), run domain where cascade proc is mentioned.

## 5. Tests

* `tests/unit/domain/gateway/test_service.py`: replace the three `get_current_cascade_proc` tests: local returns `localhost:<ts>` as generated at launch; two launches within the same second get distinct ids (patch the clock); remote returns `<host>:<ts>` and raises `GatewayExited` when the tunnel is down; unmanaged returns `<host>:unmanaged`; exited local process raises.
* `tests/unit/domain/gateway/test_types.py` (new): id formats, `local_gateway_launch_token` for local, remote and unmanaged ids, non-numeric property.
* `tests/unit/domain/run/test_service.py`, `test_run_detailed_report.py`: rename the field; the "different gateway" test uses two distinct ids.
* Unit test for the migration: create a sqlite file with the old `run` table (raw DDL including `cascade_proc INTEGER` and a row with an integer value), run `create_db_and_tables` against it (patch the engine to the temp file), assert the column is renamed, the row reads back as `GatewayId("12345")`, a new id round-trips, and a second invocation is a no-op.
* Integration: existing run tests cover submission and polling.
