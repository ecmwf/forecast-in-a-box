"""Command line entrypoint: `python -m tests.runner`, run from the `backend` directory (see `just test-service`)."""

import argparse
import faulthandler
import logging
import os
import signal
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from .audit import AUDIT_NAME, ShutdownFacts, audit
from .context import Environment
from .discovery import DiscoveryError, discover, select
from .executor import run_scenarios
from .report import failure_details, summary_table, write_junit
from .results import ScenarioResult
from .spec import Scenario

if TYPE_CHECKING:
    from .supervisor import BackendSupervisor

logger = logging.getLogger("runner")
DEFAULT_SCENARIOS = Path(__file__).resolve().parent.parent / "service"


def _parse(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="tests.runner", description="Runs backend service scenarios against one backend instance.")
    parser.add_argument("--scenarios", type=Path, default=DEFAULT_SCENARIOS, help="directory with scenario modules")
    parser.add_argument("--pattern", default="scenario_*.py", help="glob of scenario module file names")
    parser.add_argument("-k", dest="keyword", default=None, help="scenario name substring, or glob if it contains wildcards")
    parser.add_argument("--tag", action="append", default=[], help="run only scenarios having this tag, repeatable")
    parser.add_argument("--workers", type=int, default=4, help="concurrency of the shared phase")
    parser.add_argument("--repeat", type=int, default=1, help="run each selected scenario this many times")
    parser.add_argument("--shuffle", action="store_true", help="shuffle the submission order")
    parser.add_argument("--seed", type=int, default=None, help="seed of --shuffle, random if absent")
    parser.add_argument("--list", action="store_true", help="print the scenario catalogue and exit")
    parser.add_argument("--url", default=None, help="attach to a running backend (base url without /api/v1) instead of starting one")
    parser.add_argument("--admin-email", default=os.environ.get("FIAB_SERVICE_ADMIN_EMAIL"), help="admin credentials in attach mode")
    parser.add_argument("--admin-password", default=os.environ.get("FIAB_SERVICE_ADMIN_PASSWORD"), help="admin credentials in attach mode")
    parser.add_argument("--allow-exclusive", action="store_true", help="in attach mode, also run exclusive scenarios")
    parser.add_argument("--suite-timeout", type=float, default=600.0, help="hard deadline of the whole run in seconds")
    parser.add_argument("--junit", type=Path, default=None, help="write junit xml to this path")
    parser.add_argument("--keep-workdir", action="store_true", help="do not delete the working directory of a supervised backend")
    return parser.parse_args(argv)


def _print_catalogue(scenarios: list[Scenario]) -> None:
    for s in sorted(scenarios, key=lambda s: (s.spec.exclusive, s.spec.name)):
        kind = "exclusive" if s.spec.exclusive else "shared"
        print(f"{s.spec.name}  [{kind}]  tags={sorted(s.spec.tags)}  timeout={s.spec.timeout_s:.0f}s")
        print(f"    actors: {', '.join(sorted(s.header.actors))}")
        print(f"    covers: {', '.join(s.header.covers)}")
        print(f"    journey: {s.header.journey}")


def _install_suite_deadline(seconds: float, hard_kill: Callable[[], None] | None) -> None:
    def expire() -> None:
        logger.error(f"suite deadline of {seconds}s exceeded, killing the backend and exiting")
        faulthandler.dump_traceback(file=sys.stderr, all_threads=True)
        if hard_kill is not None:
            hard_kill()
        sys.stderr.flush()
        os._exit(3)

    timer = threading.Timer(seconds, expire)
    timer.daemon = True
    timer.start()


def _sigterm_to_exit(_signo: int, _frame: object) -> None:
    raise SystemExit(143)


def main(argv: list[str] | None = None) -> int:
    args = _parse(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(threadName)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    try:
        scenarios = discover(args.scenarios, args.pattern)
    except DiscoveryError as e:
        logger.error(str(e))
        return 2
    selected = select(scenarios, args.keyword, frozenset(args.tag))
    if args.list:
        _print_catalogue(selected)
        return 0
    if args.url is not None and not args.allow_exclusive:
        skipped = [s.spec.name for s in selected if s.spec.exclusive]
        if skipped:
            logger.warning(f"attach mode: not running exclusive scenarios {skipped}, use --allow-exclusive")
        selected = [s for s in selected if not s.spec.exclusive]
    if not selected:
        logger.error("no scenarios selected")
        return 2
    logger.info(f"selected scenarios: {[s.spec.name for s in selected]}")

    signal.signal(signal.SIGTERM, _sigterm_to_exit)
    supervisor: BackendSupervisor | None = None
    results: list[ScenarioResult] = []
    try:
        if args.url is None:
            # imported here as the supervisor needs psutil and forecastbox, which attach mode (eg largeE2E) must not require
            from . import supervisor as supervisor_module  # noqa: PLC0415

            supervisor = supervisor_module.BackendSupervisor(max_concurrent_jobs=args.workers)
            _install_suite_deadline(args.suite_timeout, supervisor.kill_now)
            supervisor.start()
            env = supervisor.environment
            workdir = supervisor.workdir
        else:
            _install_suite_deadline(args.suite_timeout, None)
            env = Environment(base_url=args.url, admin_email=args.admin_email, admin_password=args.admin_password)
            workdir = Path(os.environ.get("TMPDIR", "/tmp")) / f"fiab-service-attach-{os.getpid()}"
            workdir.mkdir(parents=True, exist_ok=True)
        seed = (args.seed if args.seed is not None else int.from_bytes(os.urandom(2))) if args.shuffle else None
        if seed is not None:
            logger.info(f"shuffle seed: {seed}")
        results = run_scenarios(selected, env, args.workers, workdir, repeat=args.repeat, shuffle_seed=seed)
        logger.info("running the health audit")

        def shutdown() -> ShutdownFacts | None:
            if supervisor is None:
                return None
            report = supervisor.stop()
            return ShutdownFacts(report.exit_code, report.seconds, report.graceful, report.leftover_killed)

        results.append(audit(env.base_url, shutdown))
    finally:
        if supervisor is not None:
            supervisor.stop()
    print()
    print(summary_table(results))
    details = failure_details(results)
    if details:
        print()
        print(details)
    failed = [r for r in results if r.status != "passed"]
    if args.junit is not None:
        write_junit(results, args.junit)
    if supervisor is not None:
        if failed or args.keep_workdir:
            print(f"\nbackend log and scenario files kept in {supervisor.workdir}")
        else:
            supervisor.cleanup_workdir()
    if failed:
        logger.error(f"{len(failed)} of {len(results)} result(s) not passed: {[r.name for r in failed]}")
        return 1
    logger.info(f"all {len(results)} result(s) passed, including {AUDIT_NAME}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
