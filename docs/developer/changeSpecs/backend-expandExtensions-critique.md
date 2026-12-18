# Critique of Expand Left and Multi Input

Review of [backend-expandExtensions.md](./backend-expandExtensions.md). The goal and the core idea (a `BlockOutputConstraint` that corresponds to `BlockInstanceOutput`, evaluated in fiab-core) are taken as given. This document looks only for implementation problems the spec does not anticipate. Findings are roughly ordered by severity. Where a claim depends on library behaviour, I checked it against the installed versions (qubed 0.3.1, current plugins, current frontend).

## Summary of the important findings

1. The new `Either[BlockValidation, BlockValidationError]` shape conflicts with partial validation. The block that most needs constraints (one with a missing input) usually cannot produce an `output`. Under the proposed types it can only fail hard, and then it returns no constraints. The same refactor also drops `restrictions` on hard errors, and the frontend currently relies on those (see 1.2).
Response: the current validation implementations are needlessly eager, failing hard at the first sign of a problem -- we assume the plugin validation code is where most improvements will be. The "cannot derive restrictions" should simply put the default restrictions object there (ie, None) -- that is the current implementation, for both soft and hard errors. If the frontend operates with restrictions in the presence of hard errors it does not really make sense, a hard-errored block is currently never able to generate meaningful restrictions, hence the frontend may drop this. The "cannot derive output" in the presence of soft issues should be treated by defaulting to NoOutput, which automatically makes it "unexpandable  yet".
2. `QubedOutputConstraint(required: Qube)` with "sub-qube" semantics is not well defined on top of qubed set operations. It depends on axis order, raises on dtype mismatch, and cannot express most of the predicates the existing `intersect` methods use. So expand-left and expand-right will disagree, and `satisfied` can crash `validate_expand`.
Response: but does this rule out the whole idea, or only limit the amount of what can be expressed currently? Assume this proposal will trigger in the future either improvements to qube itself, or perhaps other flags to the QubedOutputConstraint, such as `allow_axisorder_permute`, `allow_dtype_conversion`, or these would be implicitly handled in the `satisfies` implementation, etc. With this in mind, is this still a valid concern?
3. Comparing positions in a topological order is enough to rule out cycles, but it also hides valid connections. Excluding descendants correctly needs reachability.
Response: good point, we should formulate cleanly -- we want to rule out cycle-inducing pair comparison, but no other
4. The claim in Task 2.4 that every expandable block has exactly one input is false: `fiab-plugin-test`'s `product_join` has inputs `["a", "b"]` and is returned by the expander. This affects the frontend even though the spec plans no frontend changes.
Response: good catch! These inputs are symmetric, meaning the implementation does not need to decide which one to use, ie, *both* should be considered (unless an input slot is already full). This needs a remark in the plan.
5. This is a breaking fiab-core contract change (major version bump, plugins must be released together with it, all stored blueprints get flagged as a version mismatch). The spec does not mention this.
Response: understood implicitly in the spec, but you correctly point out that a detailed implementation plan should mention this.

---

## 1. Validation result refactor (Task 2.5) vs. partial validation

### 1.1 A block with a missing input has constraints but no output

Today a block with an unconnected input reaches the plugin validator with that key missing from `inputs`. Every ecmwf/demo block then raises inside `_extract_dataset` / `inputs[...]` (anemoi raises explicitly), and `QubedPluginBuilder.validate` turns that into a hard error. So "missing input" is currently a hard error, and only by accident.

Response: but that sounds like something that can be improved on the plugin side, ie, is not inherent but only accidental downside, right?

Under the spec:
- hard error -> `BlockValidationError` -> no constraints,
- soft -> `BlockValidation` with a **mandatory** `output: BlockInstanceOutput`.

For almost every non-source block the output is derived from the input qube, so without the input there is no output. Plugins are left with two bad options. They can fail hard, and then `possible_connections`/`possible_inputs` are always empty for exactly the blocks the feature is meant for. Or they can return a fake output, and `NoOutput` is the obvious candidate. But `NoOutput` means "stop any expansion", it would be validated downstream as a real output, and compile would treat it as real.

