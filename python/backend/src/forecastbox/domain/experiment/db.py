# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

"""Persistence layer for ExperimentDefinition, with auth-scoped authorization.

Uses the same session maker as ``forecastbox.schemata.jobs`` so that all tables
share a single SQLite connection pool and in-process tests can monkeypatch
a single ``sync_session_maker`` attribute to inject an in-memory database.
"""

import datetime as dt
import sqlite3
import uuid
from collections.abc import Iterable
from typing import Any, cast

from sqlalchemy import delete, exists, func, select, text
from sqlalchemy.orm import aliased

import forecastbox.schemata.jobs as _jobs_module
from forecastbox.domain.blueprint.types import BlueprintId
from forecastbox.domain.experiment.exceptions import ExperimentAccessDenied, ExperimentNotFound, ExperimentVersionConflict
from forecastbox.domain.run.types import TERMINAL_STATUSES, ExperimentDefinitionId
from forecastbox.schemata.experiment import ExperimentDefinition, ExperimentType
from forecastbox.schemata.run import Run
from forecastbox.utility.auth import AuthContext, UserId
from forecastbox.utility.db import dbRetry
from forecastbox.utility.structural import frozendc
from forecastbox.utility.time import current_time


@frozendc
class ExperimentDefinitionRecord:
    experiment_definition_id: ExperimentDefinitionId
    version: int
    created_by: UserId
    created_at: dt.datetime
    display_name: str | None
    display_description: str | None
    tags: list[str] | None
    blueprint_id: BlueprintId
    blueprint_version: int
    experiment_type: ExperimentType
    experiment_definition: dict[str, Any] | None
    is_deleted: bool


@frozendc
class ExperimentLatest:
    """An ExperimentDefinition paired with the entity's true creation time."""

    experiment: ExperimentDefinitionRecord
    created_at: dt.datetime


def _to_experiment_record(row: ExperimentDefinition) -> ExperimentDefinitionRecord:
    return ExperimentDefinitionRecord(
        experiment_definition_id=ExperimentDefinitionId(str(cast(Any, row.experiment_definition_id))),
        version=cast(int, row.version),
        created_by=cast(UserId, row.created_by),
        created_at=cast(dt.datetime, row.created_at),
        display_name=cast(str | None, row.display_name),
        display_description=cast(str | None, row.display_description),
        tags=cast(list[str] | None, row.tags),
        blueprint_id=BlueprintId(str(cast(Any, row.blueprint_id))),
        blueprint_version=cast(int, row.blueprint_version),
        experiment_type=cast(ExperimentType, row.experiment_type),
        experiment_definition=cast(dict[str, Any] | None, row.experiment_definition),
        is_deleted=cast(bool, row.is_deleted),
    )


def upsert_experiment_definition(
    *,
    auth_context: AuthContext,
    experiment_definition_id: ExperimentDefinitionId | None = None,
    blueprint_id: BlueprintId,
    blueprint_version: int,
    experiment_type: ExperimentType,
    created_by: UserId,
    experiment_definition: dict | None = None,
    display_name: str | None = None,
    display_description: str | None = None,
    tags: list[str] | None = None,
    expected_version: int | None = None,
) -> tuple[ExperimentDefinitionId, int]:
    """Insert a new version of an ExperimentDefinition and return ``(id, version)``.

    If ``experiment_definition_id`` is omitted a fresh UUID is generated (version 1).
    For updates, checks that the caller is the owner or has admin access (via
    ``auth_context.allowed()``), raising ``ExperimentAccessDenied`` otherwise.
    Raises ``ExperimentNotFound`` if an ``experiment_definition_id`` is given but
    does not exist or is deleted, and ``ExperimentVersionConflict`` if ``expected_version``
    is provided and does not match the current maximum version.
    """
    id_provided = experiment_definition_id is not None
    experiment_id = experiment_definition_id if experiment_definition_id is not None else ExperimentDefinitionId(str(uuid.uuid4()))
    ref_time = current_time("dbref")

    def function(i: int) -> int:
        with _jobs_module.sync_session_maker() as session:
            result = session.execute(
                select(func.max(ExperimentDefinition.version)).where(ExperimentDefinition.experiment_definition_id == experiment_id)
            )
            max_version: int | None = result.scalar()

            if id_provided:
                if max_version is None:
                    raise ExperimentNotFound(f"No ExperimentDefinition with id={experiment_id!r} exists; cannot add a new version.")
                if expected_version is not None and max_version != expected_version:
                    raise ExperimentVersionConflict(
                        f"Version conflict for ExperimentDefinition {experiment_id!r}: expected version {expected_version}, current is {max_version}."
                    )
                latest = session.execute(
                    select(ExperimentDefinition).where(
                        ExperimentDefinition.experiment_definition_id == experiment_id, ExperimentDefinition.version == max_version
                    )
                ).scalar_one()
                if latest.is_deleted:
                    raise ExperimentNotFound(f"ExperimentDefinition {experiment_id!r} has been deleted; cannot add a new version.")
                if not auth_context.allowed(cast(str, latest.created_by)):
                    raise ExperimentAccessDenied(
                        f"User {auth_context.user_id!r} is not allowed to modify ExperimentDefinition {experiment_id!r}."
                    )

            new_version = (max_version or 0) + 1
            session.add(
                ExperimentDefinition(
                    experiment_definition_id=experiment_id,
                    version=new_version,
                    created_by=created_by,
                    created_at=ref_time,
                    display_name=display_name,
                    display_description=display_description,
                    tags=tags,
                    blueprint_id=blueprint_id,
                    blueprint_version=blueprint_version,
                    experiment_type=experiment_type,
                    experiment_definition=experiment_definition,
                    is_deleted=False,
                )
            )
            session.commit()
            return new_version

    new_version = dbRetry(function)
    return experiment_id, new_version


