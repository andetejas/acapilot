"""Compare one app across two environments (for example DEV and UAT).

Pure: it never calls Azure. The UI reads each app's configuration (one ARM read per app) and hands it to
`snapshot`; `diff` lines the two snapshots up. Secret values are never read, and values that look like
secrets are masked: they are compared by fingerprint only, so the screen can say "differs" without showing them.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from .util import _p

# Environment words that appear in environment and app names. A value that differs only by these words
# (https://api-dev.example.com vs https://api-uat.example.com) is an expected difference.
ENV_WORDS = ("dev", "develop", "development", "int", "sit", "qa", "test", "tst", "uat", "stg", "stage", "staging",
             "preprod", "pprd", "perf", "nprd", "np", "prd", "prod", "production")

SAME, CHANGED, EXPECTED, ONLY_LEFT, ONLY_RIGHT = "same", "changed", "expected", "only-left", "only-right"

AREAS = ("image", "revisions", "resources", "scale", "env", "secrets", "probes", "ingress", "identity")
AREA_TITLES = {"image": "Image", "revisions": "Revisions & traffic", "resources": "CPU & memory",
               "scale": "Scaling", "env": "Environment variables", "secrets": "Secrets & Key Vault",
               "probes": "Health probes", "ingress": "Ingress & networking", "identity": "Identity"}

_SECRET_NAME = re.compile(r"pass(word|wd)?|secret|token|api[-_]?key|access[-_]?key|private|credential|"
                          r"conn(ection)?[-_]?str|sas|signature", re.I)
_SECRET_VALUE = re.compile(r"(AccountKey|SharedAccessKey|Password|Pwd|sig|client_secret)=|-----BEGIN|"
                           r"^eyJ[\w-]{10,}\.|^[A-Za-z0-9+/]{40,}={0,2}$", re.I)
_SPLIT = re.compile(r"[-_.]")


@dataclass
class DiffRow:
    area: str
    item: str
    left: str
    right: str
    status: str

    @property
    def differs(self) -> bool:
        return self.status in (CHANGED, ONLY_LEFT, ONLY_RIGHT)


# ---- pairing ------------------------------------------------------------------------------------------------
def env_word(name: str, words: tuple[str, ...] = ENV_WORDS) -> str:
    """The environment word in an environment or resource name: 'rfc-compass-cae-uat' -> 'uat'."""
    found = [part for part in _SPLIT.split((name or "").lower()) if part in words]
    return found[-1] if found else ""


def base_name(name: str, words: tuple[str, ...] = ENV_WORDS) -> str:
    """App name without environment words: 'orders-api-dev' and 'orders-api-uat' -> 'orders-api'."""
    parts = [p for p in _SPLIT.split((name or "").lower()) if p and p not in words]
    return "-".join(parts) or (name or "").lower()


def counterparts(app, apps: list) -> list:
    """Apps in other environments that are the same app (same name once environment words are removed)."""
    key = base_name(app.name)
    return sorted((a for a in apps if a.id != app.id and a.env != app.env and base_name(a.name) == key),
                  key=lambda a: (a.env, a.name))


# ---- snapshot -----------------------------------------------------------------------------------------------
def _fingerprint(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]


def looks_secret(name: str, value: str) -> bool:
    return bool(_SECRET_NAME.search(name or "") or _SECRET_VALUE.search(value or ""))


def _last(resource_id: str) -> str:
    return (resource_id or "").rstrip("/").rsplit("/", 1)[-1]


def _vault(url: str) -> str:
    """https://kv-x.vault.azure.net/secrets/name/version -> kv-x/name (the version is dropped)."""
    m = re.match(r"https?://([^./]+)\.vault\.[^/]+/secrets/([^/?]+)", url or "", re.I)
    return f"{m.group(1)}/{m.group(2)}" if m else (url or "")


