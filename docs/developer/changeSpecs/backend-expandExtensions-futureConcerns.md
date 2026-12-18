# Expand Extensions: Future Concerns

Deferred items that remain after the spec, the amendments, the plugin follow-ups and the frontend follow-ups have all been implemented and released. Draft for review.

## Constraint expressiveness and `satisfied`
- Qubed semantics beyond the MVP:
  - point-set (ragged) containment vs the axis projection used now;
  - constraints on cardinality (e.g. more than one ensemble member);
  - structural predicates (e.g. homogeneous step shape);
  - constraints on `QubedOutput.datatype` / `metadata`.
  
  Possibly via improvements upstream in qubed, or via flags on `QubedOutputConstraint` (e.g. `allow_axisorder_permute`, `allow_dtype_conversion`), or handled implicitly inside `satisfied`.
- `RawOutputConstraint` beyond mime type: `type_fqn`, `fetchable`, `url_dataformat`.
- A smarter `QubedOutput` -> `RawOutput` conversion (map `datatype` to a mime type instead of octet-stream). This should become an explicit contract that validators accepting raw input must also accept the converted qubed outputs.
- Symmetry between expansion directions: once `satisfied` is expressive enough, require that "output O expands into factory F" agrees with "O satisfies the constraint of an empty F instance". Enforce it via a conformance test over the shipped plugins, or derive `intersect` from the constraint in tools. Today the two are allowed to disagree.
- Serialising constraints to the frontend for client-side matching (only if the round-trip latency becomes a problem). A closed union makes this straightforward.

## Graph-editing features
- "Replace an existing arrow with a transform block":
  - plugins emit constraints for assigned keys too;
  - the backend derives the existing assignments itself;
  - the backend combines the right-expansion from the source with the left-constraint of the target.
- Multiple outputs per block: `BlockExpansionInput` and `BlockInterconnection` have no source-side key today.
- Expressing optional, conditional and exclusive inputs/configs in the catalogue (`BlockFactory.inputs` is a flat list). Today only the plugin knows, through soft issues. Compile's hard "all declared config present" check contradicts plugin-defined optional configs, and has to be reconciled.
Response: I don't think this is wise, it is impossible to do on type level in any non-trivial manner. Remove
- Reporting several soft issues per block (currently the first trouble wins).
Response: this is a plugin-concern, not a global concern. If the plugin code raises, we cannot continue in validation. Nothing prevents the plugin from collecting issues as they appear, only raising/returning when it runs out of things to validate.

## Validity lifecycle (overlaps with partialValidity)
- Missing-glyph options as soft issues, without passing the value to the validator.
- Re-validating stored blueprints on retrieval, because global glyph changes or plugin updates can change their validity.
Response: do we even store the validation result of blueprints? I think we currently don't -- expand this point to actually start storing that, but consider the invalidation correctly: a soft issue can disappear due to a glyph appearing, a plugin version changing, etc... The stored validation state, if stored at all, should always be treated as a hint, never authoritatively, because even today a valid saved blueprint can become invalid for the exact same reasons.
- Lifting the "hard errors block saving" rule.
- Checking soft issues at run submission instead of failing in background compilation.
- Removing the redundant validator re-run inside compile (compile should return the output itself).

## Performance
- Cost of `validate_expand` per edit: every block is validated on every `/expand`. Incremental validation (only the changed subgraph and its descendants) or memoisation of validator results keyed by (factory, config, input outputs).
- `InputExpander` cost (e.g. scanning checkpoint metadata): caching and batching across the unassigned keys of one request. Requires constraints and `Qube` to be cheaply hashable and comparable.
- Response size: `possible_connections` is O(B^2) and `possible_inputs` is O(free keys x factories), sent on every edit and dumped into LLM context by the MCP server. Possibly an opt-in or a lazy per-block endpoint.

## Ecosystem
- Third-party plugins: currently out of scope. Once they exist, contract changes of this size need a deprecation path (field defaults, adapters) instead of lockstep releases.
Response: keep in mind that every plugin must be constrained to exactly one major version of fiab-core (as are the in-repo plugins already). Changes of this size bump the major version of fiab-core, and third party plugins become uninstallable instead of silently/loudly crashing. There is never assumed any deprecation path when it comes to major version changes. Remove
