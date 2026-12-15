# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

"""
Admin routes — /admin/*. Corresponds to the `domain.admin` submodule.

Contains many varied utility routes related to user management, releases, versioning, and triggering the periodic database maintenance.
"""

import logging
from collections.abc import Callable
from functools import partial
from typing import Literal, TypeVar

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import UUID4

from forecastbox.domain.admin import Release, get_local_release, get_most_recent_release, get_pylock, mark_release, save_pylock
from forecastbox.domain.admin.exceptions import InvalidRelease, LocalReleaseUnavailable, ReleaseMarkerUnavailable, ReleaseUnavailable
from forecastbox.domain.auth.db import delete_user_by_id, get_user_by_id, list_users, patch_user_by_id, update_user_by_id
from forecastbox.domain.auth.users import UserRead, UserUpdate, get_admin_user
from forecastbox.domain.maintenance.exceptions import CleanupNotRunning, LogRotationNotRunning
from forecastbox.domain.maintenance.garbage_collector import trigger_cleanup
from forecastbox.domain.maintenance.log_rotation import trigger_log_rotation
from forecastbox.utility.concurrency.manager import TaskName, execution_manager
from forecastbox.utility.config import (
    ROUTE_PREFIX,
    BackendSettings,
    CascadeSettings,
    ConcurrentPools,
    ExternalServicesSettings,
    FIABConfig,
    config,
)
from forecastbox.utility.http_pools import HttpProfile, get_async
from forecastbox.utility.pydantic import FiabBaseModel
from forecastbox.utility.rsjf import ExportedSchemas, FormDefinition, from_pydantic
from forecastbox.utility.time import current_time

PREFIX = f"{ROUTE_PREFIX}/admin"

logger = logging.getLogger(__name__)


_T = TypeVar("_T")


async def _io(task_name: str, task: Callable[[], _T]) -> _T:
    """Run small blocking file IO in the IO pool."""
    return await execution_manager.awaitable_submit(ConcurrentPools.Io, TaskName(task_name), task)


router = APIRouter(
    tags=["admin"],
    responses={404: {"description": "Not found"}},
)


class ExposedSettings(FiabBaseModel):
    """Exposed settings for modification"""

    external: ExternalServicesSettings = config.external

    backend: BackendSettings = config.backend
    cascade: CascadeSettings = config.cascade

    def to_rjsf(self) -> FormDefinition:
        """Convert settings to RJSF form blueprint"""
        fields, required = from_pydantic(self)
        return FormDefinition(
            title="Settings",
            fields=fields,
            required=required,
            formData=self.model_dump(),
        )


class GetReleaseStatusResponse(FiabBaseModel):
    local_release: Release
    local_release_age_days: int
    newest_available_release: Release


class UpdateReleaseResponse(FiabBaseModel):
    release: Release


@router.get("/release", response_model=GetReleaseStatusResponse)
async def get_release_status(admin: UserRead | None = Depends(get_admin_user)) -> GetReleaseStatusResponse:
    """Get release status"""
    try:
        local_dt, local_release = await _io("admin.get_local_release", get_local_release)
    except (LocalReleaseUnavailable, InvalidRelease) as e:
        raise HTTPException(status_code=404, detail=str(e))
    try:
        newest_available_release = await get_most_recent_release(get_async(HttpProfile.Default), config.external.releases_endpoint_url)
    except (ReleaseUnavailable, InvalidRelease) as e:
        raise HTTPException(status_code=502, detail=str(e))

    local_release_age_days = (current_time("liveness") - local_dt).days

    return GetReleaseStatusResponse(
        local_release=local_release,
        local_release_age_days=local_release_age_days,
        newest_available_release=newest_available_release,
    )


# TODO rework to rely solely on `fiab.sh upgrade` -- this neither replaces the launcher nor checks the upgrade scope
@router.post("/release", response_model=UpdateReleaseResponse, deprecated=True)
async def update_release(tag: str | None = None, admin: UserRead | None = Depends(get_admin_user)) -> UpdateReleaseResponse:
    """Update release. Deprecated, use `fiab.sh upgrade` instead"""
    try:
        if tag:
            release = Release.from_string(tag)
        else:
            release = await get_most_recent_release(get_async(HttpProfile.Default), config.external.releases_endpoint_url)
        pylock_content = await get_pylock(release)
    except InvalidRelease as e:
        raise HTTPException(status_code=400, detail=str(e))
    except ReleaseUnavailable as e:
        raise HTTPException(status_code=502, detail=str(e))
    try:
        await _io("admin.mark_release", partial(mark_release, release))
    except ReleaseMarkerUnavailable as e:
        raise HTTPException(status_code=409, detail=str(e))
    await _io("admin.save_pylock", partial(save_pylock, pylock_content, release))

    # NOTE it would be tempting to just re-launch the entrypoint. But alas we need to re-launch whole fiab.sh

    return UpdateReleaseResponse(release=release)


@router.get("/settings", response_model=ExportedSchemas)
async def get_settings(admin: UserRead | None = Depends(get_admin_user)) -> ExportedSchemas:
    """Returns the settings the backend is currently running with."""
    # NOTE it would be good to add the flag of restart required, or somehow distinguish between live and pending settings, but we dont want to mess with the rsjf business at the moment
    settings = ExposedSettings()
    return settings.to_rjsf().export_all()


