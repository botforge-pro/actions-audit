import unittest

from actions_audit import checks
from actions_audit.config import parse

CONFIG = parse(
    {
        "checks": {
            "manual-only-tests": {"rule": "manual-only-tests", "repos": "*-ios"},
            "no-automatic-macos": {"rule": "no-automatic-macos"},
            "scheduled-only": {"rule": "scheduled-only", "match": "loc-graph"},
            "no-scheduled-tests": {"rule": "no-scheduled-tests"},
            "cancel-stale-tests": {
                "rule": "cancel-stale-tests",
                "except": {"org/server/deploy.yml": "a deploy cancelled half way leaves the server between versions"},
            },
            "tests-skip-docs": {"rule": "tests-skip-docs"},
            "gradle-cache-disabled": {"rule": "gradle-cache-disabled"},
            "gradle-cache-key": {"rule": "gradle-cache-key"},
            "gradle-no-daemon": {"rule": "gradle-no-daemon"},
            "gradle-minor-patch-group": {"rule": "gradle-minor-patch-group", "repos": "*-android"},
        }
    }
)

IOS_ON_PUSH = """
on:
  push:
    paths-ignore: ['**.md']
concurrency:
  group: t
  cancel-in-progress: true
jobs:
  test:
    runs-on: macos-latest
    steps:
      - run: make test
"""

ANDROID = """
on:
  push:
  schedule:
    - cron: '0 0 * * *'
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/setup-java@v6
        with:
          cache: gradle
      - uses: gradle/actions/setup-gradle@v6
      - run: ./gradlew test
      - uses: actions/cache/save@v6
"""

GRADLE_DONE_RIGHT = """
on:
  push:
    paths-ignore: ['**.md']
concurrency:
  group: t
  cancel-in-progress: true
jobs:
  build:
    runs-on: ubuntu-latest
    env:
      GRADLE_OPTS: -Dorg.gradle.daemon=false -Dorg.gradle.project.kotlin.compiler.execution.strategy=in-process
    steps:
      - uses: gradle/actions/setup-gradle@v6
        with:
          cache-disabled: "true"
      - id: gradle-cache
        uses: actions/cache/restore@v6
        with:
          path: |
            ~/.gradle/caches
            ~/.gradle/wrapper
          key: gradle-${{ runner.os }}-${{ hashFiles('**/*.gradle*') }}-${{ github.sha }}
          restore-keys: |
            gradle-${{ runner.os }}-${{ hashFiles('**/*.gradle*') }}-
            gradle-${{ runner.os }}-
      - run: ./gradlew check
      - uses: actions/cache/save@v6
        with:
          path: ~/.gradle/caches
          key: ${{ steps.gradle-cache.outputs.cache-primary-key }}
"""

CLEAN = """
on:
  workflow_dispatch:
jobs:
  test:
    runs-on: macos-latest
    steps:
      - run: make test
"""


def rules(repo, text, scheduled=(), others=None, config=CONFIG, name="w.yml"):
    siblings = checks.parse_workflows({name: text, **(others or {})})
    return sorted(f.check for f in checks.check_workflow(repo, name, list(scheduled), siblings, config))


def whats(repo, text):
    return [f.what for f in checks.check_workflow(repo, "w.yml", [], checks.parse_workflows({"w.yml": text}), CONFIG)]


class TriggersTest(unittest.TestCase):
    def test_on_as_a_list(self):
        self.assertEqual(checks.triggers({True: ["push", "workflow_dispatch"]}), {"push": {}, "workflow_dispatch": {}})

    def test_on_as_a_string(self):
        self.assertEqual(checks.triggers({True: "push"}), {"push": {}})

    def test_a_tag_push_is_not_a_code_push(self):
        self.assertEqual(checks.code_events({"push": {"tags": ["v*"]}}), set())

    def test_tags_with_branches_ignore_still_push_branches(self):
        self.assertEqual(checks.code_events({"push": {"tags": ["v*"], "branches-ignore": ["x"]}}), {"push"})


class RunsTestsTest(unittest.TestCase):
    def test_commands_that_run_a_suite(self):
        for command in [
            "make test",
            "make ci-check",
            "./gradlew check",
            "./gradlew connectedAndroidTest",
            "./gradlew :app:testDebugUnitTest",
            "swift test",
            "fastlane scan",
            "pytest -q",
            "python -m unittest",
            "flutter test",
            "xcodebuild -scheme App \\\n  -destination x \\\n  test",
        ]:
            self.assertTrue(checks.runs_tests([{"run": command}]), command)

    def test_words_that_only_look_like_tests(self):
        for command in [
            'test -n "$TOKEN"',
            "echo ubuntu-latest",
            "make backup",
            "make test-build",
            "./gradlew assembleRelease -x test",
        ]:
            self.assertFalse(checks.runs_tests([{"run": command}]), command)


