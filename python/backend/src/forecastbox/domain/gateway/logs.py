# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

"""Layout of the log root: the single source of truth for names of log files and directories.

NOTE this does not really belong to the gateway domain, but we had no better place to put it to: it is
used by the gateway, run and lens domains and the entrypoint, and the gateway is the lowest of them.

The root contains only top-level log entities, whose names carry the ids needed to find them later:

* backend log file: `backend-<backendId>.logs.txt`
* gateway log file: `gateway-<gatewayLaunchToken>-<backendId>.logs.txt`
* job directory: `job-<jobCreationTime>-<jobId>-<backendId>/`
* lens directory: `lens-<lensInstanceId>-<backendId>/`

Anything else in the root is foreign: never parsed as an entity, and symlinks are never followed.
All log files and directories must be named and parsed here.
"""

import datetime as dt
import os
import pathlib
import re
import tempfile
from dataclasses import dataclass
from enum import StrEnum
from typing import NewType

from forecastbox.utility.time import LOG_TOKEN_TIMESTAMP_PATTERN, current_time, log_token_timestamp, parse_log_token_timestamp

BackendId = NewType("BackendId", str)


class LogDirectoryUnusable(Exception):
    """The log root cannot be created or written to."""


class LogSessionNotInitialized(Exception):
    """The log session was requested before `init_log_session`."""


@dataclass(frozen=True, eq=True, slots=True)
class LogSession:
    root: pathlib.Path
    backend_id: BackendId
    started_at: dt.datetime


class LogEntityKind(StrEnum):
    backend = "backend"
    gateway = "gateway"
    job = "job"
    lens = "lens"


@dataclass(frozen=True, eq=True, slots=True)
class LogEntity:
    path: pathlib.Path
    kind: LogEntityKind
    backend_id: BackendId
    gateway_token: str | None
    """Gateway entities only: the launch time token."""
    job_id: str | None
    """Job entities only."""
    lens_instance_id: str | None
    """Lens entities only."""
    created_at: dt.datetime | None
    """Job entities only: the job creation time."""


_TS = LOG_TOKEN_TIMESTAMP_PATTERN
_BACKEND_RE = re.compile(rf"^backend-(?P<backend>{_TS})\.logs\.txt$")
_GATEWAY_RE = re.compile(rf"^gateway-(?P<gateway>{_TS})-(?P<backend>{_TS})\.logs\.txt$")
_JOB_RE = re.compile(rf"^job-(?P<created>{_TS})-(?P<job>.+)-(?P<backend>{_TS})$")
_LENS_RE = re.compile(rf"^lens-(?P<lens>.+)-(?P<backend>{_TS})$")

_session: LogSession | None = None


def init_log_session(root: pathlib.Path) -> LogSession:
    """Create the root if missing, verify it is writable, and store the process-global session.

    Raises `LogDirectoryUnusable` if the root cannot be used and `RuntimeError` if called twice.
    """
    global _session
    if _session is not None:
        raise RuntimeError("log session is already initialized")
    try:
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=root):
            pass
    except OSError as e:
        raise LogDirectoryUnusable(f"log directory {root} is not usable: {e!r}") from e
    started_at = current_time("dbref")
    # TODO race condition: two backends starting within the same second share the backend id and the log file
    backend_id = BackendId(log_token_timestamp(started_at))
    _session = LogSession(root=root, backend_id=backend_id, started_at=started_at)
    return _session


def get_log_session() -> LogSession:
    """Return the process-global session, raises `LogSessionNotInitialized` if there is none."""
    if _session is None:
        raise LogSessionNotInitialized("log session is not initialized")
    return _session


def backend_log_path(session: LogSession) -> pathlib.Path:
    """Path of the log file of the backend of the session."""
    return session.root / f"backend-{session.backend_id}.logs.txt"


def _escape_braces(value: str) -> str:
    return value.replace("{", "{{").replace("}", "}}")


def gateway_log_path(root: str, launch_token: str, backend_id: BackendId) -> str:
    """Gateway log path prefix as a cascade template, to which cascade appends `.logs.txt`."""
    return f"{_escape_braces(root)}/gateway-{launch_token}-{backend_id}"


def job_logging_template(root: str, backend_id: BackendId) -> str:
    """Cascade job log path template: one directory per job, one file group per host and role."""
    return f"{_escape_braces(root)}/job-{{createdAt}}-{{jobId}}-{backend_id}/{{host}}.{{role}}"


def lens_log_dir(session: LogSession, instance_id: str) -> pathlib.Path:
    """Directory holding the output of the given lens instance."""
    return session.root / f"lens-{instance_id}-{session.backend_id}"


def parse_log_entity(entry: os.DirEntry) -> LogEntity | None:
    """Parse a root entry into a log entity, None if it is foreign or of the wrong type."""
    try:
        is_symlink = entry.is_symlink()
        is_file = entry.is_file(follow_symlinks=False)
        is_dir = entry.is_dir(follow_symlinks=False)
    except OSError:
        return None
    if is_symlink:
        return None
    path = pathlib.Path(entry.path)
    name = entry.name
    if is_file:
        if m := _BACKEND_RE.match(name):
            return LogEntity(path, LogEntityKind.backend, BackendId(m["backend"]), None, None, None, None)
        if m := _GATEWAY_RE.match(name):
            return LogEntity(path, LogEntityKind.gateway, BackendId(m["backend"]), m["gateway"], None, None, None)
    elif is_dir:
        if m := _JOB_RE.match(name):
            return LogEntity(
                path, LogEntityKind.job, BackendId(m["backend"]), None, m["job"], None, parse_log_token_timestamp(m["created"])
            )
        if m := _LENS_RE.match(name):
            return LogEntity(path, LogEntityKind.lens, BackendId(m["backend"]), None, None, m["lens"], None)
    return None


def scan_log_root(root: pathlib.Path) -> list[LogEntity]:
    """List the log entities at the top level of the root, skipping foreign entries."""
    entities: list[LogEntity] = []
    with os.scandir(root) as it:
        for entry in it:
            entity = parse_log_entity(entry)
            if entity is not None:
                entities.append(entity)
    return entities


def entity_files(entity: LogEntity) -> list[pathlib.Path]:
    """The file of a file entity, or the sorted regular files under the directory of a directory entity."""
    if entity.kind in (LogEntityKind.backend, LogEntityKind.gateway):
        return [entity.path]
    result: list[pathlib.Path] = []
    for dirpath, dirnames, filenames in os.walk(entity.path, followlinks=False):
        dirnames.sort()
        for f in sorted(filenames):
            p = pathlib.Path(dirpath) / f
            if p.is_file() and not p.is_symlink():
                result.append(p)
    return result
