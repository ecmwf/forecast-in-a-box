# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

import typing

from forecastbox.domain.plugin.types import PluginCompositeIdStr
from forecastbox.utility.auth import UserId

BlueprintId = typing.NewType("BlueprintId", str)

ActorId = UserId | PluginCompositeIdStr
"""Owner of a blueprint: either a user, or a plugin which provides the blueprint as a template."""
