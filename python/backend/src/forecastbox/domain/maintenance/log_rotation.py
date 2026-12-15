# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

"""Log rotation thread owned by `ExecutionManager` (stage 2). Deletes old log entities from the log root,
bounded by age and by entity count, never touching entities that may still be written. The first pass runs
`INITIAL_DELAY_SECONDS` after the thread start, then every `ROTATION_INTERVAL_SECONDS` or when triggered.
Only entities recognised by `scan_log_root` are ever deleted.
"""

import datetime as dt
import logging
import os
import pathlib
import shutil
import threading
from collections.abc import Callable
from enum import StrEnum
from typing import Any

from forecastbox.domain.gateway.logs import LogEntity, LogEntityKind, get_log_session, scan_log_root
from forecastbox.domain.gateway.service import get_current_gateway_id
from forecastbox.domain.gateway.types import gateway_launch_token, is_local_gateway_id
from forecastbox.domain.lens.manager import list_live_lens_instance_ids
from forecastbox.domain.maintenance.exceptions import LogRotationNotRunning
from forecastbox.domain.run.db import list_active_cascade_job_ids
from forecastbox.utility.concurrency.manager import StatusModel
from forecastbox.utility.config import config
from forecastbox.utility.structural import frozendc
from forecastbox.utility.time import current_time

logger = logging.getLogger(__name__)

INITIAL_DELAY_SECONDS = 20 * 60
ROTATION_INTERVAL_SECONDS = 6 * 60 * 60
FOREIGN_BACKEND_GRACE_SECONDS = 60 * 60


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

    def is_ready(self) -> bool:
        return self.state in (LogRotationState.idle, LogRotationState.rotating)


class LogRotationRuntime:
    wake: threading.Event = threading.Event()
    status: LogRotationStatus = LogRotationStatus(state=LogRotationState.stopped)


@frozendc
class RotationResult:
    deleted: int
    failed: int


Protection = Callable[[LogEntity, float], bool]
"""Takes an entity and its age in seconds, returns whether the entity must not be deleted."""


def _publish(**changes: Any) -> None:
    LogRotationRuntime.status = LogRotationRuntime.status.model_copy(update=changes)


def _entity_mtime(entity: LogEntity) -> float:
    if entity.kind in (LogEntityKind.backend, LogEntityKind.gateway):
        return entity.path.lstat().st_mtime
    latest: float | None = None
    with os.scandir(entity.path) as it:
        for entry in it:
            try:
                if entry.is_file(follow_symlinks=False):
                    mtime = entry.stat(follow_symlinks=False).st_mtime
                    latest = mtime if latest is None else max(latest, mtime)
            except FileNotFoundError:
                continue
    return latest if latest is not None else entity.path.lstat().st_mtime


def _protection_predicate() -> Protection:
    session = get_log_session()
    current_token: str | None = None
    try:
        current = get_current_gateway_id()
        if is_local_gateway_id(current):
            current_token = gateway_launch_token(current)
    except Exception:
        current_token = None
    active_jobs = {str(j) for j in list_active_cascade_job_ids()}
    live_lenses = {str(i) for i in list_live_lens_instance_ids()}

    def protected(entity: LogEntity, age: float) -> bool:
        if entity.backend_id != session.backend_id:
            return age < FOREIGN_BACKEND_GRACE_SECONDS
        match entity.kind:
            case LogEntityKind.backend:
                return True
            case LogEntityKind.gateway:
                return current_token is not None and entity.gateway_token == current_token
            case LogEntityKind.job:
                return entity.job_id in active_jobs
            case LogEntityKind.lens:
                return entity.lens_instance_id in live_lenses
        return False

    return protected


def _delete(entity: LogEntity) -> None:
    if entity.kind in (LogEntityKind.backend, LogEntityKind.gateway):
        os.unlink(entity.path)
    else:
        shutil.rmtree(entity.path)


def _rotate_once(
    root: pathlib.Path,
    now: float,
    protected: Protection,
    max_age_days: int | None,
    max_entity_count: int | None,
    stop_event: threading.Event,
) -> RotationResult:
    entities: list[tuple[LogEntity, float]] = []
    for entity in scan_log_root(root):
        try:
            entities.append((entity, now - _entity_mtime(entity)))
        except FileNotFoundError:
            continue
        except OSError:
            logger.exception(f"failed to determine age of {entity.path}")
    deletable = [(e, a) for e, a in entities if not protected(e, a)]

    to_delete: list[LogEntity] = []
    if max_age_days is not None:
        to_delete += [e for e, a in deletable if a > max_age_days * 86400]
    if max_entity_count is not None:
        chosen = {e.path for e in to_delete}
        remaining = len(entities) - len(to_delete)
        for e, _ in sorted((x for x in deletable if x[0].path not in chosen), key=lambda x: x[1], reverse=True):
            if remaining <= max_entity_count:
                break
            to_delete.append(e)
            remaining -= 1
        if remaining > max_entity_count:
            logger.warning(f"protected log entities exceed max_entity_count: {remaining} > {max_entity_count}")

    deleted = 0
    failed = 0
    for e in to_delete:
        if stop_event.is_set():
            break
        try:
            _delete(e)
            deleted += 1
        except FileNotFoundError:
            pass
        except OSError:
            logger.exception(f"failed to delete log entity {e.path}")
            failed += 1
    return RotationResult(deleted=deleted, failed=failed)


def _run_once(stop_event: threading.Event) -> None:
    _publish(state=LogRotationState.rotating, last_attempt_at=current_time("liveness"))
    try:
        session = get_log_session()
        protected = _protection_predicate()
        result = _rotate_once(
            session.root,
            current_time("liveness").timestamp(),
            protected,
            config.backend.logs.max_age_days,
            config.backend.logs.max_entity_count,
            stop_event,
        )
    except Exception as e:
        logger.exception("log rotation failed")
        _publish(last_failure=repr(e))
    else:
        failure = f"{result.failed} entities could not be deleted" if result.failed else None
        _publish(last_success_at=current_time("liveness"), last_deleted_count=result.deleted, last_failure=failure)
        logger.debug(f"log rotation result: {result}")


def log_rotation_entrypoint(stop_event: threading.Event) -> None:
    # NOTE discard a stale wake from a previous run's stop request; the loop condition below checks
    # stop_event after the clear, since a stop request sets stop_event before wake
    LogRotationRuntime.wake.clear()
    delay = INITIAL_DELAY_SECONDS
    try:
        while not stop_event.is_set():
            _publish(state=LogRotationState.idle, next_wake_at=current_time("liveness") + dt.timedelta(seconds=delay))
            LogRotationRuntime.wake.wait(delay)
            if stop_event.is_set():
                break
            LogRotationRuntime.wake.clear()
            _run_once(stop_event)
            delay = ROTATION_INTERVAL_SECONDS
    finally:
        _publish(state=LogRotationState.stopped, next_wake_at=None)


def log_rotation_stop_request(timeout: float) -> None:
    LogRotationRuntime.wake.set()


def log_rotation_status() -> LogRotationStatus:
    return LogRotationRuntime.status


def trigger_log_rotation() -> None:
    if LogRotationRuntime.status.state not in (LogRotationState.idle, LogRotationState.rotating):
        raise LogRotationNotRunning("The log rotation thread is not running.")
    LogRotationRuntime.wake.set()