class RunnersTest(unittest.TestCase):
    def test_runner_forms(self):
        self.assertEqual(checks.job_runners({"runs-on": "macOS-14"}), ["macos-14"])
        self.assertEqual(checks.job_runners({"runs-on": ["self-hosted", "macOS"]}), [])
        self.assertEqual(checks.job_runners({"runs-on": {"group": "big"}}), ["big"])

    def test_matrix_runner_is_read_from_the_matrix(self):
        job = {"runs-on": "${{ matrix.os }}", "strategy": {"matrix": {"os": ["ubuntu-latest", "macos-14"]}}}
        self.assertTrue(any("macos" in runner for runner in checks.job_runners(job)))


class CallsTest(unittest.TestCase):
    MIDDLE = "on:\n  workflow_call:\njobs:\n  m:\n    uses: ./.github/workflows/suite.yml\n"
    SUITE = "on:\n  workflow_call:\njobs:\n  t:\n    runs-on: macos-14\n    steps:\n      - run: make test\n"

    def test_a_call_two_levels_deep_is_followed(self):
        caller = "on:\n  schedule:\n    - cron: '0 0 * * *'\njobs:\n  c:\n    uses: ./.github/workflows/middle.yml\n"
        found = rules("org/x", caller, others={"middle.yml": self.MIDDLE, "suite.yml": self.SUITE})
        self.assertEqual(found, ["no-automatic-macos", "no-scheduled-tests"])

    def test_a_workflow_calling_itself_ends(self):
        loop = "on:\n  workflow_call:\njobs:\n  l:\n    uses: ./.github/workflows/w.yml\n"
        self.assertEqual(rules("org/x", loop), [])

    def test_the_callers_job_concurrency_covers_the_called_jobs(self):
        caller = (
            "on:\n  push:\n    paths-ignore: ['**.md']\njobs:\n  c:\n    concurrency:\n      group: t\n"
            "      cancel-in-progress: true\n    uses: ./.github/workflows/suite.yml\n"
        )
        suite = self.SUITE.replace("macos-14", "ubuntu-latest")
        self.assertEqual(rules("org/x", caller, others={"suite.yml": suite}), [])


