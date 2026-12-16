# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

import logging
from typing import Literal, cast

from cascade.controller.report import JobId
from cascade.gateway import api
from cascade.gateway.api import (
    JobSpec,
    LocalProcesses,
    ResultDeletionRequest,
    SlurmCluster,
    SshCluster,
    SubmitJobRequest,
    SubmitJobResponse,
)
from cascade.gateway.client import request_response
from cascade.low.core import DatasetId, JobInstance, JobInstanceRich, TaskId
from cascade.low.func import assert_never
from fiab_core.fable import BlockInstanceId, UrlDataFormat
from pydantic import Field

from forecastbox.domain.blueprint.cascade import EnvironmentSpecification
from forecastbox.domain.gateway.service import get_gateway_url
from forecastbox.domain.run.exceptions import RunOutputRetrievalFailed
from forecastbox.utility.config import CascadeInfrastructureType, UnmanagedGateway, config
from forecastbox.utility.pydantic import FiabBaseModel

logger = logging.getLogger(__name__)


def _select_cascade_infra(environment: EnvironmentSpecification) -> CascadeInfrastructureType:
    if environment.cascade_infra is not None:
        return environment.cascade_infra
    return config.cascade.constraints.default_cascade_infra


def _build_infra_spec(
    environment: EnvironmentSpecification, workers_per_host: int, hosts: int
) -> LocalProcesses | SlurmCluster | SshCluster:
    requested_infra = _select_cascade_infra(environment)
    gateway = config.cascade.gateway

    if requested_infra == "localProcess":
        return LocalProcesses(workers_per_host=workers_per_host, hosts=hosts)

    elif requested_infra == "slurm":
        if not isinstance(gateway, UnmanagedGateway):
            if not gateway.startup_params.shared_path:
                raise ValueError(
                    "slurm submissions with managed gateway require setting config value of cascade.gateway.startup_params.shared_path"
                )
        return SlurmCluster(workers_per_host=workers_per_host, hosts=hosts)

    elif requested_infra == "sshCluster":
        if isinstance(gateway, UnmanagedGateway):
            raise ValueError("sshCluster submission currently not supported for unmanaged gateway")
        ssh_cluster_spec = gateway.startup_params.ssh_cluster_spec
        if ssh_cluster_spec is None:
            raise ValueError("sshCluster submissions require setting config value of cascade.gateway.startup_params.ssh_cluster_spec")
        return SshCluster(
            controller_url=ssh_cluster_spec.controller_url,
            worker_urls=ssh_cluster_spec.worker_urls,
            workers_per_host=workers_per_host,
        )

    else:
        assert_never(requested_infra)


class RawCascadeJob(FiabBaseModel):
    job_type: Literal["raw_cascade_job"]
    job_instance: JobInstance


class ExecutionSpecification(FiabBaseModel):
    job: RawCascadeJob  # = Field(discriminator="job_type")
    environment: EnvironmentSpecification
    shared: bool = Field(default=False)


INLINE_OUTPUT_MAX_BYTES = 2048
"""Cached textual outputs of at most this many bytes are stored inline in `RunOutputCharacteristic.value`."""

_STORED_TEXT_MIME_PREFIXES = ("text/plain", "image/svg+xml")
_STORED_BINARY_MIME_PREFIXES = ("image/png",)


def is_storeable(mime_type: str, size_bytes: int | None) -> bool:
    """Whether an output of this mime type and total size may be cached in the database, all or nothing.

    Accepts text/plain, svg and png outputs whose size is at most `config.db.cached_output_max_size_kb`.
    If the size is not known yet (None), only the mime type is checked.
    """
    if not mime_type.startswith(_STORED_TEXT_MIME_PREFIXES + _STORED_BINARY_MIME_PREFIXES):
        return False
    return size_bytes is None or size_bytes <= config.db.cached_output_max_size_kb * 1024


