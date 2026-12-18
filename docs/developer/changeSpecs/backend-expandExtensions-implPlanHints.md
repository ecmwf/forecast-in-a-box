# Expand Extensions: Implementation Plan Hints

Hints for whoever writes the detailed implementation plan of [the spec](./backend-expandExtensions-spec.md). These are points that are easy to miss when reading the spec alone. They are not a plan: the implementer is expected to read the relevant parts of the codebase in full.

## Release / versioning
- The spec is a breaking fiab-core contract change, so fiab-core gets a major version bump. Plugins are pinned to exactly one fiab-core major, so the backend and all in-repo plugins (ecmwf, demo, test) are released together. Plugins built against the previous major become uninstallable, which is the intended behaviour.
- Every stored blueprint is flagged `CoreVersionMismatch` after the bump. This is accepted.
- The `InputKey` NewType: a plain `str` literal is not assignable to it. Plugin code that indexes inputs by string literals, and the class-level `inputs` declarations, all need either wrapping in `InputKey(...)` or re-annotation. Many places are affected, but each one is trivial.

## fiab-core
- `fable/` split: `core` must not import `boundary` or `templates`, otherwise there is an import cycle. Check that no fable objects are persisted in pickled form, because the classes' module paths change.
- Order of checks in `satisfied`:
  1. `NoOutput` -> False;
  2. raw constraint: convert a qubed output to the default raw output, then evaluate the pattern;
  3. qubed constraint: a raw output -> False;
  4. the qubed comparison itself.
  
  Qubed set operations can raise (e.g. an assertion when the dtypes of an axis differ), so catch exceptions and treat them as False.
- Docstrings should say that `satisfied` is a necessary condition, not a sufficient one: a suggestion means "not ruled out", the same as with configuration restrictions. Constraints computed with only some inputs present can change once the other inputs are connected.
- The tools module (`QubedPluginBuilder`) currently returns the restrictions it collected even when the block validation raised. The new result type removes this in the hard branch, which is the expected regression. Fixing it is part of the plugin follow-ups, not of this spec.
- `is_hard` and `__add__` have no users outside fiab-core.

## Backend: `validate_expand`
- Unconnected inputs:
  - the frontend sends `""` as the value of an unconnected input;
  - today such a block is never emitted by the topological traversal, and is reported as referencing a non-existent block, so it would never produce constraints;
  - drop `""` entries before building the graph.
- Extra input keys (not declared by the factory):
  - report them as a soft issue;
  - keep the edge for topology and cycle detection;
  - do not pass the extra key to the validator.
- Inputs passed to the validator: only assigned keys whose source yielded a real output. The validator must tolerate missing keys; making that work is the plugin side.
- Soft propagation: track "incomplete" blocks alongside the existing set of blocks that are invalid. A child of a soft-issue block that yields `NoOutput` is not validated and gets an "upstream incomplete" soft issue. A child of a soft-issue block that yields a real output is validated normally.
- Configuration restrictions now come only from non-hard results. The existing rule of not returning them in `validate_only` mode stays.
- Right-expansions: only from blocks with a real (non-`NoOutput`) output. Soft-issue blocks with a real output are included.
- `possible_connections` and `possible_inputs`:
  - compute them after the main validation loop, when every visited output is known;
  - iterate over the constraint keys of each block;
  - defensively skip keys that are actually assigned. Plugins will legitimately emit constraints for assigned keys once "replace an arrow with a transform" is implemented.
- Candidate sources for a connection: visited blocks with a non-`NoOutput` output, excluding the target itself and the target's descendants.
- Wrap the calls to plugin expanders, in both directions, so that an exception in one plugin cannot fail the whole `/expand`. The current right-expander call is not wrapped either.
- Sort `possible_connections` and `possible_inputs` deterministically, so that tests and the frontend see a stable order.

## Backend: `utility.graph`
- The current topological traversal pops from the front of a list, which makes it O(n^2). Use a deque.
- Expose the children map (or a richer structure). Descendant sets can then be computed with one DFS per target, which is O(B*(B+E)) overall and trivial at blueprint sizes.
- One source feeding two keys of the same block already works, because the parent count is incremented twice. Keep that behaviour and cover it with a test.

## Backend: compile and other gates
- Compilation runs in the background and does not go through `validate_expand`, so it is the only gate before a run. It must therefore enforce:
  - soft issues from its own re-run of the validator;
  - the backend-detected soft issues (extra config, extra input keys), which compile does not check today.
  
  Share the per-block backend checks between validate and compile instead of duplicating them. Keep compile's existing check for missing configuration.
- A soft-issue rejection shows up as a failed run, not as a rejected submission. This is acceptable for now.
- The create and update routes keep gating only on hard block errors and global errors.
- Template ingest rejects a template with any soft issue, in addition to hard errors. Templates are validated with their example values overlaid, so a soft issue there means the template is incomplete even with its examples. This differs from the create/update routes, where soft issues do not block saving.

## Plugins (minimal pass within this spec)
- In all plugins: `InputKey` wrapping, and `target_key` on right-expansions.
- In all plugins other than the test plugin: empty constraints, and an `InputExpander` that returns `[]`.

## Test plugin (real constraints within this spec)
The test plugin exists only for testing, so it can be changed freely to make the new features easy to express and to exercise. Unlike the other plugins, it should get real (if simplistic) implementations within this spec. Otherwise the integration tests do not exercise `possible_connections` and `possible_inputs` at all.
- `product_join`: emit two right-expansions, one for key `a` and one for key `b`.
- Emit real constraints for free keys, e.g. a raw constraint on the free keys of `product_join` and the sinks.
  - If raw constraints on mime type alone are too coarse for its current outputs, change its outputs (e.g. distinct mime types per output kind). It is not bound by any real-world semantics.
- Implement a real `InputExpander`: return its sources whose output satisfies the given constraint.
- Report a missing input or a missing configuration as a soft issue instead of a hard error, so that the soft path is exercised as well.
- The existing integration scenarios then cover the new response fields without new scenarios being added. Assertions on the exact response contents may need mechanical updates.

## Frontend (minimal pass within this spec)
- Add the new fields to the zod schemas and mocks. The schemas strip unknown fields, so the new backend fields alone don't break anything.
- If wiring right-expansions by `target_key` is cheap, do it. Otherwise accept the multi-key regression; it is tracked in [frontend regressions and suggestions](./backend-expandExtensions-frontendRegressionsAndSuggestions.md).
