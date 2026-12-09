# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

"""Gateway lifecycle and URL management for the backend."""

import logging
import multiprocessing as mp
import os
import sys
import threading
import time
import urllib.parse
import uuid
from dataclasses import dataclass
from datetime import datetime
from multiprocessing.process import BaseProcess
from typing import cast

from cascade.deployment.logging import LoggingConfig
from cascade.gateway import api, client
from cascade.gateway.server import serve
from cascade.low.func import Either, assert_never

from forecastbox.domain.gateway.events import GatewayStopFailedEvent, GatewayStoppedEvent
from forecastbox.domain.gateway.exceptions import (
    GatewayAlreadyRunning,
    GatewayExited,
    GatewayNotRunning,
    GatewayNotStarted,
    GatewayStopInProgress,
)
from forecastbox.domain.gateway.types import GatewayId, local_gateway_id, remote_gateway_id, unmanaged_gateway_id
from forecastbox.utility import tunnel
from forecastbox.utility.concurrency.manager import TaskName, execution_manager
from forecastbox.utility.config import ConcurrentPools, LocalGateway, RemoteGateway, UnmanagedGateway, config, get_backend_log_directory
from forecastbox.utility.dispatcher import Event, EventName, submit_event
from forecastbox.utility.time import current_time, log_token_timestamp

logger = logging.getLogger(__name__)

GATEWAY_RUNNING = "running"


def _gateway_running(message: str) -> bool:
    return message == GATEWAY_RUNNING


@dataclass(frozen=True, eq=True, slots=True)
class LogDirectory:
    name: str


@dataclass(frozen=True, eq=True, slots=True)
class LocalProcess:
    logs_directory: LogDirectory
    process: BaseProcess
    gateway_url: str
    gateway_id: GatewayId
    launched_at: datetime


@dataclass(frozen=True, eq=True, slots=True)
class RemoteTunnel:
    handle: tunnel.ConnectionHandle
    gateway_id: GatewayId
    launched_at: datetime


@dataclass(frozen=True, eq=True, slots=True)
class RemoteUrl:
    gateway_id: GatewayId


GatewayConnection = LocalProcess | RemoteTunnel | RemoteUrl


def _initial_connection() -> GatewayConnection | None:
    if isinstance(config.cascade.gateway, UnmanagedGateway):
        return RemoteUrl(gateway_id=unmanaged_gateway_id(config.cascade.gateway.cascade_url))
    return None


class GatewayConnectionManager:
    lock: threading.Lock = threading.Lock()
    stop_lock: threading.Lock = threading.Lock()
    """Held for the duration of a background `stop_gateway`, acquired non-blockingly by `submit_stop_gateway`."""
    gateway_connection: GatewayConnection | None = _initial_connection()
    last_launched_at: datetime | None = None
    """Launch time of the most recent launch; unlike the connection, not reset on stop."""


def _remote_tunnel_target() -> tuple[str, int | None]:
    if not isinstance(config.cascade.gateway, RemoteGateway):
        raise ValueError("_remote_tunnel_target called but gateway is not RemoteGateway")
    parsed_url = urllib.parse.urlparse(config.cascade.gateway.cascade_url)
    if parsed_url.hostname is None:
        raise ValueError(f"Invalid cascade_url for remote tunnel mode: {config.cascade.gateway.cascade_url!r}")
    host = f"{parsed_url.username}@{parsed_url.hostname}" if parsed_url.username else parsed_url.hostname
    return host, parsed_url.port


def _local_process_entrypoint(cascade_url: str, log_base: str | None, max_concurrent_jobs: int | None, shared_path: str | None) -> None:
    loggingConfigSer = LoggingConfig(path_base=log_base, formatter="line").ser_cliparam()
    try:
        serve(
            url=cascade_url,
            loggingConfigSer=loggingConfigSer,
            max_concurrent_jobs=max_concurrent_jobs,
            shared_path=shared_path,
        )
    except KeyboardInterrupt:
        pass


def _get_mp_ctx() -> mp.context.SpawnContext | mp.context.ForkServerContext:
    return mp.get_context("spawn") if sys.platform == "darwin" else mp.get_context("forkserver")


