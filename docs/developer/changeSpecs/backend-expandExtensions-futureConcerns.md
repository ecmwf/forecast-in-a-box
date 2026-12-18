# Expand Extensions: Future Concerns

Deferred items that affect the system as a whole rather than one component. Assumes all of the following have been implemented, merged and released:
- [the spec](./backend-expandExtensions-spec.md);
- [plugin consequences](./backend-expandExtensions-pluginConsequences.md);
- [frontend regressions and suggestions](./backend-expandExtensions-frontendRegressionsAndSuggestions.md).

## Constraint expressiveness and `satisfied`
After the plugin follow-ups, qubed `satisfied` uses per-axis projection with dtype normalisation, wildcards meaning "axis present", and empty meaning "anything". That covers the cheap cases, but not everything that blocks check today in `intersect` or in validation.

- Qubed semantics beyond that:
  - point-set (ragged) containment, e.g. pressure-level vs surface params, where levels exist only for some params;
  - cardinality conditions (e.g. more than one ensemble member);
  - structural predicates (e.g. homogeneous step shape);
  - conditions on `QubedOutput.datatype` / `metadata`.
  
  Possible routes: improvements upstream in qubed, flags on `QubedOutputConstraint` (e.g. `allow_axisorder_permute`, `allow_dtype_conversion`), or handling inside `satisfied` without flags.
- `RawOutputConstraint` beyond mime type: `type_fqn`, `fetchable`, `url_dataformat`. These are what raw consumers actually distinguish on (e.g. a zarr consumer vs a gribdir consumer).
- A smarter conversion from qubed to raw output: map `datatype` to a mime type instead of falling back to octet-stream. Validators that accept raw inputs must then accept converted qubed outputs too; this should become an explicit contract.
- Symmetry between the two expansion directions: "output O expands into factory F" should agree with "O satisfies the constraint of an empty F instance". Today the two may disagree. Once `satisfied` is expressive enough, symmetry can be required, either through a conformance test over the shipped plugins or by deriving `intersect` from the constraint in tools.
- Serialising constraints to the frontend for client-side matching. Only worth it if the round-trip latency becomes a problem. The closed union makes it straightforward.

## Graph-editing features
- **"Replace an existing arrow with a transform block":**
  - plugins emit constraints for assigned keys too;
  - the backend tracks input assignments in more detail and derives existing assignments itself;
  - the backend combines the right-expansion from the source with the target's constraint for that key.
- **Validating children of incomplete blocks.** Today a child of a soft-issue block that yields `NoOutput` gets an "upstream incomplete" soft issue and is not validated. Better: still give it that soft issue, but also validate it with no value for that input. Then the child's constraints for its other inputs, its restrictions and its further issues become available. The catch: the backend must not offer suggestions for the input that is wired to the incomplete parent, because that input is assigned, just not yet resolvable. This needs the same detailed understanding of input assignments as the previous item, so the two belong together.
- **Multiple outputs per block:** `BlockExpansionInput` and `BlockInterconnection` have no key on the source side.

## Validity lifecycle (overlaps with partialValidity)
- Options that reference missing glyphs become soft issues, and their values are not passed to the validator.
- Storing validation results:
  - today blueprints are validated on save, but the result is not stored;
  - storing it (hard errors, soft issues, perhaps restrictions) would enable listings with an "incomplete" or "invalid" state, and save validation round trips;
  - the stored state can only ever be a hint, never authoritative. A soft issue can disappear and a valid blueprint can become invalid without the blueprint changing: a glyph gets defined or removed, a plugin version changes, a checkpoint or artifact appears or disappears. This is already true today, independently of storing anything;
  - consumers that need certainty (compile, run submission) must always re-validate;
  - if invalidation is attempted at all, it has to key on everything the result depends on (glyph state, plugin versions, artifacts). Otherwise the stored result should just carry a timestamp and the UI should offer a re-validate action.
- Lifting the rule that hard errors block saving.
- Checking soft issues at run submission instead of failing in background compilation.
- Removing the redundant re-run of the validator inside compile; compile should return the block output itself.

## Performance
- Cost of `validate_expand` per edit: every block is validated on every `/expand`. Options: incremental validation (only the changed subgraph and its descendants), or memoising validator results keyed by factory, configuration and input outputs.
- Cost of `InputExpander` (e.g. scanning checkpoint metadata): caching, and batching across all free keys of one request. Both need constraints and qubes to be cheaply hashable and comparable.
- Response size: `possible_connections` is O(B^2) and `possible_inputs` is O(free keys x factories). Both are sent on every edit, and the MCP server forwards the whole response into LLM context. Possible remedies: an opt-in, or a lazy per-block endpoint.
