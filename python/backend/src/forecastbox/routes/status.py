# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

"""Root status route — contains /status of the backend, not related to any domain entities"""

import logging

import httpx
from cascade.gateway import api, client
from fastapi import APIRouter, Request

from forecastbox.domain.experiment.scheduling.runtime import status_scheduler
from forecastbox.domain.gateway.service import get_gateway_url
from forecastbox.domain.plugin.status import status_brief
from forecastbox.utility.concurrency.manager import ExecutionStatus, SubmissionRejected, TaskName, execution_manager
from forecastbox.utility.config import ROUTE_PREFIX, ConcurrentPools, config
from forecastbox.utility.http_pools import HttpProfile, get_async
from forecastbox.utility.pydantic import FiabBaseModel

PREFIX = f"{ROUTE_PREFIX}/status"

logger = logging.getLogger(__name__)

router = APIRouter(tags=["status"])


class StatusResponse(FiabBaseModel, frozen=True):
    api: str
    cascade: str
    ecmwf: str
    # TODO remove, superseded by concurrency.threads.scheduler. Must be done in sync with the frontend
    # (frontend/src/types/status.types.ts, frontend/src/components/common/StatusDetailsPopover.tsx)
    # and python/backend/tests/integration/test_schedule.py; when scheduling is disabled the thread entry is
    # absent, which clients must treat as "off".
    scheduler: str
    version: str
    plugins: str
    concurrency: ExecutionStatus


def _probe_cascade() -> str:
    try:
        client.request_response(api.JobProgressRequest(job_ids=[]), get_gateway_url(), timeout_ms=1000)
        return "up"
    except Exception as e:
        logger.warning(f"Error connecting to Cascade: {repr(e)}")
        return "down"


@router.get("")
async def get_status(request: Request) -> StatusResponse:
    """Overall system status endpoint."""

    status: dict[str, str] = {"api": "up", "cascade": "up", "ecmwf": "up", "scheduler": "up", "version": request.app.version}

    try:
        status["cascade"] = await execution_manager.awaitable_submit(
            ConcurrentPools.General, TaskName("status.probe.cascade"), _probe_cascade
        )
    except SubmissionRejected as e:
        logger.warning(f"Cascade probe rejected: {repr(e)}")
        status["cascade"] = "down"

    try:
        status["scheduler"] = status_scheduler()
    except Exception as e:
        logger.warning(f"Error discerning scheduler status: {repr(e)}")
        status["scheduler"] = "down"

    try:
        status["plugins"] = status_brief()
    except Exception as e:
        logger.warning(f"Error discerning plugins status: {repr(e)}")
        status["plugins"] = f"failure getting status"

    try:
        response = await get_async(HttpProfile.Default).get(f"{config.external.model_repository}/MANIFEST", timeout=5)
        if response.status_code == 200:
            status["ecmwf"] = "up"
        else:
            status["ecmwf"] = "down"
    except httpx.HTTPError:
        status["ecmwf"] = "down"

    return StatusResponse(**status, concurrency=execution_manager.status())
