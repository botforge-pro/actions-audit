import base64
import json
import math
import subprocess
import time
from datetime import UTC, datetime

RUN_LISTING_CAP = 1000
TRANSIENT = ("HTTP 5", "timeout", "connection reset", "unexpected EOF")
THROTTLED = ("rate limit", "HTTP 429")
THROTTLE_DELAYS = (60, 120, 180, 240)
TRANSIENT_DELAYS = (10, 20, 30)


class OutOfRequests(RuntimeError):
    pass


def gh(*args: str) -> str:
    throttled, transient = iter(THROTTLE_DELAYS), iter(TRANSIENT_DELAYS)
    while True:
        result = subprocess.run(["gh", *args], capture_output=True, text=True)
        if result.returncode == 0:
            return result.stdout
        error = f"gh {' '.join(args)}: {result.stderr.strip()}"
        if any(sign in result.stderr for sign in THROTTLED):
            delay = next(throttled, None)
            if delay is None:
                minutes = sum(THROTTLE_DELAYS) // 60
                raise OutOfRequests(f"GitHub kept refusing requests for {minutes} minutes; {error}")
        elif any(sign in result.stderr for sign in TRANSIENT):
            delay = next(transient, None)
            if delay is None:
                raise RuntimeError(error)
        else:
            raise RuntimeError(error)
        time.sleep(delay)


def ensure_requests(needed: int, repo: str) -> None:
    core = json.loads(gh("api", "rate_limit"))["resources"]["core"]
    if core["remaining"] < needed:
        reset = datetime.fromtimestamp(core["reset"], UTC)
        raise OutOfRequests(
            f"{repo} needs about {needed} GitHub API requests and {core['remaining']} are left "
            f"until {reset:%H:%M} UTC; the limit is shared with every gh on this account, so the audit stops here"
        )


def gh_json(path: str) -> list:
    return json.loads(gh("api", "--paginate", "--slurp", path))


def org_repos(org: str, visibility: str) -> list[str]:
    query = ["--no-archived", "--limit", "1000", "--json", "nameWithOwner", "--jq", ".[].nameWithOwner"]
    if visibility != "all":
        query += ["--visibility", visibility]
    return sorted(gh("repo", "list", org, *query).split())


def repo_file(repo: str, path: str) -> str | None:
    try:
        blob = json.loads(gh("api", f"repos/{repo}/contents/{path}"))
    except RuntimeError as error:
        if "HTTP 404" in str(error):
            return None
        raise
    return base64.b64decode(blob["content"]).decode()


def workflow_files(repo: str) -> dict[str, str]:
    try:
        entries = json.loads(gh("api", f"repos/{repo}/contents/.github/workflows"))
    except RuntimeError as error:
        if "HTTP 404" in str(error):
            return {}
        raise
    files = {}
    for entry in entries:
        if entry["name"].endswith((".yml", ".yaml")):
            blob = json.loads(gh("api", f"repos/{repo}/contents/{entry['path']}"))
            files[entry["name"]] = base64.b64decode(blob["content"]).decode()
    return files


def open_pull_requests(repo: str) -> list[dict]:
    return [request for page in gh_json(f"repos/{repo}/pulls?state=open&per_page=100") for request in page]


def billed_minutes(job: dict, weights: dict[str, int]) -> int | None:
    labels = [label.lower() for label in job.get("labels") or []]
    if job.get("status") != "completed":
        return None
    if "self-hosted" in labels or not job.get("runner_name"):
        return 0
    if not job.get("started_at") or not job.get("completed_at"):
        return 0
    seconds = (datetime.fromisoformat(job["completed_at"]) - datetime.fromisoformat(job["started_at"])).total_seconds()
    weight = next((w for fragment, w in weights.items() if any(fragment in label for label in labels)), 1)
    return weight * math.ceil(seconds / 60) if seconds > 0 else 0


def recent_runs(repo: str, since: datetime, until: datetime) -> list[dict]:
    window = f"{since:%Y-%m-%dT%H:%M:%SZ}..{until:%Y-%m-%dT%H:%M:%SZ}"
    pages = gh_json(f"repos/{repo}/actions/runs?per_page=100&created={window}")
    runs = [run for page in pages for run in page["workflow_runs"]]
    listed = pages[0]["total_count"] if pages else 0
    if len(runs) >= RUN_LISTING_CAP or listed > len(runs):
        raise RuntimeError(f"{repo}: GitHub listed {len(runs)} of {listed} runs; shorten --days")
    return runs


def run_minutes(repo: str, run: dict, weights: dict[str, int]) -> tuple[int, int]:
    pages = gh_json(f"repos/{repo}/actions/runs/{run['id']}/jobs?per_page=100&filter=all")
    billed = [billed_minutes(job, weights) for page in pages for job in page["jobs"]]
    return sum(minutes for minutes in billed if minutes), billed.count(None)


def billable(run: dict, free_paths: tuple[str, ...]) -> bool:
    return not run["path"].startswith(free_paths)


def run_seconds(run: dict) -> float:
    return (datetime.fromisoformat(run["updated_at"]) - datetime.fromisoformat(run["run_started_at"])).total_seconds()