def get_experiment_definition(
    experiment_definition_id: ExperimentDefinitionId, version: int | None = None
) -> ExperimentDefinitionRecord | None:
    """Return a specific or the latest non-deleted version of an ExperimentDefinition.

    No authorization is applied; possession of the experiment ID is treated as
    sufficient read access. This is intentional and relied upon by internal
    callers (scheduling, update/delete write paths, ...) that already possess a
    validated foreign key or have performed their own ownership check. Route
    handlers exposing an ExperimentDefinition to a caller by id must NOT use this
    function -- use ``list_experiment_definitions`` (with ``experiment_definition_id``
    set) instead, which applies the same ownership scoping as the list endpoint.
    """
    latest = (
        select(ExperimentDefinition)
        .where(ExperimentDefinition.experiment_definition_id == experiment_definition_id)
        .order_by(ExperimentDefinition.version.desc())
        .limit(1)
    )

    def function(i: int) -> ExperimentDefinitionRecord | None:
        with _jobs_module.sync_session_maker() as session:
            latest_row = session.execute(latest).scalar_one_or_none()
            if latest_row is None or latest_row.is_deleted:
                return None
            if version is None or version == latest_row.version:
                return _to_experiment_record(latest_row)
            pinned = session.execute(
                select(ExperimentDefinition).where(
                    ExperimentDefinition.experiment_definition_id == experiment_definition_id,
                    ExperimentDefinition.version == version,
                )
            ).scalar_one_or_none()
            return None if pinned is None else _to_experiment_record(pinned)

    return dbRetry(function)