# NOTE it would be tempting to move this to domain/utility.py, but since this is *unsafe*, we prefer
# to keep it obfuscated here in the route
def _update_config_sections(
    target: FIABConfig, backend: BackendSettings, external: ExternalServicesSettings, cascade: CascadeSettings
) -> None:
    """Overwrite the backend, external and cascade sections of `target` in place with the given values.

    Mutates `target` in place, is not atomic and not synchronised with concurrent readers of the config, so
    must only be called with a copy of the live config.
    """

    def update(old: FiabBaseModel, new: FiabBaseModel) -> None:
        for key in type(new).model_fields:
            setattr(old, key, getattr(new, key))

    update(target.backend, backend)
    update(target.external, external)
    update(target.cascade, cascade)


@router.patch("/settings", response_class=HTMLResponse, deprecated=True)
async def update_settings(settings: ExposedSettings, admin: UserRead | None = Depends(get_admin_user)) -> HTMLResponse:
    """Persists the settings to config.toml. They apply on the next restart and do not change the running backend."""

    def _persist(settings: ExposedSettings) -> None:
        updated = config.model_copy(deep=True)
        _update_config_sections(updated, settings.backend, settings.external, settings.cascade)
        updated.save_to_file()

    try:
        await _io("admin.save_config", partial(_persist, settings))
    except Exception as e:
        return HTMLResponse(content=str(e), status_code=500)
    # TODO restart the backend automatically
    return HTMLResponse(content="Settings saved, restart the backend to apply them", status_code=200)


@router.get("/users", response_model=list[UserRead])
async def get_users(admin: UserRead | None = Depends(get_admin_user)) -> list[UserRead]:
    """Get all users"""
    return [UserRead.model_validate(u, from_attributes=True) for u in await list_users()]


@router.get("/users/{user_id}", response_model=UserRead)
async def get_user(user_id: UUID4, admin: UserRead | None = Depends(get_admin_user)) -> UserRead:
    """Get a specific user by ID"""
    user = await get_user_by_id(user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    return UserRead.model_validate(user, from_attributes=True)


@router.delete("/users/{user_id}")
async def delete_user(user_id: UUID4, admin: UserRead | None = Depends(get_admin_user)) -> None:
    """Delete a user by ID"""
    await delete_user_by_id(user_id)
    # NOTE is there a way to get number of affected rows from the result? Except for running two selects...
    # if not user:
    #    raise HTTPException(status_code=404, detail="User not found")


@router.put("/users/{user_id}", response_model=UserRead)
async def update_user(user_id: UUID4, user_data: UserUpdate, admin: UserRead | None = Depends(get_admin_user)) -> UserRead:
    """Update a user by ID"""
    update_dict = {k: v for k, v in user_data.model_dump().items() if v is not None}
    # TODO the password is actually stored as 'hash_password' -- invoke some of the auth meths here
    if "password" in update_dict:
        raise HTTPException(status_code=404, detail="Password update not supported")
    user = await update_user_by_id(user_id, update_dict)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    return UserRead.model_validate(user, from_attributes=True)


@router.patch("/users/{user_id}", response_model=UserRead)
async def patch_user(user_id: UUID4, user_data: UserUpdate, admin: UserRead = Depends(get_admin_user)) -> UserRead:
    """Patch a user by ID. Only the fields of `UserUpdate` that are set are applied."""
    update_dict = user_data.model_dump(exclude_unset=True, exclude_none=True)
    if "password" in update_dict:
        raise HTTPException(status_code=404, detail="Password update not supported")
    if update_dict:
        await patch_user_by_id(user_id, update_dict)
    # NOTE little dirty, ideally would be returned within the db session
    user = await get_user_by_id(user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    return UserRead.model_validate(user, from_attributes=True)


class ConfigResponse(FiabBaseModel, frozen=True):
    language_iso639_1: str
    authType: Literal["anonymous", "authenticated"]
    loginEndpoint: str | None  # is None <=> authType is anonymous


config_response = ConfigResponse(
    language_iso639_1="en",
    authType="anonymous" if config.auth.passthrough else "authenticated",
    loginEndpoint="/v1/auth/oidc/authorize" if not config.auth.passthrough else None,
)


@router.get("/uiConfig")
async def get_ui_config() -> ConfigResponse:
    """Config for the frontend to properly configure itself. Contains no internal or sensitive data"""
    return config_response


@router.post("/triggerCleanup")
async def trigger_cleanup_endpoint(admin: UserRead | None = Depends(get_admin_user)) -> None:
    """Wake the periodic database maintenance thread to run now. Returns once the run is
    requested, not when it completes; observe completion in GET /status under
    concurrency.threads.database-garbage-collector. Requires admin access."""
    try:
        trigger_cleanup()
    except CleanupNotRunning as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.post("/triggerLogRotation")
async def trigger_log_rotation_endpoint(admin: UserRead | None = Depends(get_admin_user)) -> None:
    """Wake the log rotation thread to run now. Returns once the run is requested, not when it
    completes; observe completion in GET /status under concurrency.threads.log-rotation.
    Requires admin access."""
    try:
        trigger_log_rotation()
    except LogRotationNotRunning as e:
        raise HTTPException(status_code=409, detail=str(e))
