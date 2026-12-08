"""Config file support: ~/.acapilot/config.toml (override with --config or ACAPILOT_CONFIG).

Everything is optional. Command line flags always win over the file.

    env = "dev"                 # start filtered to this environment
    refresh = 30                # seconds
    parallel = 4                # concurrent Azure calls; higher is faster but hits throttling sooner
    shell = "sh"
    exec = "auto"               # auto | window | inline
    logs = "auto"               # auto | rest | la | az
    subscriptions = []        # empty means all subscriptions; set explicit names or IDs to narrow scope
    read_only = ["*prd*", "*prod*"]   # environments where writes are blocked
    show_secrets = true         # allow revealing secret values at all
    check_updates = true        # look for a newer version on the Chocolatey feed at startup
    remember_view = true        # restore filters, sort and selection from the last run (--fresh skips it once)
    status_refresh = 300        # seconds before an unchanged, healthy app's revisions are read again
    update_source = ""          # Chocolatey source name or URL (default: your configured sources)
    columns = []                # app list columns to show (status env name replicas image deployed deployer detail);
                                # empty means automatic by terminal width

    [ai]
    enabled = false             # opt in before sending sanitized diagnosis evidence to an AI provider
    provider = "ollama"         # ollama | groq

    [ai.ollama]
    url = "http://localhost:11434"
    model = "your-local-model"

    [ai.groq]
    model = "openai/gpt-oss-120b"

    [theme]
    label = "#f0a45d"
    border = "#2f81f7"

    [pipelines]                 # names for CI/CD service principals (full GUID or its first 8 characters)
    4b427351 = "ADO billing release"
"""
from __future__ import annotations

import fnmatch
import os
import re
from dataclasses import dataclass, field

from .util import is_prod

try:  # Python 3.11+
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python 3.10
    try:
        import tomli as tomllib
    except ModuleNotFoundError:
        tomllib = None

_GUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
DEFAULT_READ_ONLY = ["*prd*", "*prod*", "*production*"]


@dataclass
class AIConfig:
    enabled: bool = False
    provider: str = "ollama"
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "your-local-model"
    groq_model: str = "openai/gpt-oss-120b"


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
    team_policy: str = ""
    remember_view: bool = True      # restore filters, sort and selection from the last run
    glyphs: str = "auto"
    columns: list[str] = field(default_factory=list)   # app list columns; empty = by terminal width
    theme_preset: str = ""   # "" = default, or mono when NO_COLOR is set
    ai: AIConfig = field(default_factory=AIConfig)
    theme: dict = field(default_factory=dict)
    pipelines: dict = field(default_factory=dict)   # {service principal GUID or its first 8 characters: name}
    path: str = ""
    note: str = ""

    def is_read_only(self, env: str) -> bool:
        """True when writes (restart, shell, secrets) are blocked for this environment."""
        name = (env or "").lower()
        if self.read_only == DEFAULT_READ_ONLY:
            return is_prod(env)
        return any(fnmatch.fnmatch(name, pattern.lower()) for pattern in self.read_only)


KNOWN_KEYS = {"env": str, "subscriptions": list, "refresh": int, "parallel": int, "shell": str, "exec": str,
              "logs": str, "ca_bundle": str, "read_only": list, "show_secrets": bool, "check_updates": bool,
              "status_refresh": int, "update_source": str, "team_policy": str, "remember_view": bool,
              "glyphs": str, "columns": list,
              "theme_preset": str, "theme": dict, "ai": dict,
              "pipelines": dict}
CHOICES = {"exec": ("auto", "window", "inline"), "logs": ("auto", "rest", "la", "az"),
           "glyphs": ("auto", "unicode", "safe"),
           "theme_preset": ("default", "high-contrast", "mono", "nord", "dracula", "gruvbox", "solarized")}


def _as_list(value) -> list:
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple)):
        return list(value)
    raise TypeError("not a list")


def _as_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    raise TypeError("not true/false")


def pipeline_issues(names) -> list[str]:
    """Mistakes in a [pipelines] map: empty names, keys that are not a GUID or 8 hex characters."""
    if not isinstance(names, dict):
        return []
    issues = []
    for key, value in names.items():
        k = str(key).strip()
        if not isinstance(value, str) or not value.strip():
            issues.append(f"[pipelines] '{k}' needs a name in quotes, not {value!r}")
        if not re.fullmatch(r"[0-9a-fA-F]{8}", k) and not _GUID_RE.match(k):
            issues.append(f"[pipelines] key '{k}' should be a service principal GUID or its first 8 hex characters")
    return issues


