# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

"""Launcher methods for backend and cascade -- utilized by
- entrypoint.main for launch_backend,
- entrypoint.bootstrap.service for launch_backend,

Basically just a wrapper on uvicorn launching, as we need to override the logging configuration.

The actual logic of instantiating the backend (the FastAPI app, the background threads, etc) happens in
entrypoint/app.py, as it is coupled to FastAPI's API
"""

import asyncio
import logging
import pathlib
import sys

import uvicorn

from forecastbox.domain.gateway.logs import backend_log_path, init_log_session
from forecastbox.entrypoint.bootstrap.config import setup_process
from forecastbox.utility.config import FIABConfig

logger = logging.getLogger(__name__)


async def _uvicorn_run(app_name: str, host: str, port: int) -> bool:
    """Runs the uvicorn server until it stops. Returns True if either the startup or the
    shutdown lifespan sequence failed, per uvicorn's own bookkeeping -- see
    `forecastbox.entrypoint.app.lifespan` and `forecastbox.utility.initializer` for how such
    a failure can arise on our side.
    """
    # NOTE we pass None to log config to not interfere with original logging setting
    config = uvicorn.Config(
        app_name,
        port=port,
        host=host,
        log_config=None,
        log_level=None,
        workers=1,
    )
    # NOTE this doesnt work due to the way how we start this -- fix somehow
    #    reload=True,
    #    reload_dirs=["forecastbox"],
    server = uvicorn.Server(config)
    await server.serve()
    return bool(server.lifespan.startup_failed or server.lifespan.shutdown_failed)


def launch_backend() -> None:
    config = FIABConfig()
    session = init_log_session(pathlib.Path(config.backend.logs.directory))

    # TODO something imported by this module reconfigures the logging -- find and remove! Probably inside uvicorn
    import forecastbox.entrypoint.app  # import inside function justified due to side effects

    setup_process(stdout=True, log_path=str(backend_log_path(session)))
    logger.info(f"logging into {session.root} as backend {session.backend_id}")
    logger.debug(f"logging initialized post-{forecastbox.entrypoint.app.__name__} import")
    port = config.backend.uvicorn_port
    host = config.backend.uvicorn_host
    task = _uvicorn_run("forecastbox.entrypoint.app:app", host, port)
    lifespan_failed = None
    try:
        lifespan_failed = asyncio.run(task)
    except KeyboardInterrupt:
        pass  # no need to spew stacktrace to log
    if lifespan_failed:
        logger.error("backend lifespan startup or shutdown failed, exiting with error code")
        sys.exit(1)
