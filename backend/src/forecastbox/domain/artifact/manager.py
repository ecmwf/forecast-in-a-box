# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

"""API for internal artifact management -- downloading artifact catalogs and individual artifacts.

Shared state (artifact catalog, per-artifact status) is held in ArtifactManager as immutable pyrsistent
values; writes are published under one short lock, reads are lock-free. The per-artifact status is a single map, so
the transition from downloading to available is one assignment.

Catalog refresh, downloads, and model deletion run on `ConcurrentPools.ArtifactIo`, which has exactly one
worker, for two reasons:
- catalog refresh publishes `artifact_status` from a storage listing taken earlier in the same task, so a
  download completing in between would be overwritten unless refresh and downloads are serialized,
- downloads and deletions share one lazily created SSH command handle for `ssh://` data paths, whose lock
  only protects handle creation/reconnection, not the commands executed with it.
"""

import logging
import threading
import urllib.parse
from concurrent.futures import Future
from dataclasses import dataclass, replace
from functools import partial
from typing import Literal

from cascade.low.func import Either
from pyrsistent import pmap
from pyrsistent.typing import PMap

from forecastbox.domain.artifact.base import ArtifactCatalog, CompositeArtifactId, MlModelDetail, MlModelOverview
from forecastbox.domain.artifact.catalog import get_artifacts_catalog
from forecastbox.domain.artifact.events import ArtifactDownloadFinishedEvent
from forecastbox.domain.artifact.exceptions import ArtifactManagerBusy, ArtifactNotFound
from forecastbox.domain.artifact.io import delete_artifact, download_artifact, list_storage
from forecastbox.utility import tunnel
from forecastbox.utility.concurrency.manager import SubmissionRejected, TaskName, execution_manager
from forecastbox.utility.concurrency.synchronization import timed_acquire
from forecastbox.utility.config import ConcurrentPools, config
from forecastbox.utility.dispatcher import Event, EventName, submit_event
from forecastbox.utility.tunnel import CommandHandle

logger = logging.getLogger(__name__)

timeout_acquire_request = 1  # aggressive timeout, we dont want to block async worker for long
timeout_acquire_task = 10  # leisure timeout, this is a background thread and it can wait
timeout_acquire_error = 2  # something failed, report quickly so that can be joined


@dataclass(frozen=True, eq=True, slots=True)
class ArtifactAvailable:
    """Marker status of an artifact present in local storage."""


@dataclass(frozen=True, eq=True, slots=True)
class DownloadOngoing:
    """Status of an artifact being downloaded, or whose last download attempt failed (``failure`` set)."""

    progress: int = 0
    failure: str | None = None


ArtifactStatus = ArtifactAvailable | DownloadOngoing

AVAILABLE = ArtifactAvailable()


class ArtifactManager:
    lock: threading.Lock = threading.Lock()
    ssh_handle_lock: threading.Lock = threading.Lock()
    catalog: ArtifactCatalog = pmap()
    artifact_status: PMap[CompositeArtifactId, ArtifactStatus] = pmap()
    refresh_error: str | None = None
    ssh_handle: CommandHandle | None = None

    @classmethod
    def _get_or_create_ssh_handle(cls, timeout: int) -> CommandHandle:
        """Return an alive CommandHandle for the configured SSH data_path, creating or reconnecting as needed."""
        with timed_acquire(cls.ssh_handle_lock, timeout) as result:
            if not result:
                raise ValueError("failed to acquire SSH handle lock")
            if cls.ssh_handle is not None:
                if tunnel.status_cmd(cls.ssh_handle):
                    return cls.ssh_handle
                # Stale handle -- attempt graceful close before replacing
                try:
                    tunnel.disconnect(cls.ssh_handle)
                except Exception as e:
                    logger.warning(f"Could not disconnect stale SSH handle: {e}")
            parsed = urllib.parse.urlparse(config.backend.data_path)
            cls.ssh_handle = tunnel.connect(parsed.netloc)
            return cls.ssh_handle