def snapshot(app_json: dict, revisions: list | None = None) -> dict[str, dict[str, str]]:
    """What is worth comparing, as {area: {item: display value}}. Masked values start with '•'."""
    props = (app_json or {}).get("properties") or {}
    conf = props.get("configuration") or {}
    template = props.get("template") or {}
    containers = template.get("containers") or []
    multi = len(containers) > 1
    snap: dict[str, dict[str, str]] = {area: {} for area in AREAS}

    def cname(c: dict, item: str) -> str:
        return f"{c.get('name')}: {item}" if multi else item

    for c in containers:
        snap["image"][cname(c, "image")] = str(c.get("image") or "")
        res = c.get("resources") or {}
        for key in ("cpu", "memory", "ephemeralStorage"):
            if res.get(key) not in (None, ""):
                snap["resources"][cname(c, key)] = str(res[key])
        for env in c.get("env") or []:
            name = str(env.get("name") or "")
            if env.get("secretRef"):
                snap["env"][cname(c, name)] = f"secret: {env['secretRef']}"
            else:
                value = str(env.get("value") or "")
                snap["env"][cname(c, name)] = (f"•••• masked #{_fingerprint(value)}"
                                               if looks_secret(name, value) else value)
        for probe in c.get("probes") or []:
            target = probe.get("httpGet") or probe.get("tcpSocket") or {}
            where = f"{target.get('path', '')}:{target.get('port', '')}" if target else "-"
            timing = ", ".join(f"{k}={probe[k]}" for k in ("initialDelaySeconds", "periodSeconds",
                                                           "timeoutSeconds", "failureThreshold") if k in probe)
            snap["probes"][cname(c, str(probe.get("type") or "probe"))] = where + (f"  ({timing})" if timing else "")
    for c in template.get("initContainers") or []:
        snap["image"][f"init {c.get('name')}: image"] = str(c.get("image") or "")

    scale = template.get("scale") or {}
    snap["scale"]["min replicas"] = str(scale.get("minReplicas", 0) or 0)
    snap["scale"]["max replicas"] = str(scale.get("maxReplicas", "") or "default")
    for rule in scale.get("rules") or []:
        kind = next((k for k in ("http", "tcp", "custom", "azureQueue") if k in rule), "rule")
        body = rule.get(kind) or {}
        meta = body.get("metadata") or {}
        text = kind + (" " + ", ".join(f"{k}={meta[k]}" for k in sorted(meta)) if meta else "")
        if body.get("type"):
            text = f"{body['type']}: {text}"
        snap["scale"][f"rule {rule.get('name')}"] = text

    snap["revisions"]["mode"] = str(conf.get("activeRevisionsMode") or "Single")
    ingress = conf.get("ingress") or {}
    traffic = ingress.get("traffic") or []
    if traffic:
        snap["revisions"]["traffic"] = " · ".join(
            f"{'latest' if t.get('latestRevision') else _suffix(t.get('revisionName', ''))} {t.get('weight', 0)}%"
            for t in traffic)
    active = [r for r in revisions or [] if _p(r, "active")]
    if revisions is not None:
        snap["revisions"]["active revisions"] = str(len(active))

    for secret in conf.get("secrets") or []:
        name = str(secret.get("name") or "")
        if secret.get("keyVaultUrl"):
            via = _last(secret.get("identity", "")) or "system identity"
            snap["secrets"][name] = f"Key Vault {_vault(secret['keyVaultUrl'])} via {via}"
        else:
            snap["secrets"][name] = "stored in the app"

    if ingress:
        snap["ingress"]["exposure"] = "external" if ingress.get("external") else "internal"
        snap["ingress"]["target port"] = str(ingress.get("targetPort", ""))
        snap["ingress"]["transport"] = str(ingress.get("transport") or "auto")
        snap["ingress"]["allow insecure"] = "yes" if ingress.get("allowInsecure") else "no"
        rules = ingress.get("ipSecurityRestrictions") or []
        snap["ingress"]["IP restrictions"] = (", ".join(f"{r.get('action', '')} {r.get('ipAddressRange', '')}"
                                                        for r in rules) or "none")
        for domain in ingress.get("customDomains") or []:
            snap["ingress"][f"domain {domain.get('name')}"] = str(domain.get("bindingType") or "bound")
    else:
        snap["ingress"]["exposure"] = "no ingress"
    snap["ingress"]["workload profile"] = str(props.get("workloadProfileName") or "Consumption")
    dapr = conf.get("dapr") or {}
    if dapr.get("enabled"):
        snap["ingress"]["dapr"] = f"app id {dapr.get('appId', '')}, port {dapr.get('appPort', '')}"

    identity = (app_json or {}).get("identity") or {}
    snap["identity"]["type"] = str(identity.get("type") or "None")
    for rid in identity.get("userAssignedIdentities") or {}:
        snap["identity"][f"user identity {_last(rid)}"] = "assigned"
    for reg in conf.get("registries") or []:
        puller = _last(reg.get("identity", "")) or reg.get("username") or "admin"
        snap["identity"][f"registry {reg.get('server')}"] = f"pull via {puller}"
    return snap


