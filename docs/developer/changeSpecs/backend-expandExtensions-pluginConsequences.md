# Expand Extensions: Plugin Consequences

Follow-up work on the plugins after [the spec](./backend-expandExtensions-spec.md) has been implemented and merged into a branch, to be done before a release from that branch. The spec leaves the plugins in a minimal state: every plugin emits empty constraints, every `InputExpander` returns nothing, and missing configuration or inputs are still reported as hard errors. That causes regressions (mainly lost configuration restrictions) and leaves the new left-expansion features without content.

Items are ordered by priority within each section: regressions first, then cheap wins. The focus is `fiab-plugin-ecmwf`. The demo plugin is mentioned only where relevant. The test plugin is considered ready: it already gets real constraints and a real `InputExpander` within the spec, because it exists only for testing and can be changed mechanically.

## A. qubed / fiab-core `satisfied`
The spec ships a placeholder sub-qube check. Qubed set operations depend on axis order (a required qube with the axes in a different order than the output never matches), give inconsistent results when the output has axes that the required qube lacks, and raise on dtype mismatches. The items below make `satisfied` usable for real constraints without waiting for changes in qubed itself.

- Make the qubed `satisfied` independent of axis order by using axis-projection semantics: every axis of `required` must be present in the output, and its values must be a subset of the output's values on that axis. That is what the ecmwf plugin's own `contains` helper already does. It removes both the axis-order problem and the extra-axes problem. Exact point-set (ragged) semantics are deferred.
- Normalise dtypes when comparing values (e.g. compare string representations), as the ecmwf plugin already does for steps. Otherwise `0` vs `'0'` is a permanent false negative.
- Give a wildcard value in `required` (qubed's wildcard) the meaning "the axis must be present, with any values". This one addition covers most current `intersect` predicates ("has param", "has step", "has any dimension").
- An empty `required` qube means "any qubed output". Constraints for blocks that accept anything are then free to express.
- Leave out: cardinality conditions (more than one member), structural predicates (homogeneous step shape), and constraints on `datatype`/`metadata`. See [future concerns](./backend-expandExtensions-futureConcerns.md).
- Unit tests: the cases that must work now, plus permanent negatives.

## B. fiab-core `tools` (generic, fixes most regressions at once)
All ecmwf and demo blocks go through the tools module (`QubedPluginBuilder` / `QubedBlockBuilder`), which turns any exception raised by a block's `validate` into a hard error. Restrictions survive today only because they are a mutable out-parameter that is returned even on failure. The spec's result type removes that, so the fix belongs in tools: distinguish the kind of trouble, and keep what was collected before it.

- Introduce soft-issue exception types in tools, e.g. "missing configuration" and "missing input". Make the typed configuration accessors of the rich block instance raise "missing configuration" when the option is absent (wrong types etc. stay hard). Every block that reads its config through these accessors then turns a missing option into a soft issue without any change to the block itself.
- Provide a tools-level helper to require an input by key, which raises "missing input" when the key is absent. Replace the plugin's own input-extraction helper and the direct dictionary lookups with it. A present but non-qubed input stays a hard error.
- `QubedPluginBuilder` validation, outcomes by what happened:

  | Outcome | Result |
  |---|---|
  | soft exception | soft result: `NoOutput`, the restrictions and constraints collected so far, the exception message as the issue |
  | any other exception | hard error |
  | normal return | the output, with restrictions and constraints |

- Constraints out-parameter: next to restrictions, a block's `validate` receives a mutable constraints mapping. Alternatively, bundle both into one context object to limit future signature churn. This gives the single, gradual entrypoint: set constraints and restrictions as early as possible, then check further and raise.
- Multiple soft issues: nothing forces a block to raise at the first missing item. A block may collect soft issues as it goes and raise or return only when it cannot continue. Tools could support this through the same context object (an `issues` list that the block appends to, and that ends up in the soft result).
- The tools' "only qubed inputs accepted" check stays a hard error. Make sure that a missing key does not trigger it: an absent input is not a non-qubed input.
- `InputExpander` support: an optional hook on the block builder, e.g. "given a constraint, can a default instance of this block produce a satisfying output, and under which restrictions", defaulting to "no". `QubedPluginBuilder` iterates over all blocks and ignores raw constraints.
- Optional, towards the left/right symmetry: a default `intersect` derived from the constraint of an empty instance (validate with no config and no inputs, then check `satisfied`). Only viable where validating an empty instance is cheap and has no side effects.

## C. ecmwf plugin: regressions first
These blocks set restrictions and then read config that may be missing. With B in place, most need only a verification that the frontend gets the restrictions again. A few need their reads reordered.

- `Select`: restricts `dimension`, then raises when it is unset; the same for `values`. Fixed by B. Verify that both dropdowns come back.
- `MapPlotSink`: restricts `param` and `splitby`, then reads config. Fixed by B. Verify.
- `DerivedParameters` (`ThermalIndices`, `WindSpeed`) and `PredefinedThresholdProbability`: they restrict `param` before reading it. Fixed by B. Verify.
- `AnemoiSource` / `AnemoiInputSource`:
  - they set restrictions before validating, so that the restrictions are reported along with any validation error; the new types remove exactly that;
  - reorder so that the checkpoint is read first, the restrictions are set, and only then are the remaining options (lead time, base time) read. A missing option is then soft and keeps the restrictions;
  - **remaining regression:** lead time not divisible by the model step, and members requested for a non-ensemble model, are genuine hard errors (a given value breaches a restriction). Their restrictions are dropped, so the error messages must state the allowed values themselves.
- `AnemoiTransform`: today the lead time is read before the input is checked, so a missing lead time is a hard error. Reorder: read the checkpoint, set restrictions, emit the constraint (see D), then require the input, then read the lead time.
- `OperationalForecastSource`: has no restrictions. A missing base time becomes soft via B. No regression.
- Templates: input keys need `InputKey`. Template ingestion fails on any soft issue, so re-check that every template still ingests once missing options/inputs become soft. With their example values overlaid they should produce no soft issues; if one does, the template is genuinely incomplete and needs fixing.
- Perf suite: re-baseline after B, because the soft path and the computation of constraints add some work to validation.

## D. ecmwf plugin: easy wins (new functionality)
Constraints feed `possible_connections` (wiring existing blocks into a free input). `InputExpander` feeds `possible_inputs` (suggesting new blocks for a free input). The cheapest valuable cases are listed first.

- `AnemoiTransform` "initial conditions": once a checkpoint is configured, the constraint is the checkpoint's model input. Validation already computes it, which makes this the most valuable and easiest real constraint. Align the validator's own compatibility check with the semantics of core `satisfied` (projection in both, per A), so that a suggested connection actually validates.
- `Select`, `GeographicalTransform`, `ZarrSink`, `GribSink` "dataset": an empty-`required` constraint, which accepts any qubed output and matches their current `intersect`.
- `MapPlotSink` "dataset": a `param` wildcard (needs A). With params configured, require those params.
- `Select` with dimension and values configured: require those values on that dimension.
- `EnsembleStatistics`, `Quantiles`, `CustomThresholdProbability`: wildcards on param, step and ensemble member. The "more than one member" condition is not expressible, so the constraint stays weaker than `intersect`. Accept that.
- `DerivedParameters` with params configured: if the pproc schema can tell which input params a derived param needs, emit those as required (e.g. the wind components for wind speed). Check whether it can; skip if it cannot answer cheaply.
- `InputExpander` for `AnemoiInputSource`: it matches `AnemoiTransform`'s "initial conditions" constraint, with the checkpoint restricted to those whose model input covers the constraint. This is the first real left-expansion. Watch the cost of scanning checkpoint metadata and cache it per process.
- `InputExpander` for `OperationalForecastSource`: return it when the constraint's axes and values fall within the forecast dataset presets, with the forecast option narrowed to the matching presets. This is a cheap, static check.
- `InputExpander` for `AnemoiSource`: the same as `AnemoiInputSource`, but against the model output. It is more expensive, so do it last.

## E. demo / test plugins
- demo: B applies automatically, since it goes through tools. Add trivial constraints where obvious. Low priority.
- test: basically ready, nothing to review. It received real constraints, a real `InputExpander` and soft issues within the spec. Further changes needed for testing are mechanical.
