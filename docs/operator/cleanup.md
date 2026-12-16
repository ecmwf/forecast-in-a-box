# Cleanup

This documents what the Operator should know and configure, to prevent FIAB occupying too much disk space.
There are two independent periodic cleaners, each owning a different location: the [database cleaner](#database-cleaner) for the jobs database, and the [log rotation](#log-rotation) for the log directory.
Their settings live in the `backend` section of the config, see [Tuning and Configuration](../tuningAndConfiguration.md) for how config values are provided.

## Database cleaner

A background thread deletes rows of the jobs database which are no longer needed.
The first pass happens 3 hours after backend start, then every 3 hours, or on demand via `POST /api/v1/admin/triggerCleanup` (admin only; observe in `GET /status` under `concurrency.threads.database-cleaner`).
The cleaner works in categories which run in sequence, each deleting rows by its own criterion and logging the number of deleted rows.
A failure of one category is logged and does not prevent the following categories or the next passes.

| Category | Deletes | Setting under `backend.db_cleaner` |
| --- | --- | --- |
| `OldRuns` | runs which are not part of an experiment, are in a terminal state (`completed`, `failed`, `stopped`), and were created more than the given number of days ago | `old_runs.max_run_age_days` (default `30`) |
| `OldExperimentRuns` | for each experiment, all terminal runs except the given number of newest ones | `old_experiment_runs.max_runs_per_experiment` (default `100`) |
| `OrphanedExperiments` | experiment definition versions which are not the latest version of their experiment and which no run refers to | none |
| `OrphanedBlueprints` | blueprint versions which are not the latest version of their blueprint and which no run or experiment definition refers to | none |
| `OrphanedRunOutputs` | cached run outputs larger than 2 kB, whose run no longer exists | none |
| `IncrementalVacuum` | nothing; returns freed pages of the database file to the filesystem, up to 4096 pages (16 MB) per pass, so the file shrinks gradually after deletions | none |

The last two categories only delete what is left behind once the runs or experiments referring to it are gone, hence an old version disappears one or more passes after its last run does.
The database file is created with `auto_vacuum = INCREMENTAL`; a database file created by an older version keeps the setting it has, and `IncrementalVacuum` then does nothing.
Runs are matched regardless of who created them.
Environment variable form of the settings is, for example, `fiab__backend__db_cleaner__old_runs__max_run_age_days=14`.

### Cached run outputs

Outputs of runs of type text/plain, png and svg are cached in the jobs database, so they stay available after the gateway forgets the job.
An output is cached all or nothing: if its size exceeds `db.cached_output_max_size_kb` (default `1024`), it is not cached at all.
This is a setting of the top-level `db` config section, not of `backend`; the environment variable form is `fiab__db__cached_output_max_size_kb=2048`.

## Log rotation

The backend periodically deletes old entries from the log directory: first pass 20 minutes after backend start, then every 6 hours, or on demand via `POST /api/v1/admin/triggerLogRotation` (admin only; observe in `GET /status` under `concurrency.threads.log-rotation`). The log directory is `backend.logs.directory` (default `<fiab root>/logs`). Two further settings under `backend.logs` apply, `null` disables a rule:

* `max_age_days` (default `7`) -- entries not modified for longer are deleted,
* `max_entity_count` (default `1024`) -- upper bound on the number of entries, oldest are deleted first.

Never deleted: the log of the current backend, the log of the currently connected local gateway, directories of unfinished jobs (including those in `unknown` status), directories of live lenses, and anything of another backend launch modified within the last hour. Foreign entries in the directory are never touched. The log file of the current backend is not size-bounded, and logs of remote gateways are not rotated.
