# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

"""This module tries to collect all functionality related to updating fiab itself.
As such, it is tightly coupled with the fiab.sh launcher -- make sure updates to either
are done in concert, and that the coupling does not leak to other parts of the code.

Depended on by no domain.
Depends on Maintenance domain -- directly calls into it from the `routes/admin.py`."""

import dataclasses
import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Self

import httpx

from forecastbox.domain.admin.exceptions import InvalidRelease, LocalReleaseUnavailable, ReleaseMarkerUnavailable, ReleaseUnavailable
from forecastbox.utility.config import fiab_home
from forecastbox.utility.http_pools import HttpProfile, get_async
from forecastbox.utility.time import current_time, from_timestamp

logger = logging.getLogger(__name__)


class Globals:
    # those are exported by fiab.sh
    ReleaseMarker = os.environ.get("FIAB_RELEASE_MARKER", None)
    FirstRun = os.environ.get("FIAB_FIRSTRUN", "false") == "true"


@dataclasses.dataclass(frozen=True, eq=True, slots=True)
class Release:
    major: int
    minor: int
    patch: int

    @classmethod
    def from_string(cls, release_string: str) -> Self:
        cleaned_string = release_string.lstrip("vd")
        try:
            # NOTE there may be a .devXX suffix etc when doing a local work, but we dont care
            parts = list(map(int, cleaned_string.split(".")[:3]))
            return cls(major=parts[0], minor=parts[1], patch=parts[2])
        except Exception as e:
            logger.exception(f"Invalid release string format: '{release_string}'")
            raise InvalidRelease(f"Invalid release string format: '{release_string}'") from e

    def __str__(self) -> str:
        return f"{self.major}.{self.minor}.{self.patch}"


async def get_most_recent_release(client: httpx.AsyncClient, releases_endpoint_url: str) -> Release:
    try:
        response = await client.get(releases_endpoint_url)
        response.raise_for_status()
        releases = response.json()
    except (httpx.HTTPError, ValueError) as e:
        raise ReleaseUnavailable(f"Failed to retrieve releases: {repr(e)}") from e
    if not releases:
        raise ReleaseUnavailable("No releases found on GitHub.")
    if "tag_name" not in releases[0]:
        logger.error(f"mangled release: {releases[0]}")
        raise ReleaseUnavailable("Recent release is missing tag information")
    latest_release_tag = releases[0]["tag_name"]
    return Release.from_string(latest_release_tag)


def get_lock_timestamp() -> str:
    lock_file_path = fiab_home / "pylock.toml.timestamp"
    if not lock_file_path.is_file():
        return ""
    return lock_file_path.read_text().strip()


def get_local_release() -> tuple[datetime, Release]:
    timestamp_str = get_lock_timestamp()
    if not timestamp_str:
        raise LocalReleaseUnavailable("pylock.toml.timestamp file is empty or does not exist.")

    head, *lines = timestamp_str.splitlines()
    if lines:
        raise LocalReleaseUnavailable("Invalid format in pylock.toml.timestamp: expected exactly one line.")

    parts = head.split(":")
    if len(parts) != 2:
        raise LocalReleaseUnavailable("Invalid format in pylock.toml.timestamp: expected 'datetime:release_string'.")
    dt_str, release_str = parts

    try:
        dt_obj = from_timestamp(int(dt_str))
    except Exception as e:
        raise LocalReleaseUnavailable(f"Failure to parse datetime. {dt_str[:32]}, {repr(e)}")
    release_obj = Release.from_string(release_str)
    return dt_obj, release_obj


async def get_pylock(release: Release) -> str:
    url = f"https://github.com/ecmwf/forecast-in-a-box/releases/download/v{release}/pylock.toml"
    client = get_async(HttpProfile.Default)
    try:
        response = await client.get(url)
        response.raise_for_status()
    except httpx.HTTPError as e:
        raise ReleaseUnavailable(f"Failed to retrieve pylock for release {release}: {repr(e)}") from e
    return response.text


def save_pylock(pylock: str, release: Release) -> None:
    pylock_file_path = fiab_home / "pylock.toml"
    timestamp_file_path = fiab_home / "pylock.toml.timestamp"

    fiab_home.mkdir(parents=True, exist_ok=True)

    pylock_file_path.write_text(pylock)
    pylock_time = current_time("pylock_save")
    timestamp_file_path.write_text(f"{int(pylock_time.timestamp())}:v{release}")


def mark_release(release: Release) -> None:
    if not Globals.ReleaseMarker:
        raise ReleaseMarkerUnavailable("couldnt determine Release Marker path -- fiab.sh launcher incorrectly executed?")
    releaseMarker = Path(Globals.ReleaseMarker)
    # NOTE fiab.sh expects the marker in the release tag format, ie, vX.Y.Z
    releaseMarker.write_text(f"v{release}")


def should_install_default_plugin() -> bool:
    return Globals.FirstRun
