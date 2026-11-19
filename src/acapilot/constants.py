"""Azure API constants, status vocabulary and the Resource Graph query."""
from __future__ import annotations

from .branding import C_ALERT, C_KEY, C_LABEL, C_OK, C_SCOPE  # noqa: F401  (re-exported for convenience)

ARM = "https://management.azure.com"


API = "2024-03-01"


PENDING = "…"


SEVERITY = {"FAILED": 0, "UNKNOWN": 1, "STOPPED": 2, "REV-FAIL": 3, "UNHEALTHY": 4,
            "DEPLOYING": 5, "IDLE": 6, "UP": 7, PENDING: 8}


def status_styles() -> dict[str, str]:
    """Status colours from branding, so [theme] can change them (defaults unchanged)."""
    from . import branding as b
    loud = "reverse " if b.ACTIVE_PRESET == "mono" else ""   # without colour, problems are shown reversed
    return {"UP": f"bold {b.C_OK}", "IDLE": b.C_KEY, "DEPLOYING": f"bold {b.C_DEPLOYING}",
            "REV-FAIL": f"{loud}bold {b.C_LABEL}", "UNHEALTHY": f"{loud}bold {b.C_WARN}", "STOPPED": b.C_STOPPED,
            "FAILED": f"{loud}bold {b.C_ALERT}", "UNKNOWN": b.C_MUTED, PENDING: "dim"}


STYLE = status_styles()


def rebuild_styles() -> None:
    """Called by branding.apply_theme: update in place, so modules that imported STYLE see the new colours."""
    STYLE.clear()
    STYLE.update(status_styles())


# A shape per status, so statuses read at a glance and without relying on colour.
SYMBOL = {"UP": "●", "IDLE": "○", "DEPLOYING": "◌", "REV-FAIL": "▲", "UNHEALTHY": "◆", "STOPPED": "■",
          "FAILED": "✖", "UNKNOWN": "?", PENDING: "…"}


def status_label(status: str) -> str:
    return f"{SYMBOL.get(status, '·')} {status}" if status != PENDING else PENDING


OK_STATES = {"UP", "IDLE", PENDING}


# The app list, with each app's environment type (Express, Workload profiles, Consumption only) joined from its
# managed environment. APPS_QUERY_BASIC is the same list without the join, used if Azure rejects the join.
_APP_COLUMNS = """
    env = tostring(split(envId, '/')[8]),
    prov = tostring(properties.provisioningState),
    running = tostring(properties.runningStatus),
    latest = tostring(properties.latestRevisionName),
    ready = tostring(properties.latestReadyRevisionName),
    fqdn = tostring(properties.configuration.ingress.fqdn),
    eventStream = tostring(properties.eventStreamEndpoint),
    image = tostring(properties.template.containers[0].image),
    containerCount = array_length(properties.template.containers),
    deployedBy = tostring(tags.deployedBy)
"""

APPS_QUERY = """
resources
| where type =~ 'microsoft.app/containerapps'
| extend envId = coalesce(tostring(properties.managedEnvironmentId), tostring(properties.environmentId))
| extend envKey = tolower(envId)
| join kind=leftouter (
    resources
    | where type =~ 'microsoft.app/managedenvironments'
    | project envKey = tolower(id), envKind = tolower(tostring(kind)),
        envProfiles = array_length(properties.workloadProfiles), envFound = 1
  ) on envKey
| project id, name, subscriptionId, resourceGroup, location,
    envType = case(envKind contains 'express', 'Express',
                   envProfiles > 0, 'Workload profiles',
                   envFound == 1, 'Consumption only', ''),""" + _APP_COLUMNS

APPS_QUERY_BASIC = """
resources
| where type =~ 'microsoft.app/containerapps'
| extend envId = coalesce(tostring(properties.managedEnvironmentId), tostring(properties.environmentId))
| project id, name, subscriptionId, resourceGroup, location,""" + _APP_COLUMNS
