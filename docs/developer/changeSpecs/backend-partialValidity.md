# Partial Validation and Robustness

Follow up to the partial validity described in [expand extensions](./backend-expandExtensions-spec.md).
**Incomplete**.

Validation and blueprint persistence should accept incomplete blueprints when the only issue is missing configuration values or
configuration values referencing missing glyphs; the missing values are only rejected at compile time.
Configuration values with missing glyphs should be marked as a soft issue, and the value would _not_ be passed to the plugin's validator.

This probably means that `validate_expand` would have to be called upon retrieval from DB -- or maybe stored there, with a re-evaluate button or something.