def column_issues(value) -> list[str]:
    """Mistakes in `columns`: names that are not an app list column."""
    from .ui.columns import ALL
    bad = [str(k) for k in _as_list(value) if str(k) not in ALL]
    if not bad:
        return []
    return [f"'columns' has unknown column(s) {', '.join(bad)}; use any of {', '.join(ALL)}"]


def check(data: dict) -> list[str]:
    """Problems in a parsed config file, in plain words: unknown keys, wrong types, unknown choices."""
    issues = []
    for key, value in data.items():
        kind = KNOWN_KEYS.get(key)
        if kind is None:
            issues.append(f"unknown setting '{key}'")
        elif kind is int and (isinstance(value, bool) or not isinstance(value, int)):
            issues.append(f"'{key}' should be a whole number, not {value!r}")
        elif kind is bool and not isinstance(value, bool):
            issues.append(f"'{key}' should be true or false, not {value!r}")
        elif kind is list and not isinstance(value, (list, str)):
            issues.append(f"'{key}' should be a list, for example [\"a\", \"b\"]")
        elif kind is str and not isinstance(value, str):
            issues.append(f"'{key}' should be text in quotes, not {value!r}")
        elif kind is dict and not isinstance(value, dict):
            issues.append(f"'{key}' should be a [{key}] table")
        elif key == "pipelines":
            issues.extend(pipeline_issues(value))
        elif key == "columns":
            issues.extend(column_issues(value))
        elif key in CHOICES and value not in CHOICES[key]:
            issues.append(f"'{key}' should be one of {', '.join(CHOICES[key])}, not {value!r}")
    ai = data.get("ai", {})
    if isinstance(ai, dict):
        if set(ai) - {"enabled", "provider", "ollama", "groq"}:
            issues.append("'[ai]' has unknown settings")
        if "enabled" in ai and not isinstance(ai["enabled"], bool):
            issues.append("'[ai].enabled' should be true or false")
        if "provider" in ai and ai["provider"] not in ("ollama", "groq"):
            issues.append("'[ai].provider' should be 'ollama' or 'groq'")
        for name, allowed in (("ollama", {"url", "model"}), ("groq", {"model"})):
            section = ai.get(name, {})
            if not isinstance(section, dict):
                issues.append(f"'[ai.{name}]' should be a table")
                continue
            if set(section) - allowed:
                issues.append(f"'[ai.{name}]' has unknown settings")
            for key, value in section.items():
                if key in allowed and not isinstance(value, str):
                    issues.append(f"'[ai.{name}].{key}' should be text in quotes")
    return issues


