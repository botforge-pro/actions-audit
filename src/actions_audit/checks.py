import json
import re
import shlex
from dataclasses import dataclass
from datetime import datetime

import yaml

from actions_audit.config import Config

UNREADABLE = "unreadable"
BY_HAND = {"workflow_dispatch", "workflow_call"}
CODE_EVENTS = {"push", "pull_request", "pull_request_target"}
DAEMON_OFF = "-Dorg.gradle.daemon=false"
IN_PROCESS = "-Dorg.gradle.project.kotlin.compiler.execution.strategy=in-process"
GRADLE_TASK = r"[\w:-]*(?:\b[tT]est|\b[cC]heck|[a-z](?:Test|Check))\b(?!-build)"
TEST_COMMAND = re.compile(
    rf"\b(?:make|gradlew|gradle)\b[^\n]*?(?<!-x )(?<![\w-]){GRADLE_TASK}"
    r"|\b(?:swift|go|cargo|dotnet|flutter|yarn|pnpm) test\b|\bpytest\b|\bpython3? -m unittest\b"
    r"|\bnpm (?:run )?test\b|\bxcodebuild\b[^\n]*\btest\b|\bfastlane scan\b|\bmake ci\b"
)


@dataclass(frozen=True)
class Finding:
    repo: str
    workflow: str
    check: str
    rule: str
    what: str


@dataclass(frozen=True)
class Job:
    steps: list[dict]
    runners: list[str]
    env: str
    cancels: bool | None


def parse_workflows(files: dict[str, str]) -> dict[str, object]:
    parsed: dict[str, object] = {}
    for name, text in files.items():
        try:
            parsed[name] = yaml.safe_load(text) or {}
        except yaml.YAMLError:
            parsed[name] = None
    return parsed


def triggers(workflow: dict) -> dict:
    on = workflow.get("on", workflow.get(True))
    if isinstance(on, str):
        return {on: {}}
    if isinstance(on, list):
        return {event: {} for event in on}
    return {event: settings or {} for event, settings in (on or {}).items()}


def job_runners(job: dict) -> list[str]:
    runs_on = job.get("runs-on", "")
    if isinstance(runs_on, dict):
        runs_on = runs_on.get("labels", runs_on.get("group", ""))
    labels = runs_on if isinstance(runs_on, list) else [runs_on]
    if any("matrix." in str(label) for label in labels):
        matrix = (job.get("strategy") or {}).get("matrix") or {}
        labels = [*labels, json.dumps(matrix)]
    if any(str(label).lower() == "self-hosted" for label in labels):
        return []
    return [str(label).lower() for label in labels]


def cancel_setting(*scopes: dict) -> bool | None:
    for scope in scopes:
        concurrency = scope.get("concurrency")
        if isinstance(concurrency, dict) and "cancel-in-progress" in concurrency:
            return bool(concurrency["cancel-in-progress"])
    return None


def gradle_opts(*scopes: dict) -> str:
    return " ".join(str((scope.get("env") or {}).get("GRADLE_OPTS", "")) for scope in scopes)


def jobs(
    workflow: dict, siblings: dict[str, object], callers: tuple[dict, ...] = (), seen: frozenset = frozenset()
) -> list[Job]:
    found = []
    for job in (workflow.get("jobs") or {}).values():
        called = str(job.get("uses", ""))
        if called.startswith("./.github/workflows/"):
            name = called.rsplit("/", 1)[-1]
            callee = siblings.get(name)
            if isinstance(callee, dict) and name not in seen:
                found += jobs(callee, siblings, (job, workflow, *callers), seen | {name})
        else:
            steps = job.get("steps") or []
            env = gradle_opts(workflow, job, *steps)
            cancels = cancel_setting(job, workflow, *callers)
            found.append(Job(steps, job_runners(job), env, cancels))
    return found


def runs_steps(step: dict) -> str:
    return re.sub(r"\\\n\s*", " ", str(step.get("run", "")))


def runs_tests(steps: list[dict]) -> bool:
    for step in steps:
        arguments = str((step.get("with") or {}).get("arguments", ""))
        if TEST_COMMAND.search(runs_steps(step)) or re.search(rf"(?<!-x )(?<![\w-]){GRADLE_TASK}", arguments):
            return True
    return False


def uses_gradle(steps: list[dict]) -> bool:
    return any("gradle" in str(step.get("run", "")) + str(step.get("uses", "")) for step in steps)


def saves_cache(steps: list[dict]) -> bool:
    return any(re.match(r"actions/cache(/save)?@", str(step.get("uses", ""))) for step in steps)


GRADLE_CACHES = re.compile(r"\.gradle[/\\]caches|GRADLE_USER_HOME\s*\}*[/\\]caches")


