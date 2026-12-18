# Expand Left and Multi Input

Certain blocks will require supporting multiple inputs, eg validation/anomaly products that need climatology inputs, or some regional models, or models with observations.
Currently, we expand to the right, meaning for a given block, we alllow adding consumers of its output.
To allow multi input per block, as well as unlock other UX features, such as:
- starting from a product block and suggesting source blocks for its inputs,
- connecting an existing product and source block,
- replacing an existing arrow with a transform block (out of scope of this spec, a later goal),
we need to move from `plugin.expand(input) -> *blocks` to `plugin.expand(*inputs, *outputs) -> *blocks`.
The expansion needs to be partial, as in, "given pre-existing inputs and/or outputs, can a block be put between them so that, with perhaps other blocks fed to it as missing inputs/outputs, it would yield a valid blueprint?".

This first implementation is deliberately minimal and causes regressions, mostly due to current plugins treating missing configuration/inputs as hard errors.
These are fixed by follow-ups, described in [plugin consequences](./backend-expandExtensions-pluginConsequences.md) and [frontend regressions and suggestions](./backend-expandExtensions-frontendRegressionsAndSuggestions.md).
Frontend changes within this spec are limited in size (schemas, mocks, minimal wiring); regressions requiring larger frontend work are accepted and tracked in the frontend document.

## Details
- OutputExpander (formerly Expander) signature changes from `BlockInstanceOutput -> [FactoryId, Restrictions]` to additionally denote which `InputKey`s can the BlockInstanceOutput be fed into,
- Partial validation of BlockInstances -- not having all inputs and configuration options allows for determining inputs/outputs (and in some limited sense, validity),
- A new type `BlockOutputConstraint`, such that:
  - any partially initialized BlockInstance can generate `{InputKey: BlockOutputConstraint}`, for its unassigned inputs only,
  - we can evaluate `blockInstanceOutput |= blockOutputConstraint` (note: within fiab-core, not within a plugin),
  - every plugin implements `InputExpander` with signature of `BlockOutputConstraint -> [FactoryId, Restrictions]`.

### Hard and soft issues
- Hard error: some _already given_ information is fundamentally wrong (bad type, a value breaching a restriction, an incompatible input). No amount of extra config, glyphs or inputs can make the block valid.
- Soft issue: some information is missing, and everything that is given is possibly correct, meaning it can in theory be extended to a compilable block. Only the plugin decides whether a missing input or config is a soft issue -- inputs and configs may be optional, exclusive or conditional.
- A soft result that cannot derive its output uses `NoOutput`, which makes it unexpandable (to the right) yet. There is no separate "output unknown" state, the presence of soft issues carries that information.
- A soft result that cannot derive restrictions uses the default (empty) restrictions. A hard error carries no restrictions and no constraints.
- Propagation: hard invalidity propagates to all descendants, as now -- they are not validated and cannot accept further inputs. Children of a soft-issue block are validated normally if it yields a real output. If it yields `NoOutput`, its children are not validated, and each gets a soft issue that its upstream is incomplete (transitively).
- Any soft issue (plugin-reported or backend-detected) makes compilation fail early. Soft issues never block saving; hard errors keep blocking saving. The exception is plugin template ingestion, which fails on any soft issue too.

## Steps
### Task 1: New Fiab-Core Classes
Only new code / transparent refactoring.
1. Refactoring: inside fiab-core, turn `fable.py` into `fable/`, with submodules `templates.py` (BlueprintTemplate* classes), `boundary` (BlockInstanceOutput, members of that Union, functions operating on that members, BlockExpansion*, ConfigurationOptionRestriction), and `core` (all the rest). The `__init__` would re-export all so that no other code needs to change.
2. Constraints: in `fable/boundary.py`, introduce the `QubedOutputConstraint` and `RawOutputConstraint` classes, and `BlockOutputConstraint` as their closed Union (mirroring `BlockInstanceOutput`; plugins do not subclass):
  1. The QubedOutputConstraint would consist just of a `required: Qube` field,
  2. The RawOutputConstraint would consist of `mime_type_regex` of type `re.Pattern`, evaluated with full-match semantics (the constraint author writes the complete pattern).
3. Implement `satisfied(constraint, output: BlockInstanceOutput) -> bool` in core (a function dispatching over the Union, or methods on the final classes):
  - `NoOutput` never satisfies anything,
  - it first coerces the `output` class: any `QubedOutput` converts to default `RawOutput`, but any `RawOutput` gives early `return False` in the `QubedOutputConstraint`,
  - for qubed, it checks whether required is a sub-qube of the qube of the output. This is an MVP / placeholder implementation, its precise semantics (axis order, dtypes, extra axes, wildcards) are expected to improve and are not part of the contract yet,
  - for raw output, it evaluates the Pattern,
  - it never raises, an internal failure means not satisfied.