def list_experiment_definitions(
    *,
    auth_context: AuthContext,
    experiment_type: str | None = None,
    offset: int = 0,
    limit: int | None = None,
    experiment_definition_id: ExperimentDefinitionId | None = None,
    version: int | None = None,
) -> Iterable[ExperimentLatest]:
    """Return the latest (or a pinned) non-deleted version of every ExperimentDefinition visible to the caller.

    Admins and passthrough callers (``auth_context.has_admin()``) see all experiment definitions.
    Authenticated non-admin users see only their own experiment definitions.

    ``experiment_definition_id`` narrows the result to a single entity; combined
    with ``limit=1`` this backs a single "get" lookup while still applying the
    same ownership scoping as the list endpoint -- there is deliberately no
    separate, unauthenticated single-row query for route handlers (see
    ``get_experiment_definition`` for the internal, unauthenticated equivalent).
    ``version`` optionally pins that entity to a specific version instead of its
    latest one; it is only meaningful together with ``experiment_definition_id``.

    Each returned row is paired with the entity's true ``created_at``
    (the first version's creation time), alongside the returned version's own
    ``created_at`` which represents that version's ``updated_at``.
    """

    def function(i: int) -> list[ExperimentLatest]:
        with _jobs_module.sync_session_maker() as session:
            subq = select(
                ExperimentDefinition.experiment_definition_id,
                func.max(ExperimentDefinition.version).label("max_version"),
                func.min(ExperimentDefinition.created_at).label("first_created_at"),
            )
            if experiment_definition_id is not None:
                # Safe and cheap to filter here: experiment_definition_id is the GROUP BY key
                # itself, so restricting rows before grouping cannot change
                # max_version/first_created_at for the remaining group -- it just avoids
                # aggregating over every other experiment. NOTE: created_by and
                # experiment_type are deliberately NOT filtered here -- they are attributes of
                # individual version rows, and filtering them pre-aggregation would match "any
                # version satisfies the filter" instead of "the returned version does", and
                # could even change which version is picked as the latest one.
                subq = subq.where(ExperimentDefinition.experiment_definition_id == experiment_definition_id)
            subq = subq.group_by(ExperimentDefinition.experiment_definition_id).subquery()

            if version is not None:
                join_condition = (ExperimentDefinition.experiment_definition_id == subq.c.experiment_definition_id) & (
                    ExperimentDefinition.version == version
                )
            else:
                join_condition = (ExperimentDefinition.experiment_definition_id == subq.c.experiment_definition_id) & (
                    ExperimentDefinition.version == subq.c.max_version
                )

            query = select(ExperimentDefinition, subq.c.first_created_at).join(subq, join_condition)
            if version is None:
                query = query.where(ExperimentDefinition.is_deleted.is_(False))
            else:
                # A pinned older version is visible only while the entity's latest version is not a tombstone.
                latest = aliased(ExperimentDefinition)
                query = query.join(
                    latest,
                    (latest.experiment_definition_id == subq.c.experiment_definition_id) & (latest.version == subq.c.max_version),
                ).where(latest.is_deleted.is_(False))
            if experiment_type is not None:
                query = query.where(ExperimentDefinition.experiment_type == experiment_type)
            if not auth_context.has_admin():
                query = query.where(ExperimentDefinition.created_by == auth_context.user_id)
            query = query.offset(offset)
            if limit is not None:
                query = query.limit(limit)
            result = session.execute(query)
            return [ExperimentLatest(experiment=_to_experiment_record(r[0]), created_at=r[1]) for r in result.all()]

    return dbRetry(function)


def count_experiment_definitions(
    *,
    auth_context: AuthContext,
    experiment_type: str | None = None,
) -> int:
    """Return the number of distinct non-deleted ExperimentDefinition ids visible to the caller.

    Admins and passthrough callers (``auth_context.has_admin()``) count all experiment definitions.
    Authenticated non-admin users count only their own.
    """

    def function(i: int) -> int:
        with _jobs_module.sync_session_maker() as session:
            subq = (
                select(
                    ExperimentDefinition.experiment_definition_id,
                    func.max(ExperimentDefinition.version).label("max_version"),
                )
                .group_by(ExperimentDefinition.experiment_definition_id)
                .subquery()
            )
            inner = (
                select(ExperimentDefinition.experiment_definition_id)
                .join(
                    subq,
                    (ExperimentDefinition.experiment_definition_id == subq.c.experiment_definition_id)
                    & (ExperimentDefinition.version == subq.c.max_version),
                )
                .where(ExperimentDefinition.is_deleted.is_(False))
            )
            if experiment_type is not None:
                inner = inner.where(ExperimentDefinition.experiment_type == experiment_type)
            if not auth_context.has_admin():
                inner = inner.where(ExperimentDefinition.created_by == auth_context.user_id)
            query = select(func.count()).select_from(inner.subquery())
            result = session.execute(query)
            return result.scalar() or 0

    return dbRetry(function)