def gradle_cache_key(step: dict) -> list[str]:
    if not re.match(r"actions/cache(/restore)?@", str(step.get("uses", ""))):
        return []
    settings = step.get("with") or {}
    if not GRADLE_CACHES.search(str(settings.get("path", ""))):
        return []
    wrong = []
    key = str(settings.get("key") or "").strip()
    if not key:
        wrong.append("Gradle cache without a key")
    elif not re.search(r"\$\{\{\s*github\.sha\s*\}\}$", key):
        wrong.append(f"Gradle cache key {key} does not end in the commit")
    if not str(settings.get("restore-keys") or "").strip():
        wrong.append("Gradle cache without restore-keys")
    return wrong


GRADLE_HOME = r"(?:(?:~|\$HOME|\$\{HOME\}|/home/[^/\s]+|/root)/\.gradle|\$\{?GRADLE_USER_HOME\}?)"
INIT_SCRIPT_PLACE = rf"['\"]?{GRADLE_HOME}/(?:init\.d(?:/[\w.-]*)?|init\.gradle(?:\.kts)?)/?['\"]?"
INIT_SCRIPT_COPY = re.compile(
    rf"\b(?:cp|mv|ln|install)\b.*\s(?:{INIT_SCRIPT_PLACE}|\S*init\.d/?\s+['\"]?{GRADLE_HOME}/?['\"]?)(?=\s*(?:$|[;&|#<>]|\d>))"
    rf"|(?:>|\btee\b.*\s)\s*{INIT_SCRIPT_PLACE}"
)
COMMAND_SEPARATOR = re.compile(r"[;&|(]|\b(?:then|do|else)\b")
GRADLE_PROGRAM = re.compile(r"(?:\S*/)?gradlew?(?:\.bat)?")
INFORMATION_ONLY = {"--version", "-v", "--stop", "--status", "--help", "-h"}
WRAPPERS = {"sudo", "env", "time", "nice", "nohup", "exec", "bash", "sh", "xvfb-run", "timeout"}


def words_of(command: str) -> list[str]:
    try:
        return shlex.split(command)
    except ValueError:
        return command.split()


def gradle_arguments(command: str) -> list[str] | None:
    words = [word for word in words_of(command) if not re.fullmatch(r"\w+=.*", word)]
    if not words:
        return None
    after_option = False
    for at, word in enumerate(words):
        if GRADLE_PROGRAM.fullmatch(word):
            arguments = words[at + 1 :]
            return None if arguments and set(arguments) <= INFORMATION_ONLY else arguments
        if word in WRAPPERS or (at and (word.startswith("-") or re.fullmatch(r"\d+[smhd]?", word))):
            after_option = word.startswith("-")
            continue
        if not (at and after_option):
            return None
        after_option = False
    return None


def starts_gradle(line: str) -> tuple[int, list[str]] | None:
    start = 0
    for separator in [*COMMAND_SEPARATOR.finditer(line), None]:
        end = separator.start() if separator else len(line)
        arguments = gradle_arguments(line[start:end])
        if arguments is not None:
            return start, arguments
        start = separator.end() if separator else end
    return None


def passes_init_script(arguments: list[str]) -> bool:
    return any(re.match(r"(?:--init-script|-I)(?:=|$)|-I\S", argument) for argument in arguments)


def saves_gradle_cache(steps: list[dict]) -> bool:
    for step in steps:
        settings = step.get("with") or {}
        if not re.match(r"actions/cache(/save)?@", str(step.get("uses", ""))):
            continue
        if str(settings.get("lookup-only")).lower() == "true":
            continue
        if GRADLE_CACHES.search(str(settings.get("path", ""))):
            return True
    return False


def cleans_gradle_cache(steps: list[dict]) -> bool:
    for step in steps:
        for line in runs_steps(step).splitlines():
            copy = INIT_SCRIPT_COPY.search(line)
            gradle = starts_gradle(line)
            if gradle is not None and not (copy and copy.start() < gradle[0]):
                return passes_init_script(gradle[1])
            if copy:
                return True
    return False


def code_events(on: dict) -> set[str]:
    events = set()
    for event in CODE_EVENTS & on.keys():
        settings = on[event]
        tags_only = settings.get("tags") and not settings.get("branches") and not settings.get("branches-ignore")
        if not tags_only:
            events.add(event)
    return events


def skips_docs(settings: dict) -> bool:
    narrowed = any(str(path) not in ("**", "**/*") for path in settings.get("paths") or [])
    return narrowed or any(".md" in str(path) for path in settings.get("paths-ignore") or [])


