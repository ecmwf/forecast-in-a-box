# Log Persistence, Stage 01 -- Admin Settings Apply on Restart Only

Part of the log persistence series:

* 01 admin settings apply on restart only (this document)
* 02 gateway id instead of cascade proc
* 03 log unification (persistent log root, naming, bundle)
* 04 log rotation

Open questions for all stages are collected in `logPersistence-openQuestions.md`.

Scope: `python/backend` only. Independent of the other stages; it is a prerequisite of 03 in the sense that 03 relies on the live config never changing during a backend lifetime.

## 1. Goal

`PATCH /api/v1/admin/settings` persists the new settings to `config.toml` and does not modify the live, in-memory `config` object. The new settings take effect after a manual backend restart.

## 2. Current State

* `routes/admin.py::ExposedSettings` is a model whose field *defaults* are the live config sub-objects (`external: ExternalServicesSettings = config.external`, same for `backend`, `cascade`). `GET /admin/settings` instantiates `ExposedSettings()` and exports it as an RJSF form.
* `routes/admin.py::update_settings` (deprecated, `PATCH /admin/settings`) calls `_update_config_sections(config, settings.backend, settings.external, settings.cascade)`, which `setattr`s every field of the three sections on the live config, then `config.save_to_file` on the Io pool.
* The in-place mutation is not atomic and not synchronised with readers (as noted in its docstring). Some code reads config lazily at use time (eg gateway launch reads `config.cascade.gateway`), other code read it once at startup (pools, ports, db paths), so after a `PATCH` the backend runs with a mixture of old and new values.
* No other code in `src/` mutates `config` or calls `save_to_file` (checked by grep). No test and no frontend code calls `/admin/settings`.

## 3. Design

* The live `config` object (`utility/config.py::config`) is never mutated after process start. This becomes a documented invariant (docstring of `config` in `utility/config.py` and a bullet in `python/backend/development.md` under Backwards Compatibility or Concurrency).
* `PATCH /admin/settings` builds a new config object from a deep copy of the live one, applies the three sections to the copy, saves the copy to disk, and remembers the submitted settings as *pending*.
* `GET /admin/settings` returns the pending settings when present, otherwise the live ones. This way an admin who saved settings sees what will apply after restart, not the stale live values.
* Pending settings are process-local; they vanish on restart, which is exactly when they become live.

## 4. Implementation

All in `routes/admin.py` (the route module already owns this unsafe logic, keep it there per the existing NOTE).

1. Replace the bound defaults of `ExposedSettings` with required fields and a constructor helper:
   ```python
   class ExposedSettings(FiabBaseModel):
       external: ExternalServicesSettings
       backend: BackendSettings
       cascade: CascadeSettings
       ...

   def _exposed_from(source: FIABConfig) -> ExposedSettings:
       return ExposedSettings(external=source.external, backend=source.backend, cascade=source.cascade).model_copy(deep=True)
   ```
   Keep `to_rjsf` unchanged. Check that the FastAPI request-body parsing of `ExposedSettings` in `PATCH` still works with required fields (it does, the client sends all three).
2. Pending holder, with an atomic swap of an immutable-by-convention value:
   ```python
   class _PendingSettings:
       value: ExposedSettings | None = None
   ```
   Never mutate `_PendingSettings.value` in place, only reassign.
3. `_update_config_sections(target, backend, external, cascade)` stays as is but is only ever called with a copy.
4. `update_settings`:
   ```python
   def _persist(settings: ExposedSettings) -> None:
       updated = config.model_copy(deep=True)
       _update_config_sections(updated, settings.backend, settings.external, settings.cascade)
       updated.save_to_file()

   await _io("admin.save_config", partial(_persist, settings))
   _PendingSettings.value = settings.model_copy(deep=True)
   # TODO restart the backend automatically
   return HTMLResponse(content="Settings saved, restart the backend to apply them", status_code=200)
   ```
   Errors from applying or saving return 500 as today. `_PendingSettings.value` is set only after a successful save.
5. `get_settings`: `settings = _PendingSettings.value or _exposed_from(config)`.
6. Update the docstrings of both routes: PATCH "persists to config.toml, applies on next restart"; GET "returns the settings saved by the last PATCH in this process, or the live settings".
7. `routes/__init__.py` docstring rules: no route path or schema changes (request/response contracts identical, only the response text differs). Keep `deprecated=True`.

## 5. Tests

Unit (`tests/unit/routes/test_admin_settings.py`, new; follow patterns of existing route unit tests if present, otherwise call the functions directly with a patched `fiab_home`/`save_to_file`):

* PATCH does not change `config.backend` etc (compare `model_dump()` before and after).
* PATCH calls `save_to_file` on an object whose sections equal the submitted ones.
* GET after PATCH returns the submitted values; GET without PATCH returns the live values.
* Failing `save_to_file` returns 500 and leaves the pending value unchanged.

Integration (`tests/integration/test_admin.py` or similar, admin client): PATCH with a modified harmless field (eg `backend.lens.worker_max_requests`), assert GET reflects it, assert `/status` or another observable still shows the old live behaviour if any cheap observable exists; otherwise the unit tests suffice. Make sure the integration test restores the original settings on disk (the integration `FIAB_ROOT` is a temp dir, so this is only hygiene).

## 6. Docs

* `docs/` admin/user docs mentioning settings editing (grep for `admin/settings`): state that a restart is required.
* `python/backend/development.md`: add the invariant "the live `config` is never mutated after startup; persisted changes apply on restart".
