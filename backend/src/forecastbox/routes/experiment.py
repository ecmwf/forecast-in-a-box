# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

"""
Experiment entity routes — /experiment/*. Corresponds to the `domain.experiment` submodule.

Contains three categories of routes:
 - complete CRUD+list for Experiment,
 - routes related to the domain entity Run -- each Run has a foreign key to Experiment, thus with an ExperimentId we can list all its Runs, or determine when a next Run will be in case the Experiment is cron-based
 - operational routes for the scheduler module -- not related to any domain entity, but to backend itself
"""

import datetime as dt
import logging
from typing import Annotated, cast

from fastapi import APIRouter, Depends
from fastapi.exceptions import HTTPException
from pydantic import PositiveInt

from forecastbox.domain.auth.users import get_auth_context
from forecastbox.domain.blueprint.exceptions import BlueprintNotFound
from forecastbox.domain.blueprint.types import BlueprintId
from forecastbox.domain.experiment import db as experiment_db
from forecastbox.domain.experiment import service
from forecastbox.domain.experiment.exceptions import (
    ExperimentAccessDenied,
    ExperimentNotFound,
    ExperimentVersionConflict,
    InvalidSchedule,
    PageOutOfRange,
    SchedulerBusy,
    SchedulerDisabled,
    SchedulerRestartRefused,
)
from forecastbox.domain.experiment.scheduling.runtime import restart_scheduler as restart_scheduler_sync
from forecastbox.domain.run.types import ExperimentDefinitionId, RunId
from forecastbox.utility.auth import AuthContext
from forecastbox.utility.concurrency.manager import TaskName, execution_manager
from forecastbox.utility.config import ROUTE_PREFIX, ConcurrentPools
from forecastbox.utility.pagination import PaginationSpec
from forecastbox.utility.pydantic import FiabBaseModel
from forecastbox.utility.time import current_time, value_dt2str

PREFIX = f"{ROUTE_PREFIX}/experiment"

logger = logging.getLogger(__name__)

router = APIRouter(
    tags=["experiment"],
    responses={404: {"description": "Not found"}},
)


# ---------------------------------------------------------------------------
# Route-local contracts
# ---------------------------------------------------------------------------


class ExperimentLookup(FiabBaseModel):
    """Identifies an experiment, optionally pinning a specific version.

    Used as a Depends()-based query-param group on GET endpoints, and as a
    request body field on endpoints that address a specific experiment version.
    """

    experiment_id: ExperimentDefinitionId
    version: int | None = None


class ExperimentCreateRequest(FiabBaseModel):
    blueprint_id: BlueprintId
    blueprint_version: int | None = None
    cron_expr: str
    max_acceptable_delay_hours: PositiveInt = 24
    first_run_override: dt.datetime | None = None
    display_name: str | None = None
    display_description: str | None = None
    tags: list[str] | None = None


class ExperimentCreateResponse(FiabBaseModel):
    experiment_id: ExperimentDefinitionId


class ExperimentDetail(FiabBaseModel):
    experiment_id: ExperimentDefinitionId
    experiment_version: int
    blueprint_id: BlueprintId
    blueprint_version: int
    cron_expr: str
    max_acceptable_delay_hours: int
    enabled: bool
    created_at: str
    updated_at: str
    user: str
    display_name: str | None
    display_description: str | None
    tags: list[str] | None = None


class ExperimentListResponse(FiabBaseModel):
    experiments: list[ExperimentDetail]
    total: int
    page: int
    page_size: int
    total_pages: int


class ExperimentUpdateRequest(FiabBaseModel):
    """Update a cron-schedule experiment. ``version`` must match the current version."""

    experiment_id: ExperimentDefinitionId
    version: int
    cron_expr: str | None = None
    enabled: bool | None = None
    max_acceptable_delay_hours: PositiveInt | None = None
    first_run_override: dt.datetime | None = None


class ExperimentDeleteRequest(FiabBaseModel):
    """Soft-delete an experiment. ``version`` must match the current version."""

    experiment_id: ExperimentDefinitionId
    version: int


