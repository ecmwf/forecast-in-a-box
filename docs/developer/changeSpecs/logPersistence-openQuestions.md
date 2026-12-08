# Log Persistence -- Open Questions

Collects the outstanding and newly arisen questions for the log persistence series:

* `logPersistence-01-adminSettings-spec.md`
* `logPersistence-02-gatewayId-spec.md`
* `logPersistence-03a-cascadeLoggingPaths-spec.md`
* `logPersistence-03b-logUnification-spec.md`
* `logPersistence-04-logRotation-spec.md`

All answers from the previous review rounds are incorporated into the specs. The specs are written as final; each question below names the decision the spec currently takes, so a "yes" requires no spec change.

## Stage 03b -- log unification

* **Gateway log name carries two timestamps.** Following your answer, the gateway log path is now a template and forecastbox uses the gateway-imputed `{createdAt}` in it. The bundle and rotation, however, must map the stored gateway id (`localhost:<launch time>`, imputed by the backend before the gateway process exists) to a file, and `createdAt` (gateway start, a second or so later) does not equal that launch time. Spec therefore keeps the backend-imputed launch token too: `gateway-<launchToken>-<backendId>.<createdAt>.logs.txt`, matched exactly by `<launchToken>`. Alternative with only `createdAt`: `gateway-<createdAt>-<backendId>.logs.txt`, where the bundle picks the gateway of the submission backend with the latest `createdAt` not after the job's `createdAt` (falling back to the earliest `createdAt` not before the stored launch time when there is no job directory), and rotation protects the newest gateway file of the current backend. That is heuristic but has a single timestamp in the name. Keep both timestamps, or switch to the heuristic?
