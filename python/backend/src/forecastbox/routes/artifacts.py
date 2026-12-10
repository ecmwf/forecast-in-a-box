# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

"""
Artifacts routes — /artifacts/*. Corresponds to the `domain.artifact` domain.

Contains CRUD routes for artifacts (models): list, get, download (which is effectively a create), delete.
"""

from enum import Enum
from functools import partial

from fastapi import APIRouter, Depends, HTTPException

from forecastbox.domain.artifact.base import CompositeArtifactId, MlModelDetail, MlModelOverview
from forecastbox.domain.artifact.exceptions import ArtifactManagerBusy, ArtifactNotFound
from forecastbox.domain.artifact.manager import delete_model, get_model_details, list_models, submit_artifact_download
from forecastbox.domain.auth.users import UserRead, get_admin_user
from forecastbox.utility.concurrency.manager import TaskName, execution_manager
from forecastbox.utility.config import ROUTE_PREFIX, ConcurrentPools
from forecastbox.utility.pydantic import FiabBaseModel

PREFIX = f"{ROUTE_PREFIX}/artifacts"


class DownloadStatus(str, Enum):
    available = "available"
    submitted = "download submitted"
    in_progress = "download in progress"


class DownloadModelResponse(FiabBaseModel):
    status: DownloadStatus
    progress: int
    composite_id: str


class DeleteStatus(str, Enum):
    deleted = "deleted"


class DeleteModelResponse(FiabBaseModel):
    status: DeleteStatus
    composite_id: str


router = APIRouter(
    tags=["artifacts"],
    responses={404: {"description": "Not found"}},
)


@router.get("/list_models")
async def list_models_endpoint() -> list[MlModelOverview]:
    """List all available ML models with overview information."""
    try:
        return list_models()
    except ArtifactManagerBusy:
        raise HTTPException(status_code=503, detail=f"Corresponding internal component is busy")


@router.post("/model_details")
async def get_model_details_endpoint(composite_id: CompositeArtifactId) -> MlModelDetail:
    """Get detailed information for a specific ML model."""
    try:
        detail = get_model_details(composite_id)
    except ArtifactManagerBusy:
        raise HTTPException(status_code=503, detail=f"Corresponding internal component is busy")
    except ArtifactNotFound:
        raise HTTPException(status_code=404, detail=f"Model {composite_id} not found")
    return detail


@router.post("/download_model")
async def download_model_endpoint(
    composite_id: CompositeArtifactId,
    retry: bool = False,
    admin: UserRead | None = Depends(get_admin_user),
) -> DownloadModelResponse:
    """Submit a download request for a specific ML model or get status of ongoing download."""
    result = submit_artifact_download(composite_id, retry=retry)
    if result.t is not None:
        if result.t == 100:
            return DownloadModelResponse(status=DownloadStatus.available, progress=100, composite_id=str(composite_id))
        elif result.t == 0:
            return DownloadModelResponse(status=DownloadStatus.submitted, progress=0, composite_id=str(composite_id))
        else:
            return DownloadModelResponse(status=DownloadStatus.in_progress, progress=result.t, composite_id=str(composite_id))
    else:
        raise HTTPException(status_code=400, detail=result.e)


@router.post("/delete_model")
async def delete_model_endpoint(composite_id: CompositeArtifactId, admin: UserRead | None = Depends(get_admin_user)) -> DeleteModelResponse:
    """Delete a locally available ML model."""
    try:
        result = await execution_manager.awaitable_submit(
            # NOTE ArtifactIo, since the delete may use the shared ssh handle, see domain.artifact.manager
            ConcurrentPools.ArtifactIo,
            TaskName("artifact.delete"),
            partial(delete_model, composite_id),
        )
    except ArtifactManagerBusy:
        raise HTTPException(status_code=503, detail="Corresponding internal component is busy")
    except ArtifactNotFound:
        raise HTTPException(status_code=404, detail=f"Model {composite_id} not found")
    if result.t is not None:
        return DeleteModelResponse(status=DeleteStatus.deleted, composite_id=str(composite_id))
    else:
        raise HTTPException(status_code=400, detail=result.e)