def _launch_time() -> datetime:
    """Return the current time, waiting out the second of the previous launch so that launch ids are distinct.

    Must be called under `GatewayConnectionManager.lock`.
    """
    now = current_time("gateway_launch")
    last = GatewayConnectionManager.last_launched_at
    if last is not None and log_token_timestamp(now) == log_token_timestamp(last):
        time.sleep(1)
        now = current_time("gateway_launch")
    GatewayConnectionManager.last_launched_at = now
    return now


def launch_gateway() -> None:
    with GatewayConnectionManager.lock:
        gateway = config.cascade.gateway
        if isinstance(gateway, UnmanagedGateway):
            logger.warning("gateway is unmanaged, launch_gateway is a no-op")
            return
        if GatewayConnectionManager.gateway_connection is not None:
            raise GatewayAlreadyRunning("Process already running.")
        if isinstance(gateway, LocalGateway):
            startup_params = gateway.startup_params
            max_concurrent_jobs = startup_params.max_concurrent_jobs
            shared_path = startup_params.shared_path
            # NOTE we dont use gateway.startup_params logging base, because backend already derived
            # the directory. And we must not modify config with it live as we dont want to persist
            # that value in case the config gets modified by the user using the admin api
            logs_directory = LogDirectory(get_backend_log_directory())
            logs_base = None if os.getenv("FIAB_LOGSTDOUT", "nay") == "yea" else logs_directory.name + os.sep
            gateway_url = f"tcp://localhost:{tunnel.claim_free_port()}"
            # NOTE similarly to cascade, we always spawn on MacOS because xpc_connection_invalid tends
            # to pop up otherwise. On Linux, we cannot fork because we may already have bunch of threads,
            # http clients, subprocess, etc running
            launched_at = _launch_time()
            gateway_id = local_gateway_id(launched_at)
            process = _get_mp_ctx().Process(
                target=_local_process_entrypoint,
                args=(gateway_url, logs_base, max_concurrent_jobs, shared_path),
            )
            process.start()
            logger.debug(f"spawned new gateway process with pid {process.pid}")
            GatewayConnectionManager.gateway_connection = LocalProcess(
                logs_directory=logs_directory,
                process=process,
                gateway_url=gateway_url,
                gateway_id=gateway_id,
                launched_at=launched_at,
            )
            logger.info(f"launched gateway {gateway_id} with pid {process.pid}")
        elif isinstance(gateway, RemoteGateway):
            startup_params = gateway.startup_params
            max_concurrent_jobs = startup_params.max_concurrent_jobs
            cascade_logging_base = startup_params.cascade_logging_base
            shared_path = startup_params.shared_path
            host, remote_port = _remote_tunnel_target()
            launched_at = _launch_time()
            gateway_id = remote_gateway_id(cast(str, urllib.parse.urlparse(gateway.cascade_url).hostname), launched_at)
            handle = tunnel.setup(host=host, remote_port=remote_port)
            log_base = f"{cascade_logging_base or '/tmp/'}fiabLogs{uuid.uuid4()}."
            logger.debug(f"logging base for tunnel gateway is {log_base}")
            remote_gateway_url = f"tcp://localhost:{handle.remote_port}"
            logging_config = LoggingConfig(path_base=log_base, formatter="line")
            cmd = [
                "uv",
                "run",
                "--with",
                "earthkit.workflows",
                "python",
                "-m",
                "cascade.gateway",
                "--url",
                remote_gateway_url,
                "--loggingConfigSer",
                logging_config.ser_cliparam(),
            ]
            if max_concurrent_jobs is not None:
                cmd.extend(["--max_concurrent_jobs", str(max_concurrent_jobs)])
            if shared_path is not None:
                cmd.extend(["--shared_path", shared_path])
            tunnel.execute(handle, ["mkdir", "-p", log_base])
            tunnel.execute(handle, cmd, output_path=log_base + "gwstdouterr")
            GatewayConnectionManager.gateway_connection = RemoteTunnel(handle=handle, gateway_id=gateway_id, launched_at=launched_at)
            logger.info(f"launched gateway {gateway_id} with tunnel target {host}")
        else:
            assert_never(gateway)


