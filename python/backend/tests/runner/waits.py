"""Deadline-based polling."""

import time
from collections.abc import Callable
from typing import Any


class WaitTimeout(AssertionError):
    """Raised by `retry_until` when the deadline passes without a success."""


def retry_until(
    do_action: Callable[[], Any],
    verify_ok: Callable[[Any], Any],
    *,
    deadline_s: float = 10.0,
    poll_initial_s: float = 0.1,
    poll_max_s: float = 1.0,
    tolerate: tuple[type[Exception], ...] = (),
    error_msg: str = "deadline exceeded",
) -> Any:
    """Calls `do_action()` and passes the result to `verify_ok`, until the latter returns something other than None.

    `verify_ok` returns None for "not yet", raises to signal a hard error, or returns the success value which is then
    returned. Exceptions of the `tolerate` types raised by either callable count as "not yet". The polling interval
    starts at `poll_initial_s` and grows by a factor of 1.5 up to `poll_max_s`. The deadline is measured from the call,
    and a last attempt is always made at or after it. Raises `WaitTimeout` when the deadline passes.
    """
    deadline = time.monotonic() + deadline_s
    poll = poll_initial_s
    while True:
        try:
            ok = verify_ok(do_action())
        except tolerate:
            ok = None
        if ok is not None:
            return ok
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise WaitTimeout(f"{error_msg} (deadline {deadline_s}s)")
        time.sleep(min(poll, remaining))
        poll = min(poll * 1.5, poll_max_s)
