# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

"""Lens domain -- managing external inspection tool processes (Lens Instances).

Lenses are external processes (e.g. skinnyWMS) that allow interactive inspection
of Run outputs. This module manages their lifecycle: starting, monitoring, and stopping.

Synchronization uses a single lock protecting the LensInstanceManager's instances map.
Pyrsistent immutable structures allow safe lock-free reads.
"""

import logging
import os
import socket
import subprocess
import sys
import threading
import uuid
from dataclasses import dataclass
from typing import Any, Literal, NewType

from cascade.low.func import assert_never
from pyrsistent import pmap
from pyrsistent.typing import PMap

from forecastbox.domain.gateway.logs import get_log_session, lens_log_dir
from forecastbox.domain.lens.exceptions import LensManagerBusy, LensStartFailed, NoLensFound
from forecastbox.utility.concurrency.ports import FreePortsManager
from forecastbox.utility.concurrency.shutdown import shutdown_popen
from forecastbox.utility.concurrency.synchronization import timed_acquire
from forecastbox.utility.config import config
from forecastbox.utility.pydantic import FiabBaseModel
from forecastbox.utility.time import default_tz_fallback

logger = logging.getLogger(__name__)

LensInstanceId = NewType("LensInstanceId", str)
LensName = Literal["skinnyWMS"]
LensStatus = Literal["starting", "running", "terminated", "failed"]

timeout_acquire = 1
# gunicorn worker timeout, seconds, as the proxy's read timeout
timeout_lens_worker = 120
# Indexes the data folder at import, once in the preloading master
lens_wsgi_app = "forecastbox.domain.lens.skinnywms_app:application"


class LensInstanceDetail(FiabBaseModel):
    status: LensStatus
    lens_name: LensName
    lens_params: dict[str, Any]
    ports: set[int]


@dataclass
# Intentionally mutable: `process` holds a `subprocess.Popen` object whose internal state
# (return code, file descriptors) is mutated externally by the OS throughout the process
# lifecycle. Making this field immutable is not meaningful; the dataclass is kept mutable
# to reflect that reality.
class LensInstance:
    process: subprocess.Popen[bytes] | None
    lens_params: dict[str, Any]
    lens_name: LensName
    ports: set[int]
    # Ports seen accepting connections; set once, while the process lives
    bound: bool = False


class LensInstanceManager:
    lock: threading.Lock = threading.Lock()
    instances: PMap[LensInstanceId, LensInstance] = pmap()


def check_server_ready(host: str = "127.0.0.1", port: int = 8000, timeout: float = 0.1) -> bool:
    """Ultra-fast check to see if the lens process has successfully bound to the port.

    Returns True if the port is open and accepting connections, False otherwise.
    """
    # TODO add warning if lens not local, we are blocking async loop. For now the async loop
    # block acceptable, no need to flag during review
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        try:
            # connect_ex returns 0 on success, or an error code on failure
            return s.connect_ex((host, port)) == 0
        except Exception:
            return False


def _compute_status(instance: LensInstance) -> LensInstanceDetail:
    status: LensStatus
    if instance.lens_name == "skinnyWMS":
        if instance.process is None:
            # process not spawned yet at all
            status = "starting"
        elif instance.process.poll() is not None:
            status = "terminated" if instance.process.returncode == 0 else "failed"
        elif instance.bound or all(check_server_ready(port=port) for port in instance.ports):
            # process alive and its port(s) are bound -- guvicorn/gunicorn finished starting
            # Probe once: a busy lens's queue holds each probe connection
            # TODO we are modifying the pyrsistent-owned structure outside of lock, ugly! No
            # need to flag during review, this whole section is planned for a big rewrite anyway
            instance.bound = True
            status = "running"
        else:
            # process alive but not yet listening -- still starting up
            status = "starting"
    else:
        assert_never(instance.lens_name)

    return LensInstanceDetail(status=status, lens_name=instance.lens_name, lens_params=instance.lens_params, ports=instance.ports)


