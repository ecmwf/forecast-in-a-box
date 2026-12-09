# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

"""Gateway id type and helpers.

A gateway id has the format `<host>:<qualifier>`, where the qualifier is the UTC launch time
(`YYYYmmddTHHMMSSZ`) for self-managed gateways and `unmanaged` for unmanaged ones.
"""

import re
import urllib.parse
from datetime import datetime
from typing import NewType

from forecastbox.utility.time import LOG_TOKEN_TIMESTAMP_PATTERN, log_token_timestamp

GatewayId = NewType("GatewayId", str)

LOCAL_HOST = "localhost"
UNMANAGED_QUALIFIER = "unmanaged"


def local_gateway_id(launched_at: datetime) -> GatewayId:
    return GatewayId(f"{LOCAL_HOST}:{log_token_timestamp(launched_at)}")


def remote_gateway_id(host: str, launched_at: datetime) -> GatewayId:
    return GatewayId(f"{host}:{log_token_timestamp(launched_at)}")


def unmanaged_gateway_id(cascade_url: str) -> GatewayId:
    host = urllib.parse.urlparse(cascade_url).hostname
    if host is None:
        raise ValueError(f"Invalid cascade_url for unmanaged gateway: {cascade_url!r}")
    return GatewayId(f"{host}:{UNMANAGED_QUALIFIER}")


def split_gateway_id(gateway_id: GatewayId) -> tuple[str, str]:
    """Return `(host, qualifier)`, splitting at the last colon."""
    host, _, qualifier = gateway_id.rpartition(":")
    return host, qualifier


def gateway_launch_token(gateway_id: GatewayId) -> str | None:
    """Return the qualifier if it is a launch time token, else None."""
    _, qualifier = split_gateway_id(gateway_id)
    return qualifier if re.fullmatch(LOG_TOKEN_TIMESTAMP_PATTERN, qualifier) else None


def is_local_gateway_id(gateway_id: GatewayId) -> bool:
    host, _ = split_gateway_id(gateway_id)
    return host == LOCAL_HOST and gateway_launch_token(gateway_id) is not None
