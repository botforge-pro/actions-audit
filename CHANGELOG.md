# Changelog

## [0.4.0] - 2026-12-31

### Added

- `stale-dependabot` names a Dependabot pull request that has been open for `days` whole days or
  more, 2 unless the check sets `days`. Its findings stand under `pull requests` in the workflow
  column, which is also the file an `except` names. Where the check runs, it costs one request
  per hundred open pull requests of the repository.

## [0.3.0] - 2026-12-29

### Added

- `gradle-cache-cleanup` names a job that saves the Gradle cache without an init script copied,
  moved, linked or written into `init.d` or `init.gradle(.kts)` under `~/.gradle`,
  `$HOME/.gradle`, `/home/<user>/.gradle`, `/root/.gradle` or `$GRADLE_USER_HOME`, or an
  `init.d` directory copied there, or passed to Gradle with `--init-script` or `-I`, before the
  first command that starts Gradle. Gradle's built-in cleanup runs once a day and keeps entries
  for weeks, so without a script that runs it on every build with shorter limits each entry
  inherits the one before through `restore-keys`, with dependency versions no build uses any
  more. Any init script counts: its content is not read. A command starts Gradle when it is
  `gradle` or `gradlew` (or a `.bat`), by path or not, or one of them behind any chain of
  `sudo`, `env`, `time`, `nice`, `nohup`, `exec`, `bash`, `sh`, `xvfb-run` and `timeout`, and
  asks for more than `--version`, `--stop`, `--status` or `--help` (or `-v`, `-h`). Only the
  `run` steps of the job are read, so a script copied, or Gradle started, by a Makefile target,
  a shell script or a composite action is not seen. A cache step with `lookup-only: true` saves
  nothing and is left alone.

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