class CheckWorkflowTest(unittest.TestCase):
    def test_any_event_but_a_manual_one_is_automatic(self):
        commented = IOS_ON_PUSH.replace("push:\n    paths-ignore: ['**.md']", "issue_comment:")
        self.assertEqual(rules("org/app-ios", commented), ["manual-only-tests", "no-automatic-macos"])

    def test_gradle_opts_on_the_step_count(self):
        on_step = GRADLE_DONE_RIGHT.replace("    env:\n      GRADLE_OPTS", "    env:\n      OTHER").replace(
            "      - run: ./gradlew check\n",
            "      - run: ./gradlew check\n        env:\n          GRADLE_OPTS: "
            + checks.DAEMON_OFF
            + " "
            + checks.IN_PROCESS
            + "\n",
        )
        self.assertEqual(rules("org/app-android", on_step), [])

    def test_paths_of_everything_do_not_skip_docs(self):
        everything = GRADLE_DONE_RIGHT.replace("paths-ignore: ['**.md']", "paths: ['**']")
        self.assertEqual(rules("org/app-android", everything), ["tests-skip-docs"])

    def test_ios_tests_on_push_on_macos(self):
        self.assertEqual(rules("org/app-ios", IOS_ON_PUSH), ["manual-only-tests", "no-automatic-macos"])

    def test_ios_suffix_in_any_case(self):
        self.assertIn("manual-only-tests", rules("org/QRServe-iOS", IOS_ON_PUSH))

    def test_ios_tests_on_a_schedule(self):
        scheduled = IOS_ON_PUSH.replace("push:\n    paths-ignore: ['**.md']", "schedule:\n    - cron: '0 0 * * *'")
        self.assertIn("manual-only-tests", rules("org/app-ios", scheduled))

    def test_a_library_is_not_an_ios_app(self):
        self.assertEqual(rules("org/lib-swift", IOS_ON_PUSH), ["no-automatic-macos"])

    def test_scheduled_suite(self):
        self.assertIn("no-scheduled-tests", rules("org/app-android", ANDROID, [600]))

    def test_android_caches(self):
        self.assertEqual(
            sorted(f for f in whats("org/app-android", ANDROID) if "cache" in f or "GRADLE" in f),
            sorted(
                [
                    "gradle/actions/setup-gradle@v6 without cache-disabled: true",
                    "setup-java with cache: gradle",
                    "job saving the Gradle cache without GRADLE_OPTS " + checks.DAEMON_OFF + " " + checks.IN_PROCESS,
                ]
            ),
        )

    def test_gradle_done_right_is_clean(self):
        self.assertEqual(rules("org/app-android", GRADLE_DONE_RIGHT), [])

    def test_a_gradle_cache_keyed_by_the_day_is_named(self):
        daily = GRADLE_DONE_RIGHT.replace("-${{ github.sha }}", "-${{ steps.today.outputs.date }}")
        self.assertEqual(
            whats("org/app-android", daily),
            [
                "Gradle cache key gradle-${{ runner.os }}-${{ hashFiles('**/*.gradle*') }}"
                "-${{ steps.today.outputs.date }} does not end in the commit"
            ],
        )

    def test_a_gradle_cache_without_restore_keys_is_named(self):
        exact = GRADLE_DONE_RIGHT.replace("          restore-keys: |\n", "").replace(
            "            gradle-${{ runner.os }}-${{ hashFiles('**/*.gradle*') }}-\n"
            "            gradle-${{ runner.os }}-\n",
            "",
        )
        self.assertEqual(whats("org/app-android", exact), ["Gradle cache without restore-keys"])

    def test_a_gradle_user_home_cache_counts(self):
        home = GRADLE_DONE_RIGHT.replace(
            "            ~/.gradle/caches\n", "            ${{ env.GRADLE_USER_HOME }}/caches\n"
        )
        daily = home.replace("-${{ github.sha }}", "-${{ steps.today.outputs.date }}")
        self.assertEqual(rules("org/app-android", home), [])
        self.assertEqual(rules("org/app-android", daily), ["gradle-cache-key"])

    def test_a_gradle_cache_without_key_or_restore_keys_names_both(self):
        bare = (
            GRADLE_DONE_RIGHT.replace(
                "          key: gradle-${{ runner.os }}-${{ hashFiles('**/*.gradle*') }}-${{ github.sha }}\n", ""
            )
            .replace("          restore-keys: |\n", "")
            .replace(
                "            gradle-${{ runner.os }}-${{ hashFiles('**/*.gradle*') }}-\n"
                "            gradle-${{ runner.os }}-\n",
                "",
            )
        )
        self.assertEqual(
            sorted(whats("org/app-android", bare)),
            ["Gradle cache without a key", "Gradle cache without restore-keys"],
        )

    def test_a_cache_of_something_else_may_be_keyed_by_the_day(self):
        answers = GRADLE_DONE_RIGHT.replace(
            "      - run: ./gradlew check\n",
            (
                "      - uses: actions/cache@v6\n        with:\n          path: build/answers\n"
                "          key: answers-${{ steps.today.outputs.date }}\n      - run: ./gradlew check\n"
            ),
        )
        self.assertEqual(rules("org/app-android", answers), [])

    def test_daemon_matters_only_where_the_cache_is_saved(self):
        reading = GRADLE_DONE_RIGHT.replace("      - uses: actions/cache/save@v6\n", "").replace(
            "      GRADLE_OPTS", "      OTHER"
        )
        self.assertEqual(rules("org/app-android", reading), [])

    def test_a_scheduled_backup_is_allowed(self):
        backup = (
            "on:\n  schedule:\n    - cron: '0 0 * * *'\njobs:\n  b:\n    runs-on: ubuntu-latest\n    steps:\n"
            "      - run: make backup\n"
        )
        self.assertEqual(rules("org/server", backup, [169]), [])

    def test_a_tag_push_needs_no_paths_ignore(self):
        tagged = IOS_ON_PUSH.replace("paths-ignore: ['**.md']", "tags: ['v*']")
        self.assertEqual(rules("org/app-ios", tagged), ["manual-only-tests", "no-automatic-macos"])

    def test_paths_ignore_must_cover_markdown(self):
        other = GRADLE_DONE_RIGHT.replace("['**.md']", "['.github/**']")
        self.assertEqual(rules("org/app-android", other), ["tests-skip-docs"])

    def test_job_level_concurrency_counts(self):
        job_level = GRADLE_DONE_RIGHT.replace("concurrency:\n  group: t\n  cancel-in-progress: true\n", "").replace(
            "    runs-on: ubuntu-latest\n",
            "    runs-on: ubuntu-latest\n    concurrency:\n      group: t\n      cancel-in-progress: true\n",
        )
        self.assertEqual(rules("org/app-android", job_level), [])

    def test_cancel_in_progress_false_is_named(self):
        kept = GRADLE_DONE_RIGHT.replace("cancel-in-progress: true", "cancel-in-progress: false")
        self.assertIn("tests with cancel-in-progress: false", whats("org/app-android", kept))

    def test_a_deploy_kept_running_on_purpose_is_not_reported(self):
        kept = GRADLE_DONE_RIGHT.replace("cancel-in-progress: true", "cancel-in-progress: false")
        self.assertEqual(rules("org/server", kept, name="deploy.yml"), [])
        self.assertEqual(rules("org/server", kept), ["cancel-stale-tests"])

    def test_a_called_workflow_is_followed(self):
        caller = (
            "on:\n  push:\n    paths-ignore: ['**.md']\nconcurrency:\n  group: t\n  cancel-in-progress: true\n"
            "jobs:\n  call:\n    uses: ./.github/workflows/suite.yml\n"
        )
        suite = "on:\n  workflow_call:\njobs:\n  t:\n    runs-on: macos-14\n    steps:\n      - run: make test\n"
        self.assertEqual(
            rules("org/app-ios", caller, others={"suite.yml": suite}), ["manual-only-tests", "no-automatic-macos"]
        )

    def test_loc_graph_action_in_another_file(self):
        loc = (
            "on:\n  pull_request:\njobs:\n  g:\n    runs-on: ubuntu-latest\n"
            "    steps:\n      - uses: o/loc-graph-action@v1\n"
        )
        self.assertEqual(rules("org/x", loc), ["scheduled-only"])

    def test_loc_graph_on_push(self):
        loc = (
            "on:\n  push:\njobs:\n  g:\n    runs-on: ubuntu-latest\n    steps:\n      - uses: org/loc-graph-action@v1\n"
        )
        self.assertEqual(rules("org/x", loc, name="loc-graph.yml"), ["scheduled-only"])

    def test_broken_yaml_is_reported_not_raised(self):
        self.assertEqual(whats("org/x", "on: [push\n"), ["not a YAML mapping"])

    def test_manual_workflow_is_clean(self):
        self.assertEqual(rules("org/app-ios", CLEAN), [])


