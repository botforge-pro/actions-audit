from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path

import yaml

CHECKS = (
    "manual-only-tests",
    "no-automatic-macos",
    "scheduled-only",
    "no-scheduled-tests",
    "cancel-stale-tests",
    "tests-skip-docs",
    "gradle-cache-disabled",
    "gradle-cache-key",
    "gradle-cache-cleanup",
    "gradle-no-daemon",
    "gradle-minor-patch-group",
    "stale-dependabot",
)
NEEDS_MATCH = {"scheduled-only"}
TAKES_DAYS = {"stale-dependabot"}
DEFAULT_STALE_DAYS = 2
TOP_KEYS = {"orgs", "repos", "visibility", "days", "runner-weights", "free-paths", "checks"}
CHECK_KEYS = {"rule", "repos", "except", "match", "days"}
VISIBILITIES = ("private", "public", "all")
DEFAULT_WEIGHTS = {"macos": 10, "windows": 2}
DEFAULT_FREE_PATHS = ("dynamic/dependabot/",)


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Check:
    name: str
    rule: str
    repos: tuple[str, ...] = ("*",)
    exceptions: dict[str, str] = field(default_factory=dict)
    match: str = ""
    days: int = DEFAULT_STALE_DAYS

    def applies(self, repo: str) -> bool:
        return any(fnmatchcase(repo.lower(), pattern.lower()) for pattern in self.repos)

    def excused(self, repo: str, file: str) -> bool:
        return f"{repo}/{file}".lower() in {key.lower() for key in self.exceptions}


@dataclass(frozen=True)
class Config:
    orgs: tuple[str, ...] = ()
    repos: tuple[str, ...] = ()
    visibility: str = "all"
    days: int = 7
    runner_weights: dict[str, int] = field(default_factory=lambda: dict(DEFAULT_WEIGHTS))
    free_paths: tuple[str, ...] = DEFAULT_FREE_PATHS
    checks: dict[str, Check] = field(default_factory=dict)

    def active(self, name: str, repo: str, file: str) -> Check | None:
        check = self.checks.get(name)
        if check and check.applies(repo) and not check.excused(repo, file):
            return check
        return None


def names(value: object, where: str, required: bool = False) -> tuple[str, ...]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise ConfigError(f"{where} is a name or a list of names")
    if required and not value:
        raise ConfigError(f"{where} names at least one pattern")
    return tuple(value)


def unknown(keys: object, allowed: set[str], where: str) -> None:
    extra = sorted(str(key) for key in set(keys) - allowed)
    if extra:
        raise ConfigError(f"{where}: unknown {', '.join(extra)}; known are {', '.join(sorted(allowed))}")


def parse_check(name: str, settings: object) -> Check:
    if name not in CHECKS:
        raise ConfigError(f"checks: unknown check {name}; known are {', '.join(CHECKS)}")
    if not isinstance(settings, dict):
        raise ConfigError(f"checks.{name} is a mapping with at least rule")
    unknown(settings, CHECK_KEYS, f"checks.{name}")
    rule = settings.get("rule")
    if not isinstance(rule, str) or not rule.strip():
        raise ConfigError(f"checks.{name}.rule names the rule the report cites")
    exceptions = settings.get("except") or {}
    if not isinstance(exceptions, dict):
        raise ConfigError(f"checks.{name}.except maps owner/repo/file to the reason")
    for key, reason in exceptions.items():
        if not isinstance(key, str) or key.count("/") != 2 or not isinstance(reason, str) or not reason.strip():
            raise ConfigError(f"checks.{name}.except: {key!r} needs the form owner/repo/file and a reason")
    match = settings.get("match", "")
    if name in NEEDS_MATCH and (not isinstance(match, str) or not match):
        raise ConfigError(f"checks.{name}.match names the workflow file or action it covers")
    if name not in NEEDS_MATCH and "match" in settings:
        raise ConfigError(f"checks.{name}: match belongs only to {', '.join(sorted(NEEDS_MATCH))}")
    if name not in TAKES_DAYS and "days" in settings:
        raise ConfigError(f"checks.{name}: days belongs only to {', '.join(sorted(TAKES_DAYS))}")
    days = settings.get("days", DEFAULT_STALE_DAYS)
    if isinstance(days, bool) or not isinstance(days, int) or days < 1:
        raise ConfigError(f"checks.{name}.days is a whole number of days, at least 1")
    repos = names(settings.get("repos", "*"), f"checks.{name}.repos", required=True)
    return Check(name, rule.strip(), repos, dict(exceptions), match, days)


def parse(data: object) -> Config:
    if not isinstance(data, dict):
        raise ConfigError("the configuration is a YAML mapping")
    unknown(data, TOP_KEYS, "configuration")
    orgs = names(data.get("orgs", []), "orgs")
    repos = names(data.get("repos", []), "repos")
    visibility = data.get("visibility", "all")
    if visibility not in VISIBILITIES:
        raise ConfigError(f"visibility is one of {', '.join(VISIBILITIES)}, not {visibility}")
    days = data.get("days", 7)
    if isinstance(days, bool) or not isinstance(days, int) or days < 1:
        raise ConfigError("days is a whole number of days, at least 1")
    weights = data.get("runner-weights", DEFAULT_WEIGHTS)
    if not isinstance(weights, dict) or not all(
        isinstance(label, str) and label and isinstance(weight, int) and not isinstance(weight, bool) and weight >= 0
        for label, weight in weights.items()
    ):
        raise ConfigError("runner-weights maps a runner label fragment to a whole multiplier")
    free_paths = names(data.get("free-paths", list(DEFAULT_FREE_PATHS)), "free-paths")
    checks = data.get("checks") or {}
    if not isinstance(checks, dict):
        raise ConfigError("checks maps a check name to its settings")
    return Config(
        orgs,
        repos,
        visibility,
        days,
        {label.lower(): weight for label, weight in weights.items()},
        free_paths,
        {name: parse_check(name, settings) for name, settings in checks.items()},
    )


def load(path: Path) -> Config:
    try:
        data = yaml.safe_load(path.read_text())
    except yaml.YAMLError as error:
        raise ConfigError(f"{path}: {error}") from error
    try:
        return parse(data)
    except ConfigError as error:
        raise ConfigError(f"{path}: {error}") from error
