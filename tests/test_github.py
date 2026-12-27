import unittest
import unittest.mock

from actions_audit import github
from actions_audit.config import DEFAULT_FREE_PATHS, DEFAULT_WEIGHTS

WEIGHTS = DEFAULT_WEIGHTS
FREE = DEFAULT_FREE_PATHS


class BilledMinutesTest(unittest.TestCase):
    def job(self, labels, seconds=61):
        return {
            "labels": labels,
            "status": "completed",
            "runner_name": "GitHub Actions 1",
            "started_at": "2026-12-26T10:00:00Z",
            "completed_at": f"2026-12-26T10:{seconds // 60:02d}:{seconds % 60:02d}Z",
        }

    def test_macos_counts_ten_times_and_rounds_up(self):
        self.assertEqual(github.billed_minutes(self.job(["macos-latest"]), WEIGHTS), 20)

    def test_windows_counts_twice(self):
        self.assertEqual(github.billed_minutes(self.job(["windows-latest"], 30), WEIGHTS), 2)

    def test_a_job_no_runner_took_is_free(self):
        self.assertEqual(github.billed_minutes({**self.job(["ubuntu-latest"]), "runner_name": ""}, WEIGHTS), 0)

    def test_self_hosted_is_free(self):
        self.assertEqual(github.billed_minutes(self.job(["self-hosted", "macOS"]), WEIGHTS), 0)

    def test_skipped_job_costs_nothing(self):
        skipped = {"labels": ["ubuntu-latest"], "status": "completed", "started_at": None}
        self.assertEqual(github.billed_minutes(skipped, WEIGHTS), 0)

    def test_running_job_is_not_counted(self):
        self.assertIsNone(github.billed_minutes({"labels": ["ubuntu-latest"], "status": "in_progress"}, WEIGHTS))


class BillableTest(unittest.TestCase):
    def test_dependabots_own_jobs_are_free(self):
        self.assertFalse(github.billable({"path": "dynamic/dependabot/dependabot-updates"}, FREE))

    def test_ci_on_a_dependabot_pull_request_is_billed(self):
        self.assertTrue(github.billable({"path": ".github/workflows/tests.yml"}, FREE))

    def test_other_dynamic_runs_are_billed(self):
        self.assertTrue(github.billable({"path": "dynamic/github-code-scanning/codeql"}, FREE))


class RequestBudgetTest(unittest.TestCase):
    def test_a_refusal_is_waited_out_and_then_stops_the_audit(self):
        refused = unittest.mock.Mock(returncode=1, stdout="", stderr="HTTP 403: API rate limit exceeded for user ID 1")
        done = unittest.mock.Mock(returncode=0, stdout="ok", stderr="")
        with (
            unittest.mock.patch.object(github.subprocess, "run", side_effect=[refused, done]),
            unittest.mock.patch.object(github.time, "sleep") as sleep,
        ):
            self.assertEqual(github.gh("api", "x"), "ok")
        sleep.assert_called_once_with(60)
        with (
            unittest.mock.patch.object(github.subprocess, "run", return_value=refused),
            unittest.mock.patch.object(github.time, "sleep") as sleep,
            self.assertRaisesRegex(github.OutOfRequests, "for 10 minutes"),
        ):
            github.gh("api", "x")
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [60, 120, 180, 240])

    def test_a_server_error_or_dropped_connection_is_retried(self):
        failing = unittest.mock.Mock(returncode=1, stdout="", stderr="HTTP 502: Bad Gateway")
        dropped = unittest.mock.Mock(returncode=1, stdout="", stderr='Get "https://api.github.com/x": unexpected EOF')
        done = unittest.mock.Mock(returncode=0, stdout="ok", stderr="")
        with (
            unittest.mock.patch.object(github.subprocess, "run", side_effect=[dropped, done]),
            unittest.mock.patch.object(github.time, "sleep"),
        ):
            self.assertEqual(github.gh("api", "x"), "ok")
        with (
            unittest.mock.patch.object(github.subprocess, "run", return_value=failing) as run,
            unittest.mock.patch.object(github.time, "sleep") as sleep,
            self.assertRaisesRegex(RuntimeError, "Bad Gateway"),
        ):
            github.gh("api", "x")
        self.assertEqual(run.call_count, 4)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [10, 20, 30])

    def test_the_audit_stops_before_the_limit(self):
        limit = '{"resources": {"core": {"remaining": 30, "reset": 1798290000}}}'
        with unittest.mock.patch.object(github, "gh", return_value=limit):
            github.ensure_requests(30, "org/x")
            with self.assertRaisesRegex(github.OutOfRequests, "org/x needs about 31 .* 30 are left"):
                github.ensure_requests(31, "org/x")


class WeightsTest(unittest.TestCase):
    def test_a_configured_weight_replaces_the_default(self):
        job = BilledMinutesTest().job(["macos-latest"])
        self.assertEqual(github.billed_minutes(job, {"macos": 5}), 10)
