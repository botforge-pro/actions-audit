# Changelog

## [0.2.0] - 2026-12-29

### Added

- `gradle-cache-key` names a Gradle cache restored by a key that does not end in the commit,
  such as one ending in the date, and one without a key or `restore-keys`. A key that ends in the date
  restores the day's first entry all day, so every later push builds again what changed since
  the morning.

## [0.1.0] - 2026-12-27

### Added

- Checks the workflows of every repository in the configured organisations against the checks the
  configuration switches on, each citing its configured rule.
- Counts the minutes each workflow and event spent over the configured days, with runner weights.
- `--check-config` validates the configuration without a request.