def _ssh_handle_if_needed(timeout: int = timeout_acquire_task) -> CommandHandle | None:
    """Return SSH handle if data_path uses ssh:// scheme, else None."""
    parsed = urllib.parse.urlparse(config.backend.data_path)
    if parsed.scheme == "ssh":
        return ArtifactManager._get_or_create_ssh_handle(timeout)
    return None


def refresh_catalog() -> None:
    """Fetch the catalog and list local storage, then publish both atomically under the state lock.
    Records `refresh_error` and re-raises on failure."""
    try:
        logger.info("Starting artifact catalog refresh")
        catalog = get_artifacts_catalog(config.external.artifact_stores)
        handle = _ssh_handle_if_needed()
        local_artifacts = list_storage(catalog, config.backend.data_path, handle)

        with timed_acquire(ArtifactManager.lock, timeout_acquire_task) as result:
            if not result:
                raise ValueError("failed to acquire the shared lock")
            ArtifactManager.catalog = catalog
            if ArtifactManager.artifact_status:
                logger.error(f"artifact status not empty at catalog refresh, discarding: {len(ArtifactManager.artifact_status)} entries")
            ArtifactManager.artifact_status = pmap({artifact_id: AVAILABLE for artifact_id in local_artifacts})
            ArtifactManager.refresh_error = None
        logger.info(f"Artifact catalog refreshed: {len(catalog)} total, {len(local_artifacts)} local")
    except Exception as e:
        logger.exception(f"catalog refresh failed with {repr(e)}")
        with timed_acquire(ArtifactManager.lock, timeout_acquire_error) as _:
            ArtifactManager.refresh_error = repr(e)
        raise


def submit_refresh_catalog() -> Future[None]:
    """Submit the catalog refresh to the artifact-io pool. The returned Future resolves when the refresh completes.
    Raises SubmissionRejected if the task cannot be enqueued."""
    return execution_manager.submit_unmonitored(
        ConcurrentPools.ArtifactIo,
        TaskName("artifact.catalog.refresh"),
        refresh_catalog,
    )


def _download_and_publish(composite_id: CompositeArtifactId) -> None:
    """Download a single artifact and publish it as locally available."""
    logger.info(f"Starting download for artifact {composite_id}")
    # Read checkpoint without lock - safe with pyrsistent
    checkpoint = ArtifactManager.catalog.get(composite_id, None)
    if checkpoint is None:
        raise ArtifactNotFound(f"Artifact not found in catalog: {composite_id}")

    def progress_callback(progress: int) -> None:
        report_artifact_download_progress(composite_id, progress=progress)

    handle = _ssh_handle_if_needed()
    download_artifact(composite_id, checkpoint, config.backend.data_path, handle=handle, progress_callback=progress_callback)

    with timed_acquire(ArtifactManager.lock, timeout_acquire_task) as result:
        if not result:
            logger.error("failed to acquire lock to update artifact_status")
        else:
            if not isinstance(ArtifactManager.artifact_status.get(composite_id), DownloadOngoing):
                logger.warning(f"expected {composite_id} to be in ongoing downloads")
            ArtifactManager.artifact_status = ArtifactManager.artifact_status.set(composite_id, AVAILABLE)
    logger.info(f"Successfully downloaded artifact {composite_id}")


def _notify_download_finished(composite_id: CompositeArtifactId, is_success: bool) -> None:
    try:
        submit_event(
            Event(
                name=EventName("artifact.downloaded"),
                payload=ArtifactDownloadFinishedEvent(composite_id=composite_id, is_success=is_success),
            )
        )
    except Exception as e:
        logger.exception(f"failed to submit download-completed notification for {composite_id}: {repr(e)}")


def _download_artifact_task(composite_id: CompositeArtifactId) -> None:
    """Download a single artifact, recording the outcome in the domain state and notifying.
    Re-raises download failures after recording them."""
    try:
        _download_and_publish(composite_id)
    except Exception as e:
        logger.exception(f"artifact download failed for {composite_id}: {repr(e)}")
        report_artifact_download_progress(composite_id, failure=repr(e))
        _notify_download_finished(composite_id, is_success=False)
        raise
    _notify_download_finished(composite_id, is_success=True)


