"""Lifecycle of the backend under test: a configured, isolated backend started as a subprocess in its own session.

The backend is configured purely through `FIAB_ROOT` and `fiab__*` environment variables of the child, and nothing in
the runner process imports `forecastbox`. The child runs under `guard.py`, so that the whole process group dies if
the runner does.
"""

import contextlib
import logging
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from importlib.util import find_spec
from pathlib import Path

import httpx
import psutil

from .context import Environment
from .fake_registry import STORE_ID, FakeRegistry
from .http import login, make_client, register
from .waits import retry_until

logger = logging.getLogger("runner.supervisor")

ADMIN_EMAIL = "admin@somewhere.org"
ADMIN_PASSWORD = "adminPassword"
PLUGIN_ID = {"store": "localTest", "local": "single"}
ROOT_PREFIX = "fiab-service-"
_BACKEND_DIR = Path(__file__).resolve().parents[2]
_GUARD = Path(__file__).resolve().parent / "guard.py"
_PLACEHOLDER_STATIC = Path(__file__).resolve().parent / "static"


@dataclass(frozen=True, eq=True, slots=True)
class ShutdownReport:
    exit_code: int | None
    seconds: float
    graceful: bool
    leftover_killed: bool


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _pid_alive(pid: int) -> bool:
    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


def sweep_leftovers() -> int:
    """Kills processes of earlier suite runs whose runner is gone, recognised by `FIAB_ROOT` or `FIAB_SERVICE_ROOT` pointing to a suite root.

    The suite root name embeds the pid of its runner. Processes of live runners, and everything not recognised
    as belonging to a suite root, are left alone. Returns the number of killed processes.
    """
    tmp = Path(tempfile.gettempdir()).resolve()
    killed = 0
    for proc in psutil.process_iter():
        try:
            environ = proc.environ()
            root = environ.get("FIAB_ROOT") or environ.get("FIAB_SERVICE_ROOT")
            if not root:
                continue
            root_path = Path(root).resolve()
            if root_path.parent != tmp or not root_path.name.startswith(ROOT_PREFIX):
                continue
            owner = int(root_path.name[len(ROOT_PREFIX) :].split("-", 1)[0])
            if owner == os.getpid() or _pid_alive(owner):
                continue
            logger.warning(f"killing leftover process {proc.pid} of dead runner {owner}")
            proc.kill()
            killed += 1
        except (psutil.Error, ValueError, OSError):
            continue
    return killed


