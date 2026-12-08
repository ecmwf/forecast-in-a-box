# Log Persistence -- Open Questions

Collects the remaining and newly arisen questions for the log persistence series:

* `logPersistence-01-adminSettings-spec.md`
* `logPersistence-02-gatewayId-spec.md`
* `logPersistence-03-logUnification-spec.md`
* `logPersistence-04-logRotation-spec.md`

The specs are written as final; each question below names the decision the spec currently takes, so a "yes" requires no spec change.

## Stage 01 -- admin settings

* **What GET returns after PATCH.** Spec: GET returns the settings saved by the last PATCH in this process (pending), otherwise the live ones. Alternative: always return live values and add a "restart required" indication, which would need a response contract change. OK?
Response: always return live settings, do not extend the contract. Add to the route a `# NOTE it would be good to add the flag of restart required, or somehow distinguish between live and pending settings, but we dont want to mess with the rsjf business at the moment` comment

* **Persisting env-derived values.** `save_to_file` dumps the whole config (`exclude_defaults`), which includes values that came from env vars (the main launcher exports the whole config into env before forking the backend). This is pre-existing behaviour, kept as is. Also, env vars override `config.toml` at the next start, so a saved change to a field that is set via env silently has no effect. Should we detect and warn about that, or leave it?
Response: leave these as is, be explicit about it in the spec

* **Invariant scope.** Spec makes "the live config is never mutated after startup" a documented invariant in `development.md`. Any known future feature that would need live config changes (eg plugin settings flow) which would conflict?
Response: no such future planned. Would it be easy to mark the object immutable after construction? We could do it as a part of this first task. If easy lets put it to spec, if not dont worry about it

## Stage 02 -- gateway id

* **Schema rule exception.** Spec renames the ORM attribute and changes the declared type of an existing column (`gateway_id = Column("cascade_proc", String(255))`), keeping the physical column name; existing databases are unaffected on disk (INTEGER affinity stores the non-numeric ids as TEXT). This bends the "do not change existing classes in schemata" guideline. Acceptable, or keep `cascade_proc = Column(Integer)` untouched in the ORM and only rename on the `RunRecord` level?
Response: this is a big effort hence we can breach the "do not change existing classes in schemata" guideline elements selectively, same for other backward incompatible changes like db compatibility. Instead, we prefer clean design. That said, we should still keep such changes to the minimum, ie, we only allow changes in the design phase -- the engineer implementing the specs is not to be allowed to make any further breaches. It would thus be better to name the column `cascade_gateway_id` I believe, to keep the `RunRecord`, the ORM, and the db itself named the same.

* **Unmanaged gateway id.** Spec keeps the constant `"unmanaged"` (same semantics as today: outputs of completed runs are assumed available forever). Fine until the long-lived unmanaged gateway generalisation?
Response: yes. I have the following vision: if we self manage the gateway, we assign the id ourselves, but if the gateway is externally managed, it would be able to respond with a self-generated id. That api does not exist yet, hence we can for time being set such gateway id to something like `${hostname}:unmanaged`

* **Id format.** `<YYYYmmddTHHMMSS>Z_<6 hex>` for both gateway and backend ids: human-sortable, embeds the launch time, never numeric. 24 bits of randomness per second is ample for our launch rate. OK, or prefer plain uuid4?
Response: given how long a backend takes to launch, we dont need any hex there / randomness at all, just the time is fine. Gateway is the same -- though note that for the local gateways, in the db it should be `localhost:${launchtime}`, to distinguish from the `${hostname}:unmanaged`. On disk no need for the localhost prefix, but in the log file do include it (it may be that the backend restart changes the gateway config, ie, we want to see in the /logs which gateway was the relevant one).

## Stage 03 -- log unification

* **Cascade change required.** Per-job directories cannot be expressed with cascade's current `LoggingConfig` (it only appends `"<ctx>."` to a string prefix). Spec adds `LoggingConfig.job_path_template` + `forJob(job_id, created_at)` in earthkit-workflows, plus directory creation in `init_from_obj`, then bumps our lower bound. This couples stage 03 to a cascade release. Alternative without a cascade change: flat files `<backendId>.job_<jobId>.*` in the root, with rotation grouping them by job. Go with the cascade change?
Response: go with cascade change -- but split the file in two, one that is cascade only, and another that does the bump and the adaptation on the forecastbox side. On the cascade side, make the change a bit more systemic -- the `path_base` should become a `path_template`, and we would allow the keys (jobId, createdAt, host, role). The `process_log_paths` then resolves the templates, and mkdirs (parents=True, exists_ok=True) the dirname of the whole expression. The separation into three files (logs, stdout, stderr) is unchanged.

