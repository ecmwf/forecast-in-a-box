# Expand Left and Multi Input

Certain blocks will require supporting multiple inputs, eg validation/anomaly products that need climatology inputs, or some regional models, or models with observations.
Currently, we expand to the right, meaning for a given block, we alllow adding consumers of its output.
To allow multi input per block, as well as unlock other UX features, such as:
- starting from a product block and suggesting source blocks for its inputs,
- connecting an existing product and source block,
- replacing an existing arrow with a transform block,
we need to move from `plugin.expand(input) -> *blocks` to `plugin.expand(*inputs, *outputs) -> *blocks`.
The expansion needs to be partial, as in, "given pre-existing inputs and/or outputs, can a block be put between them so that, with perhaps other blocks fed to it as missing inputs/outputs, it would yield a valid blueprint?".

## Details
- Expander(Right) signature changes from `BlockInstanceOutput -> [FactoryId, Restrictions]` to additionally denote which `inputKey`s can the BlockInstanceOutput be fed into,
- Partial validation of BlockInstances -- not having all inputs and configuration options allows for determining inputs/outputs (and in some limited sense, validity),
- A new class `BlockOutputConstraint`, such that:
  - any partially initialized BlockInstance can generate `{inputKey: BlockOutputConstraint}`,
  - we can evaluate `blockInstanceOutput |= blockOutputConstraint` (note: within fiab-core, not within a plugin),
  - every plugin implement `ExpanderLeft` with signature of `BlockOutputConstraint -> [FactoryId, Restrictions]`.

## Steps
### Task 1: New Fiab-Core Classes
Only new code / transparent refactoring.
1. Refactoring: inside fiab-core, turn `fable.py` into `fable/`, with submodules `templates.py` (BlueprintTemplate* classes), `boundary` (BlockInstanceOutput, members of that Union, functions operating on that members, BlockExpansion, ConfigurationOptionRestriction), and `core` (all the rest). The `__init__` would re-export all so that no other code needs to change.
2. InputConstraints: in `fable/boundary.py`, introduce the `QubedOutputConstraint` and `RawOutputConstraint` classes, and `BlockOutputConstraint` as their abstract base class ancestor:
  1. The QuebedOutputConstraint would consist just of a `required: Qubed` field,
  2. The RawOutputConstraint would consist of `mime_type_regex` of type `re.Pattern`,
3. On each `OutputConstraint` class, implement a `satisfied(self, output: BlockInstanceOutput) -> bool` function (abstract method on the ancestor):
  - it first tries coerces the `output` class: any `QubedOutput` converts to default `RawOutput`, but any `RawOutput` gives early `return False` in the `QubedOutputConstraint`,
  - for qubed, it checks whether required is a sub-qubed the qubed of the output,
  - for raw output, it evaluates the Pattern.
### Task 2: Plugin Interface Change
Impact all over the codebase due to contract change, but to be done in a minimalistic way, just to make the type check pass and runtime not crash.
1. Rename the Plugin class's Expander to ExpandOutput and BlockExpansion to BlockExpansionOutput. Add another field there, ExpanderInput, accepting BlockOutputConstraint and returning BlockExpansionInput. Propagate the name change to all plugins and backends. Rename backend's SerializedBlockExpansion to also add the Output prefix there, ensure that Frontend is updated to rename as well. Implement the ExpanderInput in all plugins as returning `[]`.
2. Introduce a new type for InputKey, and replace all the `str` where an input key is being referred to (BlockFactory's `inputs: list[str]`, BlockInstance's `input_ids` keys, etc. Make sure to propagate this change to the backend codebase and possibly plugins as well.
3. Add the `inputKey: InputKey` to the BlockExpansionOutput. Note that BlockExpansionInput holds no key because (currently) there is only one output per block.
4. Ensure that each plugin that implements expand fills inputKey correctly. All blocks in all plugins that support expanding have currently exactly one input, hence there should be no ambiguity.
5. Refactor `BlockValidation` class: add a field `constraints: dict[str, BlockOutputConstraint]`, replace `result` with `output: BlockInstanceOutput`, and add field `issues: list[str]`. Replace the Validator's return type with `BlockValidationResult = Either[BlockValidation, BlockValidationError]`. Drop the `is_hard` from the BlockValidationError, drop the `__add__`. This should again allow for a straightforward refactor -- all validation errors so far were hard and only returned trivial `constraints`, hence they can be safely omitted. The idea behind this refactor is to make the separation between hard and soft issues cleaner on type level -- soft issues allow for output + constraints, hard issues allow for nothing.
6. Ensure each plugin sets this `constraints` explicitly to `{}`.
### Task 3: Backend REST API
Adding new fields to the Backend responses in REST API, but not updating the frontend to utilize them, except for adding these fields to mocks and tests.
1. Ensure the inputKey value from BlockExpansion is propagated into SerializedBlockExpansionOutput as a new field.
2. Add a new field `possible_connections: list[BlockInterconnection]` to the BlueprintValidationExpansionResponse. The `BlockInterconnection` class has fields `source_block: BlockInstanceId`, `target_block: BlockInstanceId`, `target_key: str`. This would be computed when `validate_only` is False, and the `satisfied` field would be utilized for that. For each block which has some unassigned constrainable inputs (ie, go over the values of the `constraints` returend by the `validate`), we iterate over all block instance outputs which are not topological descendants of it, and if they `satisfy` the constraint, we put them here. This should go quite late in the `validate_expand` implementation, ie, we presume all glyphs resolved, cycles excluded, validation finished, etc. Note that currently `topological_order` emits an iterator, we may instead want to return a richer structure that allows for fast `cmp` queries. Think about performance here!
3. Add a new field `possible_inputs: dict[BlockInstanceId, SerializedBlockExpansionInput]` to the BlueprintValidationExpansionResponse. For each unassigned constrainable input, invoke each plugin's ExpanderInput and put the outcome to `possible_inputs`. The SerializedBlockExpansionInput mirrors the BlockExpansionInput, but also has field `other_key: InputKey`. Make sure to document intelligently, ie, the `other_key` does pertain to the outer key (the block being expanded by this), not to the inner factory id (the expanding block). It makes sense to popualte `possible_inputs` at the same time as you populate `possible_connections`, ie, as you iterate over blocks and their `constraint` outputs.
4. Add a new field, `block_issues`, to the BlueprintValidationExpansionResponse, as a `dict[BlockInstanceId, list[str]]`, collected from the validation's result. Change the "block contains extra config options" validation to go in there instead of into `block_errors` -- that is not a hard failure.


## Notes on tests
At this stage, most of confidence should stem from type checking succeeding.

We want some unit test coverage in fiab-core, but no need to overdo it.

In plugins, no new unit tests should be needed, but existing ones should pass without any (non-trivial) change.

In the backend, we may want some non-trivial extension of unit tests that handle the `validate_expand` if there are any -- if not, skip.
It is expected that some changes would be done to the `utility.graph` submodule -- make sure to cover that properly with unit tests.
Since that module is independent of all the domain logic and operates on protocols / abstract classes, it should be simple to create fake data for it to simulate various graph inputs.

For integration tests in the backend, no new scenarios should be added.
Existing ones should pass without any (non-trivial) change.