def dependabot(repo, text):
    return checks.check_dependabot(repo, "dependabot.yml", text, CONFIG)


class DependabotTest(unittest.TestCase):
    GROUPED = (
        "version: 2\nupdates:\n  - package-ecosystem: gradle\n    directory: /\n    groups:\n      small:\n"
        "        update-types: [minor, patch]\n  - package-ecosystem: github-actions\n    directory: /\n"
    )

    def test_android_gradle_updates_come_grouped(self):
        self.assertEqual(dependabot("org/app-android", self.GROUPED), [])

    def test_ungrouped_android_gradle_updates_are_reported(self):
        ungrouped = self.GROUPED.replace("    groups:\n      small:\n        update-types: [minor, patch]\n", "")
        found = dependabot("org/app-android", ungrouped)
        self.assertEqual([f.check for f in found], ["gradle-minor-patch-group"])

    def test_a_group_with_majors_does_not_count(self):
        with_majors = self.GROUPED.replace("[minor, patch]", "[major, minor, patch]")
        self.assertEqual(len(dependabot("org/app-android", with_majors)), 1)

    def test_minor_and_patch_in_two_groups_do_not_count(self):
        split = self.GROUPED.replace(
            "        update-types: [minor, patch]\n",
            "        update-types: [minor]\n      other:\n        update-types: [patch]\n",
        )
        self.assertEqual(len(dependabot("org/app-android", split)), 1)

    def test_a_missing_or_broken_configuration_is_reported(self):
        self.assertEqual(len(dependabot("org/app-android", None)), 1)
        self.assertEqual(dependabot("org/app-android", "- a\n")[0].what, "not a YAML mapping")

    def test_a_library_keeps_separate_requests(self):
        ungrouped = self.GROUPED.replace("    groups:\n      small:\n        update-types: [minor, patch]\n", "")
        self.assertEqual(dependabot("org/lib-kotlin", ungrouped), [])


class ConfiguredChecksTest(unittest.TestCase):
    def test_a_check_left_out_of_the_configuration_does_not_run(self):
        only_macos = parse({"checks": {"no-automatic-macos": {"rule": "r"}}})
        self.assertEqual(rules("org/app-ios", IOS_ON_PUSH, config=only_macos), ["no-automatic-macos"])

    def test_the_finding_carries_the_configured_rule(self):
        cited = parse({"checks": {"no-automatic-macos": {"rule": "https://example.com/ci#macos"}}})
        found = checks.check_workflow("org/x", "w.yml", [], checks.parse_workflows({"w.yml": IOS_ON_PUSH}), cited)
        self.assertEqual([f.rule for f in found], ["https://example.com/ci#macos"])

    def test_repos_narrow_a_check(self):
        self.assertNotIn("manual-only-tests", rules("org/app-android", IOS_ON_PUSH))

    def test_an_unreadable_workflow_is_reported_without_checks(self):
        self.assertEqual(rules("org/x", "on: [push\n", config=parse({})), ["unreadable"])
