import argparse
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

from actions_audit import github
from actions_audit.checks import (
    PULL_REQUESTS,
    Finding,
    check_dependabot,
    check_pull_requests,
    check_workflow,
    parse_workflows,
)
from actions_audit.config import Config, ConfigError, load

REQUESTS_PER_REPO = 20
WORKERS = 3
DEPENDABOT_FILES = (".github/dependabot.yml", ".github/dependabot.yaml")

Usage = dict[tuple[str, str, str], list[int]]


def audit_repo(repo: str, since: datetime, until: datetime, config: Config) -> tuple[list[Finding], Usage, int]:
    github.ensure_requests(REQUESTS_PER_REPO, repo)
    runs = [run for run in github.recent_runs(repo, since, until) if github.billable(run, config.free_paths)]
    github.ensure_requests(len(runs) + REQUESTS_PER_REPO, repo)
    pool = ThreadPoolExecutor(WORKERS)
    try:
        spent = list(pool.map(lambda run: github.run_minutes(repo, run, config.runner_weights), runs))
    finally:
        pool.shutdown(cancel_futures=True)
    usage: Usage = defaultdict(lambda: [0, 0])
    scheduled: dict[str, list[float]] = defaultdict(list)
    for run, (minutes, _) in zip(runs, spent):
        workflow = run["path"].removeprefix(".github/workflows/")
        usage[(repo, workflow, run["event"])][0] += 1
        usage[(repo, workflow, run["event"])][1] += minutes
        if run["event"] == "schedule" and run.get("conclusion") != "skipped":
            scheduled[workflow].append(github.run_seconds(run))
    findings = []
    if config.checks:
        parsed = parse_workflows(github.workflow_files(repo))
        for name in parsed:
            findings.extend(check_workflow(repo, name, scheduled.get(name, []), parsed, config))
        if config.active("gradle-minor-patch-group", repo, "dependabot.yml"):
            text = next(filter(None, (github.repo_file(repo, path) for path in DEPENDABOT_FILES)), None)
            findings.extend(check_dependabot(repo, "dependabot.yml", text, config))
        if config.active("stale-dependabot", repo, PULL_REQUESTS):
            findings.extend(check_pull_requests(repo, github.open_pull_requests(repo), until, config))
    return findings, usage, sum(running for _, running in spent)


def weights_text(weights: dict[str, int]) -> str:
    parts = [f"{label} ×{weight}" for label, weight in weights.items()]
    return ", ".join([*parts, "self-hosted and free paths 0"])


def report(findings: list[Finding], usage: Usage, days: int, weights: dict[str, int], running: int = 0) -> str:
    def rule_link(finding: Finding) -> str:
        if not finding.rule.startswith(("http://", "https://")):
            return finding.rule
        return f"[{finding.check}]({finding.rule})"

    lines = ["## Rule violations", "", "| repo | workflow | what | rule |", "|---|---|---|---|"]
    lines += [
        f"| {f.repo} | {f.workflow} | {f.what} | {rule_link(f)} |"
        for f in sorted(findings, key=lambda f: (f.repo, f.workflow, f.what))
    ]
    total = sum(minutes for _, minutes in usage.values())
    by_org: dict[str, int] = defaultdict(int)
    for (repo, _, _), (_, minutes) in usage.items():
        by_org[repo.split("/")[0]] += minutes
    lines += [
        "",
        f"## Minutes over {days} days, every attempt, {weights_text(weights)}: {total}",
        "",
        ", ".join(f"{org} {minutes}" for org, minutes in sorted(by_org.items(), key=lambda item: -item[1])),
    ]
    if running:
        lines += ["", f"{running} jobs were still running and are not counted."]
    lines += ["", "| repo | workflow | event | runs | minutes |", "|---|---|---|---|---:|"]
    for (repo, workflow, event), (runs, minutes) in sorted(usage.items(), key=lambda item: -item[1][1]):
        lines.append(f"| {repo} | {workflow} | {event} | {runs} | {minutes} |")
    return "\n".join(lines)


def positive(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("days is at least 1")
    return value


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="actions-audit",
        description="Check GitHub Actions workflows against your rules and count the minutes they spent",
    )
    parser.add_argument("--config", type=Path, required=True, help="the YAML file with organisations and checks")
    parser.add_argument("--repo", action="append", default=[], help="audit only this owner/repo; repeatable")
    parser.add_argument("--days", type=positive, help="override the configuration's days")
    parser.add_argument("--check-config", action="store_true", help="validate the configuration and stop")
    args = parser.parse_args(argv)
    try:
        config = load(args.config)
    except (ConfigError, OSError) as error:
        sys.exit(str(error))
    if args.check_config:
        print(f"{args.config}: {len(config.checks)} checks")
        return
    days = args.days or config.days
    try:
        listed = [] if args.repo else [repo for org in config.orgs for repo in github.org_repos(org, config.visibility)]
    except github.OutOfRequests as error:
        sys.exit(str(error))
    repos = sorted(set(args.repo or [*config.repos, *listed]))
    if not repos:
        sys.exit(f"{args.config}: name orgs or repos to audit")
    until = datetime.now(UTC)
    since = until - timedelta(days=days)
    findings: list[Finding] = []
    usage: Usage = {}
    running = 0
    stopped = ""
    for repo in repos:
        print(f"auditing {repo}", file=sys.stderr)
        try:
            repo_findings, repo_usage, repo_running = audit_repo(repo, since, until, config)
        except github.OutOfRequests as error:
            stopped = str(error)
            break
        findings += repo_findings
        usage.update(repo_usage)
        running += repo_running
    if stopped:
        print(f"PARTIAL: {stopped}.\n")
    print(f"From {since:%Y-%m-%d %H:%M} to {until:%Y-%m-%d %H:%M} UTC.\n")
    print(report(findings, usage, days, config.runner_weights, running))
    if stopped:
        print(stopped, file=sys.stderr)
        sys.exit(1)
