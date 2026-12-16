# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

"""Persistence layer for Blueprint, with auth-scoped authorization.

Uses the same session maker as ``forecastbox.schemata.jobs`` so that all tables
share a single SQLite connection pool and in-process tests can monkeypatch
a single ``sync_session_maker`` attribute to inject an in-memory database.
"""

import datetime as dt
import uuid
from collections.abc import Iterable
from typing import Any, cast

from sqlalchemy import delete, exists, func, or_, select, text
from sqlalchemy.orm import Session, aliased

import forecastbox.schemata.jobs as _jobs_module
from forecastbox.domain.blueprint.exceptions import BlueprintAccessDenied, BlueprintNotFound, BlueprintVersionConflict
from forecastbox.domain.blueprint.types import ActorId, BlueprintId
from forecastbox.domain.plugin.compatibility import get_fiabcore_version
from forecastbox.schemata.blueprint import Blueprint, BlueprintSource
from forecastbox.schemata.experiment import ExperimentDefinition
from forecastbox.schemata.run import Run
from forecastbox.utility.auth import AuthContext
from forecastbox.utility.db import dbRetry
from forecastbox.utility.structural import frozendc
from forecastbox.utility.time import current_time


@frozendc
class BlueprintRecord:
    blueprint_id: BlueprintId
    version: int
    created_by: ActorId
    created_at: dt.datetime
    source: BlueprintSource
    parent_id: BlueprintId | None
    display_name: str | None
    display_description: str | None
    tags: list[dict[str, Any]] | None
    builder: dict[str, Any] | None
    fiabcore_major: int
    is_deleted: bool


@frozendc
class BlueprintLatest:
    """A Blueprint paired with the entity's true creation time."""

    blueprint: BlueprintRecord
    created_at: dt.datetime


def _to_blueprint_record(row: Blueprint) -> BlueprintRecord:
    return BlueprintRecord(
        blueprint_id=BlueprintId(str(cast(Any, row.blueprint_id))),
        version=cast(int, row.version),
        created_by=cast(ActorId, row.created_by),
        created_at=cast(dt.datetime, row.created_at),
        source=cast(BlueprintSource, row.source),
        parent_id=cast(BlueprintId | None, row.parent_id),
        display_name=cast(str | None, row.display_name),
        display_description=cast(str | None, row.display_description),
        tags=cast(list[dict[str, Any]] | None, row.tags),
        builder=cast(dict[str, Any] | None, row.builder),
        fiabcore_major=cast(int, row.fiabcore_major),
        is_deleted=cast(bool, row.is_deleted),
    )


def upsert_blueprint(
    *,
    auth_context: AuthContext,
    blueprint_id: BlueprintId | None = None,
    source: BlueprintSource,
    created_by: ActorId,
    builder: dict | None = None,
    display_name: str | None = None,
    display_description: str | None = None,
    tags: list[dict] | None = None,
    parent_id: BlueprintId | None = None,
    expected_version: int | None = None,
) -> tuple[BlueprintId, int]:
    """Insert a new version of a Blueprint and return ``(id, version)``.

    If ``blueprint_id`` is omitted a fresh UUID is generated (version 1).
    If ``blueprint_id`` is supplied the next version is derived from the DB;
    raises ``BlueprintNotFound`` if it does not exist yet,
    ``BlueprintAccessDenied`` if the actor is not the owner or an admin, and
    ``BlueprintVersionConflict`` if ``expected_version`` is provided and does not
    match the current maximum version.
    """
    id_provided = blueprint_id is not None
    effective_blueprint_id = blueprint_id if blueprint_id is not None else BlueprintId(str(uuid.uuid4()))
    ref_time = current_time("dbref")

    def function(i: int) -> int:
        with _jobs_module.sync_session_maker() as session:
            result = session.execute(select(func.max(Blueprint.version)).where(Blueprint.blueprint_id == effective_blueprint_id))
            max_version: int | None = result.scalar()

            if id_provided:
                if max_version is None:
                    raise BlueprintNotFound(f"No Blueprint with id={effective_blueprint_id!r} exists; cannot add a new version.")
                if expected_version is not None and max_version != expected_version:
                    raise BlueprintVersionConflict(
                        f"Version conflict for Blueprint {effective_blueprint_id!r}: expected version {expected_version}, current is {max_version}."
                    )
                latest = session.execute(
                    select(Blueprint).where(Blueprint.blueprint_id == effective_blueprint_id, Blueprint.version == max_version)
                ).scalar_one()
                if latest.is_deleted:
                    raise BlueprintNotFound(f"Blueprint {effective_blueprint_id!r} has been deleted; cannot add a new version.")
                if not auth_context.allowed(cast(ActorId, latest.created_by)):
                    raise BlueprintAccessDenied(
                        f"User {auth_context.user_id!r} is not allowed to modify Blueprint {effective_blueprint_id!r}."
                    )

            new_version = (max_version or 0) + 1
            session.add(
                Blueprint(
                    blueprint_id=effective_blueprint_id,
                    version=new_version,
                    created_by=created_by,
                    created_at=ref_time,
                    source=source,
                    parent_id=parent_id,
                    display_name=display_name,
                    display_description=display_description,
                    tags=tags,
                    builder=builder,
                    fiabcore_major=get_fiabcore_version().major,
                    is_deleted=False,
                )
            )
            session.commit()
            return new_version

    new_version = dbRetry(function)
    return effective_blueprint_id, new_version


