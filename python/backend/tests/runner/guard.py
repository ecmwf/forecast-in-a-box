"""Process-group guard: runs a command as its child and takes the whole process group down when the owner vanishes.

Started by the supervisor as the leader of a new session, so that the guard, the command and all descendants of it
share one process group. The guard holds the read end of a pipe whose write end the supervisor keeps. When the
supervisor dies for any reason the pipe reaches EOF and the guard sends SIGKILL to the whole group. SIGTERM sent to
the guard is forwarded to the command, and the guard exits with the exit code of the command.

The `FIAB_ROOT` of the command is passed to the guard as `FIAB_SERVICE_ROOT`, because the backend entrypoint stops every other process with the same executable and `FIAB_ROOT`, which would include the guard.

Depends on the standard library only, and is executed by path.
"""

import os
import signal
import subprocess
import sys
import threading

ROOT_VAR = "FIAB_SERVICE_ROOT"


def _watch_lifeline(fd: int) -> None:
    while os.read(fd, 1024):
        pass
    os.killpg(os.getpgrp(), signal.SIGKILL)


def main() -> int:
    lifeline_fd = int(sys.argv[1])
    command = sys.argv[2:]
    threading.Thread(target=_watch_lifeline, args=(lifeline_fd,), daemon=True).start()
    child_env = dict(os.environ)
    child_env["FIAB_ROOT"] = child_env.pop(ROOT_VAR)
    child = subprocess.Popen(command, env=child_env)

    def forward(signo: int, _frame: object) -> None:
        if child.poll() is None:
            child.send_signal(signo)

    signal.signal(signal.SIGTERM, forward)
    signal.signal(signal.SIGINT, forward)
    while True:
        try:
            return child.wait()
        except KeyboardInterrupt:
            continue


if __name__ == "__main__":
    sys.exit(main())
