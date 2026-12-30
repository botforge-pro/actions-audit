import unittest
import unittest.mock
from pathlib import Path

from actions_audit import cli
from actions_audit.checks import Finding
from actions_audit.config import CHECKS, DEFAULT_WEIGHTS

WEIGHTS = DEFAULT_WEIGHTS
EXAMPLE = Path(__file__).resolve().parent.parent / "example.yaml"


class ReportTest(unittest.TestCase):
    def test_minutes_add_up_per_organisation(self):
        usage = {("a/x", "t.yml", "push"): [2, 30], ("a/y", "t.yml", "push"): [1, 5], ("b/z", "t.yml", "push"): [1, 7]}
        self.assertIn("a 35, b 7", cli.report([], usage, 7, WEIGHTS))

    def test_running_jobs_are_named(self):
        self.assertIn("2 jobs were still running", cli.report([], {}, 7, WEIGHTS, 2))

    def test_a_rule_given_as_an_address_becomes_a_link(self):
        linked = Finding("a/x", "t.yml", "no-automatic-macos", "https://example.com/ci#macos", "macOS runner on push")
        plain = Finding("a/x", "u.yml", "no-scheduled-tests", "Tests run on code events", "tests run on a schedule")
        text = cli.report([linked, plain], {}, 7, WEIGHTS)
        self.assertIn("| [no-automatic-macos](https://example.com/ci#macos) |", text)
        self.assertIn("| Tests run on code events |", text)

    def test_the_weights_are_named_in_the_heading(self):
        self.assertIn("macos ×10, windows ×2", cli.report([], {}, 7, WEIGHTS))


class MainTest(unittest.TestCase):
    def test_days_below_one_are_refused(self):
        with unittest.mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            cli.main(["--config", str(EXAMPLE), "--days", "0"])

    def test_the_example_configuration_is_valid(self):
        with unittest.mock.patch("builtins.print") as printed:
            cli.main(["--config", str(EXAMPLE), "--check-config"])
        self.assertIn(f"{len(CHECKS)} checks", printed.call_args.args[0])

    def test_named_repos_are_audited_without_listing_organisations(self):
        empty = ([], {}, 0)
        with (
            unittest.mock.patch.object(cli.github, "org_repos") as listing,
            unittest.mock.patch.object(cli, "audit_repo", return_value=empty) as audit,
            unittest.mock.patch("builtins.print"),
        ):
            cli.main(["--config", str(EXAMPLE), "--repo", "example-org/one"])
        listing.assert_not_called()
        self.assertEqual(audit.call_args.args[0], "example-org/one")
