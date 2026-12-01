# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

"""Domain exceptions for the job execution layer.

Raised by domain.run.db and domain.run.service; translated to
HTTP responses at the router boundary.
"""


class RunNotFound(Exception):
    """Raised when a requested Run does not exist (or has been soft-deleted)."""


class RunAccessDenied(Exception):
    """Raised when the actor lacks permission to read or mutate a Run."""


class RunNotStoppable(Exception):
    """Raised when a stop is requested for a Run whose status does not allow it."""


class RunNotDeletable(Exception):
    """Raised when a delete is requested for a Run that has not reached a terminal status."""


class RunConcurrencyIssue(Exception):
    """Raised when a Run keeps being modified concurrently and the operation gave up on it."""


class CompilationDetailNotFound(Exception):
    """Raised when no cached CompilationDetail exists for the given run."""


class CompilationDetailCorrupted(Exception):
    """Raised when the cached CompilationDetail cannot be deserialized correctly."""


class RunLogsArchiveFailed(Exception):
    """Raised when the run logs archive could not be built."""


class RunOutputRetrievalFailed(Exception):
    """Raised when retrieving or decoding a run output from the gateway failed. The message is user-facing."""


class OutputPathNotFound(Exception):
    """Raised when the output path to be archived does not exist."""


class RunNotSubmitted(Exception):
    """Raised when an operation needs a Run that has already been submitted to cascade, but it has not been."""
