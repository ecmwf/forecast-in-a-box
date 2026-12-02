"""The per-scenario context handed to `run(ctx)`."""

import contextlib
import logging
import threading
import time
import traceback
import uuid
from collections.abc import Callable, Generator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from .http import login, make_client, register
from .spec import ScenarioSpec
from .waits import retry_until


@dataclass(frozen=True, eq=True, slots=True)
class Environment:
    """What the runner knows about the backend under test. `admin_*` are None when no admin is available."""

    base_url: str
    user_email_domain: str = "somewhere.org"
    admin_email: str | None = None
    admin_password: str | None = None


@dataclass(frozen=True, eq=True, slots=True)
class StepResult:
    name: str
    duration_s: float
    ok: bool


class ScenarioContext:
    """Gives a scenario its own identity, clients, tmpdir, logger, steps and wait helper.

    The user is freshly registered on first access of `user`. `admin` is available only if declared in the spec.
    Clients are closed by `close`.
    """

    def __init__(self, spec: ScenarioSpec, env: Environment, tmpdir: Path, run_label: str) -> None:
        self.spec = spec
        self.env = env
        self.tmpdir = tmpdir
        self.run_label = run_label
        self.log = logging.getLogger(f"scenario.{run_label}")
        self.steps: list[StepResult] = []
        self.current_step: str | None = None
        self._lock = threading.Lock()
        self._clients: list[httpx.Client] = []
        self._user: httpx.Client | None = None
        self._admin: httpx.Client | None = None
        suffix = uuid.uuid4().hex[:8]
        self.user_email = f"scn-{spec.name.replace('_', '-')}-{suffix}@{env.user_email_domain}"
        self.user_password = f"pw-{uuid.uuid4().hex}"

    def anonymous(self) -> httpx.Client:
        """A new client without any credentials."""
        client = make_client(self.env.base_url)
        with self._lock:
            self._clients.append(client)
        return client

    @property
    def user(self) -> httpx.Client:
        if "user" not in self.spec.roles:
            raise RuntimeError(f"scenario {self.spec.name} did not declare the user role")
        if self._user is None:
            registrar = self.anonymous()
            register(registrar, self.user_email, self.user_password)
            self._user = self.anonymous()
            login(self._user, self.user_email, self.user_password)
        return self._user

    @property
    def admin(self) -> httpx.Client:
        if "admin" not in self.spec.roles:
            raise RuntimeError(f"scenario {self.spec.name} did not declare the admin role")
        if self.env.admin_email is None or self.env.admin_password is None:
            raise RuntimeError("no admin credentials are available")
        if self._admin is None:
            self._admin = self.anonymous()
            login(self._admin, self.env.admin_email, self.env.admin_password)
        return self._admin

    @contextlib.contextmanager
    def step(self, name: str) -> Generator[None, None, None]:
        """Names a stage of the journey. The first failing step ends the scenario, with the step name attached to the error."""
        if self.current_step is not None:
            raise RuntimeError(f"step {name!r} started inside step {self.current_step!r}")
        self.current_step = name
        self.log.info(f"step: {name}")
        start = time.monotonic()
        try:
            yield
        except BaseException as e:
            self.steps.append(StepResult(name, time.monotonic() - start, False))
            e.add_note(f"in step {name!r}")
            raise
        else:
            self.steps.append(StepResult(name, time.monotonic() - start, True))
        finally:
            self.current_step = None

    def wait_until(
        self,
        do_action: Callable[[], Any],
        verify_ok: Callable[[Any], Any],
        *,
        deadline_s: float,
        what: str,
        poll_max_s: float = 1.0,
        tolerate: tuple[type[Exception], ...] = (httpx.TimeoutException,),
    ) -> Any:
        """Deadline-based polling, see `waits.retry_until`. Read timeouts count as "not yet" by default."""
        return retry_until(do_action, verify_ok, deadline_s=deadline_s, poll_max_s=poll_max_s, tolerate=tolerate, error_msg=what)

    def close(self) -> None:
        with self._lock:
            clients, self._clients = self._clients, []
        for client in clients:
            try:
                client.close()
            except Exception:
                self.log.warning(f"failed to close client: {traceback.format_exc()}")
