# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

"""Persistence layer for Run, with auth-scoped authorization.

Uses the same session maker as ``forecastbox.schemata.jobs`` so that all tables
share a single SQLite connection pool and in-process tests can monkeypatch
``sync_session_maker`` to inject an in-memory database.

Ownership model:
- Admins and anonymous (unauthenticated) actors see and may mutate all executions.
- Authenticated non-admin actors may only read and mutate executions they created.
"""

import datetime as dt
import uuid
from collections.abc import Iterable
from typing import Any, cast

from cascade.controller.report import JobId
from fiab_core.fable import BlockInstanceId, ConfigurationOptionId
from pydantic import Field
from sqlalchemy import delete, exists, func, select, text, update

import forecastbox.schemata.jobs as _jobs_module
from forecastbox.domain.blueprint.types import BlueprintId
from forecastbox.domain.gateway.types import GatewayId
from forecastbox.domain.run.exceptions import RunAccessDenied, RunNotFound
from forecastbox.domain.run.types import TERMINAL_STATUSES, ExperimentDefinitionId, RunId
from forecastbox.schemata.run import Run, RunLargeOutput, RunStatus
from forecastbox.utility.auth import AuthContext, UserId
from forecastbox.utility.db import dbRetry, querySingle
from forecastbox.utility.pydantic import FiabBaseModel
from forecastbox.utility.structural import frozendc
from forecastbox.utility.time import current_time


class CompilerRuntimeContext(FiabBaseModel):
    """Per-execution dynamic values that override compiled ExecutionSpecification fields.

    Merged via deep_union into the compiled spec before job submission; only the fields
    explicitly set here override the compiled values. Persisted as JSON on the Run row
    so that retries reproduce the same overrides.
    """

    glyphs: dict[str, str] = Field(default_factory=dict)
    resolution: dict[BlockInstanceId, dict[ConfigurationOptionId, str | None]] = Field(default_factory=dict)
    """Maps each block instance id to the configuration options that were resolved via
    glyph substitution, together with their final (post-resolution) values. A value is
    ``None`` only for an option whose configured value is an explicit null."""


@frozendc
class RunRecord:
    run_id: RunId
    attempt_count: int
    created_by: UserId
    created_at: dt.datetime
    updated_at: dt.datetime
    blueprint_id: BlueprintId
    blueprint_version: int
    experiment_id: ExperimentDefinitionId | None
    experiment_version: int | None
    compiler_runtime_context: dict[str, Any]
    experiment_context: str | None
    status: RunStatus
    outputs: dict[str, Any] | None
    error: str | None
    progress: str | None
    cascade_job_id: JobId | None
    cascade_gateway_id: GatewayId | None
    is_deleted: bool


def _to_run_record(row: Run) -> RunRecord:
    return RunRecord(
        run_id=RunId(str(cast(Any, row.run_id))),
        attempt_count=cast(int, row.attempt_count),
        created_by=cast(UserId, row.created_by),
        created_at=cast(dt.datetime, row.created_at),
        updated_at=cast(dt.datetime, row.updated_at),
        blueprint_id=BlueprintId(str(cast(Any, row.blueprint_id))),
        blueprint_version=cast(int, row.blueprint_version),
        experiment_id=ExperimentDefinitionId(str(cast(Any, row.experiment_id))) if row.experiment_id is not None else None,
        experiment_version=cast(int | None, row.experiment_version),
        compiler_runtime_context=cast(dict, row.compiler_runtime_context) or {},
        experiment_context=cast(str | None, row.experiment_context),
        status=cast(RunStatus, row.status),
        outputs=cast(dict[str, Any] | None, dict(cast(Any, row.outputs)) if row.outputs is not None else None),
        error=cast(str | None, row.error),
        progress=cast(str | None, row.progress),
        cascade_job_id=cast(JobId | None, row.cascade_job_id),
        cascade_gateway_id=GatewayId(str(row.cascade_gateway_id)) if row.cascade_gateway_id is not None else None,
        is_deleted=cast(bool, row.is_deleted),
    )


