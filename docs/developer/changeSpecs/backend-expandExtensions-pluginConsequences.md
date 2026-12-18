# Expand Extensions: Plugin Consequences

Assumes [backend-expandExtensions.md](./backend-expandExtensions.md), with its amendments, is implemented and merged into a branch. These are the follow-ups for the plugins before a release from that branch. The list is ordered by priority within each section. Mostly about `fiab-plugin-ecmwf`; demo and test plugins are mentioned only where relevant. Draft for review.

## A. qubed / fiab-core `satisfied`
- Make the MVP qubed `satisfied` independent of axis order. The cheapest way: axis-projection semantics, i.e. every axis of `required` is present in the output and its values are a subset of the output's values on that axis. That is what `qubed_utils.contains` in the ecmwf plugin already does. It removes the axis-order and extra-axes problems in one go. Point-set (ragged) semantics come later.
- Normalise dtypes when comparing values (e.g. compare via `str`), as the ecmwf plugin already does for steps. Otherwise `0` vs `'0'` is a permanent false negative (and an exception inside qubed set ops).
- Give a wildcard value in `required` (qubed `WildcardGroup` / `["*"]`) the meaning "the axis must be present, with any values". This one addition covers most current `intersect` predicates ("has param", "has step", "has any dimension").
- An empty `required` qube means "any qubed output". Constraints for blocks like `Select`, geography and the sinks then cost nothing to express.
- Leave cardinality (more than one member), step-shape homogeneity and `datatype`/`metadata` out. Those are future work (see futureConcerns).
- Unit tests: only the cases that must work now, plus permanent negatives.

## B. fiab-core `tools` (generic, fixes most regressions at once)
- Introduce soft-issue exception types in tools, e.g. `MissingConfiguration` and `MissingInput` (the first possibly a subclass of `BlockInstanceConfigurationError`). Make `BlockInstanceRich._get_raw_value` raise `MissingConfiguration` when the option is absent. Every block that reads config through `config_as_*` then turns "missing option" into a soft issue without any change to the block itself.
- Provide a tools-level input accessor, e.g. `require_input(inputs, key)`, which raises `MissingInput`. Replace ecmwf's `_extract_dataset` and the direct `inputs[...]` lookups with it. Keep the type check (not a `QubedOutput` -> hard error).
- `QubedPluginBuilder.validate`, outcomes by what happened:

  | Outcome | Result |
  |---|---|
  | soft exception | soft result: `NoOutput`, restrictions and constraints collected so far, the exception message as the issue |
  | any other exception | hard error |
  | normal return | the output, with restrictions and constraints |

  This keeps "give up at the first sign of trouble", but distinguishes the kind of trouble.
- Constraints out-parameter: extend `QubedBlockBuilder.validate` with a mutable constraints dict, next to `restrictions` (or bundle both into one context object to limit future signature churn). This is the single, gradual entrypoint you described: set constraints and restrictions as early as possible, then raise.
- `QubedPluginBuilder._generic_validate`: once the backend no longer feeds `NoOutput` from incomplete parents, the "only QubedOutputs" check stays a hard error. Verify it is not triggered by a missing key (absent is not the same as non-qubed).
- `InputExpander` support: add an optional `QubedBlockBuilder` hook, e.g. `produces(constraint) -> restrictions | None`, defaulting to None. `QubedPluginBuilder` iterates over all builders and ignores raw constraints.
- Optional, towards the left/right symmetry: a default `intersect` derived from the constraint of an empty instance (validate with no config and no inputs, then check `satisfied`). Only viable where the validation of an empty instance is cheap and has no side effects.
- Note: only one soft issue is reported per block per validation (first trouble wins). The user fixes issues one at a time. Acceptable for now.

## C. ecmwf plugin: regressions first
- `Select`: sets `DIMENSION`, then raises when `dimension` is unset. With B in place this becomes a soft issue and the restriction is kept. Same for `VALUES` when values are unset. Verify that both dropdowns come back.
- `MapPlotSink`: sets `PARAM` / `SPLITBY`, then reads config. Same fix via B. Verify.
- `DerivedParameters` (`ThermalIndices`, `WindSpeed`), `PredefinedThresholdProbability`: they set `PARAM` restrictions before reading `PARAM`. Same fix via B. Verify.
- `AnemoiSource` / `AnemoiInputSource`:
  - the comment "Restrictions are added before validating, so they are reported with any validation error" describes exactly the behaviour that the new types remove;
  - reorder so that the checkpoint is read first, the restrictions are set, and only then are `lead_time` / `base_time` read. Then a missing `lead_time` is soft and keeps the restrictions;
  - **remaining regression:** `validate_lead_time` / `validate_ensemble` are genuine hard errors (a given value breaches a restriction), so their restrictions are dropped. The error message should therefore state the allowed values itself (e.g. "must be divisible by 6"). See the unsure list in the frontend file.
- `AnemoiTransform`: today `config_as_int(LEAD_TIME)` runs before the input check, so a missing lead time is hard. Reorder: read the checkpoint, set restrictions, emit the constraint (below), then require the input, then read `lead_time`.
- `OperationalForecastSource`: no restrictions today. A missing `base_time` (no default) is currently hard and becomes soft via B. No regression.
- Templates (`aifs_forecast`, `ifs_ensemble_statistics`, `prototype`): input keys need `InputKey`. Re-check that ingest still passes (it validates with example values, so it should not produce soft issues).
- Perf suite (`tests/perf`): re-baseline after B. The soft path and the constraint computation add some work to `validate`.

## D. ecmwf plugin: easy wins (new functionality)
- `AnemoiTransform` "initial conditions": once a checkpoint is configured, the constraint is `checkpoint.get_model_input()`. That value is already computed in `validate`, which makes this the most valuable and easiest real constraint. Align the validator's `contains(...)` check with core `satisfied` semantics (projection in both, per A), so that a suggested connection actually validates.
- `Select`, `GeographicalTransform`, `ZarrSink`, `GribSink` "dataset": an empty-`required` constraint, which accepts any qubed output and matches their current `intersect`.
- `MapPlotSink` "dataset": `param` wildcard (needs the wildcard support from A). With `PARAM` configured: those params.
- `Select` with `dimension` and `values` configured: `{dimension: values}`.
- `EnsembleStatistics`, `Quantiles`, `CustomThresholdProbability`: wildcards on `param`, `step` and `number`. The "more than one member" condition is not expressible, so the constraint stays weaker than `intersect`. Accept that.
- `DerivedParameters` (`WindSpeed`, `ThermalIndices`) with `PARAM` configured: if the pproc schema can tell which input params a derived param needs, emit those as `required` (e.g. the u/v components for wind speed). Worth checking; skip if pproc cannot answer it cheaply.
- `InputExpander` for `AnemoiInputSource`: it matches `AnemoiTransform`'s "initial conditions" constraint, with a checkpoint restriction narrowed to the checkpoints whose model input covers the constraint. This is the first real left-expansion. Watch the cost of scanning checkpoint metadata, and cache it per process.
- `InputExpander` for `OperationalForecastSource`: return it when the constraint's axes/values fall within the dataset presets (`FORECAST_DATASETS`), with `FORECAST` narrowed to the matching presets. This is a cheap, static check.
- `InputExpander` for `AnemoiSource`: the same as `AnemoiInputSource`, but against the model output qube. It is more expensive, so do it last.

## E. demo / test plugins
- demo: apply B (it goes through tools), and add trivial constraints where obvious. Low priority.
- test: `product_join` emits expansions for both `a` and `b`. Optionally add raw constraints on its free keys, so that `possible_connections` and `possible_inputs` are exercised by the existing integration scenarios.