class ExperimentRunDetail(FiabBaseModel):
    run_id: RunId
    attempt_count: int
    status: str
    created_at: str
    updated_at: str
    experiment_context: str | None


class ExperimentRunsResponse(FiabBaseModel):
    runs: list[ExperimentRunDetail]
    total: int
    page: int
    page_size: int
    total_pages: int


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _experiment_to_detail(exp: experiment_db.ExperimentDefinitionRecord, entity_created_at: dt.datetime) -> ExperimentDetail:
    exp_def = cast(dict, exp.experiment_definition) or {}
    return ExperimentDetail(
        experiment_id=ExperimentDefinitionId(str(exp.experiment_definition_id)),  # ty:ignore[invalid-argument-type]
        experiment_version=exp.version,
        blueprint_id=BlueprintId(str(exp.blueprint_id)),  # ty:ignore[invalid-argument-type]
        blueprint_version=exp.blueprint_version,
        cron_expr=str(exp_def.get("cron_expr", "")),
        max_acceptable_delay_hours=int(exp_def.get("max_acceptable_delay_hours", 24)),
        enabled=bool(exp_def.get("enabled", True)),
        created_at=value_dt2str(entity_created_at),
        updated_at=value_dt2str(exp.created_at),
        user=exp.created_by,
        display_name=exp.display_name,
        display_description=exp.display_description,
        tags=exp.tags,
    )


# ---------------------------------------------------------------------------
# Experiment CRUD endpoints
# ---------------------------------------------------------------------------


@router.put("/create")
async def create_experiment(
    request: ExperimentCreateRequest,
    auth_context: AuthContext = Depends(get_auth_context),
) -> ExperimentCreateResponse:
    """Create a new cron-schedule experiment."""
    try:
        experiment_id = await service.create_schedule(
            auth_context=auth_context,
            blueprint_id=request.blueprint_id,
            blueprint_version=request.blueprint_version,
            cron_expr=request.cron_expr,
            max_acceptable_delay_hours=request.max_acceptable_delay_hours,
            first_run_override=request.first_run_override,
            display_name=request.display_name,
            display_description=request.display_description,
            tags=request.tags,
        )
    except InvalidSchedule as e:
        raise HTTPException(status_code=400, detail=str(e))
    except (ExperimentNotFound, BlueprintNotFound) as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ExperimentAccessDenied as e:
        raise HTTPException(status_code=403, detail=str(e))
    return ExperimentCreateResponse(experiment_id=experiment_id)


@router.get("/get")
async def get_experiment(
    spec: Annotated[ExperimentLookup, Depends()],
    auth_context: AuthContext = Depends(get_auth_context),
) -> ExperimentDetail:
    """Retrieve a single experiment by id."""
    try:
        latest = await service.get_schedule(auth_context, spec.experiment_id, spec.version)
    except ExperimentNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    return _experiment_to_detail(latest.experiment, latest.created_at)


@router.get("/list")
async def list_experiments(
    pagination: Annotated[PaginationSpec, Depends()],
    auth_context: AuthContext = Depends(get_auth_context),
) -> ExperimentListResponse:
    """List experiments visible to the caller, with pagination."""
    try:
        experiments, total, total_pages = await service.list_schedules(auth_context, pagination)
    except PageOutOfRange as e:
        raise HTTPException(status_code=400, detail=str(e))
    items = [_experiment_to_detail(row.experiment, row.created_at) for row in experiments]
    return ExperimentListResponse(
        experiments=items, total=total, page=pagination.page, page_size=pagination.page_size, total_pages=total_pages
    )


