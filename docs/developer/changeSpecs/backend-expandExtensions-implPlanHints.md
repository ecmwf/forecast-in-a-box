# Expand Extensions: Implementation Plan Hints

Items for the detailed implementation plan of [backend-expandExtensions.md](./backend-expandExtensions.md) that are not obvious from the spec. Draft for review.

## Release / versioning
- fiab-core major bump. Backend, ecmwf, demo and test plugins are released together. All stored blueprints get `CoreVersionMismatch`, and that is accepted. Older plugins fail to load against the new core, and that is also accepted.
- The `InputKey` NewType: plain `str` literals are not assignable. Every `inputs["dataset"]`, `input_ids["..."]` and class attribute `inputs: list[str] = [...]` needs `InputKey(...)` or a re-annotation. The change is mechanical but touches many places.

## fiab-core
- `fable/` split: `core` must not import `boundary` or `templates`, to avoid import cycles. `__init__` re-exports everything. The `__module__` paths of the classes change; nothing should persist pickled fable objects (worth a quick check).
- `satisfied`:
  - return False early for `NoOutput`;
  - convert `QubedOutput` to `RawOutput()` for raw constraints;
  - return False early when a `RawOutput` is checked against a qubed constraint;
  - wrap the qubed part so that exceptions (e.g. the dtype assertion in qubed set ops) become False.
- `satisfied` placement: as methods on the two final classes or as a module-level function that dispatches on the union. Either works, as long as nothing invites subclassing.
- `re.Pattern` in a pydantic model or frozen dataclass: check equality/hash behaviour if constraints are ever compared or cached.
- Docstrings: `satisfied` is a necessary condition, not a sufficient one. A suggestion means "not ruled out", the same as with configuration restrictions.
- `BlockValidation` hard branch: the tools must no longer return the restrictions they collected (the type enforces this). In the soft branch they must return the restrictions and constraints collected so far (see pluginConsequences).
- `is_hard` / `__add__` removal: there are no users outside fiab-core.

## Backend, `validate_expand_sync`
- Normalise unconnected inputs: the frontend sends `""` for an unconnected input. Today such a block is never emitted by `topological_order` and is reported as referencing a non-existent block, so it never produces constraints. Drop `""` entries from `input_ids` before building the graph.
- Extra input keys (not in `factory.inputs`):
  - report them as a soft issue;
  - keep the edge for topology and cycle detection;
  - do not pass the extra key to the validator.
- Inputs passed to the validator: only assigned keys whose source has a real output. The validator must tolerate missing keys (this is the plugin side).
- Soft propagation: keep an "incomplete" set alongside `invalidable`. A child of a soft block with `NoOutput` is not validated and gets a soft issue "upstream incomplete". A child of a soft block with a real output is validated normally.
- `configuration_restrictions` are taken from the soft/ok branch only. Keep the existing "only when not validate_only" rule.
- `possible_expansions`: only from blocks with a real (non-`NoOutput`) output; soft blocks with a real output are included.
- `possible_connections` / `possible_inputs`:
  - computed in the same loop, after all blocks have been processed (so that every visited output is known);
  - iterate over the constraint keys of each block;
  - defensively skip keys that are actually assigned, in case a plugin emits constraints for assigned keys (which becomes legitimate later).
- Candidate sources: visited blocks with a non-`NoOutput` output, excluding the target itself and its descendants.
- Wrap plugin expander calls (both directions) so that an exception in one plugin cannot crash `/expand`. Today the right-expander call is not wrapped either.
- Sort `possible_connections` and `possible_inputs` deterministically, for stable tests and a stable frontend.

## Backend, `utility.graph`
- `topological_order`: use a `deque` instead of `list.pop(0)`. Return (or offer alongside it) a structure with the children map, so that descendant sets can be computed by a DFS per target. This is O(B*(B+E)) overall, which is trivial at blueprint sizes.
- Duplicate edges (one source feeding two keys of the same block) already work, because the parent count is incremented twice. Keep that behaviour and cover it with a test.

## Backend, compile and other gates
- `compile_builder` runs in the background without `validate_expand`, so it is the only gate before a run. It must enforce:
  - soft issues from its own validator re-run;
  - the backend-side soft checks (extra config, extra input keys), which compile currently does not perform.
  
  Factor the per-block backend checks into a function shared by validate and compile. Keep the existing "missing configuration" check in compile.
- A soft-issue rejection shows up as a failed run, not as a rejected submission. Acceptable for now (see future concerns).
- create/update routes: still gate only on `block_errors` (hard errors) and `global_errors`.
- Template ingest: decide whether soft issues block ingestion (see the unsure list).

## Plugins (minimal pass within this spec)
- All plugins: `constraints={}`, `InputExpander` returning `[]`, the `InputKey` wrapping, and `target_key` on right-expansions.
- Test plugin `product_join`: emit two expansions (keys `a` and `b`).
- Optional: let the test plugin emit a real constraint (e.g. a raw constraint on `product_join`'s free keys). Otherwise `possible_connections`/`possible_inputs` are not exercised by any existing scenario.

## Frontend (minimal pass within this spec)
- Update the zod schemas/mocks with the new fields. Zod strips unknown fields, so the new backend fields alone don't break anything.
- If wiring by `target_key` is cheap, do it. Otherwise accept the multi-key regression and track it (see the frontend file).
