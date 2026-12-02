# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

"""Domain exceptions for the admin domain."""


class InvalidRelease(Exception):
    """Raised when a release string cannot be parsed."""


class ReleaseUnavailable(Exception):
    """Raised when the remote release information cannot be retrieved or is malformed."""


class LocalReleaseUnavailable(Exception):
    """Raised when the local release information is missing or malformed."""


class ReleaseMarkerUnavailable(Exception):
    """Raised when the release marker path is not known, ie, the launcher was not used."""