def get_blueprint(blueprint_id: BlueprintId, version: int | None = None) -> BlueprintRecord | None:
    """Return a specific or the latest non-deleted version of a Blueprint.

    No authorization is applied; possession of the blueprint ID is treated as
    sufficient read access. This is intentional and relied upon by internal
    callers (scheduling, run execution, ...) that already possess a validated
    foreign key to the blueprint. Route handlers exposing a Blueprint to a
    caller by id must NOT use this function -- use ``list_blueprints`` (with
    ``blueprint_id`` set) instead, which applies the same ownership scoping as
    the list endpoint.
    """
    latest = select(Blueprint).where(Blueprint.blueprint_id == blueprint_id).order_by(Blueprint.version.desc()).limit(1)

    def function(i: int) -> BlueprintRecord | None:
        with _jobs_module.sync_session_maker() as session:
            latest_row = session.execute(latest).scalar_one_or_none()
            if latest_row is None or latest_row.is_deleted:
                return None
            if version is None or version == latest_row.version:
                return _to_blueprint_record(latest_row)
            pinned = session.execute(
                select(Blueprint).where(Blueprint.blueprint_id == blueprint_id, Blueprint.version == version)
            ).scalar_one_or_none()
            return None if pinned is None else _to_blueprint_record(pinned)

    return dbRetry(function)


def list_blueprints(
    *,
    auth_context: AuthContext,
    offset: int = 0,
    limit: int | None = None,
    created_by: ActorId | None = None,
    source: BlueprintSource | None = None,
    blueprint_id: BlueprintId | None = None,
    version: int | None = None,
) -> Iterable[BlueprintLatest]:
    """Return the latest (or a pinned) version of every non-deleted Blueprint visible to the caller, with optional paging.

    Admins and passthrough callers (``auth_context.has_admin()``) see all blueprints.
    Authenticated non-admin users see only their own blueprints and plugin templates.
    Orders by creation time, descending.

    ``created_by`` and ``source`` are optional caller-supplied filters applied at the
    outer query level so that paging counts and ordering remain correct.

    ``blueprint_id`` narrows the result to a single entity; combined with ``limit=1``
    this backs a single "get" lookup while still applying the same ownership scoping
    as the list endpoint -- there is deliberately no separate, unauthenticated
    single-row query for route handlers (see ``get_blueprint`` for the internal,
    unauthenticated equivalent). ``version`` optionally pins that entity to a specific
    version instead of its latest one; it is only meaningful together with
    ``blueprint_id``.

    Each returned row is paired with the entity's true ``created_at``
    (the first version's creation time), alongside the returned version's own
    ``created_at`` which represents that version's ``updated_at``.
    """

    def function(i: int) -> list[BlueprintLatest]:
        with _jobs_module.sync_session_maker() as session:
            subq = select(
                Blueprint.blueprint_id,
                func.max(Blueprint.version).label("max_version"),
                func.min(Blueprint.created_at).label("first_created_at"),
            )
            if blueprint_id is not None:
                # Safe and cheap to filter here: blueprint_id is the GROUP BY key itself, so
                # restricting rows before grouping cannot change max_version/first_created_at
                # for the remaining group -- it just avoids aggregating over every other
                # blueprint. NOTE: created_by and source are deliberately NOT filtered here --
                # unlike blueprint_id, they are attributes of individual version rows and are
                # not guaranteed constant across a blueprint's versions (``source`` is
                # recomputed from ``display_name`` on every save; ``created_by`` reflects
                # whoever authored that particular version, e.g. an admin editing another
                # user's blueprint). Filtering them pre-aggregation would match "any version
                # satisfies the filter" instead of "the returned version does", and could even
                # change which version is picked as the latest one.
                subq = subq.where(Blueprint.blueprint_id == blueprint_id)
            subq = subq.group_by(Blueprint.blueprint_id).subquery()

            join_condition = Blueprint.blueprint_id == subq.c.blueprint_id
            if version is not None:
                join_condition = join_condition & (Blueprint.version == version)
            else:
                join_condition = join_condition & (Blueprint.version == subq.c.max_version)

            query = select(Blueprint, subq.c.first_created_at).join(subq, join_condition)
            if version is None:
                query = query.where(Blueprint.is_deleted.is_(False))
            else:
                # A pinned older version is visible only while the entity's latest version is not a tombstone.
                latest = aliased(Blueprint)
                query = query.join(latest, (latest.blueprint_id == subq.c.blueprint_id) & (latest.version == subq.c.max_version)).where(
                    latest.is_deleted.is_(False)
                )
            if not auth_context.has_admin():
                query = query.where(
                    or_(
                        Blueprint.source == "plugin_template",
                        Blueprint.created_by == auth_context.user_id,
                    )
                )
            if created_by is not None:
                query = query.where(Blueprint.created_by == created_by)
            if source is not None:
                query = query.where(Blueprint.source == source)
            query = query.order_by(Blueprint.created_at.desc()).offset(offset)
            if limit is not None:
                query = query.limit(limit)
            result = session.execute(query)
            return [BlueprintLatest(blueprint=_to_blueprint_record(r[0]), created_at=r[1]) for r in result.all()]

    return dbRetry(function)