@router.post("/update")
async def update_experiment(
    update: ExperimentUpdateRequest,
    auth_context: AuthContext = Depends(get_auth_context),
) -> ExperimentDetail:
    """Update a cron-schedule experiment. All schedule fields are optional.

    ``version`` must match the current experiment version; returns 409 if it does not.
    """
    try:
        current = await service.get_schedule(auth_context, update.experiment_id)
    except ExperimentNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    if current.experiment.version != update.version:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Version conflict for experiment {update.experiment_id!r}: "
                f"expected version {update.version}, current is {current.experiment.version}."
            ),
        )
    try:
        updated = await service.update_schedule(
            auth_context=auth_context,
            experiment_id=update.experiment_id,
            cron_expr=update.cron_expr,
            enabled=update.enabled,
            max_acceptable_delay_hours=update.max_acceptable_delay_hours,
            first_run_override=update.first_run_override,
        )
    except SchedulerBusy as e:
        raise HTTPException(status_code=503, detail=str(e))
    except ExperimentNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ExperimentAccessDenied as e:
        raise HTTPException(status_code=403, detail=str(e))
    except InvalidSchedule as e:
        raise HTTPException(status_code=400, detail=str(e))
    except ExperimentVersionConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    return _experiment_to_detail(updated.experiment, updated.created_at)


@router.post("/delete")
async def delete_experiment(
    request: ExperimentDeleteRequest,
    auth_context: AuthContext = Depends(get_auth_context),
) -> None:
    """Soft-delete an experiment and clear its next scheduled run.

    ``version`` must match the current experiment version; returns 409 if it does not.
    """
    try:
        current = await service.get_schedule(auth_context, request.experiment_id)
    except ExperimentNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    if current.experiment.version != request.version:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Version conflict for experiment {request.experiment_id!r}: "
                f"expected version {request.version}, current is {current.experiment.version}."
            ),
        )
    try:
        await service.delete_schedule(auth_context, request.experiment_id)
    except SchedulerBusy as e:
        raise HTTPException(status_code=503, detail=str(e))
    except ExperimentNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ExperimentAccessDenied as e:
        raise HTTPException(status_code=403, detail=str(e))


# ---------------------------------------------------------------------------
# Experiment runs endpoints
# ---------------------------------------------------------------------------


@router.get("/runs/list")
async def list_experiment_runs(
    spec: Annotated[ExperimentLookup, Depends()],
    pagination: Annotated[PaginationSpec, Depends()],
    auth_context: AuthContext = Depends(get_auth_context),
) -> ExperimentRunsResponse:
    """Return paginated execution rows linked to a cron-schedule experiment."""
    try:
        executions, total, total_pages = await service.get_schedule_runs(auth_context, spec.experiment_id, pagination)
    except ExperimentNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except PageOutOfRange as e:
        raise HTTPException(status_code=400, detail=str(e))
    runs = [
        ExperimentRunDetail(
            run_id=RunId(str(ex.run_id)),  # ty:ignore[invalid-argument-type]
            attempt_count=ex.attempt_count,
            status=cast(str, ex.status),
            created_at=str(ex.created_at),
            updated_at=str(ex.updated_at),
            experiment_context=ex.experiment_context,
        )
        for ex in executions
    ]
    return ExperimentRunsResponse(runs=runs, total=total, page=pagination.page, page_size=pagination.page_size, total_pages=total_pages)


@router.get("/runs/next")
async def get_next_experiment_run(
    spec: Annotated[ExperimentLookup, Depends()],
    auth_context: AuthContext = Depends(get_auth_context),
) -> str:
    """Return the next scheduled run time, or 'not scheduled currently'."""
    try:
        return await service.get_next_run(auth_context, spec.experiment_id)
    except ExperimentNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))


# ---------------------------------------------------------------------------
# Operational / scheduler endpoints
# ---------------------------------------------------------------------------


@router.get("/operational/scheduler/current_time")
async def get_scheduler_current_time() -> str:
    """Return the current time used for scheduling decisions (ISO 8601)."""
    return value_dt2str(current_time("scheduling"))


@router.post("/operational/scheduler/restart")
async def restart_scheduler(auth_context: AuthContext = Depends(get_auth_context)) -> None:
    """Restart the scheduler thread. Requires admin access."""
    if not auth_context.has_admin():
        raise HTTPException(status_code=403, detail="Only admins may restart the scheduler.")
    try:
        await execution_manager.awaitable_submit(ConcurrentPools.General, TaskName("scheduler.restart"), restart_scheduler_sync)
    except SchedulerDisabled as e:
        raise HTTPException(status_code=400, detail=str(e))
    except SchedulerRestartRefused as e:
        raise HTTPException(status_code=409, detail=str(e))