def read_raw(path: str | None = None) -> tuple[str, dict | None, str]:
    """(path, parsed data or None, error) without applying anything: used by acapilot doctor."""
    path = path or default_path()
    if not os.path.exists(path):
        return path, None, ""
    if tomllib is None:
        return path, None, "install tomli to read TOML on Python 3.10"
    try:
        with open(path, "rb") as fh:
            return path, tomllib.loads(fh.read().decode("utf-8-sig")), ""
    except Exception as exc:
        return path, None, str(exc)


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
    issues = check(data)
    if issues:
        cfg.note = "config file: " + "; ".join(issues) + " (defaults used for these)"

    def get(key, convert, default):
        try:
            return convert(data[key]) if key in data else default
        except (TypeError, ValueError):
            return default

    cfg.env = get("env", str, cfg.env)
    cfg.subscriptions = get("subscriptions", lambda v: [str(x) for x in _as_list(v)], cfg.subscriptions)
    cfg.refresh = get("refresh", int, cfg.refresh)
    cfg.parallel = get("parallel", int, cfg.parallel)
    cfg.shell = get("shell", str, cfg.shell)
    cfg.exec_mode = get("exec", str, cfg.exec_mode)
    cfg.exec_mode = cfg.exec_mode if cfg.exec_mode in CHOICES["exec"] else "auto"
    cfg.logs = get("logs", str, cfg.logs)
    cfg.logs = cfg.logs if cfg.logs in CHOICES["logs"] else "auto"
    cfg.ca_bundle = get("ca_bundle", str, cfg.ca_bundle)
    cfg.read_only = get("read_only", lambda v: [str(x) for x in _as_list(v)], cfg.read_only)
    cfg.show_secrets = get("show_secrets", _as_bool, cfg.show_secrets)
    cfg.check_updates = get("check_updates", _as_bool, cfg.check_updates)
    cfg.status_refresh = max(60, get("status_refresh", int, cfg.status_refresh))
    cfg.update_source = get("update_source", str, cfg.update_source)
    cfg.team_policy = get("team_policy", str, cfg.team_policy)
    cfg.remember_view = get("remember_view", _as_bool, cfg.remember_view)
    cfg.glyphs = get("glyphs", str, cfg.glyphs)
    cfg.glyphs = cfg.glyphs if cfg.glyphs in CHOICES["glyphs"] else "auto"
    cfg.columns = get("columns", lambda v: [str(x) for x in _as_list(v)], cfg.columns)
    cfg.theme_preset = get("theme_preset", str, cfg.theme_preset)
    cfg.theme_preset = cfg.theme_preset if cfg.theme_preset in CHOICES["theme_preset"] else ""
    ai_data = data.get("ai", {})
    if isinstance(ai_data, dict):
        ollama = ai_data.get("ollama", {})
        groq = ai_data.get("groq", {})
        if not isinstance(ollama, dict):
            ollama = {}
        if not isinstance(groq, dict):
            groq = {}
        cfg.ai = AIConfig(
            enabled=ai_data.get("enabled") if isinstance(ai_data.get("enabled"), bool) else False,
            provider=ai_data.get("provider") if ai_data.get("provider") in ("ollama", "groq") else "ollama",
            ollama_url=ollama.get("url") if isinstance(ollama.get("url"), str) else "http://localhost:11434",
            ollama_model=ollama.get("model") if isinstance(ollama.get("model"), str) else "your-local-model",
            groq_model=groq.get("model") if isinstance(groq.get("model"), str) else "openai/gpt-oss-120b",
        )
    if not isinstance(data.get("theme", {}), dict):
        data["theme"] = {}
    cfg.theme = dict(data.get("theme", {}))
    if isinstance(data.get("pipelines"), dict):
        cfg.pipelines = {str(k).strip(): v.strip() for k, v in data["pipelines"].items()
                         if isinstance(v, str) and v.strip()}
    from .governance import attach
    attach(cfg, path=cfg.team_policy or None)
    return cfg


SAMPLE = '''# acapilot configuration — see https://github.com/andetejas/acapilot
# Start filtered to one environment. Left out, every environment is shown (press 0-9 or `env <x>` to filter).
# env = "dev"
# Subscriptions to load, by name or ID; empty or left out means every subscription you can see.
# subscriptions = ["my-subscription", "00000000-0000-0000-0000-000000000000"]
refresh = 30
parallel = 4             # concurrent Azure calls (max 32)
shell = "sh"
exec = "auto"            # auto | window | inline
logs = "auto"            # auto | rest | la | az
# HTTPS uses the operating system's trust store. Set a PEM bundle only when needed.
# REQUESTS_CA_BUNDLE or CURL_CA_BUNDLE can share the same trust setting with other tools.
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
# Optional shared team policy TOML path; ACAPILOT_POLICY overrides this path.
team_policy = ""
# Restore the environment, filters, sort order and selected app from the last run.
remember_view = true
# Characters for charts, buttons and scroll bars. "safe" uses only what Consolas / Lucida Console can draw
# (no boxes with question marks); auto = safe on Windows, unicode elsewhere.
glyphs = "auto"          # auto | unicode | safe
# App list columns, overriding the automatic choice by terminal width. Keys: status env name replicas image
# deployed deployer detail (status, name, replicas and detail always stay).
# columns = ["status", "env", "name", "replicas", "detail"]
# Colour preset, applied before [theme]. With NO_COLOR set and no preset here, mono is used.
# theme_preset = "default"   # default | high-contrast | mono | nord | dracula | gruvbox | solarized

[ai]
enabled = false
provider = "ollama"         # ollama | groq

[ai.ollama]
url = "http://localhost:11434"
model = "your-local-model"  # run `ollama pull <model>` first

[ai.groq]
model = "openai/gpt-oss-120b"

[theme]
# Any colour can be changed. Keys: label value key action scope alert ok border warn deploying stopped muted
# app system background surface panel hover focus selection
# label = "#f0a45d"
# border = "#2f81f7"

[pipelines]
# Show a name instead of "pipeline (service principal 4b427351)". Key: the service principal's GUID or its
# first 8 characters (see the Changes screen, <m>).
# 4b427351 = "ADO billing release"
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
