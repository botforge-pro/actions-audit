# Changelog

## [0.1.0] - 2026-12-27

### Added

- Checks the workflows of every repository in the configured organisations against the checks the
  configuration switches on, each citing its configured rule.
- Counts the minutes each workflow and event spent over the configured days, with runner weights.
- `--check-config` validates the configuration without a request.
