import unittest
from pathlib import Path

from actions_audit.config import CHECKS, ConfigError, load, parse

EXAMPLE = Path(__file__).resolve().parent.parent / "example.yaml"


class ParseTest(unittest.TestCase):
    def refused(self, data, message):
        with self.assertRaisesRegex(ConfigError, message):
            parse(data)

    def test_the_example_names_every_check(self):
        self.assertEqual(sorted(load(EXAMPLE).checks), sorted(CHECKS))

    def test_defaults(self):
        config = parse({"orgs": "example-org"})
        self.assertEqual((config.orgs, config.visibility, config.days), (("example-org",), "all", 7))
        self.assertEqual(config.runner_weights, {"macos": 10, "windows": 2})

    def test_a_misspelt_check_is_refused(self):
        self.refused({"checks": {"cancel-stale-test": {"rule": "r"}}}, "unknown check cancel-stale-test")

    def test_a_misspelt_key_is_refused(self):
        self.refused({"checks": {"tests-skip-docs": {"rule": "r", "repo": "*"}}}, "unknown repo")
        self.refused({"org": ["x"]}, "unknown org")

    def test_days_belong_to_the_stale_dependabot_check_only(self):
        self.refused({"checks": {"tests-skip-docs": {"rule": "r", "days": 2}}}, "days belongs only to stale-dependabot")
        self.refused({"checks": {"stale-dependabot": {"rule": "r", "days": 0}}}, "at least 1")
        self.refused({"checks": {"stale-dependabot": {"rule": "r", "days": True}}}, "at least 1")
        self.assertEqual(parse({"checks": {"stale-dependabot": {"rule": "r"}}}).checks["stale-dependabot"].days, 2)

    def test_every_check_names_its_rule(self):
        self.refused({"checks": {"tests-skip-docs": {"repos": "*"}}}, "rule names the rule")

    def test_an_exception_names_the_file_and_the_reason(self):
        self.refused({"checks": {"tests-skip-docs": {"rule": "r", "except": {"org/repo": "why"}}}}, "owner/repo/file")
        self.refused({"checks": {"tests-skip-docs": {"rule": "r", "except": {"o/r/w.yml": ""}}}}, "owner/repo/file")

    def test_match_belongs_to_scheduled_only(self):
        self.refused({"checks": {"scheduled-only": {"rule": "r"}}}, "match names")
        self.refused({"checks": {"tests-skip-docs": {"rule": "r", "match": "x"}}}, "match belongs only")

    def test_a_check_with_no_repos_is_refused(self):
        self.refused({"checks": {"tests-skip-docs": {"rule": "r", "repos": []}}}, "at least one pattern")

    def test_a_key_that_is_not_text_is_refused(self):
        self.refused({1: "x"}, "unknown 1")
        self.refused({"checks": {"tests-skip-docs": {"rule": "r", True: 2}}}, "unknown True")

    def test_an_exception_names_the_bare_file(self):
        exempt = {"o/r/.github/workflows/w.yml": "why"}
        self.refused({"checks": {"tests-skip-docs": {"rule": "r", "except": exempt}}}, "owner/repo/file")

    def test_an_empty_runner_label_is_refused(self):
        self.refused({"runner-weights": {"": 5}}, "runner-weights")

    def test_visibility_and_days_are_checked(self):
        self.refused({"visibility": "secret"}, "visibility is one of")
        self.refused({"days": 0}, "days is a whole number")


class CheckTest(unittest.TestCase):
    def test_repos_match_in_any_case(self):
        check = parse({"checks": {"manual-only-tests": {"rule": "r", "repos": "*-ios"}}}).checks["manual-only-tests"]
        self.assertTrue(check.applies("org/Scanner-iOS"))
        self.assertFalse(check.applies("org/lib-swift"))

    def test_an_exception_covers_one_file(self):
        config = parse({"checks": {"tests-skip-docs": {"rule": "r", "except": {"o/r/deploy.yml": "why"}}}})
        self.assertIsNone(config.active("tests-skip-docs", "o/r", "deploy.yml"))
        self.assertIsNotNone(config.active("tests-skip-docs", "o/r", "tests.yml"))
