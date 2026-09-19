"""Azure API constants, status vocabulary and the Resource Graph query."""
from __future__ import annotations

from .branding import C_ALERT, C_KEY, C_LABEL, C_OK, C_SCOPE  # noqa: F401  (re-exported for convenience)

ARM = "https://management.azure.com"


API = "2024-03-01"


PENDING = "…"


SEVERITY = {"FAILED": 0, "UNKNOWN": 1, "STOPPED": 2, "REV-FAIL": 3, "UNHEALTHY": 4,
            "DEPLOYING": 5, "IDLE": 6, "UP": 7, PENDING: 8}


STYLE = {"UP": "bold #7ee787", "IDLE": "#4fb4ff", "DEPLOYING": "bold #f0a45d",
         "REV-FAIL": "bold #f0a45d", "UNHEALTHY": "bold #ffd866", "STOPPED": "#ff9e64",
         "FAILED": "bold #ff6b6b", "UNKNOWN": "#c586c0", PENDING: "dim"}


OK_STATES = {"UP", "IDLE", PENDING}


APPS_QUERY = """
resources
| where type =~ 'microsoft.app/containerapps'
| extend envId = coalesce(tostring(properties.managedEnvironmentId), tostring(properties.environmentId))
| project id, name, subscriptionId, resourceGroup, location,
    env = tostring(split(envId, '/')[8]),
    prov = tostring(properties.provisioningState),
    running = tostring(properties.runningStatus),
    latest = tostring(properties.latestRevisionName),
    ready = tostring(properties.latestReadyRevisionName),
    fqdn = tostring(properties.configuration.ingress.fqdn),
    eventStream = tostring(properties.eventStreamEndpoint),
    image = tostring(properties.template.containers[0].image),
    containerCount = array_length(properties.template.containers)
"""
