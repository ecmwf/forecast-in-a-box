# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

"""Domain exceptions for the lens layer.

Translated to HTTP exceptions in the routes layer.
"""


class NoLensFound(Exception):
    """Raised when retrieving details of a LensId for which no Lens exists."""


class LensPathNotFound(Exception):
    """Raised when starting a Lens on a local path which does not exist."""


class UnproxyableLens(Exception):
    """Raised when trying to proxy a Lens which is unproxyable, eg, has more than one port."""


class LensStarting(Exception):
    """Raised when trying to proxy a Lens which is still starting (process alive, port not yet bound).

    The caller should retry later -- this is a transient condition.
    """


class LensFailure(Exception):
    """Raised when trying to proxy a Lens which has exited (terminated or failed), and thus cannot serve requests."""


class LensManagerBusy(Exception):
    """Raised when the lens manager lock cannot be acquired within the timeout."""


class LensStartFailed(Exception):
    """Raised when a Lens instance could not be started or was removed during its startup."""


class LensUnreachable(Exception):
    """Raised when the upstream Lens instance refuses or fails the connection."""


class LensTimeout(Exception):
    """Raised when the upstream Lens instance does not answer in time."""
