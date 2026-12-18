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
- Reporting several soft issues per block (currently the first trouble wins).

## Validity lifecycle (overlaps with partialValidity)
- Missing-glyph options as soft issues, without passing the value to the validator.
- Re-validating stored blueprints on retrieval, because global glyph changes or plugin updates can change their validity.
- Lifting the "hard errors block saving" rule.
- Checking soft issues at run submission instead of failing in background compilation.
- Removing the redundant validator re-run inside compile (compile should return the output itself).

## Performance
- Cost of `validate_expand` per edit: every block is validated on every `/expand`. Incremental validation (only the changed subgraph and its descendants) or memoisation of validator results keyed by (factory, config, input outputs).
- `InputExpander` cost (e.g. scanning checkpoint metadata): caching and batching across the unassigned keys of one request. Requires constraints and `Qube` to be cheaply hashable and comparable.
- Response size: `possible_connections` is O(B^2) and `possible_inputs` is O(free keys x factories), sent on every edit and dumped into LLM context by the MCP server. Possibly an opt-in or a lazy per-block endpoint.

## Ecosystem
- Third-party plugins: currently out of scope. Once they exist, contract changes of this size need a deprecation path (field defaults, adapters) instead of lockstep releases.
