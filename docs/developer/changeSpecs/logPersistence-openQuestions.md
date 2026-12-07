# Log Persistence -- Open Questions

Collects the remaining and newly arisen questions for the log persistence series:

* `logPersistence-01-adminSettings-spec.md`
* `logPersistence-02-gatewayId-spec.md`
* `logPersistence-03-logUnification-spec.md`
* `logPersistence-04-logRotation-spec.md`

The specs are written as final; each question below names the decision the spec currently takes, so a "yes" requires no spec change.

## Stage 01 -- admin settings

* **What GET returns after PATCH.** Spec: GET returns the settings saved by the last PATCH in this process (pending), otherwise the live ones. Alternative: always return live values and add a "restart required" indication, which would need a response contract change. OK?
* **Persisting env-derived values.** `save_to_file` dumps the whole config (`exclude_defaults`), which includes values that came from env vars (the main launcher exports the whole config into env before forking the backend). This is pre-existing behaviour, kept as is. Also, env vars override `config.toml` at the next start, so a saved change to a field that is set via env silently has no effect. Should we detect and warn about that, or leave it?
* **Invariant scope.** Spec makes "the live config is never mutated after startup" a documented invariant in `development.md`. Any known future feature that would need live config changes (eg plugin settings flow) which would conflict?

## Stage 02 -- gateway id

* **Schema rule exception.** Spec renames the ORM attribute and changes the declared type of an existing column (`gateway_id = Column("cascade_proc", String(255))`), keeping the physical column name; existing databases are unaffected on disk (INTEGER affinity stores the non-numeric ids as TEXT). This bends the "do not change existing classes in schemata" guideline. Acceptable, or keep `cascade_proc = Column(Integer)` untouched in the ORM and only rename on the `RunRecord` level?
* **Unmanaged gateway id.** Spec keeps the constant `"unmanaged"` (same semantics as today: outputs of completed runs are assumed available forever). Fine until the long-lived unmanaged gateway generalisation?
* **Id format.** `<YYYYmmddTHHMMSS>Z_<6 hex>` for both gateway and backend ids: human-sortable, embeds the launch time, never numeric. 24 bits of randomness per second is ample for our launch rate. OK, or prefer plain uuid4?

## Stage 03 -- log unification

* **Cascade change required.** Per-job directories cannot be expressed with cascade's current `LoggingConfig` (it only appends `"<ctx>."` to a string prefix). Spec adds `LoggingConfig.job_path_template` + `forJob(job_id, created_at)` in earthkit-workflows, plus directory creation in `init_from_obj`, then bumps our lower bound. This couples stage 03 to a cascade release. Alternative without a cascade change: flat files `<backendId>.job_<jobId>.*` in the root, with rotation grouping them by job. Go with the cascade change?
* **Kind prefixes in names.** You proposed `(jobCreationTime)-(jobId)-(backendId)` for jobs and lens id + backend id for lenses. Spec adds a kind prefix to every top-level entity (`job-`, `lens-`, `backend-`, `gateway-`) so that parsing, rotation and humans can tell them apart at a glance. OK?
* **jobCreationTime source.** Spec uses the gateway's enqueue time (UTC), because cascade names the directory and the job id only exists once the gateway accepts the job. It is within milliseconds of the backend's submission, but differs from `Run.created_at` (row creation, before compilation and artifact download). OK?
* **Gateway logs as top-level entities.** Your entity list was backend logs, lens directories and job directories. Spec keeps gateway logs as top-level files named `gateway-<gatewayId>-<backendId>...`, counted and rotated like the others. OK, or should gateway logs go into a directory too?
* **Archive names for lens files.** Spec uses `lens-<instance>-<backendId>.stdout.txt` (flat, "server" group in the frontend). OK?
* **Integration test count assertion.** `test_blueprint.py` asserts an exact number of archive entries; with lens logs of the current backend included, the count depends on whether lens tests ran earlier in the same session (already true today). Spec suggests asserting presence of specific entries instead of a total. OK?
* **Directory creation responsibility.** Spec requires the root to exist (validated) and adds `mkdir -p` to `fiab.sh`, the root `justfile`, both Dockerfiles/entrypoints and the test fixtures. Any other install path (eg packaged service units, the cli) that creates `~/.fiab` and would need the same?

## Stage 04 -- log rotation

* **Protection of current-backend entities.** Spec protects precisely: the current backend log, the current gateway log, job directories of non-terminal runs (jobs db query), and live lens directories. The 1h grace applies only to entities of other backends. Rationale: a long-running backend must still rotate its own finished jobs, and the integration test needs a just-finished job to be deletable. This makes Maintenance depend on the Run, Lens and Gateway domains. OK?
* **Integration test fragility.** With `max_entity_count = 0` for the whole integration session and the first automatic pass after 20 minutes, a session running longer than 20 minutes gets an automatic pass that deletes the job directories of all finished runs, which breaks any later test that inspects `/run/logs` (eg `test_blueprint.py`). Options: accept (the suite is currently shorter), run the rotation test as the last one, or make the initial delay overridable via an env var used only by the test fixture. Preference?
* **Meaning of "the /logs result is empty" after rotation.** Spec asserts no `job_` entries remain; the current backend log and the current gateway log stay because they are protected. OK?
* **Age by mtime.** Spec uses modification time (max over a directory's files) for all entities rather than the creation time in the job directory name, so long-running jobs and long-lived lenses are not aged out while active. OK?
* **Thread naming and endpoint.** `log-rotation` thread, `POST /admin/triggerLogRotation` (consistent with `/admin/triggerCleanup`). OK?

## Cross-cutting

* **Stage order.** 01 and 02 are independent of each other; 03 needs both and the cascade release; 04 needs 03. OK to ship 01 and 02 first?
* **Deferred items.** Explicitly out of scope per your input: unbounded size of the current backend log, remote gateway logs, legacy directories, unifying backend vs cascade logging dicts, multi-host local-gateway infra. Listed here so they are not lost.

## Side findings (not part of these stages)

* `routes/run.py::get_run_logs` logs `"will fetch logs for {spec=}"` without the `f` prefix.
* cascade `gateway/spawning/local.py` writes `/tmp/<job_id>.json` per job and never removes it.
* The remote-tunnel `cascade_proc` (8 hex chars of a uuid5) is coerced to an integer by sqlite when it happens to be all digits; fixed by stage 02.
