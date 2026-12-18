# Expand Extensions: Frontend Regressions and Suggestions

For the frontend architect. Assumes [backend-expandExtensions.md](./backend-expandExtensions.md), with its amendments, is implemented and merged, and the frontend received only the minimal changes (schemas/mocks). Draft for review.

## Regressions of existing functionality
- **Restriction dropdowns for unconfigured blocks go empty.** This lasts until the plugin follow-ups (pluginConsequences B/C) land. Examples: ecmwf `Select` (dimension/values), map plot (param/splitby), derived parameters, threshold probability.
  - After the plugin fix, restrictions arrive with soft issues again. They no longer arrive for hard-errored blocks; the frontend should not expect them there.
- **Hard errors no longer carry restrictions, even when a restriction would explain the error.** Example: anemoi lead time not divisible by the model step. The hint must come from the error text instead.
- **Extra-config messages disappear.** They move from `block_errors` to `block_issues`, which is not displayed.
- **Saving is no longer rejected for extra config.** create/update no longer return 422 for extra config (and extra input keys).
- **Blocks with missing inputs look valid.** Today a block with an unconnected input gets a (somewhat cryptic) hard error from the plugin. After the plugin follow-ups it is a soft issue in `block_issues`.
  - Missing config is still flagged by the frontend's own `getMissingRequiredConfigErrors`, but there is no client-side check for missing inputs.
  - So `isValid` becomes true, review/run are enabled, and the run fails during background compilation.
  - This is the most user-visible regression. It is fixed by displaying `block_issues` and gating review/run on them.
- **Expansions for multi-input factories are broken.** Right-expansions now come once per `target_key`. For a factory with several inputs (test plugin `product_join` today; ecmwf in the future):
  - `possibleExpansions` contains duplicates;
  - `toExpansionRestrictionMap` is keyed by factory, so the last key's restrictions win;
  - `useSidebarBlockDrop` wires the new block via `inputs[0]` regardless of `target_key`.
- **Blocks downstream of an incomplete block show no expansions.** A soft-issue block with `NoOutput` has no `possible_expansions` and no `block_output_qubes`, and its children get an "upstream incomplete" soft issue (also invisible until `block_issues` is shown). Expected, but the UX changes: today such a chain shows hard errors.
- **Every stored blueprint shows the `CoreVersionMismatch` tag after the upgrade.** This is accepted, but the UI will show the tag everywhere.

## Suggestions (consistency, cleanup)
- Rename the schema `BlockExpansionSchema` to the backend names (`BlockExpansionOutput`, and a new `BlockExpansionInput`). Optional, the frontend's decision. The wire format is unaffected.
- Adopt the `target_key` convention: always the input key of the consuming block. In output-expansions the consumer is the new block; in input-expansions and connections it is the existing block.
- Show issues by severity:
  - `block_errors` = hard (red; blocks saving),
  - `block_issues` = soft (amber; allows saving, blocks review/run).
  
  `isValid` should split into "savable" and "runnable".
- Stop deriving missing config client-side (`getMissingRequiredConfigErrors`) once `block_issues` is displayed. The plugin is the authority on whether a config/input is required (optional, conditional and exclusive cases exist), so the client-side rule will drift from it.
- Stop sending `""` for unconnected inputs (`replace-block.ts`); omit the key. The backend normalises `""` anyway, but omitting it is cleaner.
- Optional: a branded `InputKey` type in TS, mirroring the backend.

## Newly unlocked functionality
- **Wiring by `target_key`:** right-expansions into a specific input of a multi-input block. One output may also feed several keys of the same block.
- **Multi-input blocks as first-class nodes:** one handle per declared input, each showing its own suggestions.
- **`possible_connections`:**
  - when the user drags from (or selects) a free input handle, highlight existing blocks whose output satisfies the constraint;
  - offer "connect existing source to existing product" directly;
  - can also validate a manual connection optimistically before the round trip.
- **`possible_inputs`:**
  - "add a block feeding this input": left-expansion from a product/transform toward sources;
  - create the new block with the given restrictions applied, and wire it into `target_key`;
  - enables the start-from-product workflow (place the product first, then fill its inputs).
- **`block_issues`:** a per-block checklist of what is missing ("connect initial conditions", "set lead time"). Together with the restrictions now preserved on soft issues, this guides the user through completing a block.
- **Save incomplete work:** blueprints with soft issues can be saved. The UI can drop any "fix errors before saving" friction that only applied to soft issues.
- Note: until plugins emit constraints (pluginConsequences D), `possible_connections` and `possible_inputs` are empty for ecmwf. The UI should treat "empty" as normal, not as an error.
