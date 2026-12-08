# Log Persistence -- Open Questions

Collects the outstanding and newly arisen questions for the log persistence series:

* `logPersistence-01-adminSettings-spec.md`
* `logPersistence-02-gatewayId-spec.md`
* `logPersistence-03a-cascadeLoggingTemplates-spec.md`
* `logPersistence-03b-logUnification-spec.md`
* `logPersistence-04-logRotation-spec.md`

All answers from the previous review rounds are incorporated into the specs. The specs are written as final; each question below names the decision the spec currently takes, so a "yes" requires no spec change.

## Stage 01 -- admin settings

* **Config immutability not enforced.** Freezing the config models was assessed as not cheap: about 35 test sites mutate or monkeypatch the live config (integration `conftest.py`, `test_cascade.py`, `test_runtime.py`, `test_warmup.py`, ...). The spec lists it as a non-goal and documents the invariant only. OK, or do you want a separate follow-up task for it?
Response: ok, ignore

## Stage 02 -- gateway id

* **Remote (ssh, self-managed) gateway id.** You specified `localhost:<launchtime>` for local and `<hostname>:unmanaged` for unmanaged. Spec uses `<ssh hostname from cascade_url>:<launchtime>` for the remote gateway, since we launch it ourselves. OK?
Response: for remote self managed, yes, `${hostname}:${launchtime}` is perfect. We dont need to distinguish, on the db gateway id level / logs bundle level, whether its managed or unmanaged. It is currently distinguishable because of the `unamanaged` being in place of the launchtime, but that will eventually be replaced by the launchtime of unmanaged gateway too, that is fine.

* **Hostname for unmanaged gateways.** Spec takes it from the configured `cascade_url` (eg `tcp://gw.example.org:5555` -> `gw.example.org:unmanaged`), not from a DNS lookup or `socket.getfqdn()`. If the URL says `localhost`, the id is `localhost:unmanaged`, still distinct from local ids by the qualifier. OK?
Response: yeah this is fine.

* **In-place column rename.** Spec renames the column to `cascade_gateway_id` and adds a one-off, idempotent `ALTER TABLE run RENAME COLUMN cascade_proc TO cascade_gateway_id` in `schemata/jobs.py::create_db_and_tables`, so existing `job.db` files keep working. This is the first ad hoc migration in the codebase. Alternatives: no migration (existing databases fail on the first run query after upgrade; users would have to delete `job.db`), or wait for the migrations framework (`backend-db_migrations.md`). Go with the in-place rename?
Response: no migrations, users would have to delete job.db

* **Same-second uniqueness.** Without randomness, two gateway launches in the same second would collide; spec has the gateway service sleep until the next second in that case (and `init_log_session` does the same for backend ids, see 03b). OK?
Response: hmm -- with the gateway, it should be possible to prevent this in the `launch_gateway` method, where there is the gateway management lock -- so we could check if the previous gateway connection instance (which btw we must extend with the id!) has been launched in the current second and sleep(1) if yes. For the backend, I think we can live with that -- I don't think we can make it atomic anyway. But leave there a TODO about this race condition.


## Stage 03a -- cascade logging path templates

* **Missing keys.** Spec resolves keys without a value to the empty string and drops empty dot-separated segments of the final path component, so `{host}.{role}` gives `host_0.executor` for an executor and `controller` for the controller. Alternative: strict resolution (a missing key is an error), which forces separate templates per process kind. Is the lenient rule acceptable?
Response: lets keep it simple, and use a key hostAndRole, so that we dont need to specify for controller. Then we can treat missing key as an error, which is what we want. But we dont need separate template per process kind, we dont want that.

* **Separate gateway and job configs.** Your design has one `path_template`. The gateway's own log and the job logs need different shapes for us (`gateway-...` file vs `job-.../` directory), which one template cannot express, so the spec adds an optional `jobLoggingConfigSer` parameter to `serve` (defaulting to the gateway's own config). OK, or would you prefer a different mechanism (eg a second template field on `LoggingConfig`)?
Response: I think we dont need to template for gateway, therefore, lets have two fields on the LoggingConfig, one template for jobs, one path for gateway.

* **Gateway `createdAt`.** Spec sets `createdAt` for the gateway process to the gateway start time, so cascade-standalone deployers keep unique gateway logs across restarts via the template (replacing the current hard-coded local-time suffix). OK?
Response: ok

* **Distributed mode roles.** `main_dist` executors currently log under role `executor_<idx>`; spec switches them to host context `host_<idx>` with role `executor`, consistent with local mode. Any deployment relying on the old file names?
Response: this is correct change, no deployment relies on old names

* **Removing `path_base` outright.** Breaking change of the serialized logging CLI parameter. Are there cascade consumers besides forecastbox (eg troika or operational slurm setups passing `--loggingConfigSer`) that need a deprecation path instead?
Response: the breaking change is fine, no other deployment -- but there are integration tests within the cascade repo, those needs to be overall addressed in the context of this change

## Stage 03b -- log unification

* **Gateway log name without role.** Spec names the gateway log `gateway-<launchToken>-<backendId>.logs.txt` (template without `{role}`), instead of the earlier `...gateway.logs.txt`. OK?
Response: note the response about splitting template for jobs and path for the gateway, ie, and the name `gateway-<time>-<backendId>` should be it

* **Remote gateway adaptation.** The remote branch must move to templates because `path_base` disappears. Spec keeps the location (`<cascade_logging_base or /tmp/>fiabLogs<uuid>`) but makes it a directory containing `{createdAt}.{jobId}.{host}.{role}` files and `gwstdouterr`, instead of today's sibling files with a common prefix. OK, given remote logs are otherwise out of scope?
Response: note the response about splitting template for jobs and path for the gateway -- ideally remote gateway has no difference, ie, it follows these two configs. It just wont end up in the same directory as the backend as its remote, but locally on the host where it runs, it should follow the same structure

* **Validation vs creation.** Validation (main launcher, warmup) only checks without side effects (absolute; existing directory writable, or nearest existing ancestor writable); the backend creates the root at start and raises `LogDirectoryUnusable` on failure. OK?
Response: ok

## Stage 04 -- log rotation

* **Runs in status `unknown`.** `RunStatus` includes `unknown`. Spec protects job directories of every non-terminal run, where terminal is `completed`, `failed`, `stopped` (the set used by `domain/run/stop.py`). Hence job directories of runs stuck in `unknown` are never deleted. Should `unknown` count as terminal for rotation purposes?
Response: `unknown` should be protected, because `unknown` as a state is not assumed to be final -- the backend should eventually replace it with some final state which would then allow rotation
