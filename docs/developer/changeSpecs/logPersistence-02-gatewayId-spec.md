# Log Persistence, Stage 02 -- Gateway Id Instead of Cascade Proc

Part of the log persistence series:

* 01 admin settings apply on restart only
* 02 gateway id instead of cascade proc (this document)
* 03 log unification (persistent log root, naming, bundle)
* 04 log rotation

Open questions for all stages are collected in `logPersistence-openQuestions.md`.

Scope: `python/backend` only. Independent of stage 01. Prerequisite of stage 03 (the logs bundle finds the run's gateway log via the stored gateway id).

## 1. Goal

Replace the "cascade proc" concept (gateway pid or ad hoc string) stored per run with a backend-generated, globally unique **gateway id**, assigned at every gateway launch. Store it in the run row instead of the pid.

## 2. Current State

* `schemata/run.py::Run.cascade_proc = Column(Integer, nullable=True)`.
* `domain/run/db.py::RunRecord.cascade_proc: int | None`, filled by `_to_run_record`.
* `domain/gateway/service.py::get_current_cascade_proc() -> int | str` returns:
  * local gateway: the gateway process pid (raises `GatewayExited`/`GatewayNotStarted` if dead/unstarted),
  * remote tunnel: `uuid5(NAMESPACE_OID, repr(handle)).hex[:8]` (raises `GatewayExited` if the tunnel is down),
  * unmanaged: the literal `"unmanaged"`.
* Written once: `domain/run/background.py` (`db.update_run_runtime(..., cascade_proc=get_current_cascade_proc(), ...)`) right after a successful submission.
* Read once: `domain/run/service.py::_poll_and_update_once` compares the stored value with `_current_cascade_proc_or_none()` to decide whether outputs of a completed run are still held by the live gateway, or must come from the locally cached values ("Gateway Proc changed").
* Problems: pids are reused (after a reboot, or after many restarts), so the comparison can be a false positive; the remote value depends on `repr` of a handle; the Integer column stores strings for non-local gateways; an 8-hex string that happens to be all digits is coerced to an integer by sqlite's INTEGER affinity.
* Not exposed in any API response, frontend, cli or mcp server (checked by grep).

## 3. Design

* `GatewayId = NewType("GatewayId", str)` in a new `domain/gateway/types.py`.
* Format: `<YYYYmmddTHHMMSS>Z_<6 lowercase hex>`, UTC launch time plus `secrets.token_hex(3)`, eg `20260515T101113Z_9b0e44`. It is never purely numeric, so sqlite's INTEGER affinity on existing databases stores it as TEXT unchanged. The same format generator is reused for the backend id in stage 03.
* Unmanaged gateway: the constant `UNMANAGED_GATEWAY_ID = GatewayId("unmanaged")`. Same semantics as today.
* The id is generated in `launch_gateway` for both local and remote gateways, under `GatewayConnectionManager.lock`, and stored in the connection object.
* Database: no physical schema change. The ORM attribute is renamed and retyped, mapped onto the existing physical column:
  ```python
  gateway_id = Column("cascade_proc", String(255), nullable=True)
  ```
  * Existing databases keep their `cascade_proc INTEGER` column; `create_all` does not alter it. Strings with letters are stored as TEXT under INTEGER affinity, so the new ids round-trip.
  * New databases get `cascade_proc VARCHAR(255)`.
  * Legacy rows contain pids (ints); `_to_run_record` converts with `GatewayId(str(v))`. Such a value never equals a newly generated id, so legacy completed runs are treated as "gateway changed", which is correct after a restart. Beyond that, deployments are assumed to start from a clean state.
  * This is an exception to the "do not change existing classes in the schemata module" rule; justify it in a comment next to the column (physical name and on-disk compatibility are preserved).

## 4. Implementation

1. `utility/time.py`: add `log_token_timestamp(value: datetime) -> str` (UTC `%Y%m%dT%H%M%SZ`) and `parse_log_token_timestamp(token: str) -> datetime`. Use `current_time("dbref")` at call sites. (Shared with stage 03.)
2. `utility/ids.py` (new, or add to an existing utility module if a better fit exists): `new_time_token_id() -> str` returning `f"{log_token_timestamp(current_time('dbref'))}_{secrets.token_hex(3)}"` and the regex `TIME_TOKEN_ID_PATTERN = r"\d{8}T\d{6}Z_[0-9a-f]{6}"`.
3. `domain/gateway/types.py`: `GatewayId`, `UNMANAGED_GATEWAY_ID`.
4. `domain/gateway/service.py`:
   * add `gateway_id: GatewayId` to `LocalProcess` and `RemoteTunnel`; `RemoteUrl` stays empty;
   * in `launch_gateway` generate `GatewayId(new_time_token_id())` for local and remote, log it at info together with the pid (local) or the tunnel target (remote);
   * replace `get_current_cascade_proc() -> int | str` with `get_current_gateway_id() -> GatewayId` with identical raising semantics (`GatewayNotStarted`, `GatewayExited`), returning `connection.gateway_id` for local/remote and `UNMANAGED_GATEWAY_ID` for `RemoteUrl`. Drop the `uuid5`-based derivation.
5. `schemata/run.py`: `gateway_id = Column("cascade_proc", String(255), nullable=True)` with the justification comment.
6. `domain/run/db.py`: `RunRecord.gateway_id: GatewayId | None`; `_to_run_record` converts as described. `update_run_runtime` callers pass `gateway_id=`.
7. `domain/run/background.py`: `gateway_id=get_current_gateway_id()`.
8. `domain/run/service.py`: rename `_current_cascade_proc_or_none` to `_current_gateway_id_or_none`, `stored_cascade_proc` to `stored_gateway_id`. Keep the lost-output reason text `"Gateway Proc changed"` unchanged: it is part of the `lost_task_ids` API response and asserted by `tests/integration/test_blueprint.py`.
9. Docstrings: gateway domain `__init__.py` (exposes the gateway id), run domain where it mentions cascade proc, TODO at `service.py` ~L392 ("jobs with inactive cascade_proc_id") reworded to gateway id.

## 5. Tests

* `tests/unit/domain/gateway/test_service.py`: replace the three `get_current_cascade_proc` tests: local returns the id stored at launch; a second launch yields a different id; unmanaged returns `UNMANAGED_GATEWAY_ID`; remote returns the stored id and raises `GatewayExited` when the tunnel is down; exited local process raises.
* `tests/unit/domain/run/test_service.py`, `test_run_detailed_report.py`: rename the field; the "different gateway" test uses two distinct `GatewayId`s.
* `tests/unit/domain/run/test_db.py` (or wherever the run db helpers are tested): legacy integer value round trip -- insert a row with an int via raw SQL, read back `GatewayId("12345")`; new id round trip.
* Unit test for `new_time_token_id` format and non-numeric-ness.
* Integration: existing run tests cover submission and polling; no new integration test needed.
