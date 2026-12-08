# Log Persistence, Stage 01 -- Admin Settings Apply on Restart Only

Part of the log persistence series:

* 01 admin settings apply on restart only (this document)
* 02 gateway id instead of cascade proc
* 03a cascade logging path templates (earthkit-workflows)
* 03b log unification (forecastbox)
* 04 log rotation

Open questions for all stages are collected in `logPersistence-openQuestions.md`.

Scope: `python/backend` only. Independently shippable (01, 02 and 03a have no mutual dependencies). Stage 03b relies on the invariant established here: the live config never changes during a backend lifetime.

## 1. Goal

`PATCH /api/v1/admin/settings` persists the submitted settings to `config.toml` and does not modify the live, in-memory `config` object. The new settings take effect after a manual backend restart. `GET /api/v1/admin/settings` keeps returning the live settings.

## 2. Non-goals

The implementer must not attempt any of these:

* changing request or response contracts of the settings routes (no "restart required" flag, no pending/live distinction in the RJSF payload);
* automatic backend restart (a TODO comment is left instead);
* changing what `save_to_file` persists (see 3.2);
* detecting or warning about env vars that override persisted values (see 3.2);
* making the config object technically immutable (frozen pydantic models). Assessed as not cheap: about 35 test sites mutate or monkeypatch the live config (`tests/integration/conftest.py`, `tests/unit/domain/run/test_cascade.py`, `tests/unit/scheduling/test_runtime.py`, `tests/unit/entrypoint/test_warmup.py`, ...) and would all need rework. The invariant is documented instead.

## 3. Background and Design

### 3.1 Current state

* `routes/admin.py::ExposedSettings` has the live config sub-objects as field defaults (`external: ExternalServicesSettings = config.external`, same for `backend`, `cascade`). `GET /admin/settings` instantiates `ExposedSettings()` and exports it as an RJSF form.
* `PATCH /admin/settings` (`update_settings`, deprecated) calls `_update_config_sections(config, ...)`, which `setattr`s every field of the three sections on the live config, then `config.save_to_file` on the Io pool. The in-place mutation is not atomic and not synchronised with readers; some code reads config lazily, some only at startup, so after a PATCH the backend runs with a mixture of old and new values.
* No other code in `src/` mutates `config` or calls `save_to_file`. No test and no frontend code calls `/admin/settings`.

### 3.2 Design

* The live `config` object (`utility/config.py::config`) is never mutated after process start. This is a documented invariant, not technically enforced.
* PATCH applies the submitted sections to a deep copy of the live config and saves the copy. The live object is untouched.
* GET is unchanged and returns the live settings, ie after a PATCH it shows the old values until restart.
* Persistence semantics are explicitly unchanged:
  * `save_to_file` writes `model_dump(exclude_defaults=True, exclude_none=True)` of the whole config. This includes values that originate from env vars (the main launcher exports the whole config into env vars before forking the backend), so they get written into `config.toml`.
  * Env vars take precedence over `config.toml` at the next start (`FIABConfig.settings_customise_sources`). A saved change to a field that is also set via an env var therefore has no effect after restart. This is known and accepted.

## 4. Implementation

All in `routes/admin.py` (the route module owns this unsafe logic, keep it there per the existing NOTE).

1. `update_settings`:
   ```python
   def _persist(settings: ExposedSettings) -> None:
       updated = config.model_copy(deep=True)
       _update_config_sections(updated, settings.backend, settings.external, settings.cascade)
       updated.save_to_file()

   try:
       await _io("admin.save_config", partial(_persist, settings))
   except Exception as e:
       return HTMLResponse(content=str(e), status_code=500)
   # TODO restart the backend automatically
   return HTMLResponse(content="Settings saved, restart the backend to apply them", status_code=200)
   ```
   `_update_config_sections` stays as is; its docstring states that it mutates `target` in place and must only be called with a copy of the live config.
2. `get_settings`: unchanged behaviour; add the comment
   ```python
   # NOTE it would be good to add the flag of restart required, or somehow distinguish between live and pending settings, but we dont want to mess with the rsjf business at the moment
   ```
3. `ExposedSettings` keeps the live sub-objects as defaults. FastAPI builds a new instance for the PATCH body; when a section is omitted, the default is the live object itself, which is harmless because `_persist` only reads it.
4. Docstrings of both routes: PATCH "persists to config.toml, applies on next restart, does not change the running backend"; GET "returns the settings the backend is currently running with".
5. `utility/config.py`: docstring on the module-level `config` stating the invariant.
6. `python/backend/development.md`: add under Concurrency Considerations (or Backwards Compatibility) "the live `config` object is never mutated after startup; persisted changes via the admin route apply on restart".
7. `routes/__init__.py` docstring rules: no path or schema changes, only the response text of PATCH differs. Keep `deprecated=True`.

## 5. Tests

Unit (`tests/unit/routes/test_admin_settings.py`, new; call the route functions directly, patch `FIABConfig.save_to_file` or `fiab_home` to a `tmp_path`):

* PATCH does not change `config.backend`, `config.external`, `config.cascade` (compare `model_dump()` before and after).
* PATCH saves an object whose three sections equal the submitted ones and whose other sections equal the live ones.
* GET after PATCH still returns the live values.
* A failing save returns 500 and leaves the live config unchanged.

No integration test is needed; the unit tests cover the behaviour fully.

## 6. Docs

* Admin/user docs mentioning settings editing (grep `docs/` for `admin/settings` and "settings"): a restart is required; env vars override the saved file.