### Task 2: Plugin Interface Change
Impact all over the codebase due to contract change, but to be done in a minimalistic way, just to make the type check pass and runtime not crash.
1. Rename the Plugin class's `Expander` to `OutputExpander` and `BlockExpansion` to `BlockExpansionOutput`. Add another field there, `InputExpander`, accepting `BlockOutputConstraint` and returning `list[BlockExpansionInput]`. Propagate the name change to all plugins and backends. Rename backend's `SerializedBlockExpansion` to `SerializedBlockExpansionOutput`, and introduce `SerializedBlockExpansionInput`. Implement the `InputExpander` in all plugins as returning `[]`, except for the test plugin (see 6.).
2. Introduce a new type for InputKey, and replace all the `str` where an input key is being referred to (BlockFactory's `inputs: list[str]`, BlockInstance's `input_ids` keys, etc. Make sure to propagate this change to the backend codebase and possibly plugins as well.
3. Add the `target_key: InputKey` to the BlockExpansionOutput. Note that BlockExpansionInput holds no key because (currently) there is only one output per block.
4. Ensure that each plugin that implements expand fills `target_key` correctly. A factory with multiple inputs emits one expansion per eligible key (eg, test plugin's `product_join` emits one for `a` and one for `b`). Nothing forbids feeding a single output into multiple keys of the same block.
5. Refactor `BlockValidation` class: add a field `constraints: dict[InputKey, BlockOutputConstraint]`, replace `result` with `output: BlockInstanceOutput`, and add field `issues: list[str]`. Replace the Validator's return type with `BlockValidationResult = Either[BlockValidation, BlockValidationError]`. Drop the `is_hard` from the BlockValidationError, drop the `__add__`. All validation errors so far were hard, hence this is a straightforward refactor. The idea behind this refactor is to make the separation between hard and soft issues cleaner on type level, as described in the Hard and soft issues section. A key present in `constraints` means "this input is unassigned and suggestions are wanted"; an absent key means no suggestions for that input.
  - Regression: current plugins set restrictions and then raise on missing config (eg ecmwf `Select`, map plot), which now becomes a hard error with no restrictions. This is fixed by the plugin follow-ups.
6. Ensure each plugin sets this `constraints` explicitly to `{}`, except for the test plugin: it serves no purpose other than testing, so it can be changed arbitrarily to emit real constraints and implement a real `InputExpander`, such that the existing scenarios exercise the new code paths.
### Task 3: Backend REST API
Adding new fields to the Backend responses in REST API, but not updating the frontend to utilize them, except for adding these fields to mocks and tests.
1. Ensure the `target_key` value from BlockExpansionOutput is propagated into SerializedBlockExpansionOutput as a new field. Naming convention for all the classes here: `target_key` is always the input key of the _consuming_ block, the class name tells which block is new -- in `SerializedBlockExpansionOutput` the consumer is the new block, in `SerializedBlockExpansionInput` and `BlockInterconnection` the consumer is the existing block. Document this in the docstrings, as well as the corresponding meaning of restrictions: "configure the new block so that it accepts the existing output" vs "configure the new block so that its output satisfies the existing constraint".
2. Add a new field `possible_connections: list[BlockInterconnection]` to the BlueprintValidationExpansionResponse. The `BlockInterconnection` class has fields `source_block: BlockInstanceId`, `target_block: BlockInstanceId`, `target_key: InputKey`. This would be computed when `validate_only` is False, and the `satisfied` would be utilized for that. For each block which has some unassigned constrainable inputs (ie, go over the keys of the `constraints` returned by the `validate`), we iterate over all visited block instance outputs whose connection would not induce a cycle (ie, the source is neither the target nor its descendant), skipping `NoOutput`s, and if they `satisfy` the constraint, we put them here. This should go quite late in the `validate_expand` implementation, ie, we presume all glyphs resolved, cycles excluded, validation finished, etc. Note that a comparison of positions in a topological order is not enough (it would exclude valid connections between sibling branches), we need reachability. Think about performance here!
3. Add a new field `possible_inputs: dict[BlockInstanceId, list[SerializedBlockExpansionInput]]` to the BlueprintValidationExpansionResponse. For each unassigned constrainable input, invoke each plugin's InputExpander and put the outcome to `possible_inputs`. The SerializedBlockExpansionInput mirrors the BlockExpansionInput, but also has field `target_key: InputKey`. It makes sense to populate `possible_inputs` at the same time as you populate `possible_connections`, ie, as you iterate over blocks and their `constraint` outputs.
4. Add a new field, `block_issues`, to the BlueprintValidationExpansionResponse, as a `dict[BlockInstanceId, list[str]]`, collected from the validation's result. Additionally, backend-detected soft issues go there: change the "block contains extra config options" validation to go in there instead of into `block_errors`, and treat input keys not declared by the factory the same way. Consequently, blueprints with extra config or input keys become savable. The frontend does not display `block_issues` yet, an accepted regression.
5. Make compilation fail early in the presence of any soft issue, whether reported by the plugin's validator or detected by the backend.
6. Make plugin template ingestion fail in the presence of any soft issue, in addition to the hard errors as now.


## Notes on tests
At this stage, most of confidence should stem from type checking succeeding.

We want some unit test coverage in fiab-core, but no need to overdo it.
For `satisfied`, test positive cases that must work now, and negative cases that must stay negative permanently (eg, `NoOutput`, raw vs qubed mismatch) -- but do not pin down placeholder behaviour that is expected to change.

In plugins, no new unit tests should be needed, but existing ones should pass without any (non-trivial) change.

In the backend, we may want some non-trivial extension of unit tests that handle the `validate_expand` if there are any -- if not, skip.
It is expected that some changes would be done to the `utility.graph` submodule -- make sure to cover that properly with unit tests (siblings, diamonds, cycles, dangling references, one source feeding two keys of a single block).
Since that module is independent of all the domain logic and operates on protocols / abstract classes, it should be simple to create fake data for it to simulate various graph inputs.
Mechanical churn in existing tests (constructing `BlockValidation` or plugins directly) is expected and acceptable.

For integration tests in the backend, no new scenarios should be added.
Existing ones should pass without any (non-trivial) change.
