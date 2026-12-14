# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

"""Run logs archive creation.

Also hosts archive creation for run output directories.

Queries the gateway for the job state and packages it, the run record and the
matching log files into an in-memory ZIP archive. The log files are selected from the
log root (see `domain.gateway.logs`) by the job id and gateway id of the run, regardless of
which backend launch executed it. Blocking work is executed on named execution-manager pools.
"""

import io
import logging
import os
import pathlib
import zipfile
from dataclasses import asdict
from functools import partial

import orjson
from cascade.controller.report import JobId
from cascade.gateway import api, client

from forecastbox.domain.gateway.logs import LogEntity, LogEntityKind, LogSession, entity_files, get_log_session, scan_log_root
from forecastbox.domain.gateway.service import get_gateway_url
from forecastbox.domain.gateway.types import GatewayId, gateway_launch_token, is_local_gateway_id
from forecastbox.domain.run.db import RunRecord
from forecastbox.domain.run.exceptions import OutputPathNotFound, RunLogsArchiveFailed, RunNotSubmitted
from forecastbox.utility.concurrency.manager import TaskName, execution_manager
from forecastbox.utility.config import ConcurrentPools
from forecastbox.utility.structural import frozendc

logger = logging.getLogger(__name__)


def fetch_gateway_job_state(cascade_job_id: JobId) -> dict:
    """Blocking gateway query; never raises, errors are embedded in the returned dict."""
    try:
        request = api.JobProgressRequest(job_ids=[cascade_job_id])
        return client.request_response(request, get_gateway_url()).model_dump()
    except TimeoutError:
        return {"progresses": {}, "datasets": {}, "error": "TimeoutError"}
    except Exception as e:
        return {"progresses": {}, "datasets": {}, "error": repr(e)}


@frozendc
class LogSelection:
    files: tuple[tuple[pathlib.Path, str], ...]
    """Pairs of source path and archive name."""
    manifest: dict
    notes: tuple[str, ...]


def _dotted(base: pathlib.Path, file: pathlib.Path) -> str:
    return str(file.relative_to(base)).replace(os.sep, ".")


def select_log_files(
    entities: list[LogEntity],
    cascade_job_id: JobId,
    cascade_gateway_id: GatewayId | None,
    session: LogSession,
) -> LogSelection:
    """Select the log files relevant to the run: its job directory, its gateway log, and the backend logs and lens directories
    of the current backend and of the backend which submitted the run."""
    files: list[tuple[pathlib.Path, str]] = []
    notes: list[str] = []

    job_dirs = [e for e in entities if e.kind == LogEntityKind.job and e.job_id == cascade_job_id]
    if len(job_dirs) > 1:
        notes.append("multiple job directories for the job id")
    if not job_dirs:
        notes.append("job directory not found (never spawned, stdout logging, remote gateway, or rotated)")
    for d in job_dirs:
        for f in entity_files(d):
            files.append((f, f"job_{cascade_job_id}.{_dotted(d.path, f)}"))

    token = None
    if cascade_gateway_id and is_local_gateway_id(cascade_gateway_id):
        token = gateway_launch_token(cascade_gateway_id)
    if token is None:
        notes.append(f"gateway {cascade_gateway_id} is not a local gateway, its logs are not available")
    gateways = [e for e in entities if e.kind == LogEntityKind.gateway and e.gateway_token == token] if token else []
    if token and not gateways:
        notes.append("gateway log not found (stdout logging or rotated)")
    for g in gateways:
        files.append((g.path, g.path.name))

    if job_dirs:
        submission_backend = job_dirs[0].backend_id
    elif gateways:
        submission_backend = gateways[0].backend_id
    else:
        submission_backend = None
        notes.append("submission backend unknown")
    backend_ids = {session.backend_id} | ({submission_backend} if submission_backend is not None else set())

    for backend_id in sorted(backend_ids):
        backend_logs = [e for e in entities if e.kind == LogEntityKind.backend and e.backend_id == backend_id]
        if not backend_logs:
            notes.append(f"backend log of {backend_id} not found")
        for b in backend_logs:
            files.append((b.path, b.path.name))
    for d in sorted((e for e in entities if e.kind == LogEntityKind.lens and e.backend_id in backend_ids), key=lambda e: e.path.name):
        for f in entity_files(d):
            files.append((f, f"{d.path.name}.{_dotted(d.path, f)}"))

    manifest = {
        "cascade_gateway_id": cascade_gateway_id,
        "backend_ids": sorted(backend_ids),
        "current_backend_id": session.backend_id,
        "submission_backend_id": submission_backend,
        "job_directories": [d.path.name for d in job_dirs],
        "notes": notes,
    }
    return LogSelection(files=tuple(files), manifest=manifest, notes=tuple(notes))