def count_blueprints(*, auth_context: AuthContext, created_by: ActorId | None = None, source: BlueprintSource | None = None) -> int:
    """Return the total number of distinct non-deleted Blueprint ids visible to the actor.

    ``created_by`` and ``source`` are optional caller-supplied filters.
    """

    def function(i: int) -> int:
        with _jobs_module.sync_session_maker() as session:
            latest_version = (
                select(Blueprint.blueprint_id, func.max(Blueprint.version).label("max_version")).group_by(Blueprint.blueprint_id).subquery()
            )
            query = (
                select(func.count())
                .select_from(Blueprint)
                .join(
                    latest_version,
                    (Blueprint.blueprint_id == latest_version.c.blueprint_id) & (Blueprint.version == latest_version.c.max_version),
                )
                .where(Blueprint.is_deleted.is_(False))
            )
            if not auth_context.has_admin():
                query = query.where(
                    or_(
                        Blueprint.source == "plugin_template",
                        Blueprint.created_by == auth_context.user_id,
                    )
                )
            if created_by is not None:
                query = query.where(Blueprint.created_by == created_by)
            if source is not None:
                query = query.where(Blueprint.source == source)
            result = session.execute(query)
            return result.scalar() or 0

    return dbRetry(function)


def find_plugin_template_id(*, created_by: ActorId, display_name: str) -> BlueprintId | None:
    """Return the blueprint_id of the latest non-deleted ``plugin_template`` row owned by a plugin.

    Returns ``None`` if no matching row exists. Used by template ingestion to
    decide whether to append a new version to an existing blueprint or create a
    fresh one.
    """
    query = (
        select(Blueprint)
        .where(
            Blueprint.source == "plugin_template",
            Blueprint.created_by == created_by,
            Blueprint.display_name == display_name,
        )
        .order_by(Blueprint.created_at.desc(), Blueprint.version.desc())
    )

    def function(i: int) -> BlueprintId | None:
        with _jobs_module.sync_session_maker() as session:
            for row in session.execute(query).scalars():
                if _is_latest_live(session, row):
                    return BlueprintId(str(row.blueprint_id))
            return None

    return dbRetry(function)


def soft_delete_blueprint(blueprint_id: BlueprintId, *, expected_version: int, auth_context: AuthContext) -> None:
    """Soft-delete a Blueprint by appending a copy of its latest version with ``version + 1`` and ``is_deleted=True``.

    Check and insert happen in a single transaction.

    Raises ``BlueprintNotFound`` if the blueprint does not exist,
    ``BlueprintAccessDenied`` if the actor is not the owner or an admin, and
    ``BlueprintVersionConflict`` if ``expected_version`` does not match the
    current latest version.
    """
    ref_time = current_time("dbref")

    def function(i: int) -> None:
        with _jobs_module.sync_session_maker() as session:
            latest = session.execute(
                select(Blueprint).where(Blueprint.blueprint_id == blueprint_id).order_by(Blueprint.version.desc()).limit(1)
            ).scalar_one_or_none()
            if latest is None or latest.is_deleted:
                raise BlueprintNotFound(f"No Blueprint with id={blueprint_id!r}.")
            if latest.version != expected_version:
                raise BlueprintVersionConflict(
                    f"Version conflict for Blueprint {blueprint_id!r}: expected version {expected_version}, current is {latest.version}."
                )
            if not auth_context.allowed(cast(ActorId, latest.created_by)):
                raise BlueprintAccessDenied(f"User {auth_context.user_id!r} is not allowed to delete Blueprint {blueprint_id!r}.")
            session.add(_tombstone_of(latest, ref_time))
            session.commit()

    dbRetry(function)