def _suffix(revision: str) -> str:
    return "--" + revision.split("--", 1)[1] if "--" in revision else revision


# ---- diff ---------------------------------------------------------------------------------------------------
def normalize(value: str, word: str) -> str:
    """Replace an environment word used as a name segment, so '-dev.' and '-uat.' compare equal."""
    if not word or value.startswith("•"):
        return value
    return re.sub(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])", "{env}", value, flags=re.I)


def _status(left: str | None, right: str | None, left_word: str, right_word: str) -> str:
    if left is None:
        return ONLY_RIGHT
    if right is None:
        return ONLY_LEFT
    if left == right:
        return SAME
    if normalize(left, left_word) == normalize(right, right_word):
        return EXPECTED
    return CHANGED


def diff(left: dict[str, dict[str, str]], right: dict[str, dict[str, str]],
         left_env: str = "", right_env: str = "") -> list[DiffRow]:
    """Rows for every item in either snapshot, in area order. Image tags are compared as they are."""
    lw, rw = env_word(left_env), env_word(right_env)
    rows: list[DiffRow] = []
    for area in AREAS:
        lvals, rvals = left.get(area, {}), right.get(area, {})
        for item in list(lvals) + [k for k in rvals if k not in lvals]:
            lv, rv = lvals.get(item), rvals.get(item)
            status = _status(lv, rv, lw, rw)
            if area == "image" and status == EXPECTED:
                status = CHANGED  # a different image is never "just the environment name"
            rows.append(DiffRow(area, item, "" if lv is None else lv, "" if rv is None else rv, status))
    return rows


def summary(rows: list[DiffRow]) -> dict[str, int]:
    out = {SAME: 0, CHANGED: 0, EXPECTED: 0, ONLY_LEFT: 0, ONLY_RIGHT: 0}
    for row in rows:
        out[row.status] += 1
    return out


def report_text(left_app, right_app, rows: list[DiffRow]) -> str:
    """Plain-text comparison for a ticket or chat. Only differences; secret values are never included."""
    counts = summary(rows)
    lines = [f"acapilot compare: {left_app.name} ({left_app.env})  vs  {right_app.name} ({right_app.env})",
             f"{counts[CHANGED]} different, {counts[ONLY_LEFT] + counts[ONLY_RIGHT]} only on one side, "
             f"{counts[EXPECTED]} differ only by environment name, {counts[SAME]} the same", ""]
    area = ""
    for row in rows:
        if not row.differs:
            continue
        if row.area != area:
            area = row.area
            lines.append(f"[{AREA_TITLES[area]}]")
        lines.append(f"  {row.item}")
        lines.append(f"    {left_app.env}: {row.left or '(missing)'}")
        lines.append(f"    {right_app.env}: {row.right or '(missing)'}")
    if not any(r.differs for r in rows):
        lines.append("No differences apart from environment names.")
    return "\n".join(lines).rstrip() + "\n"
