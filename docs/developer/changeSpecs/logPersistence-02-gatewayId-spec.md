# Log Persistence, Stage 02 -- Gateway Id Instead of Cascade Proc

Part of the log persistence series:

* 01 admin settings apply on restart only
* 02 gateway id instead of cascade proc (this document)
* 03a cascade logging paths (earthkit-workflows)
* 03b log unification (forecastbox)
* 04 log rotation

Open questions for all stages are collected in `logPersistence-openQuestions.md`.

Scope: `python/backend` only. Independently shippable (01, 02 and 03a have no mutual dependencies). Prerequisite of 03b: the logs bundle finds the run's gateway log via the stored gateway id.

Design-phase exception: this stage deliberately changes an existing schemata class and renames a database column without any migration, breaking existing `job.db` files (section 3.3). These are the only breaches of the "do not change existing schemata classes" / database compatibility guidelines allowed for this stage; the implementer must not introduce any further ones.

## 1. Goal

Replace the "cascade proc" value stored per run (gateway pid or ad hoc string) with a **gateway id** that identifies the gateway the run was submitted to. Rename the column, ORM attribute and `RunRecord` field to `cascade_gateway_id`.

## 2. Non-goals

* An API for externally managed (unmanaged) gateways to report their own id. Unmanaged gateways get a derived placeholder id (3.1) until such an API exists.
* Any change to the run polling semantics beyond replacing the compared value.
* Changing the user-visible lost-output reason `"Gateway Proc changed"`: it is part of the `lost_task_ids` API response and asserted by `tests/integration/test_blueprint.py`.
* Any database migration, compatibility shim or startup detection for existing `job.db` files (3.3). Crashing with a 500 on the first run query against a stale database is accepted.
* Distinguishing managed from unmanaged gateways by the id. Today the `unmanaged` qualifier happens to make them distinguishable; once unmanaged gateways report their own launch time this will no longer hold, which is intended.

## 3. Design

### 3.1 Gateway id

`GatewayId = NewType("GatewayId", str)` in a new `domain/gateway/types.py`, format `<host>:<qualifier>`:

| Gateway | Id | Example |
| --- | --- | --- |
| local (self-managed process) | `localhost:<launch time>` | `localhost:20260515T101113Z` |
| remote (self-managed over ssh) | `<ssh hostname from cascade_url>:<launch time>` | `hpc-login1:20260515T101113Z` |
| unmanaged | `<hostname from cascade_url>:unmanaged` (placeholder until unmanaged gateways report their launch time) | `gw.example.org:unmanaged` |

* `<launch time>` is the UTC time of `launch_gateway`, formatted `YYYYmmddTHHMMSSZ` (no randomness).
* Uniqueness within a backend process: launches are serialized by `GatewayConnectionManager.lock`. The connection objects carry `gateway_id` and `launched_at`; the manager additionally keeps `last_launched_at: datetime | None` (the connection itself is reset to `None` on stop, the timestamp is not). Under the lock, `launch_gateway` checks whether `log_token_timestamp(now)` equals `log_token_timestamp(last_launched_at)`; if so it does `time.sleep(1)` and takes a fresh `now`. Across backend restarts the timestamps differ by construction (a backend start takes seconds).
* Hostnames come from the configured `cascade_url` (no DNS lookup); an unmanaged URL with `localhost` yields `localhost:unmanaged`, still distinct from local ids by the qualifier.
* Unmanaged ids are constant per configured URL -- the same semantics as today's `"unmanaged"` (outputs of completed runs are assumed to stay available), plus the host for diagnostics.

Helpers in `domain/gateway/types.py`:

* `local_gateway_id(launched_at: datetime) -> GatewayId`
* `remote_gateway_id(host: str, launched_at: datetime) -> GatewayId`
* `unmanaged_gateway_id(cascade_url: str) -> GatewayId`
* `split_gateway_id(gateway_id: GatewayId) -> tuple[str, str]` -- `(host, qualifier)`, splitting at the last `:`.
* `gateway_launch_token(gateway_id: GatewayId) -> str | None` -- the qualifier if it matches `LOG_TOKEN_TIMESTAMP_PATTERN`, else `None`. Used by 03b and 04 to map a stored id to the gateway log file name.
* `is_local_gateway_id(gateway_id: GatewayId) -> bool` -- host is `localhost` and a launch token is present.