* **Kind prefixes in names.** You proposed `(jobCreationTime)-(jobId)-(backendId)` for jobs and lens id + backend id for lenses. Spec adds a kind prefix to every top-level entity (`job-`, `lens-`, `backend-`, `gateway-`) so that parsing, rotation and humans can tell them apart at a glance. OK?
Response: correct

* **jobCreationTime source.** Spec uses the gateway's enqueue time (UTC), because cascade names the directory and the job id only exists once the gateway accepts the job. It is within milliseconds of the backend's submission, but differs from `Run.created_at` (row creation, before compilation and artifact download). OK?
Response: ok

* **Gateway logs as top-level entities.** Your entity list was backend logs, lens directories and job directories. Spec keeps gateway logs as top-level files named `gateway-<gatewayId>-<backendId>...`, counted and rotated like the others. OK, or should gateway logs go into a directory too?
Response: gateway logs should be a top level entity

* **Archive names for lens files.** Spec uses `lens-<instance>-<backendId>.stdout.txt` (flat, "server" group in the frontend). OK?
Response: ok

* **Integration test count assertion.** `test_blueprint.py` asserts an exact number of archive entries; with lens logs of the current backend included, the count depends on whether lens tests ran earlier in the same session (already true today). Spec suggests asserting presence of specific entries instead of a total. OK?
Response: ok, presence/absence asserts are more robust than counts

* **Directory creation responsibility.** Spec requires the root to exist (validated) and adds `mkdir -p` to `fiab.sh`, the root `justfile`, both Dockerfiles/entrypoints and the test fixtures. Any other install path (eg packaged service units, the cli) that creates `~/.fiab` and would need the same?
Response: try to make the directory creation a part of the backend's starting logic, raising an exception upon failure. We have already too much of "this must be duplicated across all install/start paths", we dont want any other item there

## Stage 04 -- log rotation

* **Protection of current-backend entities.** Spec protects precisely: the current backend log, the current gateway log, job directories of non-terminal runs (jobs db query), and live lens directories. The 1h grace applies only to entities of other backends. Rationale: a long-running backend must still rotate its own finished jobs, and the integration test needs a just-finished job to be deletable. This makes Maintenance depend on the Run, Lens and Gateway domains. OK?
Response: ok

* **Integration test fragility.** With `max_entity_count = 0` for the whole integration session and the first automatic pass after 20 minutes, a session running longer than 20 minutes gets an automatic pass that deletes the job directories of all finished runs, which breaks any later test that inspects `/run/logs` (eg `test_blueprint.py`). Options: accept (the suite is currently shorter), run the rotation test as the last one, or make the initial delay overridable via an env var used only by the test fixture. Preference?
Response: if a suite runs for 20 minutes, we already consider it to be "broken and untrustable", no worries. When we refactor to service test runner it will be made more robust.

* **Meaning of "the /logs result is empty" after rotation.** Spec asserts no `job_` entries remain; the current backend log and the current gateway log stay because they are protected. OK?
Response: yeah, empty assumes "no job_ entries", protected should actually be asserted to be _always_ present in the test

* **Age by mtime.** Spec uses modification time (max over a directory's files) for all entities rather than the creation time in the job directory name, so long-running jobs and long-lived lenses are not aged out while active. OK?
Response: correct

* **Thread naming and endpoint.** `log-rotation` thread, `POST /admin/triggerLogRotation` (consistent with `/admin/triggerCleanup`). OK?
Response: ok

## Cross-cutting

* **Stage order.** 01 and 02 are independent of each other; 03 needs both and the cascade release; 04 needs 03. OK to ship 01 and 02 first?
Response: ok. With the 03 being split into the cascade part and follow up, it would be that 01 02 and 03-cascade would be independently shippable first

* **Deferred items.** Explicitly out of scope per your input: unbounded size of the current backend log, remote gateway logs, legacy directories, unifying backend vs cascade logging dicts, multi-host local-gateway infra. Listed here so they are not lost.
Response: acknowledged, correct. Make the non-scope of these explicit in the spec so that the implementer does not attempt to solve them

## Side findings (not part of these stages)

* `routes/run.py::get_run_logs` logs `"will fetch logs for {spec=}"` without the `f` prefix.
Response: good catch, include the fix in one of the specs

* cascade `gateway/spawning/local.py` writes `/tmp/<job_id>.json` per job and never removes it.
Response: Add a `# TODO remove the json at job collection time or earlier` to the code, but do not address it

* The remote-tunnel `cascade_proc` (8 hex chars of a uuid5) is coerced to an integer by sqlite when it happens to be all digits; fixed by stage 02.
Response: good catch, the fix in stage 02 is appropriate