@dataclass(frozen=True, eq=True, slots=True)
class ArtifactDownloadStatus:
    state: Literal["available", "downloading", "failed", "absent"]
    progress: int | None = None
    error: str | None = None


def get_download_status(composite_id: CompositeArtifactId) -> ArtifactDownloadStatus:
    """Return the local availability and download state of an artifact."""
    # NOTE lock-free: the status is one immutable map entry
    entry = ArtifactManager.artifact_status.get(composite_id)
    if isinstance(entry, ArtifactAvailable):
        return ArtifactDownloadStatus("available")
    if isinstance(entry, DownloadOngoing):
        if entry.failure is not None:
            return ArtifactDownloadStatus("failed", error=entry.failure)
        return ArtifactDownloadStatus("downloading", progress=entry.progress)
    return ArtifactDownloadStatus("absent")


def submit_artifact_download(composite_id: CompositeArtifactId, retry: bool = False) -> Either[int, str]:  # ty: ignore[invalid-type-arguments]
    """Submit artifact download task. Returns progress (0-100) on success or ongoing download, error message on failure."""
    with timed_acquire(ArtifactManager.lock, timeout_acquire_request) as result:
        if not result:
            return Either.error("Corresponding internal component is busy")
        if composite_id not in ArtifactManager.catalog:
            return Either.error(f"ArtifactId not found: {composite_id}")
        current = ArtifactManager.artifact_status.get(composite_id)
        if isinstance(current, ArtifactAvailable):
            return Either.ok(100)
        if isinstance(current, DownloadOngoing):
            if current.failure is None:
                return Either.ok(current.progress)
            elif not retry:
                return Either.error(current.failure)
            logger.debug(f"Retrying artifact download for {composite_id}")
        ArtifactManager.artifact_status = ArtifactManager.artifact_status.set(composite_id, DownloadOngoing())

    try:
        execution_manager.submit_monitored(
            ConcurrentPools.ArtifactIo,
            TaskName("artifact.download"),
            partial(_download_artifact_task, composite_id),
        )
    except SubmissionRejected:
        # roll back the reservation so the artifact is not stuck "in progress"
        with timed_acquire(ArtifactManager.lock, timeout_acquire_task) as result:
            if not result:
                logger.error(f"failed to acquire lock to roll back the download reservation of {composite_id}")
            elif isinstance(ArtifactManager.artifact_status.get(composite_id), DownloadOngoing):
                ArtifactManager.artifact_status = ArtifactManager.artifact_status.remove(composite_id)
        raise
    return Either.ok(0)


def report_artifact_download_progress(composite_id: CompositeArtifactId, progress: int | None = None, failure: str | None = None) -> None:
    """Report progress or failure for an ongoing artifact download."""
    # NOTE we block shortly even though we are in a background thread because we dont
    # want to get a timeout on ongoing download
    with timed_acquire(ArtifactManager.lock, timeout_acquire_request) as result:
        if not result:
            logger.warning(f"Failed to acquire lock to report progress for {composite_id}")
            return

        current = ArtifactManager.artifact_status.get(composite_id)
        if isinstance(current, DownloadOngoing):
            if failure is not None:
                ArtifactManager.artifact_status = ArtifactManager.artifact_status.set(composite_id, replace(current, failure=failure))
            elif progress is not None:
                ArtifactManager.artifact_status = ArtifactManager.artifact_status.set(composite_id, replace(current, progress=progress))
        else:
            logger.warning(f"Attempted to report {progress=}, {failure=}, but {composite_id=} not found")


def _capture_catalog_and_status() -> tuple[ArtifactCatalog, PMap[CompositeArtifactId, ArtifactStatus]]:
    """Capture a consistent snapshot of the catalog and the artifact status, which refresh_catalog
    publishes together under the lock. Raises ArtifactManagerBusy if fails to acquire."""
    with timed_acquire(ArtifactManager.lock, timeout_acquire_request) as result:
        if not result:
            raise ArtifactManagerBusy("artifact manager lock could not be acquired")
        return ArtifactManager.catalog, ArtifactManager.artifact_status


