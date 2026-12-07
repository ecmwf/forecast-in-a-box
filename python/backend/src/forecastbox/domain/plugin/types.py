# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

"""Plugin domain types."""

import typing

from fiab_core.fable import PluginCompositeId

PluginCompositeIdStr = typing.NewType("PluginCompositeIdStr", str)
"""Stringified PluginCompositeId, for use at the database and route boundaries only."""


def plugin_id_to_str(plugin_id: PluginCompositeId) -> PluginCompositeIdStr:
    return PluginCompositeIdStr(PluginCompositeId.to_str(plugin_id))


def plugin_id_from_str(plugin_id: PluginCompositeIdStr | str) -> PluginCompositeId:
    return PluginCompositeId.from_str(plugin_id)
