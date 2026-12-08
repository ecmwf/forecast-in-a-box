# Log Persistence -- Open Questions

Collects the outstanding and newly arisen questions for the log persistence series:

* `logPersistence-01-adminSettings-spec.md`
* `logPersistence-02-gatewayId-spec.md`
* `logPersistence-03a-cascadeLoggingPaths-spec.md`
* `logPersistence-03b-logUnification-spec.md`
* `logPersistence-04-logRotation-spec.md`

All answers from the previous review rounds are incorporated into the specs. The specs are written as final; each question below names the decision the spec currently takes, so a "yes" requires no spec change.

## Stage 02 -- gateway id

* **User experience of the broken `job.db`.** Without a migration, the first run query after the upgrade fails with `no such column: run.cascade_gateway_id`, likely surfacing as 500s on the run/experiment pages rather than at startup. Spec covers it with a release note and a troubleshooting entry only. Should the backend instead detect the old schema at startup (column `cascade_proc` present in `run`) and refuse to start with an explicit "delete job.db" message? That would be a small check in `schemata/jobs.py::create_db_and_tables`, still not a migration.
Response: no fancy support for stale databases, it is fine to crash with a 500 on the first query

## Stage 03a -- cascade logging paths

* **Template must contain `{hostAndRole}`.** Spec validates that `job_path_template` contains `{hostAndRole}` (otherwise all processes of a job would write into the same files); `{jobId}` and `{createdAt}` are optional, so standalone `cascade.main local` runs (no gateway, hence no job id) can use a template like `/logs/{hostAndRole}`. OK?
Response: ok

* **Gateway log uniqueness.** With a fixed `gateway_path`, cascade no longer adds its own timestamp to the gateway log name (`roleLoggingStr` is removed); a deployer reusing the same `gateway_path` across gateway restarts gets one appended file. Forecastbox passes a unique path per launch. You earlier agreed to a gateway `createdAt`; with no template for the gateway it has no place anymore. OK to drop it?
Response: hm ok, lets actually keep it simpler/more unified, turn the gateway logging path to template, and have forecastbox utilize it with `createdAt`, meaning the gateway itself is responsible for imputing it there. That would be safer with gateway path reusal. No need to worry about conflicts, appened file is not a huge deal because we still have proc id typically in the log lines, ie, we still would be able to distinguish which is which

## Stage 03b -- log unification

* **Remote log root.** Spec uses `startup_params.cascade_logging_base` as the root on the remote host, defaulting to `/tmp/fiabLogs` (not `~/.fiab/logs`: the local default is an absolute path expanded on the backend host, which generally does not exist on the remote host, and cascade does not expand `~`). The remote process output goes to `gateway-<G>-<B>.stdouterr.txt` next to the gateway log. OK?
Response: ok