def upsert_run(
    *,
    run_id: RunId | None = None,
    blueprint_id: BlueprintId,
    blueprint_version: int,
    created_by: UserId,
    status: RunStatus,
    experiment_id: ExperimentDefinitionId | None = None,
    experiment_version: int | None = None,
    compiler_runtime_context: CompilerRuntimeContext = CompilerRuntimeContext(),
    experiment_context: str | None = None,
) -> tuple[RunId, int, dt.datetime]:
    """Insert a new attempt of a Run and return (id, attempt_count, created_at).

    If ``run_id`` is omitted a fresh UUID is generated (attempt 1).
    If ``run_id`` is supplied the next attempt number is derived from the database;
    raises ``RunNotFound`` if that id does not exist yet.
    No actor-level auth is enforced on creation; any caller may create an execution.
    """
    supplied_run_id = run_id
    effective_run_id = run_id if run_id is not None else RunId(str(uuid.uuid4()))
    ref_time = current_time("dbref")

    def function(i: int) -> int:
        with _jobs_module.sync_session_maker() as session:
            result = session.execute(select(func.max(Run.attempt_count)).where(Run.run_id == effective_run_id))
            max_attempt: int | None = result.scalar()
            if supplied_run_id is not None and max_attempt is None:
                raise RunNotFound(f"Run {supplied_run_id!r} does not exist")
            new_attempt = (max_attempt or 0) + 1
            session.add(
                Run(
                    run_id=effective_run_id,
                    attempt_count=new_attempt,
                    created_by=created_by,
                    created_at=ref_time,
                    updated_at=ref_time,
                    blueprint_id=blueprint_id,
                    blueprint_version=blueprint_version,
                    experiment_id=experiment_id,
                    experiment_version=experiment_version,
                    compiler_runtime_context=compiler_runtime_context.model_dump(exclude_unset=True),
                    experiment_context=experiment_context,
                    status=status,
                    is_deleted=False,
                )
            )
            session.commit()
            return new_attempt

    new_attempt = dbRetry(function)
    return effective_run_id, new_attempt, ref_time


def get_run(
    run_id: RunId,
    attempt_count: int | None = None,
    *,
    auth_context: AuthContext,
) -> RunRecord:
    """Return a specific or the latest non-deleted attempt of a Run.

    Raises ``RunNotFound`` if the execution does not exist.
    Raises ``RunAccessDenied`` if the actor is an authenticated non-admin
    who does not own the execution.
    """
    if attempt_count is not None:
        query = select(Run).where(
            Run.run_id == run_id,
            Run.attempt_count == attempt_count,
            Run.is_deleted.is_(False),
        )
    else:
        query = select(Run).where(Run.run_id == run_id, Run.is_deleted.is_(False)).order_by(Run.attempt_count.desc()).limit(1)
    dto = querySingle(query, _jobs_module.sync_session_maker, _to_run_record)
    if dto is None:
        raise RunNotFound(f"Run {run_id!r} not found.")
    if not auth_context.has_admin() and auth_context.user_id != dto.created_by:
        raise RunAccessDenied(f"User {auth_context.user_id!r} does not have access to Run {run_id!r}.")
    return dto


def get_run_unchecked(run_id: RunId, attempt_count: int) -> RunRecord | None:
    """Return a specific non-deleted attempt of a Run, or None if it does not exist. No actor-level auth."""
    query = select(Run).where(Run.run_id == run_id, Run.attempt_count == attempt_count, Run.is_deleted.is_(False))
    return querySingle(query, _jobs_module.sync_session_maker, _to_run_record)


def update_run_runtime(run_id: RunId, attempt_count: int, *, expected_status: RunStatus | None = None, **kwargs: object) -> bool:
    """Update mutable runtime fields on a specific Run attempt.

    No actor-level auth; this is an internal system operation called during execution.
    Any update of the ``status`` field must supply ``expected_status``, which is then part of the
    where clause (compare-and-swap). Returns whether a row was updated; always True when
    ``expected_status`` is not supplied and the row exists. On False the caller is expected to
    re-read the Run and decide anew.
    """
    if "status" in kwargs and expected_status is None:
        raise ValueError("updating status requires expected_status")
    ref_time = current_time("dbref")
    conditions = [Run.run_id == run_id, Run.attempt_count == attempt_count]
    if expected_status is not None:
        conditions.append(Run.status == expected_status)
    stmt = update(Run).where(*conditions).values(updated_at=ref_time, **kwargs)

    def function(i: int) -> bool:
        with _jobs_module.sync_session_maker() as session:
            result = session.execute(stmt)
            session.commit()
            return cast(Any, result).rowcount == 1

    return dbRetry(function)


