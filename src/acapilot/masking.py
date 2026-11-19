"""One vocabulary for "what looks like a secret", used everywhere acapilot masks values (not named secrets.py,
so it never shadows the standard library module of that name).

- redact(text): masks secrets inside free text (crash logs, doctor output, error messages, AI evidence).
- looks_secret(name, value): decides whether a setting's value must be masked (environment compare).

Besides key=value secrets it knows credentials inside URLs (scheme://user:pass@host -> scheme://user:***@host)
and well-known token prefixes (ghp_, github_pat_, xoxb-/xoxp-, AKIA, sk-).

Both are built from the same word lists below, so a new kind of secret only has to be added once.
These are patterns, not proof: a secret with an unusual name and shape can still slip through (see SECURITY.md).
"""
from __future__ import annotations

import re

# Setting / key names whose values are secret. Regex fragments, matched case-insensitively.
SECRET_NAME_WORDS = (
    r"pass(?:word|wd)?", r"secret", r"token", r"api[-_]?key", r"access[-_]?key", r"account[-_]?key",
    r"private", r"credential", r"conn(?:ection)?[-_]?str", r"sas", r"signature",
)  # not "sig" or "pwd" on their own: they match SIGNAL_*, DESIGN_* and the PWD working-directory variable
# Keys that introduce a secret inside a connection string or query string: AccountKey=..., sig=...
SECRET_ASSIGNMENT_KEYS = (
    "AccountKey", "SharedAccessKey", "SharedAccessSignature", "Password", "Pwd", "sig", "client_secret", "token",
    r"api[-_]?key", r"access[-_]?key", "secret",
)
# JSON fields whose values are secret: "accessToken": "..."
SECRET_JSON_KEYS = ("token", "accessToken", "access_token", "password", "secret", "value", "client_secret")

# Well-known token formats, recognised by their prefix wherever they appear (GitHub, Slack, AWS, OpenAI-style).
TOKEN_PATTERNS = (
    r"gh[pousr]_[A-Za-z0-9]{20,}", r"github_pat_[A-Za-z0-9_]{20,}", r"xox[abposr]-[A-Za-z0-9-]{10,}",
    r"(?:AKIA|ASIA)[0-9A-Z]{16}", r"sk-(?=[\w-]*\d)(?=[\w-]*[A-Za-z])[\w-]{20,}",
)
# scheme://user:password@host (also redis://:password@host): the password part is masked.
# A URL without a password, or with only a user, is left alone.
_URL_CREDENTIALS = r"\b([a-z][a-z0-9+.\-]*://)([^\s:/@]*):([^\s@/]+)@"
_TOKEN = r"(?<![A-Za-z0-9_-])(" + "|".join(TOKEN_PATTERNS) + r")"

_NAME = re.compile("|".join(SECRET_NAME_WORDS), re.I)
_VALUE = re.compile(r"(?:" + "|".join(SECRET_ASSIGNMENT_KEYS) + r")\s*=|-----BEGIN|"
                    r"^eyJ[\w-]{10,}\.|^[A-Za-z0-9+/]{40,}={0,2}$", re.I)
_VALUE_URL = re.compile(_URL_CREDENTIALS, re.I)
_VALUE_TOKEN = re.compile(_TOKEN)  # case matters: AKIA..., not akia...
_REDACTIONS = [
    (_VALUE_URL, r"\1\2:***@"),
    (_VALUE_TOKEN, lambda m: _token_prefix(m.group(1)) + "***"),
    (re.compile(r"(Bearer\s+)[\w\-.~+/]+=*", re.I), r"\1***"),
    (re.compile(r"\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]*"), "***jwt***"),
    (re.compile(r"((?:" + "|".join(SECRET_ASSIGNMENT_KEYS) + r")\s*[=:]\s*)['\"]?[^\s;'\"&,]+", re.I), r"\1***"),
    (re.compile(r"(\"(?:" + "|".join(SECRET_JSON_KEYS) + r")\"\s*:\s*\")[^\"]*", re.I), r"\1***"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
     "-----PRIVATE KEY masked-----"),
]


def _token_prefix(token: str) -> str:
    """The non-secret prefix kept when a token is masked, so the reader still sees what kind it was."""
    for prefix in ("github_pat_", "AKIA", "ASIA", "sk-"):
        if token.startswith(prefix):
            return prefix
    return token[:5] if token.startswith("xox") else token[:4]  # xoxb-, xoxp-, ghp_, gho_, ...


def redact(text: str) -> str:
    """Mask anything in free text that looks like a token, key, password or connection-string secret."""
    for pattern, replacement in _REDACTIONS:
        text = pattern.sub(replacement, text)
    return text


def looks_secret(name: str, value: str) -> bool:
    """True when a setting must be masked: a secret-sounding name, or a value shaped like a secret."""
    value = value or ""
    return bool(_NAME.search(name or "") or _VALUE.search(value) or _VALUE_URL.search(value)
                or _VALUE_TOKEN.search(value))
