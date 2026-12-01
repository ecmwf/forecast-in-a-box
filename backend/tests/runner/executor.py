"""Execution of scenarios: shared ones concurrently on worker threads, then exclusive ones serially.

Each scenario has a deadline enforced by a watchdog: on overrun the scenario is marked as timed out and the stacks
of all threads are dumped, but the thread itself is left running (a thread cannot be killed) and replaced by a new
worker so the concurrency is retained.
"""

import collections
import faulthandler
import logging
import random
import shutil
import sys
import threading
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path

from .context import Environment, ScenarioContext
from .results import ScenarioResult
from .spec import Scenario

logger = logging.getLogger("runner")
_WATCHDOG_TICK_S = 0.2


@dataclass(eq=False)
class _Run:
    scenario: Scenario
    label: str
    ctx: ScenarioContext
    started: float = 0.0
    result: ScenarioResult | None = None
    abandoned: bool = False


@dataclass(eq=False)
class _Phase:
    pending: collections.deque[_Run]
    lock: threading.Lock = field(default_factory=threading.Lock)
    running: list[_Run] = field(default_factory=list)
    finished: list[_Run] = field(default_factory=list)
    total: int = 0


def _finish(phase: _Phase, run: _Run, result: ScenarioResult) -> bool:
    """Records the result unless one is already there. Returns whether this call was the one that recorded it."""
    with phase.lock:
        if run.result is not None:
            return False
        run.result = result
        if run in phase.running:
            phase.running.remove(run)
        phase.finished.append(run)
        return True


def _execute(phase: _Phase, run: _Run, keep_tmpdirs: bool) -> None:
    ctx = run.ctx
    start = run.started
    exclusive = run.scenario.spec.exclusive
    try:
        run.scenario.run(ctx)
        result = ScenarioResult(run.label, "passed", time.monotonic() - start, exclusive, tuple(ctx.steps))
    except BaseException as e:
        failing = next((s.name for s in reversed(ctx.steps) if not s.ok), None)
        text = "".join(traceback.format_exception(e))
        result = ScenarioResult(run.label, "failed", time.monotonic() - start, exclusive, tuple(ctx.steps), failing, text)
    finally:
        ctx.close()
    if _finish(phase, run, result):
        marker = "PASSED" if result.status == "passed" else f"FAILED (step: {result.failing_step})"
        logger.info(f"scenario {run.label} {marker} in {result.duration_s:.1f}s")
    if not keep_tmpdirs:
        shutil.rmtree(ctx.tmpdir, ignore_errors=True)


def _worker(phase: _Phase, keep_tmpdirs: bool) -> None:
    while True:
        with phase.lock:
            if not phase.pending:
                return
            run = phase.pending.popleft()
            run.started = time.monotonic()
            phase.running.append(run)
        logger.info(f"scenario {run.label} started")
        _execute(phase, run, keep_tmpdirs)
        if run.abandoned:
            return


def _run_phase(runs: list[_Run], workers: int, keep_tmpdirs: bool) -> list[ScenarioResult]:
    phase = _Phase(pending=collections.deque(runs), total=len(runs))

    def spawn() -> None:
        threading.Thread(target=_worker, args=(phase, keep_tmpdirs), name=f"worker-{len(runs)}", daemon=True).start()

    for _ in range(min(workers, len(runs))):
        spawn()
    while True:
        time.sleep(_WATCHDOG_TICK_S)
        now = time.monotonic()
        with phase.lock:
            if len(phase.finished) >= phase.total:
                break
            overrun = [r for r in phase.running if now - r.started > r.scenario.spec.timeout_s]
        for run in overrun:
            failing = run.ctx.current_step
            result = ScenarioResult(
                run.label,
                "timeout",
                now - run.started,
                run.scenario.spec.exclusive,
                tuple(run.ctx.steps),
                failing,
                f"scenario exceeded its deadline of {run.scenario.spec.timeout_s}s",
            )
            if _finish(phase, run, result):
                run.abandoned = True
                logger.error(f"scenario {run.label} TIMED OUT after {run.scenario.spec.timeout_s}s (step: {failing}), dumping all stacks")
                faulthandler.dump_traceback(file=sys.stderr, all_threads=True)
                with phase.lock:
                    has_pending = bool(phase.pending)
                if has_pending:
                    spawn()
    return [r.result for r in phase.finished if r.result is not None]


def run_scenarios(
    scenarios: list[Scenario],
    env: Environment,
    workers: int,
    workdir: Path,
    *,
    repeat: int = 1,
    shuffle_seed: int | None = None,
    keep_tmpdirs: bool = False,
) -> list[ScenarioResult]:
    """Runs all shared scenarios concurrently on `workers` threads, then all exclusive ones one after another.

    With `repeat` above 1 each scenario is run that many times, labelled `name#k`. With a `shuffle_seed` the order of
    submission within each phase is shuffled.
    """
    labelled: list[tuple[Scenario, str]] = []
    for scenario in scenarios:
        for k in range(repeat):
            labelled.append((scenario, scenario.spec.name if repeat == 1 else f"{scenario.spec.name}#{k + 1}"))
    if shuffle_seed is not None:
        random.Random(shuffle_seed).shuffle(labelled)

    def make_runs(exclusive: bool) -> list[_Run]:
        runs = []
        for scenario, label in labelled:
            if scenario.spec.exclusive != exclusive:
                continue
            tmpdir = workdir / "scenarios" / label.replace("#", "-")
            tmpdir.mkdir(parents=True, exist_ok=True)
            runs.append(_Run(scenario, label, ScenarioContext(scenario.spec, env, tmpdir, label)))
        return runs

    results: list[ScenarioResult] = []
    shared = make_runs(False)
    if shared:
        logger.info(f"shared phase: {len(shared)} scenario run(s) on {workers} worker(s)")
        results += _run_phase(shared, workers, keep_tmpdirs)
    exclusive = make_runs(True)
    if exclusive:
        logger.info(f"exclusive phase: {len(exclusive)} scenario run(s), serially")
        results += _run_phase(exclusive, 1, keep_tmpdirs)
    return results