The soft branch needs an "output unknown" state (e.g. `output: BlockInstanceOutput | None`). The backend must then treat a block with an unknown output the same as an invalid one for its descendants (skip them, but don't report an error on them), and it must not offer right-expansions from it.

Response: what would be the difference between NoOutput and OutputUnknown? They both should "stop any expansion" (to the right!). I don't think NoOutput has any other semantic significance. We could say "presence of NoOutput allows compilation and is not a sign of invalidity, whereas OutputUnknown means the block is not complete", but I don't like that because that duplicates the "there are some soft issues" information. What would a block that gives OutputUnknown but has no soft issues mean? That sounds like invalid state, but the types would allow it. I don't think we need to "copy" the "soft issues present" information into the output type. Or do I miss anything?

### 1.2 Restrictions are lost on hard errors (regression)

`QubedPluginBuilder.validate` deliberately passes `restrictions` as a mutable out-parameter and returns it **even when `factory.validate` raises**. The backend copies restrictions into `configuration_restrictions` *before* it checks for the error. Real blocks depend on this:
- ecmwf `Select`: sets `restrictions[DIMENSION]` (and `VALUES`), then raises `"Configuration option 'dimension' must be provided"` if the option is not configured yet,
- plotting: sets `restrictions[PARAM]` / `restrictions[SPLITBY]`, then reads config that may be missing.

In other words, the frontend's enum dropdowns for a freshly added, unconfigured block come from a validation that **failed**. The spec says "all validation errors so far were hard and only returned trivial `constraints`". That holds for constraints but not for restrictions. If `BlockValidationError` carries nothing, those dropdowns go empty. This is not caught by type checking, and probably not by the integration tests either.

Response: I think the problem here is that plugins treat missing option as hard error, which it is not. The spec could perhaps be clearer: hard error means "no amount of extra config or glyphs or inputs can make this block valid, some _already given_ information is fundamentally wrong (bad type, constraint breaching value, etc), whereas soft error means "some data is missing, but all the data that is not missing is _possibly_ correct". I understand this is a regression given current plugin implementations -- but a follow-up PR that turns all the "something missing" into eager return, or instead a smarter try-catch block that is capable of returning soft issues _and_ preserve the already set constraints, should not be hard, right? You however point out correctly that spec misses the regression, hence it should be pointed out there.

### 1.3 Exceptions as control flow lose constraints

The reason for the out-parameter trick in 1.2 is that `QubedBlockBuilder.validate` signals every problem by raising. Constraints computed inside `validate` will be lost in the same way whenever anything raises after they are computed, unless they are also collected through an out-parameter or computed in a separate hook. The spec only says "ensure each plugin sets constraints to `{}`". Since ecmwf/demo go through `QubedPluginBuilder`, the real question is what the `QubedBlockBuilder` API for constraints should be. A separate `constraints(block, partial_inputs)` method, independent of `validate`, seems a better fit than another out-parameter. Either way, the spec should decide this before plugins start emitting constraints.

Response: this is similar to 1.2; I think we just need a smarter and more careful logic inside each plugin's validate. We want a single, gradual entrypoint that sets constraints and looks for issues. We can retain the conceptual "on the first sign of trouble, give up", we just need to distinguish the trouble kind -- right?

### 1.4 Who detects "unassigned", and what does the frontend send

- The backend never checks `factory.inputs` against `instance.input_ids.keys()` in either direction. Missing keys are left to the plugin (see 1.1), and extra keys are not detected at all. `possible_connections` needs "unassigned keys" and `BlockInterconnection.target_key` must be a valid key, so the backend should compute this itself from the catalogue rather than infer it from the keys of `constraints`.
- The frontend sends `""` for unconnected inputs (`replace-block.ts`: `inputs[name] = ... : ''`). Today the backend treats `""` as a block id, so `topological_order` never emits that block and it is reported as "References non-existent block(s): ['']". Such a block is never validated, so it would never produce constraints. "Unassigned" has to include `""` (or the request should normalise it away). The same applies to `""` config values, but that belongs to partialValidity.

Response: good catches. The backend should treat extra input keys like it does extra configuration values. However, I don't think backend should be expected to determine free/unfree slots, because some can be conditional or exclusive. Hence deriving from the constraints is, I believe, the better call, even though with the current plugin implementation it would not really work.

### 1.5 One untyped `issues` bucket mixes two different severities

The spec moves "extra config" into `block_issues`, and partial validation will add "missing input" / "missing config". These are different:
- extra config: harmless, should not block saving or compiling,
- missing input / missing config: may be allowed when saving (partialValidity), but **must** block compiling.

`compile_builder` checks for missing configuration but **not** for missing inputs. It assumes validation already rejected those. Once missing inputs become soft, a blueprint can be saved and then crash inside plugin `compile` with a `KeyError` on `block.input_ids["dataset"]`. Either compile gets an explicit "all inputs assigned" check, or issues need a severity/kind so that compile (and template ingest, and the create/update routes) can tell what is fatal.

Response: ultimately, we want *any* soft issues block compiling, but never block saving. Regardless of how harmless they look -- extra config is expectedly a misconfiguration on the user site, an uncaptured intent. We do not want even start compiling this one, same for extra input. Missing config or missing input is a soft issue *only* if the plugin identifies it as such -- some inputs may be optional, exclusive, conditional, etc. Same for configuration values.

Also note that `create`/`update`/template ingest refuse to save when `block_errors` is non-empty. Moving extra config out of `block_errors` therefore means blueprints with extra config can now be saved. Extra values are stored and also passed to plugins unconverted, because `convert_known_configuration_values` passes unknown keys through. That may be intended, but it is a behaviour change. Also, because the frontend will not read `block_issues` yet, the extra-config message disappears from the UI.

Response: yes, saving blueprints with extra configs should allow for saving. The decision on not saving blueprints with hard errors is kinda arbitrary, we may lift it later.
A regression in the frontend for not displaying extra configs until it starts reading soft issues is not a showstoper, but should be indeed tracked, good catch.

### 1.6 Smaller points

- If a multi-input block has one valid upstream and one invalid upstream, it is currently skipped entirely (`if any(source_id in invalidable ...)`). It therefore produces no constraints for its *other*, unassigned inputs. That is probably acceptable, but the spec should say so explicitly.
Response: yes, hard invalidity is propagating to children, including making them unable to accept further inputs
- `compile.py` re-runs the validator and reads `.result`. The type checker will catch that, but it then has to decide how to treat soft issues (see 1.5).
Response: compile should fail in the presence of any soft issues -- this should go to spec

## 2. Constraint semantics and expressiveness (Task 1.2/1.3)

### 2.1 "Sub-qube" is not a single operation in qubed

qubed 0.3.1 has no subset operation, so `satisfied` has to be built from `-` / `&` / `==`. I tried it against `out = {param: [2t, tp], step: [0, 6], number: [1, 2, 3]}`:

| required | `(req - out)` empty | `(req & out) == req` |
|---|---|---|
| same axes, same order | True | True |
| same axes, **different axis order** | **False** | False |
| subset of axes (no `number`) | True | **False** |
| same, reordered, subset of axes | False | False |
| wildcards `['*']` on all axes | False | False |
| `step` given as `'0'` (str) | **raises AssertionError** (dtype mismatch) | |

Consequences:
- **Axis order matters.** Set operations group children by key level by level, so a `required` qube built by plugin A with a different axis order from plugin B's output never matches, and no error tells you why. Plugins have no shared canonical axis order.
- **Extra axes.** The two formulas disagree when `required` lacks axes that `out` has, which is the normal case (a block requires `param`/`step` and does not care about `number`). The spec needs to say which semantics it means. What plugins actually do today (`qubed_utils.contains`) is a projection check per axis ("every required value appears somewhere on that axis"). That is a different relation from point-set inclusion, and for ragged qubes (pressure-level vs surface params) the two give different answers.
- **Exceptions.** A dtype mismatch (int vs str, which is common: steps are compared via `str(x)` in the ecmwf plugin) raises instead of returning False. `satisfied` runs inside the O(B^2) loop of `validate_expand`, so it must not raise. It has to catch exceptions, or normalise dtypes first.
- **Wildcards do not express "has axis X".** That is the most common requirement in the existing `intersect` methods.

Performance of the operation itself is not a concern: about 0.1-0.4 ms for qubes of realistic size (e.g. 8 params x 13 levels x 41 steps x 51 members, unioned with surface params).

Response: noted, this is a future concern for expressibility of the `satisfied` operation. The initial `satisfied` implementation should be viewed as an MVP of sorts, maybe even a placeholder

### 2.2 Expand-left and expand-right will drift apart

Current `intersect` predicates that `required: Qube` cannot express:
- `EnsembleStatistics`: has `step`; all step strings have the same number of `-` parts; has `number` with **more than 1** value; has `param`,
- `Select`: has **any** dimension,
- `AnemoiTransform`: has `param` (as a right-expander). As a validator, it requires the checkpoint's input qube, which depends on configuration,
- `QubedOutput.datatype` / `metadata` are not covered by any constraint.

So "B appears in `possible_expansions` of O" and "O appears in `possible_connections` for B" will disagree, in both directions. Users will see the builder offer an edge from one side and not the other. Every block now carries two hand-maintained encodings of one predicate (`intersect` and the constraint for the unconfigured block), and they will drift. To get the correspondence you want, one of these is needed:
- a richer constraint language (axis presence, minimum cardinality, value inclusion with defined projection semantics, datatype), so that `intersect` can be *derived* in core as `constraint_for_unconfigured_block.satisfied(output)`, or
- an explicit decision that the two are allowed to disagree, plus a test that measures how much they do for the shipped plugins.

Response: this is confusing -- possible expansion is about block factories, whereas possible connection about block instances. They cannot agree/disagree, they deal with different concepts. It is valid to compare "does BI expand into a factory BF" with "does BI connect with a default empty instance coming from BF", and these should end up using the same code when the direction of expand matches that of connection (ie, both use the satisfy), but we dont strictly require symmetricity from start. But as the Qubed/satisfy capabilities will improve, the symmetricity should become mandateable -- or not?

### 2.3 RawOutputConstraint

- Match mode is unspecified (`match` / `fullmatch` / `search`). Mime types carry parameters (`text/plain; charset=utf-8`), which is why the codebase uses `startswith("text/plain")`. With `fullmatch`, plugin authors will write `text/plain` and silently fail to match.
Response: a minor detail -- fullmatch is better, hence the regexp author will need to include the full regexp
- Mime type alone cannot express what raw consumers actually distinguish on: `type_fqn` (the test plugin's expander branches on `int` vs `str`/`bytes`), `fetchable`, `url_dataformat` (a zarr consumer vs a gribdir consumer).
Response: should be fine for the MVP implementation, we will add more fields/capability if it becomes required
- Coercing `QubedOutput` to `RawOutput()` gives `application/octet-stream`. A permissive raw constraint (`.*`, e.g. "dump to file") will then match every qubed output, while that block's validator may reject `QubedOutput` (the test plugin's sinks don't, but nothing in the contract prevents it). The coercion is imposed by core, so a plugin cannot opt out. If the coercion stays, it should be documented as a contract that validators must honour. `QubedOutput.datatype` could be mapped to a mime type instead of falling back to octet-stream.
Response: correct, we _may_ in the future require a smarter cast into RawOutput, but not required for now
- `NoOutput` is not mentioned. It must never satisfy, and the `possible_connections` loop should skip it before calling `satisfied`.
Response: good catch, that should be included

### 2.4 Abstract base class vs closed union

`BlockInstanceOutput` is a closed `Union`. Making `BlockOutputConstraint` an abstract base class lets plugins subclass it and override `satisfied`. That contradicts "evaluated within fiab-core, not within a plugin" and puts arbitrary plugin code into the cross-plugin matching loop. A closed union, mirroring `BlockInstanceOutput`, keeps the correspondence explicit and also makes later serialisation to the frontend straightforward (discriminated union).
Response: good point. I initially wanted to use classes to make the type coercion in satisfy more streamlined, but we dont want plugins do any subclassing -- the spec needs a change

### 2.5 Necessary vs sufficient

The spec should say that a constraint is a *necessary* condition. A suggestion only means "not ruled out". The final validation can still fail, because:
- a constraint on key `k` is computed from the other inputs that are present, and connecting `k` can change what key `j` requires (anomaly: forecast vs climatology),
- constraints for unconfigured blocks are weaker than for configured ones (anemoi: checkpoint-dependent).

That is fine, since right-expansion is already optimistic. But it needs stating, so that nobody later reads `satisfied` as "this will validate".
Response: that is implicitly understood, that is the same as the configuration restrictions. Not needed in the spec, but may go to the detailed implementation plan

## 3. `possible_connections` (Task 3.2)

### 3.1 Topological order is sound but incomplete

If `idx(S) < idx(T)` in a topological order, then S is not a descendant of T, so adding `S -> T` is safe. The reverse does not hold: blocks after T in the order are often unrelated siblings, and connecting them is perfectly valid. A comparison based on topological index would therefore hide valid connections, especially in graphs with several independent branches (several sources feeding a multi-input product), which is exactly the multi-input case. Correct exclusion needs reachability: the descendant set of each target, or a transitive closure. For blueprints with tens of blocks, a DFS per target block is O(B*(B+E)), which costs essentially nothing.

Two details:
- Reachability should be computed on the full edge set. That includes blocks that were never visited (cycles, dangling references), not only the visited subgraph. In practice it doesn't change the result (invalid blocks have no output and invalidity propagates downstream), but it avoids relying on that.
- `topological_order` uses `queue.pop(0)`, which makes it O(n^2). That is irrelevant at current sizes, but worth fixing if you touch the function anyway (`collections.deque`).

Response: correct, this should be fixed in the spec, ie, we want to consider all valid connections that wont induce a cycle. I would say we should restrict it to visited blocks only, unless it introduces some unnecessary complication (this is an implementation detail tho). Good catch with the topological order, indeed the resulting implementation should be performant.

### 3.2 Scope vs motivation

The motivation lists "replace an existing arrow with a transform block". That needs the constraint on an **assigned** key, combined with right-expansion from the current source. The spec computes and exposes constraints only for unassigned keys, and constraints are not serialised to the client. So that UX case is not covered by this phase. That's fine if deliberate, but the REST shape (`possible_inputs` keyed only by unassigned inputs) should not make it awkward to add later.

Response: the "replace existing arrow with transform" is out of current scope, but indeed will come later. Lets keep it as is for now, and when that requirement come we will have plugins emit constraints for assigned plugins as well, and derive existing assignments by backend. I think there is already enough changes coming the plugin way that we need to postpone this.

### 3.3 Response size

`possible_connections` is O(B^2) and `possible_inputs` is O(unassigned keys x all factories). The response goes to the frontend on every edit, and the MCP server (`fable_add_block`) puts the whole `/expand` JSON into LLM context. Probably acceptable, but worth checking on the largest templates.

Response: acknowledged, no need to explicate anywhere

## 4. `possible_inputs` / ExpanderInput (Task 2.1, 3.3)

- **Type error in the spec:** `dict[BlockInstanceId, SerializedBlockExpansionInput]` holds one expansion per block. It needs to be a list, and with several unassigned keys per block it needs the key too: either nested by key, or `other_key` on each item (as the spec has it). `other_key` is ambiguous as a name, as the spec itself notes. Something like `target_key`, consistent with `BlockInterconnection`, would make the extra documentation unnecessary.
Response: good catch, should be a list. The other key must be inside. Happy with target key name instead. It is ok to also rename SerializedBlockExpansionOutput's field, to make it even more clear and less ambiguous

- **ExpanderInput is an inverse problem.** "Can factory F, under some configuration, produce an output satisfying C" is answerable for sources only by reasoning over their configuration space (which MARS params, which checkpoints). For transforms/products the output depends on an input that does not exist yet, so the plugin can only guess. Expect implementations to be heuristic and optimistic. Expect also that some will be expensive: anemoi would have to scan checkpoint metadata for every call, and it gets called for every unassigned key on every `/expand`. Calls with equal constraints repeat across edits, so this is a natural place to cache. Note that `Qube` hashability/equality cost would then matter.
Response: heuristics and optimism in implementations is implicitly understood, no need to explicate anywhere. The cacheability/batch processing/hashability etc for performance is a future concern that should be noted

- `restrictions` returned by ExpanderInput mean "configure the new block like this so its output satisfies C". That is a different meaning from right-expansion restrictions ("configure the new block like this so it accepts O"). Same type, different intent. Worth a docstring.
Response: correct. This could perhaps be considered with the naming convention that we decide on for the "other key" in SerializedBlockExpansion* classes. There should be some clear convention to denote whether we are talking about existing or new block, and which one

## 5. `inputKey` on right-expansion (Task 2.3/2.4)

- `fiab-plugin-test` `product_join` has `inputs=["a", "b"]` and is returned by `expander` for `int` outputs. The plugin must either emit two `BlockExpansionOutput`s (one per key) or choose one.
- If it emits two, the frontend shows them as duplicates in `toPluginFactoryIds`. Worse, `toExpansionRestrictionMap` is keyed by factory, so the second entry's restrictions overwrite the first's, and restrictions may legitimately differ per key. The frontend also wires new blocks via `nodeFactory.inputs[0]` (`useSidebarBlockDrop.ts`), so an expansion for key `b` would get connected to `a`. "No frontend change" therefore still changes what users see once any multi-input factory is involved.
Response: already noted above, this is not that bad given that these inputs are symmetric, but still worth consideration. The plugin should return two expansions, one for a and another for b, I dont think we should instead allow having one expansion correspond to multiple keys. I dont even think anything should forbid the user to feed a single output into both keys, should they desire so, even though logically it makes little sense. The frontend will need to support this first-class. If the changeset in frontend would be too involved, we will instead accept a regression within this spec, and note it as a future concern for the frontend to handle. It is a requirement for this spec that all frontend changes are limited in size.

## 6. Contract, versioning, typing

- **Major bump.** Renaming `Expander`/`BlockExpansion`, changing the `Validator` return type and adding a `Plugin` field all break plugins. Compatibility is "plugin major == fiab-core major", so ecmwf/demo/test plugins and any third-party plugin have to be released together with core. If the new `Plugin` field has no default, any plugin built against old core fails to construct (`TypeError`) instead of failing gracefully. A default of `lambda _: []` would make the field addition itself non-breaking, even though the rest of the change is breaking anyway.
Response: implicitly understood, this is a major compatibility breaking spec. It is assumed that once it lands, existing databases, serialized blueprints, etc, become incompatible, and a complete release must happen.
- **Stored blueprints.** Every stored blueprint gets the `CoreVersionMismatch` tag after the bump, although the persisted shape (`BlockInstance`) does not change at all. The tag will be noise in this case. Either accept that, or reconsider what `fiabcore_major` on a blueprint is meant to track.
Response: that is accepted, core version mismatch is desired here, for safety and consistency
- **The `InputKey` NewType adds more churn than it looks.** A plain `str` literal is not assignable to a `NewType`. Every `inputs["dataset"]`, `block.input_ids["initial conditions"]` and class attribute `inputs: list[str] = ["dataset"]` in plugins becomes a type error, or needs `InputKey(...)` wrapping. That is mechanical but spread across all plugins and third-party code. The spec also contradicts itself here: `constraints: dict[str, ...]` (2.5) and `target_key: str` (3.2) should be `InputKey` if 2.2 is done.
Response: yes, InputKey wrapping is accounted for, and its large impact is acknowledged. The crucial thing is that yes there are many callsites / affected places, but migration of each individual one is trivial, which makes it acceptable. No third-party plugin is of concern at the moment, the spec is limited to this repository. The 2.5/3.2 annotations are indeed to be fixed in the spec, good catch
- **Not type-checked call sites.** `fiab-core/scripts/performanceSuite/*` call `plugin.validator(...)` / `plugin.expander(...)`. Check that they are covered by the type checker, or they will break silently.
Response: why do you think they are not type checked -- have you looked at the justfile? I thought we glob over scrips and type check them explicitly?
- **`SerializedBlockExpansion` rename.** The JSON field names do not change and the frontend schema is already called `BlockExpansionSchema`, so renaming the backend class has no wire impact. The frontend rename in Task 2.1 is optional.
Response: if it is optional then we can remove it from the spec and only mention it in the frontend impacts, as a suggestion to rename to keep things synchronized, but leave the decision to frontend architects
- **Naming.** The spec uses `ExpandOutput`, `ExpanderInput` and `ExpanderLeft` for related things. One consistent pair (e.g. `OutputExpander` / `InputExpander`, matching `BlockExpansionOutput` / `BlockExpansionInput`) would avoid confusion in plugin code. `ExpanderInput` should also return a `list[...]`, not a single `BlockExpansionInput`.
Response: since we are going to rename things in this spec a lot, making them more consistent is a good idea

## 7. Tests

- "Existing tests pass without non-trivial change" is realistic for plugins. In the backend, around 40 sites in tests construct `BlockValidation` / plugins directly (e.g. `test_compile.py`). Those are mechanical, but expect the churn.
Response: mechanical changes with lot of churn is fine
- Nothing in the plan would catch the restrictions regression from 1.2. A unit test that asserts restrictions on an unconfigured `Select` block (ecmwf) would.
Response: lack of unit test coverage of this kind is fine for now, especially since it would be a temporary hindrance given the regression. It should be rectified by the time we fix the regression
- For `satisfied`, the fiab-core unit tests should cover the cases from the table in 2.1: axis order, missing axes, dtype mismatch, `NoOutput`, mime parameters. Otherwise the semantics will be decided by whatever the first implementation happens to do.
Response: we need to be careful here, given that we accept a "placeholder" behaviour for start. The tests should be thus mainly positive, as in, test that expected-to-work cases work, but _not_ test cases that dont work yet but will be fixed later. However, negative cases that should return a False even in the future can of course be present