def check_workflow(
    repo: str, name: str, scheduled_seconds: list[float], siblings: dict[str, object], config: Config
) -> list[Finding]:
    findings = []

    def active(check: str) -> bool:
        return config.active(check, repo, name) is not None

    def find(check: str, what: str) -> None:
        findings.append(Finding(repo, name, check, config.checks[check].rule, what))

    workflow = siblings.get(name)
    if not isinstance(workflow, dict):
        return [Finding(repo, name, UNREADABLE, UNREADABLE, "not a YAML mapping")]
    on = triggers(workflow)
    automatic = on.keys() - BY_HAND
    on_code = code_events(on)
    all_jobs = jobs(workflow, siblings)
    testing_jobs = [job for job in all_jobs if runs_tests(job.steps)]

    if active("manual-only-tests") and testing_jobs and automatic:
        find("manual-only-tests", f"tests start on {', '.join(sorted(automatic))}")
    if active("no-automatic-macos") and automatic and any("macos" in r for job in all_jobs for r in job.runners):
        find("no-automatic-macos", f"macOS runner on {', '.join(sorted(automatic))}")
    scheduled_only = config.active("scheduled-only", repo, name)
    if scheduled_only and on_code:
        uses = [str(step.get("uses", "")) for job in all_jobs for step in job.steps]
        if scheduled_only.match in name or any(scheduled_only.match in used for used in uses):
            find("scheduled-only", f"{scheduled_only.match} on {', '.join(sorted(on_code))}")
    if active("no-scheduled-tests") and "schedule" in on and testing_jobs:
        longest = f", up to {max(scheduled_seconds):.0f} s a run" if scheduled_seconds else ""
        find("no-scheduled-tests", f"tests run on a schedule{longest}")
    if active("cancel-stale-tests") and testing_jobs and on_code:
        cancels = {job.cancels for job in testing_jobs}
        if None in cancels:
            find("cancel-stale-tests", "tests without concurrency cancel-in-progress")
        elif False in cancels:
            find("cancel-stale-tests", "tests with cancel-in-progress: false")
    if active("tests-skip-docs") and testing_jobs:
        for event in sorted(on_code):
            if not skips_docs(on[event]):
                find("tests-skip-docs", f"tests on {event} without paths-ignore for **.md")
    for job in all_jobs:
        for step in job.steps if active("gradle-cache-disabled") else []:
            uses = str(step.get("uses", ""))
            settings = step.get("with") or {}
            if ("setup-gradle" in uses or "dependency-submission" in uses) and str(
                settings.get("cache-disabled")
            ).lower() != "true":
                find("gradle-cache-disabled", f"{uses} without cache-disabled: true")
            if "gradle-build-action" in uses:
                find("gradle-cache-disabled", f"{uses} caches by itself")
            if "setup-java" in uses and settings.get("cache") == "gradle":
                find("gradle-cache-disabled", "setup-java with cache: gradle")
        for step in job.steps if active("gradle-cache-key") else []:
            for wrong in gradle_cache_key(step):
                find("gradle-cache-key", wrong)
        if active("gradle-cache-cleanup") and saves_gradle_cache(job.steps) and not cleans_gradle_cache(job.steps):
            find(
                "gradle-cache-cleanup",
                "job saving the Gradle cache without an init script before its first Gradle step",
            )
        if active("gradle-no-daemon") and uses_gradle(job.steps) and saves_cache(job.steps):
            missing = [flag for flag in (DAEMON_OFF, IN_PROCESS) if flag not in job.env]
            if missing:
                find("gradle-no-daemon", f"job saving the Gradle cache without GRADLE_OPTS {' '.join(missing)}")
    return sorted(set(findings), key=lambda f: (f.check, f.what))


def check_dependabot(repo: str, file: str, text: str | None, config: Config) -> list[Finding]:
    check = config.active("gradle-minor-patch-group", repo, file)
    if check is None:
        return []
    if text is None:
        return [Finding(repo, file, check.name, check.rule, "no Dependabot configuration")]
    try:
        dependabot = yaml.safe_load(text)
    except yaml.YAMLError:
        dependabot = None
    if not isinstance(dependabot, dict):
        return [Finding(repo, file, UNREADABLE, UNREADABLE, "not a YAML mapping")]
    findings = []
    for update in dependabot.get("updates") or []:
        if not isinstance(update, dict) or update.get("package-ecosystem") != "gradle":
            continue
        groups = [set((group or {}).get("update-types") or []) for group in (update.get("groups") or {}).values()]
        if not any({"minor", "patch"} <= kinds and "major" not in kinds for kinds in groups):
            what = "Gradle updates without one group of minor and patch updates only"
            findings.append(Finding(repo, file, check.name, check.rule, what))
    return findings


DEPENDABOT = "dependabot[bot]"
PULL_REQUESTS = "pull requests"


def check_pull_requests(repo: str, requests: list[dict], now: datetime, config: Config) -> list[Finding]:
    check = config.active("stale-dependabot", repo, PULL_REQUESTS)
    if check is None:
        return []
    findings = []
    for request in requests:
        if (request.get("user") or {}).get("login") != DEPENDABOT:
            continue
        days = (now - datetime.fromisoformat(request["created_at"])).days
        if days >= check.days:
            what = f"Dependabot's #{request['number']} open for {days} days: {request['title']}"
            findings.append(Finding(repo, PULL_REQUESTS, check.name, check.rule, what))
    return findings
