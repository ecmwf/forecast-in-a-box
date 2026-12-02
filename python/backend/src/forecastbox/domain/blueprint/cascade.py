# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

"""Cascade execution data models: environment specification."""

from typing import Literal

from fiab_core.artifacts import CompositeArtifactId
from pydantic import Field, PositiveInt

from forecastbox.utility.pydantic import FiabBaseModel


class EnvironmentSpecification(FiabBaseModel):
    # NOTE warning -- this class is used by the web api. Be careful about changes here
    cascade_infra: Literal["localProcess", "slurm", "sshCluster"] | None = Field(
        default=None,
        description="Cascade infrastructure to use; when None, the configured default (cascade.constraints.default_cascade_infra) applies",
    )
    hosts: PositiveInt | None = Field(default=None)
    workers_per_host: PositiveInt | None = Field(default=None)
    environment_variables: dict[str, str] = Field(default_factory=dict)
    runtime_artifacts: list[CompositeArtifactId] = Field(default_factory=list)