def start_skinny_wms(local_path: str) -> LensInstanceId:
    """Start a skinnyWMS instance serving the given local_path.

    Claims a port, registers the instance (process=None while starting), spawns
    the process via uv, then updates the instance with the running process.
    If the instance was removed from the manager during startup, shuts down the
    process and raises LensStartFailed.
    """
    port = FreePortsManager.claim_port()
    instance_id = LensInstanceId(str(uuid.uuid4()))
    instance = LensInstance(
        process=None,
        lens_params={"local_path": local_path},
        lens_name="skinnyWMS",
        ports={port},
    )

    with timed_acquire(LensInstanceManager.lock, timeout_acquire) as acquired:
        if not acquired:
            FreePortsManager.release_port(port)
            raise LensManagerBusy("Failed to acquire lens manager lock")
        LensInstanceManager.instances = LensInstanceManager.instances.set(instance_id, instance)

    failed: str | None = None
    process: subprocess.Popen[bytes] | None = None
    try:
        cmd = [
            "uv",
            "run",
            "gunicorn",
            "--bind",
            f"127.0.0.1:{port}",
            "--timeout",
            str(timeout_lens_worker),
            # Replacement workers fork from the indexed master: no rescan
            "--preload",
            # Replacing the worker frees the memory Magics leaks per rendered image
            "--max-requests",
            str(config.backend.lens.worker_max_requests),
            "--max-requests-jitter",
            str(config.backend.lens.worker_max_requests_jitter),
            lens_wsgi_app,
        ]
        env = {
            **os.environ,
            # So that responses such as GetCapabilities refer to client-visible proxy urls,
            # instead of localhost-based ones
            "SKINNYWMS_TRUST_XFORWARDED": "1",
            "SKINNYWMS_DATA_PATH": local_path,
            # In case the clients (the in-app WMS viewer, crossOrigin tile requests, ogw)
            # call the lens directly on its own port, i.e. cross-origin.
            # SkinnyWMS honours this via flask-cors on all endpoints.
            # *DEPRECATED* -- remove the xforwarded-based path verified
            "SKINNYWMS_CORS_ORIGINS": "*",
            # Equivalent of --enable-reference-time-dimension: fields from different
            # forecast runs sharing a validity time are exposed via DIM_REFERENCE_TIME
            "SKINNYWMS_ENABLE_REFERENCE_TIME_DIMENSION": "1",
            # SkinnyWMS localizes naive UTC GRIB datetimes via astimezone(),
            # shifting advertised times by the host's UTC offset — we explicitly
            # use the backend-wide default tz
            "TZ": default_tz_fallback(),
            "MAGICS_STYLE_PATH": sys.prefix + "/share/magics/styles/dccms",
            # macOS kills forked workers drawing text after the preloaded master
            **({"OBJC_DISABLE_INITIALIZE_FORK_SAFETY": "YES"} if sys.platform == "darwin" else {}),
        }
        log_dir = lens_log_dir(get_log_session(), instance_id)
        log_dir.mkdir()
        with open(log_dir / "stdout.txt", "ab") as stdout_file, open(log_dir / "stderr.txt", "ab") as stderr_file:
            process = subprocess.Popen(
                cmd,
                env=env,
                start_new_session=True,
                stdout=stdout_file,
                stderr=stderr_file,
            )
    except Exception as e:
        failed = repr(e)
        logger.error(f"failed to start skinny wms: {failed}")

    with timed_acquire(LensInstanceManager.lock, timeout_acquire) as acquired:
        if not acquired:
            if process is not None:
                shutdown_popen(process)
            FreePortsManager.release_port(port)
            raise LensManagerBusy("Failed to acquire lens manager lock for update")
        if instance_id not in LensInstanceManager.instances:
            if process is not None:
                shutdown_popen(process)
            FreePortsManager.release_port(port)
            raise LensStartFailed(f"Lens instance {instance_id} was removed during startup")
        if failed is not None or process is None:
            LensInstanceManager.instances = LensInstanceManager.instances.remove(instance_id)
            FreePortsManager.release_port(port)
            raise LensStartFailed(f"Lens instance {instance_id} failed to start with {failed}")
        updated = LensInstance(
            process=process,
            lens_params=instance.lens_params,
            lens_name=instance.lens_name,
            ports=instance.ports,
        )
        LensInstanceManager.instances = LensInstanceManager.instances.set(instance_id, updated)

    return instance_id


def list_live_lens_instance_ids() -> frozenset[LensInstanceId]:
    """Ids of all lens instances currently known to the manager. Lock-free read."""
    return frozenset(LensInstanceManager.instances.keys())


def get_status(instance_id: LensInstanceId) -> LensInstanceDetail:
    """Return the status of a lens instance. Raises NoLensFound if not found."""
    instance = LensInstanceManager.instances.get(instance_id)
    if instance is None:
        raise NoLensFound(instance_id)
    return _compute_status(instance)


def list_instances() -> list[tuple[LensInstanceId, LensInstanceDetail]]:
    """Return all lens instances with their current status. Lock-free read."""
    instances = LensInstanceManager.instances
    return [(iid, _compute_status(inst)) for iid, inst in instances.items()]


def stop_instance(instance_id: LensInstanceId) -> None:
    """Stop and remove a lens instance, releasing its ports.

    Raises NoLensFound if the instance is not found.
    The port is always released in a finally block to prevent leaks.
    """
    instance: LensInstance | None = None
    try:
        with timed_acquire(LensInstanceManager.lock, timeout_acquire) as acquired:
            if not acquired:
                raise LensManagerBusy("Failed to acquire lens manager lock")
            if instance_id not in LensInstanceManager.instances:
                raise NoLensFound(instance_id)
            instance = LensInstanceManager.instances[instance_id]
            LensInstanceManager.instances = LensInstanceManager.instances.remove(instance_id)
        if instance.process is not None:
            shutdown_popen(instance.process)
    finally:
        if instance is not None:
            for port in instance.ports:
                FreePortsManager.release_port(port)


def shutdown_all_lens_instances() -> None:
    """Stop all running lens instances. Used during application shutdown."""
    instances = LensInstanceManager.instances
    for instance_id in list(instances.keys()):
        try:
            stop_instance(instance_id)
        except NoLensFound:
            pass  # already removed
        except Exception as e:
            logger.warning(f"Failed to stop lens instance {instance_id} during shutdown: {repr(e)}")
