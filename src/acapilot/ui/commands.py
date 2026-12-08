"""Parser and completion for the ':' command line (pure, no widgets)."""
from __future__ import annotations

from dataclasses import dataclass

# verb -> aliases. Verbs that take an app name are listed in APP_VERBS.
ALIASES = {
    "quit": ("q", "exit"),
    "help": ("?", "h"),
    "all": ("apps", "*"),
    "problems": ("bad", "issues"),
    "up": ("ok",),
    "sub": ("subscription",),
    "env": ("environment",),
    "logs": ("log", "l"),
    "why": ("w", "diagnose"),
    "metrics": ("metric", "m"),
    "describe": ("desc", "d"),
    "compare": ("cmp", "c"),
    "diff": ("changed", "what"),
    "start": (),
    "stop": (),
    "unpinned": ("latest",),
    "audit": (),
    "theme": ("colors", "colours"),
}
APP_VERBS = ("logs", "why", "metrics", "describe", "compare", "diff", "start", "stop")
POWER_VERBS = ("start", "stop")   # parse() keeps which one was typed: ':start x' never stops x
VERBS = tuple(ALIASES)
_LOOKUP = {alias: verb for verb, aliases in ALIASES.items() for alias in (verb, *aliases)}


@dataclass(frozen=True)
class Command:
    verb: str  # canonical verb, or "" when the text is not a known verb
    args: str  # the rest, stripped, original case
    raw: str


def parse(raw: str) -> Command:
    """':logs billing' -> Command('logs', 'billing'). Unknown first words give verb '' and the text as args
    (the caller treats that as an environment name, as before)."""
    text = (raw or "").lstrip(":").strip()
    head, _, rest = text.partition(" ")
    verb = _LOOKUP.get(head.lower(), "")
    if verb:
        return Command(verb, rest.strip(), raw)
    return Command("", text, raw)


def match_apps(query: str, names: list[str], limit: int = 3) -> tuple[list[str], bool]:
    """Names containing `query` (case-insensitive). Exact match wins. Returns (top matches, ambiguous)."""
    q = (query or "").strip().lower()
    if not q:
        return [], False
    exact = [name for name in names if name.lower() == q]
    if exact:
        return exact[:1], False
    found = sorted((n for n in names if q in n.lower()), key=lambda n: (not n.lower().startswith(q), len(n), n))
    return found[:limit], len(found) > 1


def complete(prefix: str, names: list[str]) -> str:
    """Best completion of the whole command line, or '' when there is none.

    A first word completes to a verb; the argument of an app verb completes to an app name."""
    text = (prefix or "").lstrip(":")
    head, space, rest = text.partition(" ")
    if not space:
        if not head:
            return ""
        verb = next((v for v in VERBS if v.startswith(head.lower()) and v != head.lower()), "")
        return verb
    verb = _LOOKUP.get(head.lower(), "")
    if verb in APP_VERBS and rest:
        found, _ = match_apps(rest, names, 1)
        starts = [n for n in names if n.lower().startswith(rest.lower()) and n.lower() != rest.lower()]
        if starts:
            return f"{head} {sorted(starts, key=len)[0]}"
        if found and found[0].lower() != rest.lower():
            return f"{head} {found[0]}"
    return ""
