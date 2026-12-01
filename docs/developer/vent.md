
* `utility/db.py::dbRetry` holds a process-wide `lock` around every DB callable, which serializes all jobs-DB access in-process and hides transaction races in tests. Versioned-entity writes should stay correct without it (single transaction, PK conflict on `(id, version)`), but an `IntegrityError` from a lost race is not currently translated into the domain `*VersionConflict` exceptions.
