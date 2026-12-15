# Troubleshooting
This document collects a list of frequently encountered issues, grouped by category & optionally tagged by platform (**[macos]** or **[linux]** or **[containers]**).
Additionally, there is a general-purpose guideline on [how to get logs](#how-to-get-logs).

## Installation

* **[macOS]** You may need to install `fftw` first, if using older versions of the `atlas` library in the workflows.
* If you get `Cache is currently in-use, waiting for other uv process to finish` when running `fiab.sh`: this means there is another `uv` process running or hanging on your system. You can either:
  1. locate and terminate the process (this applies when explicitly using `uv` elsewhere),
  2. run `uv cache prune --force` (this applies when not aware of `uv` being executed), then re-run your `fiab.sh`.
* **[macOS]** `Library not loaded: /opt/homebrew/opt/fftw/lib/libfftw3.3.dylib` -- run `brew install fftw` (or wait for this to get fixed on Mac)
* unpickle issue with `pathlib._local` -- use python3.12+

## Network and browser

* **[macOS]** If the server is not getting any remote traffic, i.e. no packets flowing outside the HTTP connection although curling from localhost works (meaning not a firewall problem) -- make sure the device has the dialog `allow application Python to receive network traffic` approved.
* `69:77: execution error: Can't get application "chrome". (-1728)` -- set `launch_browser = false` in the `[backend]` section of `config.toml`, or export `fiab__backend__launch_browser=False`, or install any browser on the machine. The key is `backend.launch_browser`; older notes referred to `general.launch_browser`, which does not exist.

## Runtime and executors

* `ExecutorFailure(host='h0', detail="ValueError('process on h0.w0 failed to terminate correctly: 1814799 -> -11')")` -- this is likely due to venv incompatibility, for example when submittiing a different venv from that which executors are using, leading to unstable cloudpickle behaviour. Make sure the venvs are the same, or use JobInstances without cloudpickle.
* **[macOS]** `zmq.error.ZMQError: Operation not supported by device` -- issue with incorrect self-host detection, should be covered by cascade's platform module
* **[Linux] [containers]** `CascadeUserError('host=h0; process on h0.w0 failed to terminate correctly: 1859 -> -7')` -- the `-7` stands for `SIGBUS`, which often (though not always) suggests lack of `/dev/shm` memory, which is used by both cascade itself and by particular libraries such as `torch`. If you would see `df -h /dev/shm` returning particularly low values (like megabytes), ramp it up significantly (see for example `deployment/v2/justfile` for how we execute docker with extra shm)
* `sqlite3.OperationalError` pertaining to the datbase schema, surfacing as a 500 on run queries, for example `sqlite3.OperationalError: no such column: run.cascade_gateway_id`  -- the `job.db` file was created by an older version that is not compatible with the current backend (in the concrete example, runs stored `cascade_proc` instead of `cascade_gateway_id`). Since there is currently no migration; delete `job.db` so that it is automatically recreated on the next run (you will lose all history though). Alternatively, you can do the `fiab.sh`-based reinstall (or `just dev`-based reinstall if you work directly with the repository). If you don't want to lose history, you need to downgrate the backend explicitly.


## Model checkpoints

* `ValueError(TaskFailure(worker=h0.w1, task='run_as_earthkit:97b3503430ebbc42fec29533c043672907647970346c53cce4f4fa8d53f27fc0', detail='AttributeError("module \'torch.mps\' has no attribute \'current_device\'")'))` and similar -- model hardcodes CUDA. Make sure you have sufficiently high versions of the anemoi stack
  * Similarly, `ModuleNotFoundError: No module named 'flash_attn'` is a sign of a non-portable checkpoint
* something like `cannot install anemoi-models-x.y.z.local1` -- model was trained with local modifications that aren't on pypi
* `ValueError: ExecutorFailure(host='h0', detail="ValueError('process on h0.w0 failed to terminate correctly: 2488 -> -6')")` -- this *could* mean incompatible versions, e.g. model checkpoint being pickled with torch geometric < 2.4 but unpickled with >= 2.4, or being pickled multiple times in a forked process -- if you are on macOS, preferably don't use fork/forkserver in combination with torch, even with the disable safety envar set to true (fiab by default only spawns on macOS)
  * **[macOS]** A similar error caused by fork/forkserver manifests as ` ValueError: {'progress': '0.00', 'status': 'errored', 'created_at': '2025-08-06 13:50:02.147142', 'error': 'ValueError(TaskFailure(worker=h0.w5, task=\'run_as_earthkit:bcc898d809ec13faed614e3f64f10158a1f9e2b65ad7ef18114e2096c62b0002\', detail="SyntaxError(\'Compiler encountered XPC_ERROR_CONNECTION_INVALID (is the OS shutting down?)\')"))'}`

## File systems
* **[containers]** cascade jobs refuse to proceed past venv creation -- have a look at `/tmp`, there could be too many files created by cascade/fiab. Delete them all. This happens when you have a long running container which does not have `/tmp` cleanup executed regularly.

## How to get logs

Often you get `TaskFailure(detail="something went wrong but there are no details", worker="h0.w1")` in the logs, but not the stack trace itself.
This is because executor logs don't go to the stdout generally -- only the fiab server logs end up there.
To get the full stacktrace and full history, you can either:
1. call the logs endpoint, `api/v1/run/logs?run_id=<id>`, which will return you a zip file with the logs relevant to that run (this is useful for pair debugging),
2. pick the logs from the file system -- all logs of all backend launches live in `~/.fiab/logs` (or `$FIAB_ROOT/logs`, or the directory configured as `backend.logs.directory`, env form `fiab__backend__logs__directory`). At start the backend logs a line `logging into <directory> as backend <backendId>`,
3. export `FIAB_LOGSTDOUT=yea` before you start your fiab process -- then the gateway and jobs do not log into files, but everything will be in the stdout.

The log directory contains only the following top-level entries, each named with the ids needed to find it later (`<backendId>` and the timestamps are UTC in the form `YYYYmmddTHHMMSSZ`):

| Entry | Name | Content |
|---|---|---|
| backend log | `backend-<backendId>.logs.txt` | the backend process, including output of installers and tunnels |
| gateway log | `gateway-<gatewayLaunchTime>-<backendId>.logs.txt` | the local gateway |
| job directory | `job-<jobCreationTime>-<jobId>-<backendId>/` | `controller.controller.logs.txt`, `host_<i>.executor.logs.txt`, `host_<i>.shm.logs.txt`, `host_<i>.dsr.logs.txt`, `host_<i>.worker_<w>.{logs,stdout,stderr}.txt` |
| lens directory | `lens-<lensInstanceId>-<backendId>/` | `stdout.txt`, `stderr.txt` |

To find the directory of a job, use `ls ~/.fiab/logs | grep <jobId>`. The `<backendId>` in a gateway or job name is that of the backend launch which started the gateway. Remote gateways log into the same layout on the remote host, under `cascade_logging_base` (default `/tmp/fiabLogs`), and are not bundled by the logs endpoint.

### Log rotation

The backend periodically deletes old entries from the log directory: first pass 20 minutes after backend start, then every 6 hours, or on demand via `POST /api/v1/admin/triggerLogRotation` (admin only; observe in `GET /status` under `concurrency.threads.log-rotation`). Two settings under `backend.logs` apply, `null` disables a rule:

* `max_age_days` (default `7`) -- entries not modified for longer are deleted,
* `max_entity_count` (default `1024`) -- upper bound on the number of entries, oldest are deleted first.

Never deleted: the log of the current backend, the log of the currently connected local gateway, directories of unfinished jobs (including those in `unknown` status), directories of live lenses, and anything of another backend launch modified within the last hour. Foreign entries in the directory are never touched. The log file of the current backend is not size-bounded, and logs of remote gateways are not rotated.

Note: A large amount of logs may be produced, which may hinder option 3. The file-based logging separates logs from controller, gateway, executors, etc. In this example we would find the stacktrace in the job directory, in the file with `host_0.worker_1` in name, though in some cases logs of the controller or other workers may be relevant as well.