class BackendSupervisor:
    """Starts, prepares, and stops one backend instance and its fake external services."""

    def __init__(self, max_concurrent_jobs: int, startup_timeout_s: float = 120.0, shutdown_timeout_s: float = 30.0) -> None:
        self.max_concurrent_jobs = max_concurrent_jobs
        self.startup_timeout_s = startup_timeout_s
        self.shutdown_timeout_s = shutdown_timeout_s
        self.workdir = Path(tempfile.mkdtemp(prefix=f"{ROOT_PREFIX}{os.getpid()}-"))
        self.port = _free_port()
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.log_path = self.workdir / "backend.log"
        self._registry = FakeRegistry(_free_port())
        self._process: subprocess.Popen[bytes] | None = None
        self._lifeline_write: int | None = None
        self._static_symlink: Path | None = None
        self._stopped: ShutdownReport | None = None

    @property
    def environment(self) -> Environment:
        return Environment(base_url=self.base_url, admin_email=ADMIN_EMAIL, admin_password=ADMIN_PASSWORD)

    def _backend_env(self) -> dict[str, str]:
        data = self.workdir / "data"
        data.mkdir()
        (self.workdir / "pylock.toml.timestamp").write_text("1761908420:d0.0.1")
        plugin_location = _BACKEND_DIR / "packages" / "fiab-plugin-test"
        env = {k: v for k, v in os.environ.items() if not k.startswith(("fiab__", "FIAB_"))}
        env.update(
            {
                "FIAB_SERVICE_ROOT": str(self.workdir),
                "FIAB_IGNORE_CONFIG_SOURCES": "1",
                "fiab__auth__jwt_secret": "x" * 32,
                "fiab__auth__domain_allowlist_registry": '["somewhere.org"]',
                "fiab__auth__passthrough": "false",
                "fiab__backend__uvicorn_host": "127.0.0.1",
                "fiab__backend__uvicorn_port": str(self.port),
                "fiab__backend__data_path": f"file://{data}",
                "fiab__backend__allow_scheduler": "true",
                "fiab__backend__launch_browser": "false",
                "fiab__db__sqlite_userdb_path": str(self.workdir / "user.db"),
                "fiab__db__sqlite_jobdb_path": str(self.workdir / "job.db"),
                "fiab__cascade__gateway__gateway_type": "local",
                "fiab__cascade__gateway__startup_params__max_concurrent_jobs": str(self.max_concurrent_jobs),
                f"fiab__external__artifact_stores__{STORE_ID}__url": self._registry.catalog_url,
                f"fiab__external__artifact_stores__{STORE_ID}__method": "file",
                "fiab__external__plugin_stores__localTest__url": f"-e file://{plugin_location}",
                "fiab__external__plugin_stores__localTest__method": "localSingle",
                "fiab__external__default_plugins": '["localTest:single"]',
                "fiab__external__model_repository": f"http://127.0.0.1:{self._registry.port}",
                "fiab__external__releases_endpoint_url": f"http://127.0.0.1:{self._registry.port}/releases",
            }
        )
        return env

    def _ensure_static_placeholder(self) -> None:
        spec = find_spec("forecastbox")
        assert spec is not None and spec.submodule_search_locations, "forecastbox is not importable"
        static = Path(next(iter(spec.submodule_search_locations))) / "static"
        if not static.exists():
            static.symlink_to(_PLACEHOLDER_STATIC, target_is_directory=True)
            self._static_symlink = static

    def start(self) -> None:
        """Starts the backend, registers the admin, installs the test plugin, and returns once the backend is ready."""
        killed = sweep_leftovers()
        if killed:
            logger.warning(f"swept {killed} leftover process(es)")
        self._registry.start()
        self._ensure_static_placeholder()
        env = self._backend_env()
        read_fd, write_fd = os.pipe()
        self._lifeline_write = write_fd
        with open(self.log_path, "wb") as log:
            self._process = subprocess.Popen(
                [sys.executable, str(_GUARD), str(read_fd), sys.executable, "-m", "forecastbox.entrypoint.main"],
                env=env,
                cwd=self.workdir,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                pass_fds=(read_fd,),
            )
        os.close(read_fd)
        logger.info(f"backend started as pid {self._process.pid} at {self.base_url}, root and logs in {self.workdir}")
        self._wait_ready_and_prepare()

    def _wait_ready_and_prepare(self) -> None:
        process = self._process
        assert process is not None
        with make_client(self.base_url, timeout_s=10) as client:

            def status() -> dict | None:
                if process.poll() is not None:
                    raise RuntimeError(f"backend exited prematurely with code {process.returncode}, see {self.log_path}")
                try:
                    response = client.get("/status")
                except httpx.TransportError:
                    return None
                return response.json() if response.status_code == 200 else None

            def plugins_ok(data: dict | None) -> dict | None:
                return data if data is not None and data.get("plugins") == "ok" else None

            retry_until(status, plugins_ok, deadline_s=self.startup_timeout_s, error_msg="backend did not become ready")
            register(client, ADMIN_EMAIL, ADMIN_PASSWORD)
            login(client, ADMIN_EMAIL, ADMIN_PASSWORD)
            response = client.post("/plugin/install", json=PLUGIN_ID)
            assert response.is_success, f"failed to submit install of the test plugin: {response.text}"
            retry_until(status, plugins_ok, deadline_s=self.startup_timeout_s, error_msg="test plugin install did not settle")
            catalogue = client.get("/blueprint/catalogue")
            assert catalogue.is_success and catalogue.json(), "no plugin is installed after the setup"

    def _group_alive(self, pgid: int) -> bool:
        try:
            os.killpg(pgid, 0)
            return True
        except ProcessLookupError:
            return False

    def _wait_group_empty(self, pgid: int, grace_s: float) -> bool:
        """Waits briefly for descendants to exit by themselves. Returns True, after logging them, if some are still alive."""
        deadline = time.monotonic() + grace_s
        while self._group_alive(pgid):
            if time.monotonic() >= deadline:
                members = []
                for proc in psutil.process_iter():
                    with contextlib.suppress(psutil.Error, OSError):
                        if os.getpgid(proc.pid) == pgid:
                            members.append(f"{proc.pid}:{proc.status()}:{' '.join(proc.cmdline())[:100]}")
                logger.error(f"processes left in the backend group {pgid}: {members}")
                return True
            time.sleep(0.1)
        return False

    def stop(self) -> ShutdownReport:
        """Terminates the backend: SIGTERM to the entrypoint, bounded wait, then SIGKILL of the whole process group."""
        if self._stopped is not None:
            return self._stopped
        process = self._process
        report = ShutdownReport(exit_code=None, seconds=0.0, graceful=True, leftover_killed=False)
        try:
            if process is not None:
                pgid = process.pid
                start = time.monotonic()
                process.send_signal(signal.SIGTERM)
                graceful = True
                try:
                    process.wait(timeout=self.shutdown_timeout_s)
                except subprocess.TimeoutExpired:
                    graceful = False
                    logger.error(f"backend did not stop within {self.shutdown_timeout_s}s of SIGTERM")
                seconds = time.monotonic() - start
                leftover = self._wait_group_empty(pgid, grace_s=3.0)
                if leftover or not graceful:
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(pgid, signal.SIGKILL)
                    process.wait()
                    deadline = time.monotonic() + 5
                    while self._group_alive(pgid) and time.monotonic() < deadline:
                        time.sleep(0.1)
                report = ShutdownReport(
                    exit_code=process.returncode,
                    seconds=seconds,
                    graceful=graceful,
                    leftover_killed=leftover,
                )
        finally:
            self._stopped = report
            if self._lifeline_write is not None:
                os.close(self._lifeline_write)
                self._lifeline_write = None
            with contextlib.suppress(Exception):
                self._registry.stop()
            if self._static_symlink is not None:
                self._static_symlink.unlink(missing_ok=True)
        return report

    def kill_now(self) -> None:
        """Hard kill of the process group, for the suite deadline."""
        if self._process is not None:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(self._process.pid, signal.SIGKILL)

    def cleanup_workdir(self) -> None:
        shutil.rmtree(self.workdir, ignore_errors=True)
