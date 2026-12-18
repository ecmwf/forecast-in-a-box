# Expand Extensions: Spec Amendments

Proposed edits to [backend-expandExtensions.md](./backend-expandExtensions.md), derived from the critique and your responses. Draft for review.

## Motivation / scope
- Mark "replace an existing arrow with a transform block" as out of scope for this spec (it stays in the motivation as a later goal). Constraints are emitted only for unassigned keys in this phase.
- State that the frontend changes are deliberately small (mocks, schemas, minimal wiring). Regressions that would need larger frontend work are accepted and tracked separately.
Response: ok, include the name of the frontend file in this note
- State explicitly that this first implementation causes regressions (listed below), which are fixed by follow-ups in the plugins and the frontend.
Response: ok, include the name of the frontend/plugin files in this note

## Hard vs soft semantics (new subsection under Details, used by Task 2.5)
- Hard error: some information that is *already given* is fundamentally wrong (bad type, a value breaching a restriction, an incompatible input). No amount of extra config, glyphs or inputs can make the block valid.
- Soft issue: some information is missing, and everything that *is* given is possibly correct. Only the plugin decides whether a missing input/config is a soft issue, because inputs/configs may be optional, exclusive or conditional.
Response: "is possibly correct" -> "is possibly correct, meaning it can in theory be extended to a compilable block"
- A soft result that cannot derive its output uses `NoOutput`. That makes the block not expandable to the right yet. There is no separate "output unknown" state, because "soft issues present" already carries that information.
- A soft result that cannot derive its restrictions uses the default (empty) restrictions. A hard error carries no restrictions and no constraints.
- Propagation: hard invalidity propagates to all descendants, as today. They are not validated, and they cannot accept further inputs. For a soft-issue block: if it yields a real output, its children are validated normally. If it yields `NoOutput`, its children are not validated, and each child gets a soft issue saying the upstream block is incomplete (this applies transitively). *This rule is my proposal, see the unsure list.*
Response: I like your suggestion, include it. However, put to the future concerns file a note that "children that have NoOutput as a block should get a soft issue as before but additionally should themselves be validated, with no value in place of that input. However, we need to take care of not propagating output constraints for these inputs, ie, it requires backend understanding assignments to input in greater detail" -- ie, this couples nicely together with the "replace arrow with transform" effort
- Any soft issue (plugin-reported or backend-reported) makes compilation fail. Soft issues never block saving. Hard errors keep blocking saving for now (a rule that may be lifted later).
Response: makes compilation fail -> compilation fail *early*. The "rule may be lifted later" should go to future concerns, does not need to be in the spec

## Task 1 (fiab-core classes)
- `BlockOutputConstraint` becomes a closed union `QubedOutputConstraint | RawOutputConstraint` (mirroring `BlockInstanceOutput`) instead of an abstract base class. Plugins do not subclass it. `satisfied` is implemented in core only.
- `satisfied` rules to add:
  - `NoOutput` never satisfies any constraint.
  - `RawOutputConstraint` uses full-match regex semantics; constraint authors must write the complete pattern.
  - `satisfied` never raises; an internal failure counts as not satisfied.
- State that the qubed `satisfied` implementation is an MVP/placeholder. Its exact semantics (axis order, dtypes, extra axes, wildcards) are expected to improve later and are not part of the contract yet.

## Task 2 (plugin interface)
- Naming: use one consistent naming scheme throughout:
  - `OutputExpander` / `InputExpander` for the plugin fields,
  - `BlockExpansionOutput` / `BlockExpansionInput` for the plugin-side results,
  - `SerializedBlockExpansionOutput` / `SerializedBlockExpansionInput` for the backend-side results.
  
  This replaces the mix of `ExpandOutput`, `ExpanderInput` and `ExpanderLeft`.
- `InputExpander` takes a `BlockOutputConstraint` and returns a `list[BlockExpansionInput]`.
- Drop the requirement to rename the frontend schema. Move it to the frontend suggestions.
- Task 2.3/2.4: rename `inputKey` to `target_key` (see the naming convention below). Correct the claim that all expandable blocks have exactly one input:
  - a multi-input factory emits one expansion per eligible key (test plugin `product_join`: one for `a`, one for `b`);
  - nothing forbids feeding one output into several keys of the same block.
- Task 2.5:
  - `constraints` is keyed by `InputKey`;
  - add the hard/soft definitions above;
  - say explicitly that the presence of a key in `constraints` means "this slot is free and suggestions are wanted";
  - say explicitly that the absence of a key means no suggestions for that slot;
  - acknowledge the regression that restrictions on unconfigured blocks (e.g. ecmwf `Select`, map plot) disappear until the plugins report missing config as a soft issue.

## Task 3 (REST API)
- Naming convention for keys: `target_key` is always the input key of the *consuming* block. The class name tells which block is new:
  - in `SerializedBlockExpansionOutput` the consumer is the new block;
  - in `SerializedBlockExpansionInput` and `BlockInterconnection` the consumer is the existing block.
  
  Document this once, in docstrings. Also document that restrictions in an output-expansion mean "configure the new block so that it accepts the existing output", while in an input-expansion they mean "configure the new block so that its output satisfies the existing constraint".
- Task 3.2:
  - `target_key: InputKey`;
  - replace "not topological descendants, fast cmp" with: all connections that do not create a cycle (the source is neither the target nor one of its descendants), restricted to visited blocks;
  - sources with `NoOutput` are skipped;
  - drop the topological-index comparison idea, because it is sound but misses valid connections.
- Task 3.3: `possible_inputs: dict[BlockInstanceId, list[SerializedBlockExpansionInput]]`, where each item carries `target_key`.
- Task 3.4:
  - `block_issues` collects plugin-reported soft issues plus backend-detected ones: extra config values, and extra input keys (input keys not declared by the factory, treated the same way as extra config).
  - Note that blueprints with extra config/input keys become savable.
  - Note that the frontend does not display them yet (accepted regression).
- New item: compilation (`compile_builder`) fails when any soft issue is present, whether reported by the plugin validator or detected by the backend.

## Notes on tests
- Unit tests for `satisfied`: positive cases that must work now, plus negative cases that must stay negative permanently (e.g. `NoOutput`, raw vs qubed mismatch). No tests that pin down placeholder behaviour expected to change.
- `utility.graph`: tests for the cycle-free-connection query (siblings, diamonds, cycles, dangling references, duplicate edges from one source into two keys).
- Accept a lot of mechanical test churn (around 40 places that construct `BlockValidation`/plugins directly).