def get_gateway_url() -> str:
    gateway_connection = GatewayConnectionManager.gateway_connection
    if gateway_connection is None:
        raise GatewayNotRunning("Gateway is not running")
    if isinstance(gateway_connection, LocalProcess):
        return gateway_connection.gateway_url
    elif isinstance(gateway_connection, RemoteTunnel):
        return gateway_connection.handle.as_local_url()
    elif isinstance(gateway_connection, RemoteUrl):
        if isinstance(config.cascade.gateway, UnmanagedGateway):
            return config.cascade.gateway.cascade_url
        else:
            raise ValueError("RemoteUrl gateway connection but gateway is not UnmanagedGateway")
    else:
        assert_never(gateway_connection)


def get_logs_directory() -> Either[LogDirectory, str]:  # ty: ignore[invalid-type-arguments]
    gateway_connection = GatewayConnectionManager.gateway_connection
    if gateway_connection is None:
        return Either.error("gateway connection not initialized")
    if isinstance(gateway_connection, LocalProcess):
        return Either.ok(gateway_connection.logs_directory)
    elif isinstance(gateway_connection, RemoteTunnel):
        return Either.error("Logs directory is available only for local gateway process")
    elif isinstance(gateway_connection, RemoteUrl):
        return Either.error("Logs directory is available only for local gateway process")
    else:
        assert_never(gateway_connection)


def status_gateway() -> str:
    gateway_connection = GatewayConnectionManager.gateway_connection
    if gateway_connection is None:
        raise GatewayNotStarted("Gateway was not started")
    if isinstance(gateway_connection, LocalProcess):
        if gateway_connection.process.exitcode is not None:
            raise GatewayExited(gateway_connection.process.exitcode)
    elif isinstance(gateway_connection, RemoteTunnel):
        if not tunnel.status(gateway_connection.handle):
            raise GatewayExited(255)
    elif isinstance(gateway_connection, RemoteUrl):
        pass
    else:
        assert_never(gateway_connection)

    try:
        response = client.request_response(
            api.JobProgressRequest(job_ids=[], detailed_report=False),
            get_gateway_url(),
            timeout_ms=1000,
        )
        response = cast(api.JobProgressResponse, response)
    except Exception as error:
        return f"error: {repr(error)}"

    if response.error:
        return f"error: {response.error}"
    return GATEWAY_RUNNING


def ensure_gateway(attempts: int = 30, interval_seconds: float = 0.5) -> None:
    """Poll status_gateway until it reports gateway_running status.

    Intended to be called right after launch_gateway, to bound how long we wait for
    the newly launched gateway to confirm it is up. Raises GatewayExited immediately
    if the process is observed to have already exited, without retrying further.
    Raises GatewayNotRunning if the gateway does not report running status within
    the attempt budget.
    """
    last_error: BaseException | None = None
    for _ in range(attempts):
        try:
            status = status_gateway()
        except GatewayExited:
            raise
        except GatewayNotStarted as error:
            last_error = error
        else:
            if _gateway_running(status):
                return
        time.sleep(interval_seconds)
    raise GatewayNotRunning(f"gateway did not report running status within {attempts * interval_seconds:.1f}s") from last_error


def get_current_gateway_id() -> GatewayId:
    """Return the id of the currently active and connected gateway."""
    gateway_connection = GatewayConnectionManager.gateway_connection
    if gateway_connection is None:
        raise GatewayNotStarted("Gateway was not started")
    if isinstance(gateway_connection, LocalProcess):
        if gateway_connection.process.exitcode is not None:
            raise GatewayExited(gateway_connection.process.exitcode)
        return gateway_connection.gateway_id
    elif isinstance(gateway_connection, RemoteTunnel):
        if tunnel.status(gateway_connection.handle):
            return gateway_connection.gateway_id
        raise GatewayExited(255)
    elif isinstance(gateway_connection, RemoteUrl):
        return gateway_connection.gateway_id
    else:
        assert_never(gateway_connection)