def insert_run_large_output(run_id: RunId, attempt_count: int, created_by: UserId, blob: bytes) -> str:
    """Store an output blob of a Run attempt and return its id. No actor-level auth; internal system operation."""
    ref_time = current_time("dbref")

    def function(i: int) -> str:
        with _jobs_module.sync_session_maker() as session:
            row = RunLargeOutput(run_id=run_id, attempt_count=attempt_count, created_at=ref_time, created_by=created_by, blob=blob)
            session.add(row)
            session.commit()
            return str(row.run_large_output_id)

    return dbRetry(function)


def get_run_large_output(run_id: RunId, attempt_count: int, run_large_output_id: str) -> bytes | None:
    """Return the blob of a large output of a Run attempt, or None if there is no such row. No actor-level auth."""
    stmt = select(RunLargeOutput.blob).where(
        RunLargeOutput.run_large_output_id == int(run_large_output_id),
        RunLargeOutput.run_id == run_id,
        RunLargeOutput.attempt_count == attempt_count,
    )

    def function(i: int) -> bytes | None:
        with _jobs_module.sync_session_maker() as session:
            blob = session.execute(stmt).scalar_one_or_none()
            return bytes(blob) if blob is not None else None

    return dbRetry(function)


def list_runs(*, auth_context: AuthContext, offset: int = 0, limit: int | None = None) -> Iterable[RunRecord]:
    """Return the latest non-deleted attempt of every Run, with optional paging.

    Admins and anonymous actors see all executions.  Authenticated non-admins see only
    executions they created.  Orders by creation time, descending.
    """

    def function(i: int) -> list[RunRecord]:
        with _jobs_module.sync_session_maker() as session:
            subq = (
                select(Run.run_id, func.max(Run.attempt_count).label("max_attempt"))
                .where(Run.is_deleted.is_(False))
                .group_by(Run.run_id)
                .subquery()
            )
            query = (
                select(Run)
                .join(
                    subq,
                    (Run.run_id == subq.c.run_id) & (Run.attempt_count == subq.c.max_attempt),
                )
                .order_by(Run.created_at.desc())
                .offset(offset)
            )
            if not auth_context.has_admin():
                query = query.where(Run.created_by == auth_context.user_id)
            if limit is not None:
                query = query.limit(limit)
            result = session.execute(query)
            return [_to_run_record(r[0]) for r in result.all()]

    return dbRetry(function)


def count_runs(*, auth_context: AuthContext) -> int:
    """Return the total number of distinct non-deleted Run ids visible to the actor."""

    def function(i: int) -> int:
        with _jobs_module.sync_session_maker() as session:
            query = select(func.count(func.distinct(Run.run_id))).where(Run.is_deleted.is_(False))
            if not auth_context.has_admin():
                query = query.where(Run.created_by == auth_context.user_id)
            result = session.execute(query)
            return result.scalar() or 0

    return dbRetry(function)


def soft_delete_run(run_id: RunId, attempt_count: int, *, expected_status: RunStatus, also_hide_statuses: Iterable[RunStatus]) -> bool:
    """Mark a specific attempt of a Run as deleted if it has the expected status, in a single transaction.

    Other attempts of the same Run whose status is among ``also_hide_statuses`` are marked deleted as well.
    Returns whether the specific attempt was updated; if not, nothing is changed. No actor-level auth.
    """
    stmt = (
        update(Run)
        .where(Run.run_id == run_id, Run.attempt_count == attempt_count, Run.status == expected_status, Run.is_deleted.is_(False))
        .values(is_deleted=True)
    )
    others = update(Run).where(Run.run_id == run_id, Run.status.in_(list(also_hide_statuses))).values(is_deleted=True)

    def function(i: int) -> bool:
        with _jobs_module.sync_session_maker() as session:
            if cast(Any, session.execute(stmt)).rowcount != 1:
                session.rollback()
                return False
            session.execute(others)
            session.commit()
            return True

    return dbRetry(function)