def is_stored_as_text(mime_type: str) -> bool:
    """Whether a cached output of this mime type may be stored inline as text, as opposed to always in the RunLargeOutput table."""
    return mime_type.startswith(_STORED_TEXT_MIME_PREFIXES)


class RunOutputCharacteristic(FiabBaseModel):
    mime_type: str = "application/octet-stream"
    fetchable: bool = False
    url_dataformat: UrlDataFormat | None = None
    skinnywms_issue: str | None = None
    display_name: str | None = None
    dimension_kvs: list[tuple[str, str]] | None = None
    original_block: BlockInstanceId
    value: str | None = Field(
        default=None,
        description=(
            f"If the output is textual, storeable and at most {INLINE_OUTPUT_MAX_BYTES} bytes, it is stored here once computed, decoded"
        ),
    )
    run_large_output_id: str | None = Field(
        default=None,
        description=(
            f"If the output is storeable and either binary or larger than {INLINE_OUTPUT_MAX_BYTES} bytes, it is stored in the "
            "RunLargeOutput table once computed, and this is the id of that row"
        ),
    )

    uncacheable: bool | None = Field(
        default=None,
        description="Set to true once the output has been retrieved and found too large to be cached, so that it is not retrieved again",
    )

    def is_cached(self) -> bool:
        return self.value is not None or self.run_large_output_id is not None


class RunOutputs(FiabBaseModel):
    outputs: dict[TaskId, RunOutputCharacteristic]


def execute_cascade(spec: ExecutionSpecification) -> SubmitJobResponse:
    """Convert spec to JobInstance and submit to cascade api.

    ``spec.job.job_instance.ext_outputs`` must already be set by the caller
    (``compile_builder`` sets it as part of compilation) and all runtime artifacts
    of ``spec.environment`` must already be available locally. Gateway exceptions
    are returned as a ``SubmitJobResponse`` with ``job_id=None``.
    """
    job = spec.job.job_instance

    environment = spec.environment
    hosts = min(config.cascade.constraints.max_hosts, environment.hosts or config.cascade.constraints.default_hosts)
    workers_per_host = min(
        config.cascade.constraints.max_workers_per_host, environment.workers_per_host or config.cascade.constraints.default_workers_per_host
    )

    infra_spec = _build_infra_spec(environment, workers_per_host=workers_per_host, hosts=hosts)

    r = SubmitJobRequest(
        job=JobSpec(
            infra_spec=infra_spec,
            envvars=spec.environment.environment_variables,
            job_instance=JobInstanceRich(jobInstance=job, checkpointSpec=None),
        )
    )
    try:
        submit_job_response: SubmitJobResponse = request_response(r, get_gateway_url())  # type: ignore
    except Exception as e:
        return SubmitJobResponse(job_id=None, error=repr(e))

    return submit_job_response


def delete_cascade_datasets(cascade_job_id: JobId) -> None:
    """Delete all datasets of the given job in the gateway. Errors reported by the gateway are ignored."""
    request = ResultDeletionRequest(datasets={cascade_job_id: []})
    request_response(request, get_gateway_url())


def retrieve_output_bytes(cascade_job_id: JobId, dataset: DatasetId) -> bytes:
    """Blocking gateway retrieval and decode of a dataset. Raises RunOutputRetrievalFailed with a user-facing message on failure."""
    response = request_response(
        api.ResultRetrievalRequest(job_id=cascade_job_id, dataset_id=dataset),
        get_gateway_url(),
    )
    response = cast(api.ResultRetrievalResponse, response)
    if response.error:
        raise RunOutputRetrievalFailed(f"Result retrieval failed: {response.error}")
    try:
        decoded = api.decoded_result(response, job=None)  # ty: ignore[invalid-argument-type]
    except Exception as e:
        raise RunOutputRetrievalFailed(f"Result decoding failed: {e}")
    if not isinstance(decoded, bytes):
        raise RunOutputRetrievalFailed(f"Result decoding failed: expected bytes, got {type(decoded).__name__}")
    return decoded
