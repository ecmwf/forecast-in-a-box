# Expand Extensions: Frontend Regressions and Suggestions

For the frontend architect, after [the spec](./backend-expandExtensions-spec.md) has been implemented and merged. Within the spec the frontend received only minimal changes (schemas and mocks). The backend response of `/expand` changed as follows:

- new fields `block_issues`, `possible_connections` and `possible_inputs`;
- `target_key` on right-expansions;
- a hard/soft split of validation results: hard errors stay in `block_errors`, soft issues (something missing) go to `block_issues`.

The plugin follow-ups in [plugin consequences](./backend-expandExtensions-pluginConsequences.md) change which problems end up in which bucket. The regressions below take both into account.

## Regressions of existing functionality
- **Restriction dropdowns for unconfigured blocks are empty.** This lasts until the plugin follow-ups land. Plugins currently report a missing option as a hard error, and hard errors no longer carry restrictions. Examples: ecmwf `Select` (dimension/values), map plot (param/splitby), derived parameters, threshold probability. After the plugin fix, restrictions arrive again together with the soft issue. They will never arrive for hard-errored blocks, so the frontend should not expect them there.
- **Hard errors no longer carry restrictions, even when a restriction would explain the error.** Example: an anemoi lead time that is not divisible by the model step. The hint has to come from the error text instead.
- **Extra-config messages disappear from the UI.** They moved from `block_errors` to `block_issues`, which is not displayed yet.
- **Saving is no longer rejected for extra config.** Blueprints with extra config (or extra input keys) are now saved without a 422 error.
- **Blocks with missing inputs look valid.** Today a block with an unconnected input gets a (somewhat cryptic) hard error from the plugin. After the plugin follow-ups it is a soft issue in `block_issues`.
  - Missing configuration is still caught by the frontend's own client-side check of required options, but there is no equivalent check for missing inputs.
  - So the blueprint is considered valid, review and run are enabled, and the run then fails during background compilation.
  - This is the most user-visible regression. It is fixed by displaying `block_issues` and gating review/run on them.
- **Expansions for multi-input factories are broken.** Right-expansions now come once per `target_key`. For a factory with several inputs (the test plugin's `product_join` today; ecmwf blocks in the future):
  - the list of possible expansions contains duplicates;
  - the restrictions of a factory's expansions are stored per factory, so the last key's restrictions win;
  - dropping a new block wires it into the factory's first input, regardless of `target_key`.
- **Blocks downstream of an incomplete block show no expansions.** A soft-issue block that cannot derive its output yields `NoOutput`, so it has no possible expansions and no output qube for the qube lens. Its children get an "upstream incomplete" soft issue (also invisible until `block_issues` is shown). This is expected, but the UX changes compared to today, where such a chain shows hard errors.
- **Every stored blueprint shows the `CoreVersionMismatch` tag after the upgrade.** This is accepted, but the tag will be visible everywhere in the UI.

## Suggestions (consistency, cleanup)
- Rename the expansion schemas after the backend names (`BlockExpansionOutput`, and a new `BlockExpansionInput`). Optional, the frontend's decision; the wire format is unaffected.
- Adopt the `target_key` convention: it is always the input key of the consuming block. In output-expansions the consumer is the new block; in input-expansions and connections it is the existing block.
- Show issues by severity:
  - `block_errors` = hard (blocks saving);
  - `block_issues` = soft (allows saving, blocks review/run).
  
  The single "is valid" notion should split into "savable" and "runnable".
- Stop deriving missing configuration client-side once `block_issues` is displayed. Only the plugin knows whether an option or input is required (optional, conditional and exclusive cases exist), so the client-side rule will drift from it.
- Stop sending `""` for unconnected inputs; omit the key instead. The backend treats `""` as unassigned anyway, but omitting it is cleaner.
- Optional: a branded `InputKey` type in TS, mirroring the backend.

## Newly unlocked functionality
- **Wiring by `target_key`:** right-expansions into a specific input of a multi-input block. One output may also feed several keys of the same block.
- **Multi-input blocks as first-class nodes:** one handle per declared input, each showing its own suggestions.
- **`possible_connections`:** existing blocks whose output can be wired into a free input of another existing block, without creating a cycle.
  - when the user drags from (or selects) a free input handle, highlight those blocks;
  - offer "connect existing source to existing product" directly;
  - check a manual connection optimistically before the round trip.
- **`possible_inputs`:** factories (with restrictions) whose new instance could feed a free input.
  - this is the left-expansion: "add a block feeding this input" from a product or transform toward sources;
  - create the new block with the restrictions applied and wire it into `target_key`;
  - enables the start-from-product workflow (place the product first, then fill its inputs).
- **`block_issues`:** a per-block checklist of what is missing ("connect initial conditions", "set lead time"). Together with the restrictions that are now kept on soft issues, this guides the user through completing a block.
- **Save incomplete work:** blueprints with soft issues can be saved, so the UI can drop any "fix errors before saving" friction for them.
- Note: `possible_connections` and `possible_inputs` stay empty for ecmwf until the plugins emit constraints and implement `InputExpander` (plugin consequences, section D). The UI should treat "empty" as a normal state.