def list_runs_by_experiment(
    experiment_id: ExperimentDefinitionId,
    *,
    auth_context: AuthContext,
    offset: int = 0,
    limit: int | None = None,
) -> Iterable[RunRecord]:
    """Return the latest non-deleted attempt of each execution linked to an experiment.

    Admins and anonymous actors see all.  Authenticated non-admins see only their own.
    Orders by creation time, descending.
    """

    def function(i: int) -> list[RunRecord]:
        with _jobs_module.sync_session_maker() as session:
            subq = (
                select(Run.run_id, func.max(Run.attempt_count).label("max_attempt"))
                .where(Run.experiment_id == experiment_id, Run.is_deleted.is_(False))
                .group_by(Run.run_id)
                .subquery()
            )
            query = (
                select(Run)
                .join(
                    subq,
                    (Run.run_id == subq.c.run_id) & (Run.attempt_count == subq.c.max_attempt),
                )
                .order_by(Run.created_at.desc())
                .offset(offset)
            )
            if not auth_context.has_admin():
                query = query.where(Run.created_by == auth_context.user_id)
            if limit is not None:
                query = query.limit(limit)
            result = session.execute(query)
            return [_to_run_record(r[0]) for r in result.all()]

    return dbRetry(function)


def count_runs_by_experiment(experiment_id: ExperimentDefinitionId, *, auth_context: AuthContext) -> int:
    """Return the total number of distinct non-deleted Run ids linked to an experiment and visible to the actor."""

    def function(i: int) -> int:
        with _jobs_module.sync_session_maker() as session:
            query = select(func.count(func.distinct(Run.run_id))).where(
                Run.experiment_id == experiment_id,
                Run.is_deleted.is_(False),
            )
            if not auth_context.has_admin():
                query = query.where(Run.created_by == auth_context.user_id)
            result = session.execute(query)
            return result.scalar() or 0

    return dbRetry(function)


def list_active_cascade_job_ids() -> frozenset[JobId]:
    """Cascade job ids of non-deleted runs whose status is not terminal. No actor-level auth."""
    stmt = select(Run.cascade_job_id).where(
        Run.is_deleted.is_(False), Run.cascade_job_id.is_not(None), Run.status.not_in(list(TERMINAL_STATUSES))
    )

    def function(i: int) -> frozenset[JobId]:
        with _jobs_module.sync_session_maker() as session:
            return frozenset(JobId(str(job_id)) for job_id in session.execute(stmt).scalars())

    return dbRetry(function)


def maintenance_delete_old_runs(*, auth_context: AuthContext, max_age_days: int) -> int:
    """Delete all Run rows outside of any experiment, in a terminal status, created more than `max_age_days` ago.

    DO NOT USE from any other domain than maintenance. Applies to all rows regardless of attempt_count and
    created_by, hence the caller must pass an admin auth context, otherwise RunAccessDenied is raised.
    Returns the number of deleted rows.
    """
    if not auth_context.has_admin():
        raise RunAccessDenied("maintenance_delete_old_runs requires an admin auth context")
    threshold = current_time("liveness") - dt.timedelta(days=max_age_days)

    def function(i: int) -> int:
        with _jobs_module.sync_session_maker() as session:
            session.execute(
                delete(Run).where(
                    Run.experiment_id.is_(None),
                    Run.status.in_(list(TERMINAL_STATUSES)),
                    Run.created_at < threshold,
                )
            )
            changed = session.execute(text("SELECT changes()")).scalar_one()
            session.commit()
            return int(changed)

    return dbRetry(function)


def maintenance_delete_orphaned_run_outputs(*, auth_context: AuthContext) -> int:
    """Delete RunLargeOutput rows whose (run_id, attempt_count) no longer exists in the Run table.

    DO NOT USE from any other domain than maintenance. The caller must pass an admin auth context, otherwise
    RunAccessDenied is raised. Returns the number of deleted rows.
    """
    if not auth_context.has_admin():
        raise RunAccessDenied("maintenance_delete_orphaned_run_outputs requires an admin auth context")

    def function(i: int) -> int:
        with _jobs_module.sync_session_maker() as session:
            run_ref = exists().where(Run.run_id == RunLargeOutput.run_id, Run.attempt_count == RunLargeOutput.attempt_count)
            session.execute(delete(RunLargeOutput).where(~run_ref))
            changed = session.execute(text("SELECT changes()")).scalar_one()
            session.commit()
            return int(changed)

    return dbRetry(function)