def _tombstone_of(row: Blueprint, ref_time: dt.datetime) -> Blueprint:
    """Return a new row that copies ``row`` with ``version + 1`` and ``is_deleted=True``."""
    return Blueprint(
        blueprint_id=row.blueprint_id,
        version=cast(int, row.version) + 1,
        created_by=row.created_by,
        created_at=ref_time,
        source=row.source,
        parent_id=row.parent_id,
        display_name=row.display_name,
        display_description=row.display_description,
        tags=row.tags,
        builder=row.builder,
        fiabcore_major=row.fiabcore_major,
        is_deleted=True,
    )


def _is_latest_live(session: Session, row: Blueprint) -> bool:
    """Return whether ``row`` is the latest version of its entity and is not a tombstone."""
    max_version = session.execute(select(func.max(Blueprint.version)).where(Blueprint.blueprint_id == row.blueprint_id)).scalar()
    return cast(int, row.version) == max_version and not cast(bool, row.is_deleted)


def _soft_delete_latest_matching(*conditions: Any) -> None:
    """Append a tombstone version to every live Blueprint whose latest version satisfies ``conditions``, in one transaction."""
    ref_time = current_time("dbref")

    def function(i: int) -> None:
        with _jobs_module.sync_session_maker() as session:
            latest_version = (
                select(Blueprint.blueprint_id, func.max(Blueprint.version).label("max_version")).group_by(Blueprint.blueprint_id).subquery()
            )
            query = (
                select(Blueprint)
                .join(
                    latest_version,
                    (Blueprint.blueprint_id == latest_version.c.blueprint_id) & (Blueprint.version == latest_version.c.max_version),
                )
                .where(Blueprint.is_deleted.is_(False), *conditions)
            )
            for row in session.execute(query).scalars().all():
                session.add(_tombstone_of(row, ref_time))
            session.commit()

    dbRetry(function)


def soft_delete_plugin_template(*, created_by: ActorId, display_name: str) -> None:
    """Append a deleted version to every live ``plugin_template`` Blueprint owned by a plugin with a given display name.

    Performs one transaction keyed on ``(created_by, display_name)`` of the latest versions, without
    version or auth checks because the calling plugin owns these rows.
    """
    _soft_delete_latest_matching(
        Blueprint.source == "plugin_template",
        Blueprint.created_by == created_by,
        Blueprint.display_name == display_name,
    )


def soft_delete_all_plugin_templates(*, created_by: ActorId) -> None:
    """Append a deleted version to every live ``plugin_template`` Blueprint owned by a plugin, regardless of display name.

    Used when a plugin is disabled to remove all its blueprint templates at once.
    Performs one transaction without version or auth checks because the calling plugin
    owns these rows.
    """
    _soft_delete_latest_matching(
        Blueprint.source == "plugin_template",
        Blueprint.created_by == created_by,
    )


def maintenance_delete_orphaned_blueprints(*, auth_context: AuthContext) -> int:
    """Delete Blueprint rows that are not the latest version of their entity and are referenced by no Run or ExperimentDefinition row.

    DO NOT USE from any other domain than maintenance. The caller must pass an admin auth context, otherwise
    BlueprintAccessDenied is raised. Returns the number of deleted rows.
    """
    if not auth_context.has_admin():
        raise BlueprintAccessDenied("maintenance_delete_orphaned_blueprints requires an admin auth context")

    def function(i: int) -> int:
        with _jobs_module.sync_session_maker() as session:
            other = aliased(Blueprint)
            latest_version = select(func.max(other.version)).where(other.blueprint_id == Blueprint.blueprint_id).scalar_subquery()
            run_ref = exists().where(Run.blueprint_id == Blueprint.blueprint_id, Run.blueprint_version == Blueprint.version)
            experiment_ref = exists().where(
                ExperimentDefinition.blueprint_id == Blueprint.blueprint_id,
                ExperimentDefinition.blueprint_version == Blueprint.version,
            )
            session.execute(delete(Blueprint).where(Blueprint.version < latest_version, ~run_ref, ~experiment_ref))
            changed = session.execute(text("SELECT changes()")).scalar_one()
            session.commit()
            return int(changed)

    return dbRetry(function)
