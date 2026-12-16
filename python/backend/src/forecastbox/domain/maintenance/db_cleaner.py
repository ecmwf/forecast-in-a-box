# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

"""Periodic jobs-database cleaner thread owned by `ExecutionManager` (stage 2, so it starts after
and stops before the scheduler). Runs every `CLEANUP_INTERVAL_SECONDS` or when triggered, never at startup.

The work is split into categories, each a `CleanupCategory` entry in `CATEGORIES`: a name plus a function
that performs one DELETE through a `maintenance_*` function of the owning domain and returns the number of
deleted rows (for the final vacuum category, the number of freed pages). Categories run in sequence on the cleaner's own thread, with an admin `AuthContext` crafted
here; a failure of one category is logged and does not prevent the following ones. To add a category,
write the `maintenance_*` query in the owning domain, add its settings to `DbCleanerSettings` in the
config if needed, and append an entry to `CATEGORIES`.
"""

import datetime as dt
import logging
import threading
from collections.abc import Callable
from enum import StrEnum
from typing import Any

from forecastbox.domain.blueprint.db import maintenance_delete_orphaned_blueprints
from forecastbox.domain.experiment.db import maintenance_delete_old_experiment_runs, maintenance_delete_orphaned_experiments
from forecastbox.domain.maintenance.db import maintenance_incremental_vacuum
from forecastbox.domain.maintenance.exceptions import CleanupNotRunning
from forecastbox.domain.run.db import maintenance_delete_old_runs, maintenance_delete_orphaned_run_outputs
from forecastbox.utility.auth import PASSTHROUGH_USER_ID, AuthContext
from forecastbox.utility.concurrency.manager import StatusModel
from forecastbox.utility.config import config
from forecastbox.utility.structural import frozendc
from forecastbox.utility.time import current_time

logger = logging.getLogger(__name__)

CLEANUP_INTERVAL_SECONDS = 3 * 60 * 60
VACUUM_CHUNK_PAGES = 4096
"""Pages freed per transaction by the vacuum category, which keeps each one well below a second."""


@frozendc
class CleanupCategory:
    name: str
    run: Callable[[AuthContext], int]


def _maintenance_auth() -> AuthContext:
    return AuthContext(user_id=PASSTHROUGH_USER_ID, is_admin=True)


def _incremental_vacuum(auth: AuthContext) -> int:
    total = 0
    while freed := maintenance_incremental_vacuum(max_pages=VACUUM_CHUNK_PAGES):
        total += freed
    return total


CATEGORIES: tuple[CleanupCategory, ...] = (
    CleanupCategory(
        "OldRuns",
        lambda auth: maintenance_delete_old_runs(auth_context=auth, max_age_days=config.backend.db_cleaner.old_runs.max_run_age_days),
    ),
    CleanupCategory(
        "OldExperimentRuns",
        lambda auth: maintenance_delete_old_experiment_runs(
            auth_context=auth, max_runs_per_experiment=config.backend.db_cleaner.old_experiment_runs.max_runs_per_experiment
        ),
    ),
    CleanupCategory("OrphanedExperiments", lambda auth: maintenance_delete_orphaned_experiments(auth_context=auth)),
    CleanupCategory("OrphanedBlueprints", lambda auth: maintenance_delete_orphaned_blueprints(auth_context=auth)),
    CleanupCategory("OrphanedRunOutputs", lambda auth: maintenance_delete_orphaned_run_outputs(auth_context=auth)),
    CleanupCategory("IncrementalVacuum", _incremental_vacuum),
)


class DbCleanerState(StrEnum):
    idle = "idle"
    querying = "querying"
    stopped = "stopped"


class DbCleanerStatus(StatusModel):
    state: DbCleanerState
    last_attempt_at: dt.datetime | None = None
    last_success_at: dt.datetime | None = None
    next_wake_at: dt.datetime | None = None
    last_failed_categories: list[str] = []
    last_failure: str | None = None

    def is_ready(self) -> bool:
        return self.state in (DbCleanerState.idle, DbCleanerState.querying)


class DbCleanerRuntime:
    wake: threading.Event = threading.Event()
    status: DbCleanerStatus = DbCleanerStatus(state=DbCleanerState.stopped)


def _publish(**changes: Any) -> None:
    DbCleanerRuntime.status = DbCleanerRuntime.status.model_copy(update=changes)


def _run_once() -> None:
    _publish(state=DbCleanerState.querying, last_attempt_at=current_time("liveness"))
    auth = _maintenance_auth()
    failed: list[str] = []
    for category in CATEGORIES:
        try:
            deleted = category.run(auth)
        except Exception:
            logger.exception(f"database cleanup category {category.name} failed")
            failed.append(category.name)
        else:
            logger.info(f"database cleanup category {category.name} deleted {deleted} rows")
    if failed:
        _publish(last_failed_categories=failed, last_failure=f"categories failed: {', '.join(failed)}")
    else:
        _publish(last_success_at=current_time("liveness"), last_failed_categories=[], last_failure=None)


def db_cleaner_entrypoint(stop_event: threading.Event) -> None:
    # NOTE discard a stale wake from a previous run's stop request; the loop condition below checks
    # stop_event after the clear, since a stop request sets stop_event before wake
    DbCleanerRuntime.wake.clear()
    try:
        while not stop_event.is_set():
            _publish(
                state=DbCleanerState.idle,
                next_wake_at=current_time("liveness") + dt.timedelta(seconds=CLEANUP_INTERVAL_SECONDS),
            )
            DbCleanerRuntime.wake.wait(CLEANUP_INTERVAL_SECONDS)
            if stop_event.is_set():
                break
            DbCleanerRuntime.wake.clear()
            _run_once()
    finally:
        _publish(state=DbCleanerState.stopped, next_wake_at=None)


def db_cleaner_stop_request(timeout: float) -> None:
    DbCleanerRuntime.wake.set()


def db_cleaner_status() -> DbCleanerStatus:
    return DbCleanerRuntime.status


def trigger_cleanup() -> None:
    if DbCleanerRuntime.status.state not in (DbCleanerState.idle, DbCleanerState.querying):
        raise CleanupNotRunning("The database maintenance thread is not running.")
    DbCleanerRuntime.wake.set()
