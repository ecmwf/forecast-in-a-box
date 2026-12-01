"""Post-suite health audit, reported as a result in its own right.

Checks that need only the api (`audit_live`) work against any backend. Checks of the shutdown (`audit_shutdown`)
need a supervised backend. Scanning the backend log for error lines is not implemented.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass

import httpx

from .context import StepResult
from .http import make_client
from .results import ScenarioResult

AUDIT_NAME = "health_audit"
MAX_GRACEFUL_SHUTDOWN_S = 20.0


@dataclass(frozen=True, eq=True, slots=True)
class ShutdownFacts:
    """What the supervisor observed while stopping the backend. Kept independent of the supervisor module."""

    exit_code: int | None
    seconds: float
    graceful: bool
    leftover_killed: bool


def _live_checks(status: dict) -> list[tuple[str, Callable[[], None]]]:
    concurrency = status["concurrency"]

    def no_monitored_failures() -> None:
        failures = concurrency["monitored_failures"]
        assert not failures, f"execution manager recorded {len(failures)} monitored failure(s): {failures}"

    def threads_alive() -> None:
        dead = [name for name, thread in concurrency["threads"].items() if not thread["alive"]]
        assert not dead, f"managed threads not alive: {dead}"
        uncaught = {n: t["uncaught_exception"] for n, t in concurrency["threads"].items() if t["uncaught_exception"]}
        assert not uncaught, f"managed threads with uncaught exceptions: {uncaught}"

    def manager_healthy() -> None:
        assert concurrency["healthy"] is True, f"execution manager reports unhealthy: {concurrency}"

    return [
        ("status reports no monitored failures", no_monitored_failures),
        ("all managed threads are alive", threads_alive),
        ("execution manager is healthy", manager_healthy),
    ]


def _shutdown_checks(facts: ShutdownFacts) -> list[tuple[str, Callable[[], None]]]:
    def stopped_in_time() -> None:
        assert facts.graceful, "backend did not stop after SIGTERM within the allowed time"
        assert facts.seconds <= MAX_GRACEFUL_SHUTDOWN_S, f"shutdown took {facts.seconds:.1f}s, limit {MAX_GRACEFUL_SHUTDOWN_S}s"

    def exit_code_zero() -> None:
        assert facts.exit_code == 0, f"backend exit code {facts.exit_code}"

    def group_empty() -> None:
        assert not facts.leftover_killed, "processes were left in the backend process group after shutdown"

    return [
        ("shutdown completes in time", stopped_in_time),
        ("shutdown exit code is 0", exit_code_zero),
        ("process group is empty after shutdown", group_empty),
    ]


def _evaluate(checks: list[tuple[str, Callable[[], None]]]) -> list[tuple[StepResult, str | None]]:
    outcome = []
    for name, check in checks:
        start = time.monotonic()
        try:
            check()
            outcome.append((StepResult(name, time.monotonic() - start, True), None))
        except AssertionError as e:
            outcome.append((StepResult(name, time.monotonic() - start, False), str(e)))
    return outcome


def audit(base_url: str, shutdown: Callable[[], ShutdownFacts | None]) -> ScenarioResult:
    """Runs the live checks, then calls `shutdown` (which stops the backend, or returns None if there is nothing to stop) and checks it."""
    start = time.monotonic()
    checks: list[tuple[str, Callable[[], None]]] = []
    try:
        with make_client(base_url, timeout_s=10) as client:
            response = client.get("/status")
            response.raise_for_status()
            checks += _live_checks(response.json())
    except (httpx.HTTPError, KeyError) as e:
        error = f"status unavailable: {e!r}"

        def unavailable() -> None:
            raise AssertionError(error)

        checks.append(("status is available", unavailable))
    facts = shutdown()
    if facts is not None:
        checks += _shutdown_checks(facts)
    outcome = _evaluate(checks)
    failed = [(step, msg) for step, msg in outcome if not step.ok]
    return ScenarioResult(
        name=AUDIT_NAME,
        status="failed" if failed else "passed",
        duration_s=time.monotonic() - start,
        exclusive=True,
        steps=tuple(step for step, _ in outcome),
        failing_step=failed[0][0].name if failed else None,
        error="\n".join(f"{step.name}: {msg}" for step, msg in failed) or None,
    )
