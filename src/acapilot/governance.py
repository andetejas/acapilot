"""Client-side team policy loading and monotonic policy evaluation.

This is a convenience guard only; Azure RBAC and Azure Policy remain authoritative.
"""
from __future__ import annotations

import fnmatch
import os
from dataclasses import dataclass

from .util import is_prod

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python 3.10
    try:
        import tomli as tomllib
    except ModuleNotFoundError:  # pragma: no cover
        tomllib = None

MUTATING_ACTIONS = {"restart", "start", "stop", "shell", "edit_environment_variables"}
AUDITABLE_ACTIONS = MUTATING_ACTIONS | {"secret_read"}


def default_path() -> str:
    return os.environ.get("ACAPILOT_POLICY") or os.environ.get("ACAPILOT_TEAM_POLICY") or os.path.join(
        os.path.expanduser("~"), ".acapilot", "team-policy.toml")


@dataclass(frozen=True)
class TeamPolicy:
    path: str = ""
    configured: bool = False
    valid: bool = True
    error: str = ""
    read_only: tuple[str, ...] = ()
    require_prod_confirmation: bool = False
    allow_shell: bool = True
    ai_enabled: bool = True
    mcp_enabled: bool = True
    ai_allow: tuple[str, ...] = ("*",)
    ai_deny: tuple[str, ...] = ()
    mcp_allow: tuple[str, ...] = ("*",)
    mcp_deny: tuple[str, ...] = ()

    @property
    def source(self) -> str:
        if not self.configured:
            return "none (built-in defaults)"
        return self.path


def load(path: str | None = None) -> TeamPolicy:
    explicitly_configured = path is not None or bool(os.environ.get("ACAPILOT_TEAM_POLICY"))
    path = path or default_path()
    if not os.path.exists(path):
        if explicitly_configured:
            return TeamPolicy(path=path, configured=True, valid=False,
                              error="configured team policy is unavailable")
        return TeamPolicy(path=path)
    if tomllib is None:
        return TeamPolicy(path=path, configured=True, valid=False,
                          error="TOML support is unavailable")
    try:
        with open(path, "rb") as fh:
            data = tomllib.loads(fh.read().decode("utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError("policy must be a TOML table")
        allowed = {"read_only", "require_prod_confirmation", "allow_shell", "ai", "mcp"}
        unknown = set(data) - allowed
        if unknown:
            raise ValueError("unknown policy setting")

        def bool_value(container: dict, key: str, default: bool) -> bool:
            value = container.get(key, default)
            if not isinstance(value, bool):
                raise ValueError(f"{key} must be true or false")
            return value

        def patterns(container: dict, key: str, default: tuple[str, ...]) -> tuple[str, ...]:
            value = container.get(key, default)
            if isinstance(value, str):
                value = [value]
            if not isinstance(value, (list, tuple)) or not all(isinstance(item, str) for item in value):
                raise ValueError(f"{key} must be a list of strings")
            return tuple(value)

        read_only = patterns(data, "read_only", ())
        nested: dict[str, dict] = {}
        for key in ("ai", "mcp"):
            item = data.get(key, {})
            if not isinstance(item, dict) or set(item) - {"enabled", "allow", "deny"}:
                raise ValueError(f"{key} must contain only enabled, allow, and deny")
            nested[key] = item
        return TeamPolicy(
            path=path, configured=True, read_only=read_only,
            require_prod_confirmation=bool_value(data, "require_prod_confirmation", False),
            allow_shell=bool_value(data, "allow_shell", True),
            ai_enabled=bool_value(nested["ai"], "enabled", True),
            mcp_enabled=bool_value(nested["mcp"], "enabled", True),
            ai_allow=patterns(nested["ai"], "allow", ("*",)),
            ai_deny=patterns(nested["ai"], "deny", ()),
            mcp_allow=patterns(nested["mcp"], "allow", ("*",)),
            mcp_deny=patterns(nested["mcp"], "deny", ()),
        )
    except Exception as exc:
        # Do not echo parser data or the policy contents into UI/doctor.
        return TeamPolicy(path=path, configured=True, valid=False,
                          error=f"policy could not be loaded ({type(exc).__name__})")


def attach(cfg, policy: TeamPolicy | None = None, path: str | None = None) -> TeamPolicy:
    """Attach effective policy without exposing policy contents through diagnostics."""
    configured_path = (os.environ.get("ACAPILOT_POLICY") or os.environ.get("ACAPILOT_TEAM_POLICY")
                       or path or getattr(cfg, "team_policy", "") or None)
    team = policy or load(configured_path)
    cfg.governance = team
    return team


def denied(cfg, env: str, action: str) -> str:
    """A denial reason or an empty string. Team denials only narrow personal capabilities."""
    if action == "secret_read":
        if cfg.is_read_only(env):
            return "environment is read-only in personal configuration"
        policy: TeamPolicy = getattr(cfg, "governance", None) or TeamPolicy()
        if not policy.valid:
            return "team policy is invalid or unavailable; secret values stay hidden"
        if any(fnmatch.fnmatch((env or "").lower(), pattern.lower()) for pattern in policy.read_only):
            return "environment is read-only in team policy"
        return ""
    if action not in MUTATING_ACTIONS:
        return ""
    policy: TeamPolicy = getattr(cfg, "governance", None) or TeamPolicy()
    if not policy.valid:
        return "team policy is invalid or unavailable; mutations are disabled"
    if cfg.is_read_only(env):
        return "environment is read-only in personal configuration"
    name = (env or "").lower()
    if any(fnmatch.fnmatch(name, pattern.lower()) for pattern in policy.read_only):
        return "environment is read-only in team policy"
    if action == "shell" and not policy.allow_shell:
        return "shell access is disabled by team policy"
    return ""


def allows_integration(cfg, kind: str, name: str = "") -> bool:
    """Evaluate the policy hooks for optional AI/MCP integrations (deny rules win)."""
    policy: TeamPolicy = getattr(cfg, "governance", None) or TeamPolicy()
    if not policy.valid:
        return False
    if kind not in ("ai", "mcp"):
        return False
    if not getattr(policy, f"{kind}_enabled"):
        return False
    allow = getattr(policy, f"{kind}_allow")
    deny = getattr(policy, f"{kind}_deny")
    subject = name.lower()
    return any(fnmatch.fnmatch(subject, p.lower()) for p in allow) and not any(
        fnmatch.fnmatch(subject, p.lower()) for p in deny)


def requires_shell_confirmation(cfg, env: str) -> bool:
    """Keep the built-in production prompt; a team may require prompts for every shell."""
    policy: TeamPolicy = getattr(cfg, "governance", None) or TeamPolicy()
    return is_prod(env) or policy.require_prod_confirmation


def summary(cfg) -> str:
    """Safe source/effective-policy summary; never includes file contents."""
    policy: TeamPolicy = getattr(cfg, "governance", None) or TeamPolicy()
    if not policy.valid:
        return f"source: {policy.path}; effective: mutations blocked (invalid policy)"
    readonly = "personal + team restrictions" if policy.read_only else "personal restrictions"
    return (f"source: {policy.source}; effective: read-only = {readonly}, "
            f"shell = {'allowed' if policy.allow_shell else 'blocked'}, "
            "production confirmation = required, "
            f"extra shell confirmation = {'required' if policy.require_prod_confirmation else 'not required'}, "
            f"AI = {'allowed' if policy.ai_enabled else 'blocked'}, "
            f"MCP = {'allowed' if policy.mcp_enabled else 'blocked'}")
