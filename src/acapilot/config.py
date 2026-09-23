"""Config file support: ~/.acapilot/config.toml (override with --config or ACAPILOT_CONFIG).

Everything is optional. Command line flags always win over the file.

    env = "dev"                 # start filtered to this environment
    refresh = 30                # seconds
    parallel = 4                # concurrent Azure calls; higher is faster but hits throttling sooner
    shell = "sh"
    exec = "auto"               # auto | window | inline
    logs = "auto"               # auto | rest | az
    subscriptions = ["RFC-COMMON-NPRD-02"]
    read_only = ["*prd*", "*prod*"]   # environments where writes are blocked
    show_secrets = true         # allow revealing secret values at all
    check_updates = true        # look for a newer version on the Chocolatey feed at startup
    status_refresh = 300        # seconds before an unchanged, healthy app's revisions are read again
    update_source = ""          # Chocolatey source name or URL (default: your configured sources)

    [theme]
    label = "#f0a45d"
    border = "#2f81f7"
"""
from __future__ import annotations

import fnmatch
import os
from dataclasses import dataclass, field

try:  # Python 3.11+
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python 3.10
    try:
        import tomli as tomllib
    except ModuleNotFoundError:
        tomllib = None

DEFAULT_READ_ONLY = ["*prd*", "*prod*", "*production*"]


@dataclass
class Config:
    env: str = ""
    subscriptions: list[str] = field(default_factory=list)
    refresh: int = 30
    parallel: int = 4
    shell: str = "sh"
    exec_mode: str = "auto"
    logs: str = "auto"
    ca_bundle: str = ""
    read_only: list[str] = field(default_factory=lambda: list(DEFAULT_READ_ONLY))
    show_secrets: bool = True
    check_updates: bool = True
    status_refresh: int = 300
    update_source: str = ""
    theme: dict = field(default_factory=dict)
    path: str = ""
    note: str = ""

    def is_read_only(self, env: str) -> bool:
        """True when writes (restart, shell, secrets) are blocked for this environment."""
        name = (env or "").lower()
        return any(fnmatch.fnmatch(name, pattern.lower()) for pattern in self.read_only)


def default_path() -> str:
    return os.environ.get("ACAPILOT_CONFIG") or os.path.join(
        os.path.expanduser("~"), ".acapilot", "config.toml")


def load(path: str | None = None) -> Config:
    """Read the config file if present. A broken file never stops the app; it reports a note."""
    cfg = Config()
    cfg.path = path or default_path()
    if not os.path.exists(cfg.path):
        cfg.path = ""
        return cfg
    if tomllib is None:
        cfg.note = "config file ignored: install tomli to read TOML on Python 3.10"
        return cfg
    try:
        with open(cfg.path, "rb") as fh:
            # utf-8-sig: Notepad and Windows PowerShell often save UTF-8 with a byte-order mark.
            data = tomllib.loads(fh.read().decode("utf-8-sig"))
    except Exception as exc:
        cfg.note = f"config file could not be read ({exc})"
        return cfg
    cfg.env = str(data.get("env", cfg.env))
    cfg.subscriptions = [str(x) for x in data.get("subscriptions", cfg.subscriptions)]
    cfg.refresh = int(data.get("refresh", cfg.refresh))
    cfg.parallel = int(data.get("parallel", cfg.parallel))
    cfg.shell = str(data.get("shell", cfg.shell))
    cfg.exec_mode = str(data.get("exec", cfg.exec_mode))
    cfg.logs = str(data.get("logs", cfg.logs))
    cfg.ca_bundle = str(data.get("ca_bundle", cfg.ca_bundle))
    if "read_only" in data:
        cfg.read_only = [str(x) for x in data["read_only"]]
    cfg.show_secrets = bool(data.get("show_secrets", cfg.show_secrets))
    cfg.check_updates = bool(data.get("check_updates", cfg.check_updates))
    cfg.status_refresh = max(60, int(data.get("status_refresh", cfg.status_refresh)))
    cfg.update_source = str(data.get("update_source", cfg.update_source))
    cfg.theme = dict(data.get("theme", {}))
    return cfg


SAMPLE = '''# acapilot configuration — see https://github.com/andetejas/acapilot
env = "dev"
refresh = 30
parallel = 4             # concurrent Azure calls (max 32)
shell = "sh"
exec = "auto"            # auto | window | inline
logs = "auto"            # auto | rest | az
# Optional PEM file for enterprise proxy/private CA certificates.
# Prefer REQUESTS_CA_BUNDLE or CURL_CA_BUNDLE when sharing this trust setting.
ca_bundle = ""
read_only = ["*prd*", "*prod*"]
show_secrets = true
# Seconds before an unchanged, healthy app's revisions are read again (minimum 60).
# The app list itself still refreshes every `refresh` seconds from one Resource Graph query.
status_refresh = 300
# Startup check for a newer version, using Chocolatey and your internal feed.
check_updates = true
# Chocolatey source name or URL of the internal feed; empty uses your configured sources.
update_source = ""

[theme]
# label = "#f0a45d"
# border = "#2f81f7"
'''


def write_sample(path: str | None = None) -> str:
    path = path or default_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(SAMPLE)
    return path


def set_value(key: str, value: str, path: str | None = None) -> str:
    """Set one top-level string setting in the config file, keeping everything else. Returns the file path.

    The value is written as a TOML literal string ('...') so Windows paths keep their backslashes. It is placed
    before the first [table], because a key written after [theme] would belong to that table.
    """
    if "'" in value or "\n" in value:
        raise ValueError("the value cannot contain single quotes or line breaks")
    path = path or default_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    lines: list[str] = []
    if os.path.exists(path):
        with open(path, encoding="utf-8-sig") as fh:
            lines = fh.read().splitlines()
    new_line = f"{key} = '{value}'"
    first_table = next((i for i, line in enumerate(lines) if line.lstrip().startswith("[")), len(lines))
    for i in range(first_table):
        if lines[i].split("=", 1)[0].strip() == key:
            lines[i] = new_line
            break
    else:
        insert = lines[:first_table]
        while insert and not insert[-1].strip():
            insert.pop()
        lines = insert + [new_line] + ([""] if first_table < len(lines) else []) + lines[first_table:]
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(lines) + "\n")
    return path
