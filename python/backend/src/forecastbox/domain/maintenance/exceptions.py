# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

"""Exceptions of the maintenance domain."""


class LogRotationNotRunning(Exception):
    """Raised when a log rotation is triggered while the log rotation thread is not running."""


class CleanupNotRunning(Exception):
    """Raised when a cleanup is triggered while the maintenance thread is not running."""