def list_models() -> list[MlModelOverview]:
    """List all available models with overview information. Raises ArtifactManagerBusy if fails to acquire"""
    catalog, artifact_status = _capture_catalog_and_status()

    overviews = []
    for composite_id, artifact in catalog.items():
        if artifact.artifact_type != "AnemoiCheckpoint":
            continue
        common = artifact.common
        overview = MlModelOverview(
            composite_id=composite_id,
            display_name=common.display_name,
            display_author=common.display_author,
            disk_size_bytes=common.disk_size_bytes,
            supported_platforms=common.supported_platforms,
            tags=common.tags,
            is_available=isinstance(artifact_status.get(composite_id), ArtifactAvailable),
            is_locally_compatible=artifact.is_locally_compatible,
            local_compatibility_detail=artifact.local_compatibility_detail,
        )
        overviews.append(overview)

    return overviews


def get_model_details(composite_id: CompositeArtifactId) -> MlModelDetail:
    """Get detailed information for a specific model. Raises ArtifactNotFound if not present, ArtifactManagerBusy if fails to acquire"""
    catalog, artifact_status = _capture_catalog_and_status()

    artifact = catalog.get(composite_id)
    if artifact is None:
        raise ArtifactNotFound(f"Model {composite_id} not found")
    if artifact.artifact_type != "AnemoiCheckpoint":
        raise ArtifactNotFound(f"Artifact {composite_id} is not an AnemoiCheckpoint")
    checkpoint = artifact.specific
    common = artifact.common

    return MlModelDetail(
        composite_id=composite_id,
        display_name=common.display_name,
        display_author=common.display_author,
        display_description=common.display_description,
        url=common.url,
        disk_size_bytes=common.disk_size_bytes,
        pip_package_constraints=checkpoint.pip_package_constraints,
        supported_platforms=common.supported_platforms,
        tags=common.tags,
        input_qube=checkpoint.input_qube,
        output_qube=checkpoint.output_qube,
        input_characteristics=checkpoint.input_characteristics,
        is_available=isinstance(artifact_status.get(composite_id), ArtifactAvailable),
        is_locally_compatible=artifact.is_locally_compatible,
        local_compatibility_detail=artifact.local_compatibility_detail,
    )


def delete_model(composite_id: CompositeArtifactId) -> Either[str, str]:  # ty: ignore[invalid-type-arguments]
    """Delete a locally available model. Returns confirmation message on success, error message on failure.
    Raises ArtifactManagerBusy if lock cannot be acquired, ArtifactNotFound if model not in catalog."""
    # Lock-free reads of pyrsistent structures are safe
    if composite_id not in ArtifactManager.catalog:
        raise ArtifactNotFound(f"Model {composite_id} not found")

    with timed_acquire(ArtifactManager.lock, timeout_acquire_request) as result:
        if not result:
            raise ArtifactManagerBusy("artifact manager lock could not be acquired")
        current = ArtifactManager.artifact_status.get(composite_id)
        if isinstance(current, DownloadOngoing):
            return Either.error(f"Model {composite_id} has an ongoing download")
        if not isinstance(current, ArtifactAvailable):
            return Either.error(f"Model {composite_id} is not locally available")
        ArtifactManager.artifact_status = ArtifactManager.artifact_status.remove(composite_id)

    # TODO race condition possibility 1/ pop in one thread 2/ another request triggers a download
    # 3/ unlink happens while download is ongoing -> fix by making the delete two-step. Narrowed
    # since delete and download both run on the single ArtifactIo worker, so the download only starts
    # after the unlink finished -- but its reservation can still be made in between.
    # TODO a delete queued behind a long download holds the HTTP request; consider fire-and-forget
    # with a notification event.
    handle = _ssh_handle_if_needed()
    try:
        delete_artifact(composite_id, config.backend.data_path, handle=handle)
    except Exception as e:
        logger.exception(f"Failed to delete artifact {composite_id}: {repr(e)}")
        return Either.error(f"Failed to delete: {repr(e)}")

    logger.info(f"Successfully deleted model {composite_id}")
    return Either.ok(f"Model {composite_id} deleted")
