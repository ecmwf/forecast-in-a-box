# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

import typing

from forecastbox.schemata.run import RunStatus

RunId = typing.NewType("RunId", str)

# Lives here, not in the Experiment domain, because the Run database entity records the Experiment it belongs to.
ExperimentDefinitionId = typing.NewType("ExperimentDefinitionId", str)

# statuses in which no computation is going on anymore
TERMINAL_STATUSES: frozenset[RunStatus] = frozenset(typing.cast(tuple[RunStatus, ...], ("completed", "failed", "stopped")))
