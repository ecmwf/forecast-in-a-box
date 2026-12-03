# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

"""Plugin-domain operations backing the plugin routes: settings resolution, compatible version
lookup, and template example values with glyph remapping applied.
Asynchronous; call from the event loop.
"""

from dataclasses import dataclass
from functools import partial
from typing import cast

from fiab_core.fable import BlockInstanceId, BlueprintTemplateExampleInput, ConfigurationOptionId, PluginCompositeId
from packaging.version import Version

from forecastbox.domain.glyphs.resolution import remap_glyph_names
from forecastbox.domain.plugin.compatibility import get_compatible_versions
from forecastbox.domain.plugin.db import PluginStateRecord, get_plugin_state
from forecastbox.domain.plugin.exceptions import PluginNotLoaded, TemplateExcluded, TemplateNotFound
from forecastbox.domain.plugin.settings import PluginSettings
from forecastbox.domain.plugin.state import PluginManager
from forecastbox.domain.plugin.store import get_plugins_detail
from forecastbox.utility.concurrency.manager import execution_manager
from forecastbox.utility.http_pools import HttpProfile, get_async
from forecastbox.utility.packages import get_package_versions_async


@dataclass(frozen=True, eq=True, slots=True)
class TemplateExamples:
    """Example values of one blueprint template, with the stored glyph remapping applied."""

    example_values: dict[BlockInstanceId, dict[ConfigurationOptionId, BlueprintTemplateExampleInput]]
    example_glyphs: dict[str, BlueprintTemplateExampleInput]


async def resolve_plugin_settings(plugin_id: PluginCompositeId) -> PluginSettings | None:
    """Return the settings of a plugin known to the store or the database, or None if unknown."""
    store_detail = get_plugins_detail()
    if plugin_id in store_detail:
        store_entry, _ = store_detail[plugin_id]
        return PluginSettings(pip_source=store_entry.pip_source, module_name=store_entry.module_name)
    plugin_id_str = PluginCompositeId.to_str(plugin_id)
    db_state = await execution_manager.await_jobs_db("plugin.state.get", partial(get_plugin_state, plugin_id_str))
    if db_state is not None:
        return db_state.to_settings()
    return None


async def list_compatible_versions(pip_source: str) -> list[str]:
    """Return the versions available in the package index which are compatible with the installed
    fiab-core, sorted newest first."""
    client = get_async(HttpProfile.Default)
    available = await get_package_versions_async(pip_source, client)
    compatible = get_compatible_versions(pip_source, iter(available))
    return sorted(compatible, key=lambda v: Version(v), reverse=True)


async def get_template_examples(plugin_id: PluginCompositeId, display_name: str) -> TemplateExamples:
    """Return example values and example glyphs of a template of a loaded plugin, with the stored glyph
    remapping applied to both keys and values.

    Raises PluginNotLoaded, TemplateNotFound, or TemplateExcluded.
    """
    plugin_id_str = PluginCompositeId.to_str(plugin_id)
    plugin = PluginManager.plugins.get(plugin_id)
    if plugin is None:
        raise PluginNotLoaded(f"Plugin {plugin_id_str!r} not loaded")

    template = next((t for t in plugin.blueprint_templates if t.display_name == display_name), None)
    if template is None:
        raise TemplateNotFound(f"Template {display_name!r} not found in plugin {plugin_id_str!r}")

    plugin_state = cast(
        PluginStateRecord | None,
        await execution_manager.await_jobs_db("plugin.state.get", partial(get_plugin_state, plugin_id_str)),
    )
    if plugin_state is None:
        raise PluginNotLoaded(f"Plugin {plugin_id_str!r} not installed")
    if display_name in set(plugin_state.excluded_templates):
        raise TemplateExcluded(f"Template {display_name!r} is excluded")

    glyph_remapping = dict(plugin_state.glyph_remapping)
    example_values: dict[BlockInstanceId, dict[ConfigurationOptionId, BlueprintTemplateExampleInput]] = {
        BlockInstanceId(block_id): {
            ConfigurationOptionId(opt_id): inp.model_copy(update={"example_value": remap_glyph_names(inp.example_value, glyph_remapping)})
            for opt_id, inp in opts.items()
        }
        for block_id, opts in template.example_values.items()
    }
    example_glyphs: dict[str, BlueprintTemplateExampleInput] = {
        glyph_remapping.get(key, key): inp.model_copy(update={"example_value": remap_glyph_names(inp.example_value, glyph_remapping)})
        for key, inp in template.example_glyphs.items()
    }
    return TemplateExamples(example_values=example_values, example_glyphs=example_glyphs)
