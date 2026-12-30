# actions-audit

[![check](https://github.com/botforge-pro/actions-audit/actions/workflows/check.yml/badge.svg)](https://github.com/botforge-pro/actions-audit/actions/workflows/check.yml)

Walks every repository of your GitHub organisations, checks each workflow against the CI rules you
switched on, and counts the minutes each workflow and event spent. It only reads.

```
$ actions-audit --config ci.yaml
From 2026-12-20 10:00 to 2026-12-27 10:00 UTC.

## Rule violations

| repo | workflow | what | rule |
|---|---|---|---|
| example-org/scanner-ios | tests.yml | macOS runner on push | [no-automatic-macos](https://docs.example.com/ci#macos) |
| example-org/scanner-ios | tests.yml | tests start on push | Mobile app tests start only by hand |

## Minutes over 7 days, every attempt, macos ×10, windows ×2, self-hosted and free paths 0: 412

example-org 412

| repo | workflow | event | runs | minutes |
|---|---|---|---|---:|
| example-org/scanner-ios | tests.yml | push | 9 | 380 |
| example-org/server | deploy.yml | push | 4 | 32 |
```

## Install

```
pipx install git+https://github.com/botforge-pro/actions-audit.git@v0.1.0
```

It calls [`gh`](https://cli.github.com/), so `gh auth login` first with read access to the
organisations. The API limit is shared with every `gh` on the account: the audit stops before it
runs out and prints what it had read, marked `PARTIAL`.

## Configuration

One YAML file names what to audit and which checks to run. A check left out does not run. Every
check names its `rule`, which the report cites; an address becomes a link. A misspelt check or key
stops the audit instead of silently switching the check off.

```yaml
orgs: [example-org]
visibility: private
checks:
  manual-only-tests:
    rule: Mobile app tests start only by hand
    repos: "*-ios"
  cancel-stale-tests:
    rule: https://docs.example.com/ci#cancel
    except:
      example-org/server/deploy.yml: a deploy cancelled half way leaves the server between versions
```

[`example.yaml`](https://github.com/botforge-pro/actions-audit/blob/main/example.yaml) switches on
every check.

| key | meaning | default |
|---|---|---|
| `orgs` | organisations whose repositories are listed | none |
| `repos` | further `owner/repo` names | none |
| `visibility` | `private`, `public` or `all` repositories of the organisations | `all` |
| `days` | how far back minutes are counted | `7` |
| `runner-weights` | multiplier by runner label fragment | `macos: 10`, `windows: 2` |
| `free-paths` | run paths that cost nothing | `dynamic/dependabot/` |

Each check also takes `repos`, glob patterns matched against `owner/repo` in any case, and
`except`, which maps `owner/repo/file` (the workflow's file name, or `pull requests` for `stale-dependabot`) to the
reason that file is exempt from the check. `stale-dependabot` also takes `days`.

```
actions-audit --config ci.yaml --check-config   # validate only, no requests
actions-audit --config ci.yaml --repo example-org/server --days 3
```

## Checks

| check | reports |
|---|---|
| `manual-only-tests` | a workflow that runs tests and starts on anything but `workflow_dispatch` or `workflow_call` |
| `no-automatic-macos` | a macOS runner in a workflow that starts by itself |
| `scheduled-only` | a workflow whose file name or action contains `match` and that runs on a branch push or pull request |
| `no-scheduled-tests` | tests on a `schedule`, with the longest run |
| `cancel-stale-tests` | tests on code events without `concurrency` `cancel-in-progress: true` |
| `tests-skip-docs` | tests on code events with neither a `paths-ignore` for Markdown nor a narrowing `paths` |
| `gradle-cache-disabled` | Gradle actions or `setup-java` caching by themselves |
| `gradle-cache-key` | a Gradle cache restored by a key that does not end in `${{ github.sha }}`, or without `restore-keys` |
| `gradle-cache-cleanup` | a job saving a Gradle cache without an init script copied, moved, linked or written into `init.d` or `init.gradle(.kts)` under `~/.gradle`, `$HOME/.gradle`, `/home/<user>/.gradle`, `/root/.gradle` or `$GRADLE_USER_HOME`, or an `init.d` directory copied there, or passed to `gradle` or `gradlew` with `--init-script` or `-I`, before Gradle starts; any init script counts; Gradle starts with a command that is `gradle` or `gradlew`, by path or not, or one of them (or a `.bat`) behind any chain of `sudo`, `env`, `time`, `nice`, `nohup`, `exec`, `bash`, `sh`, `xvfb-run` and `timeout`, and asks for more than `--version`, `--stop`, `--status` or `--help` (or `-v`, `-h`); only `run` steps are read; `lookup-only` caches are left alone |
| `gradle-no-daemon` | a job saving a Gradle cache without the daemon and in-process Kotlin turned off |
| `gradle-minor-patch-group` | Dependabot Gradle updates without one group of minor and patch updates |
| `stale-dependabot` | a Dependabot pull request open for `days` whole days or more, by default 2; the archived repositories of `orgs` are left out, as for every check |

A test is a recognised test command in a `run` step or a Gradle `arguments`. Called workflows in
the same repository are followed, and the caller's `concurrency` counts for them.

## Minutes

Every attempt of every run in the window counts, job by job, each rounded up to a whole minute and
multiplied by its runner's weight, as GitHub bills private repositories. Self-hosted runners, jobs
no runner took and runs under `free-paths` count zero. Jobs still running are left out and their number is
printed.