Time helpers in `utility/time.py` (shared with 03b): `log_token_timestamp(value: datetime) -> str` (UTC `%Y%m%dT%H%M%SZ`), `parse_log_token_timestamp(token: str) -> datetime`, `LOG_TOKEN_TIMESTAMP_PATTERN = r"\d{8}T\d{6}Z"`. They replace `log_directory_timestamp` once 03b removes its last user; until then both coexist.

### 3.2 Current state being replaced

* `schemata/run.py::Run.cascade_proc = Column(Integer, nullable=True)`; `domain/run/db.py::RunRecord.cascade_proc: int | None`.
* `domain/gateway/service.py::get_current_cascade_proc() -> int | str`: pid for local, `uuid5(NAMESPACE_OID, repr(handle)).hex[:8]` for remote (coerced to an integer by sqlite when all digits), `"unmanaged"` for unmanaged.
* Written in `domain/run/background.py` after a successful submission; read in `domain/run/service.py::_poll_and_update_once` to decide whether outputs of a completed run are still held by the live gateway. Pids are reused, so this comparison can give false positives today.
* Not exposed in any API response, frontend, cli or mcp server.

### 3.3 Database

* ORM: `cascade_gateway_id = Column(String(255), nullable=True)` replaces `cascade_proc` in `schemata/run.py::Run`. Database column, ORM attribute, `RunRecord` field and all keyword arguments to `update_run_runtime` share the name `cascade_gateway_id`.
* No migration. Existing `job.db` files still have the `cascade_proc` column and lack `cascade_gateway_id`; `create_all` does not alter existing tables, so the first query touching runs fails. Users upgrading must delete `job.db` (release note, and an entry in `docs/troubleshooting.md` describing the resulting `no such column: run.cascade_gateway_id` error).

## 4. Implementation

1. `utility/time.py`: the helpers from 3.1.
2. `domain/gateway/types.py`: `GatewayId` and helpers from 3.1.
3. `domain/gateway/service.py`:
   * add `gateway_id: GatewayId` and `launched_at: datetime` to `LocalProcess` and `RemoteTunnel`;
   * `RemoteUrl` gets `gateway_id: GatewayId` too, built in `_initial_connection` via `unmanaged_gateway_id(config.cascade.gateway.cascade_url)`;
   * add `last_launched_at: datetime | None = None` to `GatewayConnectionManager`;
   * `launch_gateway`, under the lock, for local and remote: apply the same-second guard from 3.1, generate the id, set `last_launched_at`, store both on the connection; log at info `launched gateway {gateway_id}` with the pid (local) or tunnel target (remote);
   * replace `get_current_cascade_proc() -> int | str` with `get_current_gateway_id() -> GatewayId`, identical raising semantics (`GatewayNotStarted`, `GatewayExited`), returning `connection.gateway_id`. Drop the `uuid5` derivation.
4. `schemata/run.py`: the column from 3.3; update the class docstring if it mentions cascade identifiers.
5. `domain/run/db.py`: `RunRecord.cascade_gateway_id: GatewayId | None`, conversion `GatewayId(value)` in `_to_run_record`.
6. `domain/run/background.py`: `cascade_gateway_id=get_current_gateway_id()`.
7. `domain/run/service.py`: `_current_cascade_proc_or_none` -> `_current_gateway_id_or_none`, `stored_cascade_proc` -> `stored_gateway_id`; reword the TODO near L392 ("jobs with inactive cascade_proc_id") to the gateway id. Keep the `"Gateway Proc changed"` string.
8. Docstrings: gateway domain `__init__.py` (owns gateway ids), run domain where cascade proc is mentioned.

## 5. Tests

* `tests/unit/domain/gateway/test_service.py`: replace the three `get_current_cascade_proc` tests: local returns `localhost:<ts>` as generated at launch; a relaunch within the same second as the previous launch (also after a stop, which clears the connection) sleeps one second and gets a distinct id (patch the clock and `time.sleep`); remote returns `<host>:<ts>` and raises `GatewayExited` when the tunnel is down; unmanaged returns `<host>:unmanaged`; exited local process raises.
* `tests/unit/domain/gateway/test_types.py` (new): id formats, `split_gateway_id`, `gateway_launch_token` and `is_local_gateway_id` for local, remote and unmanaged ids.
* `tests/unit/domain/run/test_service.py`, `test_run_detailed_report.py`: rename the field; the "different gateway" test uses two distinct ids.
* `tests/unit/domain/run/test_db.py` (or wherever the run db helpers are tested): `cascade_gateway_id` round trip.
* Integration: existing run tests cover submission and polling.
