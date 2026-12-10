# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

"""
Gateway operations routes — /gateway/*. Corresponds to operational functions in
`domain.gateway`, not a persisted user-managed entity.

All routes are purely operational, no ids -- gateway start, status, kill.
"""

from enum import Enum

from fastapi import APIRouter, HTTPException

from forecastbox.domain.gateway.exceptions import (
    GatewayAlreadyRunning,
    GatewayExited,
    GatewayNotRunning,
    GatewayNotStarted,
    GatewayStopInProgress,
)
from forecastbox.domain.gateway.service import launch_gateway, status_gateway, submit_stop_gateway
from forecastbox.utility.concurrency.manager import SubmissionRejected, TaskName, execution_manager
from forecastbox.utility.config import ROUTE_PREFIX, ConcurrentPools, UnmanagedGateway, config

PREFIX = f"{ROUTE_PREFIX}/gateway"


class GatewayStartResult(str, Enum):
    started = "started"


class GatewayKillResult(str, Enum):
    stopping = "stopping"


router = APIRouter(
    tags=["gateway"],
    responses={404: {"description": "Not found"}},
)


@router.post("/start")
async def start_gateway() -> GatewayStartResult:
    if isinstance(config.cascade.gateway, UnmanagedGateway):
        raise HTTPException(400, "This instance does not manage the gateway")
    try:
        await execution_manager.awaitable_submit(ConcurrentPools.General, TaskName("gateway.start"), launch_gateway)
    except GatewayAlreadyRunning:
        raise HTTPException(400, "Process already running.")
    return GatewayStartResult.started


@router.get("/status")
async def get_status() -> str:
    """Get the status of the Cascade Gateway process."""
    # NOTE this cannot be an enum because the values include dynamic ones ("exited with <code>", "error: <detail>")
    if isinstance(config.cascade.gateway, UnmanagedGateway):
        return "not managed"
    try:
        return await execution_manager.awaitable_submit(ConcurrentPools.General, TaskName("gateway.status"), status_gateway)
    except GatewayNotStarted:
        return "not started"
    except GatewayExited as e:
        return f"exited with {e.exitcode}"


@router.post("/kill")
async def kill_gateway() -> GatewayKillResult:
    """Request the gateway to be stopped. The stop happens in the background and reports its outcome through a notification."""
    if isinstance(config.cascade.gateway, UnmanagedGateway):
        raise HTTPException(400, "This instance does not manage the gateway")
    try:
        submit_stop_gateway()
    except GatewayNotRunning:
        raise HTTPException(400, "Gateway is not running")
    except GatewayStopInProgress:
        raise HTTPException(409, "Gateway stop already in progress")
    except SubmissionRejected as e:
        raise HTTPException(503, f"Gateway stop could not be enqueued: {e}")
    return GatewayKillResult.stopping
