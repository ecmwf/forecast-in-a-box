"""Process-related utilities, mostly for non-service mode:
- ChildProcessGroup for gracefully terminating the backend,
- previous_cleanup in case the previous backend instance didnt finish cleanly.
"""

import logging
import os
from dataclasses import dataclass
from multiprocessing import connection
from multiprocessing.process import BaseProcess
from pathlib import Path

import psutil

import forecastbox.utility.config as fiab_config
from forecastbox.utility.concurrency.shutdown import shutdown_correctly
from forecastbox.utility.fs import path_resolve

logger = logging.getLogger(__name__)


@dataclass(frozen=True, eq=True, slots=True)
class ChildProcessGroup:
    procs: tuple[BaseProcess, ...]

    def wait(self) -> None:
        if self.procs:  # NOTE wait([]) actually stucks forever
            connection.wait([p.sentinel for p in self.procs])

    def shutdown(self) -> None:
        for p in self.procs:
            shutdown_correctly(p)


def previous_cleanup() -> None:
    """Attempts killing all cascade/fiab procesess sharing both the executable and the FIAB_ROOT
    of this process. Processes whose environment cannot be read are left alone. To be executed prior to starting,
    to deal with leftovers from previous possibly unclean exit. *Not* to be executed
    when we are in service mode, ie, the system automatically started fiab process
    and we are just launching frontend.
    """
    # NOTE we implement by "was launched from the same executable", which should be
    # the safest given we have fiab-only python. We could filter by name, by user,
    # persits pids, etc, but ultimately those sound less reliable / less safe
    # NOTE this is inherently risky because it kills all descendants of this process!
    # We protect immediate children to not have issues in pytest / resource_tracker,
    # but this method must not be called before any other children are actually created
    self = psutil.Process()
    executable = self.exe()

    def same_root(p: psutil.Process) -> bool:
        env_root = p.environ().get("FIAB_ROOT")
        # NOTE FIAB_ROOT is always expected -- provided by fiab.sh/just dev. Better
        # to be cautious and fully reject in its absence -- that is just any other
        # python process launched from same venv, no need to investigate/kill/warn
        if not env_root:
            return False
        # NOTE a relative FIAB_ROOT is relative to the cwd of the other process, not ours
        root = Path(env_root).expanduser()
        if not root.is_absolute():
            root = Path(p.cwd()) / root
        return path_resolve(root) == fiab_config.fiab_home

    def filtering(p: psutil.Process) -> bool:
        try:
            return p.exe() == executable and p.pid != self.pid and p.ppid() != self.pid and same_root(p)
        except (psutil.AccessDenied, psutil.ZombieProcess, psutil.NoSuchProcess):
            return False

    processes = [p for p in psutil.process_iter(["pid", "exe", "ppid"]) if filtering(p)]
    for p in processes:
        try:
            logger.warning(f"stopping process {p.pid}, believing it a remnant of previous run")
            p.terminate()
            try:
                p.wait(1.0)
            except psutil.TimeoutExpired:
                p.kill()
                p.wait(1.0)
        except ProcessLookupError:
            # NOTE likely some earlier kill brought this one down too
            pass
        except Exception as e:
            logger.error(f"failed to stop {p.pid} with {repr(e)}, continuing despite that")