def soft_delete_experiment_definition(experiment_id: ExperimentDefinitionId, *, expected_version: int, auth_context: AuthContext) -> None:
    """Soft-delete an ExperimentDefinition by appending a copy of its latest version with ``version + 1`` and ``is_deleted=True``.

    Check and insert happen in a single transaction. Raises ``ExperimentNotFound`` if the experiment
    does not exist or is already deleted, ``ExperimentAccessDenied`` if the actor is not the owner or
    an admin, and ``ExperimentVersionConflict`` if ``expected_version`` does not match the current latest version.
    """
    ref_time = current_time("dbref")

    def function(i: int) -> None:
        with _jobs_module.sync_session_maker() as session:
            latest = session.execute(
                select(ExperimentDefinition)
                .where(ExperimentDefinition.experiment_definition_id == experiment_id)
                .order_by(ExperimentDefinition.version.desc())
                .limit(1)
            ).scalar_one_or_none()
            if latest is None or latest.is_deleted:
                raise ExperimentNotFound(f"No ExperimentDefinition with id={experiment_id!r}.")
            if latest.version != expected_version:
                raise ExperimentVersionConflict(
                    f"Version conflict for ExperimentDefinition {experiment_id!r}: expected version {expected_version}, current is {latest.version}."
                )
            if not auth_context.allowed(cast(str, latest.created_by)):
                raise ExperimentAccessDenied(
                    f"User {auth_context.user_id!r} is not allowed to delete ExperimentDefinition {experiment_id!r}."
                )
            session.add(
                ExperimentDefinition(
                    experiment_definition_id=latest.experiment_definition_id,
                    version=cast(int, latest.version) + 1,
                    created_by=latest.created_by,
                    created_at=ref_time,
                    display_name=latest.display_name,
                    display_description=latest.display_description,
                    tags=latest.tags,
                    blueprint_id=latest.blueprint_id,
                    blueprint_version=latest.blueprint_version,
                    experiment_type=latest.experiment_type,
                    experiment_definition=latest.experiment_definition,
                    is_deleted=True,
                )
            )
            session.commit()

    dbRetry(function)


def maintenance_delete_old_experiment_runs(*, auth_context: AuthContext, max_runs_per_experiment: int) -> int:
    """For each experiment, delete all terminal Run rows except the `max_runs_per_experiment` newest ones.

    DO NOT USE from any other domain than maintenance. Applies to all rows regardless of created_by, hence the
    caller must pass an admin auth context, otherwise ExperimentAccessDenied is raised. Requires SQLite 3.25.0+
    for window functions. Returns the number of deleted rows.
    """
    if not auth_context.has_admin():
        raise ExperimentAccessDenied("maintenance_delete_old_experiment_runs requires an admin auth context")
    if sqlite3.sqlite_version_info < (3, 25, 0):
        raise RuntimeError(f"SQLite 3.25.0+ is required for window functions, found {sqlite3.sqlite_version}")
    # NOTE bindparams give no extra safety or performance here, as all values are program constants; used for cleaner design
    statuses = sorted(TERMINAL_STATUSES)
    placeholders = ", ".join(f":s{i}" for i in range(len(statuses)))
    query = text(
        f"""
        WITH ranked AS (
            SELECT rowid AS run_rowid,
                   ROW_NUMBER() OVER (PARTITION BY experiment_id ORDER BY created_at DESC, rowid DESC) AS rn
            FROM run
            WHERE experiment_id IS NOT NULL AND status IN ({placeholders})
        )
        DELETE FROM run WHERE rowid IN (SELECT run_rowid FROM ranked WHERE rn > :keep)
        """
    ).bindparams(keep=max_runs_per_experiment, **{f"s{i}": status for i, status in enumerate(statuses)})

    def function(i: int) -> int:
        with _jobs_module.sync_session_maker() as session:
            session.execute(query)
            changed = session.execute(text("SELECT changes()")).scalar_one()
            session.commit()
            return int(changed)

    return dbRetry(function)


def maintenance_delete_orphaned_experiments(*, auth_context: AuthContext) -> int:
    """Delete ExperimentDefinition rows that are not the latest version of their entity and are referenced by no Run row.

    DO NOT USE from any other domain than maintenance. The caller must pass an admin auth context, otherwise
    ExperimentAccessDenied is raised. Returns the number of deleted rows.
    """
    if not auth_context.has_admin():
        raise ExperimentAccessDenied("maintenance_delete_orphaned_experiments requires an admin auth context")

    def function(i: int) -> int:
        with _jobs_module.sync_session_maker() as session:
            other = aliased(ExperimentDefinition)
            latest_version = (
                select(func.max(other.version))
                .where(other.experiment_definition_id == ExperimentDefinition.experiment_definition_id)
                .scalar_subquery()
            )
            referenced = exists().where(
                Run.experiment_id == ExperimentDefinition.experiment_definition_id,
                Run.experiment_version == ExperimentDefinition.version,
            )
            session.execute(delete(ExperimentDefinition).where(ExperimentDefinition.version < latest_version, ~referenced))
            changed = session.execute(text("SELECT changes()")).scalar_one()
            session.commit()
            return int(changed)

    return dbRetry(function)
