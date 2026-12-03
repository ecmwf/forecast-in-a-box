# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

"""Domain exceptions for the plugin layer.

Raised by domain.plugin.db and domain.plugin.service; translated to
HTTP responses at the router boundary.
"""


class PluginNotFound(Exception):
    """Raised when a requested plugin is not found in the DB and cannot be eg updated"""


class PluginManagerBusy(Exception):
    """Raised when the PluginManager lock cannot be acquired within the allowed timeout.

    The caller should translate this to an HTTP 503 (Service Unavailable / Retry Later)
    response so the client can retry the request after a short back-off.
    """


class PluginStoreNotFound(Exception):
    """Raised when a plugin store or a plugin within a store is not known, or the stores are not initialized."""


class PluginEnvironmentAlreadyBroken(Exception):
    """Raised by domain.plugin.compatibility.check_environment_baseline when `uv pip check`
    fails in the existing active environment -- signals that no pip activity should be
    carried further, and that user should be notified.
    """


class PluginTemplatesUnavailable(Exception):
    """Raised by domain.plugin.service when template data is requested for a plugin that is not
    published or has no plugin_state row."""


class PluginTemplateIngestFailed(Exception):
    """Raised after the failure has already been reported to clients."""


class PluginTemplateHooksNotRegistered(Exception):
    """Raised by domain.plugin.template_hooks when template ingestion/removal is requested before
    the entrypoint registered the template hooks."""


class PluginNotLoaded(Exception):
    """Raised by domain.plugin.templates when template data is requested for a plugin that is not loaded
    or has no stored state."""


class TemplateNotFound(Exception):
    """Raised by domain.plugin.templates when a loaded plugin has no template with the requested display name."""


class TemplateExcluded(Exception):
    """Raised by domain.plugin.templates when the requested template is excluded by admin settings."""