def build_logs_archive(cascade_job_id: JobId, cascade_gateway_id: GatewayId | None, db_entity_ser: bytes, gw_state: dict) -> bytes:
    """Blocking disk work; raises RunLogsArchiveFailed on failure."""
    try:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "a", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("db_entity.json", db_entity_ser)
            zf.writestr("gw_state.json", orjson.dumps(gw_state))
            try:
                session = get_log_session()
                selection = select_log_files(scan_log_root(session.root), cascade_job_id, cascade_gateway_id, session)
            except Exception as e:
                zf.writestr("logs_directory.error.txt", f"log selection failed: {repr(e)}")
            else:
                added: list[dict] = []
                errors: list[dict] = []
                for source, arcname in selection.files:
                    try:
                        size = source.stat().st_size
                        zf.write(source, arcname=arcname)
                        added.append({"archive_name": arcname, "source_path": str(source), "size": size})
                    except Exception as e:
                        errors.append({"archive_name": arcname, "source_path": str(source), "error": repr(e)})
                manifest = {**selection.manifest, "files": added, "errors": errors}
                zf.writestr("logs_selection.json", orjson.dumps(manifest, option=orjson.OPT_INDENT_2))
        return buffer.getvalue()
    except Exception as e:
        logger.exception("building zip")
        raise RunLogsArchiveFailed() from e


async def get_run_logs_archive(run: RunRecord) -> bytes:
    """Awaits the gateway query on the General pool, then the archive build on the Io pool."""
    cascade_job_id = run.cascade_job_id
    if cascade_job_id is None:
        raise RunNotSubmitted("run has no cascade_job_id")
    db_entity_ser = orjson.dumps(asdict(run))
    gw_state = await execution_manager.awaitable_submit(
        ConcurrentPools.General,
        TaskName("run.logs.gateway-state"),
        partial(fetch_gateway_job_state, cascade_job_id),
    )
    return await execution_manager.awaitable_submit(
        ConcurrentPools.Io,
        TaskName("run.logs.build-archive"),
        partial(build_logs_archive, cascade_job_id, run.cascade_gateway_id, db_entity_ser, gw_state),
    )


# NOTE it does not exactly fit here, but we expected this function to be eventually replaced by something else
def build_output_archive(path: pathlib.Path, root_name: str) -> bytes:
    """Blocking disk work; zips the file or directory tree at path, raises RunLogsArchiveFailed on failure."""
    try:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(path, arcname=root_name)
            if path.is_dir():
                for dirpath, dirnames, filenames in os.walk(path):
                    dirnames.sort()
                    base = pathlib.Path(dirpath)
                    for d in dirnames:
                        zf.write(base / d, arcname=str(pathlib.Path(root_name) / (base / d).relative_to(path)))
                    for f in sorted(filenames):
                        zf.write(base / f, arcname=str(pathlib.Path(root_name) / (base / f).relative_to(path)))
        return buffer.getvalue()
    except Exception as e:
        logger.exception("building output zip")
        raise RunLogsArchiveFailed() from e


async def get_output_archive(path: pathlib.Path) -> tuple[bytes, str]:
    """Returns the zipped output at path and the archive root name; the build runs on the Io pool."""
    if not path.exists():
        raise OutputPathNotFound(str(path))
    root_name = path.resolve().name or "output"
    archive = await execution_manager.awaitable_submit(
        ConcurrentPools.Io,
        TaskName("run.output.build-archive"),
        partial(build_output_archive, path, root_name),
    )
    return archive, root_name
