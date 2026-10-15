"""The app model and the status decision logic."""
from __future__ import annotations

from dataclasses import dataclass, field

from .constants import PENDING
from .util import _p


@dataclass
class AppInfo:
    id: str
    name: str
    env: str
    rg: str
    sub: str
    location: str
    prov: str
    running: str
    latest: str
    ready: str
    fqdn: str
    event_stream: str
    image: str = ""
    env_type: str = ""      # Express, Workload profiles or Consumption only ("" when unknown)
    container_count: int = 0
    status: str = PENDING
    replicas: int | None = None
    revisions: list = field(default_factory=list)
    error: str = ""
    checked_at: float = 0.0   # time.monotonic() of the last successful revisions read
    stale: bool = False       # the last read failed (for example throttled), so the status shown is older
    cached_deployed: str = "" # deployment timestamp from the inventory cache; revisions are never cached
    deployed_by: str = ""     # optional attribution supplied by a deployedBy resource tag
    deployed_by_source: str = ""  # "" for the tag (or cache), "activity log" when read from Azure's activity log
    restart_state: str = ""
    restart_revision: str = ""
    restart_message: str = ""
    restart_started_at: float = 0.0
    restart_deadline: float = 0.0
    restart_before: list[str] = field(default_factory=list)
    restart_before_restarts: int = 0

    @property
    def fingerprint(self) -> tuple[str, str, str, str]:
        """What Resource Graph tells us about the app; when it changes, the revisions must be read again."""
        return (self.prov, self.running, self.latest, self.ready)

    @classmethod
    def from_graph(cls, r: dict) -> AppInfo:
        g = lambda k: r.get(k) or ""  # noqa: E731
        return cls(id=g("id"), name=g("name"), env=g("env") or "-", rg=g("resourceGroup"),
                   sub=g("subscriptionId"), location=g("location"), prov=g("prov"),
                   running=g("running"), latest=g("latest"), ready=g("ready"),
                   fqdn=g("fqdn"), event_stream=g("eventStream"), image=g("image"), env_type=g("envType"),
                   container_count=int(r.get("containerCount") or 0), deployed_by=g("deployedBy"))

    @property
    def active(self) -> list:
        return [r for r in self.revisions if _p(r, "active")]

    @property
    def deployed(self) -> str:
        """Creation time of the newest active revision, i.e. when the running version was deployed."""
        times = [str(_p(r, "createdTime")) for r in self.active if _p(r, "createdTime")]
        return max(times) if times else self.cached_deployed

    def primary_revision(self) -> str:
        act = sorted(self.active, key=lambda r: _p(r, "replicas") or 0, reverse=True)
        return act[0]["name"] if act else (self.ready or self.latest)

    def apply_revisions(self, revisions: list) -> None:
        self.revisions, self.error = revisions, ""
        act = self.active
        self.replicas = sum(int(_p(r, "replicas") or 0) for r in act)
        running = " ".join(str(_p(r, "runningState") or "") for r in act).lower()
        health = [str(_p(r, "healthState") or "") for r in act]
        prov = self.prov.lower()
        if prov == "failed" or "failed" in running or "degraded" in running:
            self.status = "FAILED"
        elif self.running.lower() == "stopped" or not act:
            self.status = "STOPPED"
        elif any(x in prov for x in ("inprogress", "updating", "deploying")) or \
                any(x in running for x in ("activating", "processing", "provisioning")):
            self.status = "DEPLOYING"
        elif self.latest and self.ready and self.latest != self.ready:
            self.status = "REV-FAIL"
        elif "Unhealthy" in health:
            self.status = "UNHEALTHY"
        elif self.replicas == 0:
            self.status = "IDLE"
        else:
            self.status = "UP"