def stop_gateway() -> None:
    with GatewayConnectionManager.lock:
        gateway_connection = GatewayConnectionManager.gateway_connection
        if gateway_connection is None:
            raise GatewayNotRunning("Gateway is not running")
        if isinstance(gateway_connection, LocalProcess):
            if gateway_connection.process.exitcode is not None:
                raise GatewayNotRunning("Gateway is not running")
            logger.debug("gateway shutdown message")
            m = api.ShutdownRequest()
            # TODO current gateway's shutdown is heavy and blocking, thus a long timeout. Remove once improved
            client.request_response(m, gateway_connection.gateway_url, 15_000)
            logger.debug("gateway terminate and join")

            process = gateway_connection.process
            process.terminate()
            process.join(1)
            if process.exitcode is None:
                logger.debug("gateway kill")
                process.kill()
            GatewayConnectionManager.gateway_connection = None
        elif isinstance(gateway_connection, RemoteTunnel):
            logger.debug("remote gateway shutdown message")
            m = api.ShutdownRequest()
            client.request_response(m, gateway_connection.handle.as_local_url(), 4_000)
            # TODO -- if shutdown via gateway API fails, the nohup-launched process may outlive the tunnel.
            tunnel.stop(gateway_connection.handle)
            GatewayConnectionManager.gateway_connection = None
        elif isinstance(gateway_connection, RemoteUrl):
            raise NotImplementedError("RemoteUrl gateway cannot be stopped by backend")
        else:
            assert_never(gateway_connection)


def _submit_stop_notification(event: GatewayStoppedEvent | GatewayStopFailedEvent, event_name: str) -> None:
    try:
        submit_event(Event(name=EventName(event_name), payload=event))
    except Exception as error:
        logger.exception(f"failed to submit gateway stop notification {event_name!r}: {repr(error)}")


def submit_stop_gateway() -> None:
    """Enqueue `stop_gateway` on the general pool, monitored by the execution manager, and return without waiting for it.

    Raises ``GatewayNotRunning`` if there is no gateway to stop, ``GatewayStopInProgress`` if
    a previously submitted stop has not finished yet, and ``SubmissionRejected`` if the pool does not
    accept the task. Completion and failure are reported through gateway notification events.
    """
    connection = GatewayConnectionManager.gateway_connection
    if connection is None or (isinstance(connection, LocalProcess) and connection.process.exitcode is not None):
        raise GatewayNotRunning("Gateway is not running")
    if not GatewayConnectionManager.stop_lock.acquire(blocking=False):
        raise GatewayStopInProgress("Gateway stop is already in progress")

    def task() -> None:
        try:
            stop_gateway()
        except GatewayNotRunning as error:
            logger.warning("background gateway stop found gateway not running")
            _submit_stop_notification(GatewayStopFailedEvent(error=repr(error)), "gateway.stop_failed")
        except Exception as error:
            logger.exception("background gateway stop failed")
            _submit_stop_notification(GatewayStopFailedEvent(error=repr(error)), "gateway.stop_failed")
        else:
            _submit_stop_notification(GatewayStoppedEvent(), "gateway.stopped")
        finally:
            GatewayConnectionManager.stop_lock.release()

    try:
        execution_manager.submit_monitored(ConcurrentPools.General, TaskName("gateway.stop"), task)
    except BaseException:
        GatewayConnectionManager.stop_lock.release()
        raise


async def shutdown_processes() -> None:
    """Terminate all running gateway processes on app shutdown."""
    # TODO this is async but performs blocking calls (stop_gateway, up to 15s) on the event loop;
    # acceptable at shutdown, address later.
    gateway_connection = GatewayConnectionManager.gateway_connection
    logger.debug(f"initiating graceful gateway shutdown of {gateway_connection}")
    if gateway_connection is None:
        return
    if isinstance(gateway_connection, LocalProcess):
        if gateway_connection.process.exitcode is None:
            try:
                stop_gateway()
            except GatewayNotRunning:
                pass
        else:
            with GatewayConnectionManager.lock:
                GatewayConnectionManager.gateway_connection = None
    elif isinstance(gateway_connection, RemoteTunnel):
        if tunnel.status(gateway_connection.handle):
            try:
                stop_gateway()
            except GatewayNotRunning:
                pass
        else:
            with GatewayConnectionManager.lock:
                GatewayConnectionManager.gateway_connection = None
    elif isinstance(gateway_connection, RemoteUrl):
        pass
    else:
        assert_never(gateway_connection)
