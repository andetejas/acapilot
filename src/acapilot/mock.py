"""Fake Azure data so the UI can be developed, demoed and tested offline."""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone

from .util import _p


class MockAzure:
    """Fake data so the UI can be tried without Azure (--mock)."""

    def __init__(self) -> None:
        self.rows, self.revs, self.scenario = [], {}, {}
        self.restart_generation = {}
        scenarios = ["up", "up", "idle", "revfail", "up", "unhealthy", "failed", "up"]
        i = 0
        for env in ("demo-aca-dev", "demo-aca-qa", "demo-aca-uat"):
            for name in ("demo-web", "billing-api", "card-api",
                         "identity-api", "pricing-api", "shipping-adapter"):
                s = scenarios[i % len(scenarios)]
                i += 1
                rg = env.replace("-aca-", "-rg-")
                app_id = f"/subscriptions/0000-mock/resourceGroups/{rg}/providers/Microsoft.App/containerApps/{name}"
                latest, ready = f"{name}--v{i + 1}", f"{name}--v{i}" if s == "revfail" else f"{name}--v{i + 1}"
                self.rows.append({"id": app_id, "name": name, "env": env, "resourceGroup": rg,
                                  "subscriptionId": "0000-mock",
                                  "location": "westeurope" if env.endswith("uat") else "germanywestcentral",
                                  "prov": "Failed" if s == "failed" else "Succeeded", "running": "Running",
                                  "latest": latest, "ready": ready, "fqdn": f"{name}.mock.example.invalid",
                                  "eventStream": "mock", "image": self._image(name, i), "containerCount": 1,
                                  "deployedBy": "ci-bot@example.invalid" if i % 2 else "GitHub Actions",
                                  "envType": {"dev": "Workload profiles", "qa": "Consumption only",
                                              "uat": "Express"}[env.rsplit("-", 1)[1]]})
                reps = {"up": 2, "idle": 0, "revfail": 1, "unhealthy": 1, "failed": 0}[s]
                self.revs[app_id] = [{"name": ready, "properties": {
                    "template": self._template(name, i, env),
                    "active": True, "replicas": reps, "trafficWeight": 100, "createdTime": "2026-09-10T08:00:00Z",
                    "healthState": "Unhealthy" if s == "unhealthy" else "Healthy",
                    "runningState": "Failed" if s == "failed" else "Running"}}]
                if s == "revfail":
                    self.revs[app_id].append({"name": latest, "properties": {
                        "template": self._template(name, i + 1, env),
                        "active": False, "replicas": 0, "trafficWeight": 0, "createdTime": "2026-09-15T08:00:00Z",
                        "healthState": "Unhealthy", "runningState": "Failed",
                        "runningStateDetails": "Deployment Progress Deadline Exceeded. 0/1 replicas ready. "
                                               "The TargetPort 8080 does not match the listening port 3000."}})
                self.scenario[app_id] = s

    @staticmethod
    def _image(name, i):
        return f"registry.example.invalid/demo/{name}:1.0.1090{i:02d}"

    def _template(self, name, i, env="demo-aca-dev"):
        short = env.rsplit("-", 1)[1]
        # A few realistic differences between environments, for the compare screen.
        memory = "2Gi" if (short == "uat" and name == "billing-api") else "1Gi"
        min_replicas = 0 if (short == "qa" and name == "pricing-api") else 1
        extra = [{"name": "FEATURE_NEW_PRICING", "value": "true"}] if short == "dev" else []
        return {
            "containers": [{
                "name": name, "image": self._image(name, i),
                "resources": {"cpu": 1.0 if memory == "2Gi" else 0.5, "memory": memory},
                "env": [
                    {"name": "SPRING_PROFILES_ACTIVE", "value": short},
                    {"name": "SERVER_PORT", "value": "8080"},
                    {"name": "PRICING_URL", "value": f"https://pricing-{short}.example.invalid"},
                    {"name": "HTTP_TIMEOUT_MS", "value": "5000" if short == "uat" else "30000"},
                    *extra,
                    {"name": "DB_PASSWORD", "secretRef": "db-password"},
                    {"name": "SERVICEBUS_CONNECTION", "secretRef": "servicebus-connection"},
                ],
                "probes": [
                    {"type": "Liveness", "httpGet": {"path": "/actuator/health/liveness", "port": 8080},
                     "periodSeconds": 10},
                    {"type": "Readiness", "httpGet": {"path": "/actuator/health/readiness", "port": 8080}},
                ],
                "volumeMounts": [{"volumeName": "config", "mountPath": "/app/config"}],
            }],
            "initContainers": [],
            "scale": {"minReplicas": min_replicas, "maxReplicas": 5, "rules": [
                {"name": "http-scaler", "http": {"metadata": {"concurrentRequests": "50"}}}]},
            "volumes": [{"name": "config", "storageType": "Secret"}],
        }

    def app(self, app_id):
        time.sleep(0.1)
        row = next(r for r in self.rows if r["id"] == app_id)
        rev = self.revs[app_id][0]
        return {"id": app_id, "name": row["name"], "location": row["location"],
                "identity": {"type": "UserAssigned", "userAssignedIdentities": {
                    "/subscriptions/0000-mock/resourceGroups/rg-demo/providers"
                    "/Microsoft.ManagedIdentity/userAssignedIdentities/id-demo": {}}},
                "systemData": {"createdBy": "automation@example.invalid", "createdAt": "2026-01-10T10:00:00Z",
                               "lastModifiedBy": "azure-devops-sp", "lastModifiedAt": "2026-09-15T08:00:00Z"},
                "properties": {
                    "provisioningState": row["prov"], "runningStatus": "Running",
                    "workloadProfileName": "Consumption", "latestRevisionName": row["latest"],
                    "latestReadyRevisionName": row["ready"], "outboundIpAddresses": ["203.0.113.10", "203.0.113.11"],
                    "configuration": {
                        "activeRevisionsMode": "Single",
                        "ingress": {"external": row["name"] == "demo-web", "fqdn": row["fqdn"],
                                    "targetPort": 8080, "transport": "Auto", "allowInsecure": False,
                                    "traffic": [{"latestRevision": True, "weight": 100}],
                                    "ipSecurityRestrictions": [{"name": "office", "ipAddressRange": "192.0.2.0/24",
                                                                "action": "Allow"}]},
                        "secrets": [{"name": "db-password"},
                                    {"name": "servicebus-connection",
                                     "keyVaultUrl": f"https://vault-demo-{row['env'].rsplit('-', 1)[1]}"
                                                    ".vault.azure.net/secrets/sb-conn",
                                     "identity": "id-demo"}],
                        "registries": [{"server": "registry.example.invalid", "identity": "id-demo"}],
                        "dapr": {"enabled": False},
                    },
                    "template": _p(rev, "template"),
                }}

    def list_secrets(self, app_id):
        time.sleep(0.1)
        return {"db-password": "example-not-a-secret",
                "servicebus-connection": "Endpoint=sb://example.invalid/"}

    calls = 0        # same attributes as AzureClient (see backend.AzureBackend)
    throttled = 0

    def identity(self):
        return "you@example.com (mock)"

    def identity_key(self):
        return "mock-tenant:mock-user"

    def reset_auth(self):
        """Nothing to forget: mock mode has no sign-in."""

    def throttled_recently(self, window=120.0):
        return False

    def probe_https(self, url):
        """Mock mode makes no network calls, so every host is reachable."""

    def subscriptions(self, max_age=60.0):
        return [
            {"subscriptionId": "0000-mock", "displayName": "DEMO-NONPROD (mock)"},
            {"subscriptionId": "0001-mock", "displayName": "DEMO-PROD (mock)"},
        ]

    def resource_groups(self, subscription_id):
        return sorted({row["resourceGroup"] for row in self.rows if row["subscriptionId"] == subscription_id})

    def graph(self, query, subscription_ids):
        time.sleep(0.2)
        return self.rows

    def revisions(self, app_id):
        time.sleep(0.05)
        return self.revs[app_id]

    def replicas(self, app_id, revision):
        rev = next(r for r in self.revs[app_id] if r["name"] == revision)
        name = app_id.rsplit("/", 1)[1]
        unhealthy = self.scenario.get(app_id) == "unhealthy"
        generation = self.restart_generation.get((app_id, revision), 0)
        suffix = "7f9c" if generation == 0 else f"r{generation:02d}"
        return [{"name": f"{revision}-{suffix}{k}", "properties": {
            "runningState": "Running", "createdTime": "2026-09-16T06:00:00Z",
            "containers": [{"name": name, "ready": not unhealthy, "restartCount": 4 if unhealthy else k,
                            "runningState": "Running",
                            "runningStateDetails": "Container terminated with exit code '137' (OOMKilled)"
                            if unhealthy else ""}]}}
            for k in range(_p(rev, "replicas") or 0)]

    def recent_logs(self, app, kind="system", revision="", replica="", container="", tail=100, max_lines=400):
        time.sleep(0.05)
        scenario = self.scenario.get(app.id, "up")
        stamp = "2026-09-21T08:00:00Z"

        def event(kind_, reason, msg):
            return json.dumps({"TimeStamp": stamp, "Type": kind_, "ContainerAppName": app.name,
                               "RevisionName": revision or app.latest, "ReplicaName": f"{app.latest}-7f9c0",
                               "Reason": reason, "Msg": msg})
        if kind == "system":
            events = [event("Normal", "RevisionReady", "Revision ready")]
            if scenario == "unhealthy":
                events += [event("Warning", "ContainerTerminated",
                                 "Container 'app' was terminated with exit code '137' because of OOMKilled"),
                           event("Warning", "ProbeFailed", "Probe of StartUp failed with status code: 503")]
            elif scenario == "failed":
                events += [event("Warning", "ImagePullFailure",
                                 f"Failed to pull image '{app.image}': manifest unknown")]
            elif scenario == "revfail":
                events += [event("Warning", "ProbeFailed", "Probe of Readiness failed: dial tcp 10.0.0.5:8080: "
                                                          "connect: connection refused")]
            return events
        if scenario == "revfail":
            return [json.dumps({"TimeStamp": stamp, "Log": msg}) for msg in (
                "INFO  Tomcat started on port 3000 (http)",
                "ERROR Readiness check from 10.0.0.5 never arrived on port 3000")]
        if scenario in ("unhealthy", "failed"):
            return [json.dumps({"TimeStamp": stamp, "Log": msg}) for msg in (
                "INFO  Starting application",
                "ERROR Failed to connect to database: timeout after 30s",
                "java.lang.OutOfMemoryError: Java heap space")]
        return [json.dumps({"TimeStamp": stamp, "Log": "INFO  all good"})]

    def log_tails(self, app, targets, tail=300, max_lines=400, workers=4):
        """Tails per container: repeated timeouts on unhealthy apps, so grouping and windows can be tried."""
        time.sleep(0.05)
        scenario = self.scenario.get(app.id, "up")
        out = {}
        for rev, rep, cname, _endpoint in targets:
            lines = []
            for k in range(60):
                stamp = f"2026-09-21T07:{k // 6 + 50:02d}:{(k % 6) * 10:02d}Z"
                if scenario in ("unhealthy", "failed") and k % 3 == 0:
                    msg = f"ERROR Timeout after 30000ms calling pricing-api at 10.0.4.{k % 7}:8080 (request {k})"
                elif scenario in ("unhealthy", "failed") and k % 10 == 1:
                    msg = "java.lang.OutOfMemoryError: Java heap space"
                elif scenario == "revfail" and k % 5 == 0:
                    msg = "ERROR Readiness check never arrived on port 3000"
                else:
                    msg = f"INFO  handled request {k} in {k % 40 + 5}ms"
                lines.append(json.dumps({"TimeStamp": stamp, "Log": msg}))
            out[(rev, rep, cname)] = lines[-tail:]
        return out, {}

    def restart_revision(self, app_id, revision):
        time.sleep(0.2)
        key = (app_id, revision)
        self.restart_generation[key] = self.restart_generation.get(key, 0) + 1

    def system_stream(self, app, tail=50, on_status=None):
        closed = threading.Event()
        scenario = self.scenario.get(app.id, "up")
        events = [("Normal", "ReplicaScheduled", f"Replica '{app.latest}-7f9c0' has been scheduled"),
                  ("Normal", "PullingImage", f"Pulling image '{app.image}'"),
                  ("Normal", "ContainerStarted", f"Started container '{app.name}'")]
        if scenario == "unhealthy":
            events += [("Warning", "ProbeFailed", "Probe of StartUp failed with status code: 503"),
                       ("Warning", "ContainerTerminated",
                        "Container 'app' was terminated with exit code '137' (OOMKilled)")]
        events.append(("Normal", "RevisionReady", "Revision ready"))

        def lines():
            n = 0
            while not closed.is_set():
                kind, reason, msg = events[n % len(events)]
                n += 1
                yield json.dumps({"TimeStamp": f"{datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%S}Z", "Type": kind,
                                  "ContainerAppName": app.name, "RevisionName": app.latest,
                                  "ReplicaName": f"{app.latest}-7f9c0", "Reason": reason, "Msg": msg})
                closed.wait(0.6)
        return lines(), closed.set, "mock (system)"

    def log_stream(self, app, revision, replica, container, tail=200, on_status=None):
        closed = threading.Event()

        samples = [
            "INFO  c.e.billing.InvoiceController : GET /invoices/42 200 in 18ms",
            "INFO  c.e.billing.BatchJob : batch finished with 0 errors",
            '{"level":"warn","msg":"slow response from pricing service","durationMs":2140}',
            "ERROR 1 --- [nio-8080-exec-3] o.a.c.c.C.[dispatcherServlet] : Servlet.service() threw exception",
            "java.lang.NullPointerException: Cannot invoke \"Invoice.getTotal()\" because \"invoice\" is null",
            "\tat com.example.billing.InvoiceService.calculate(InvoiceService.java:88)",
            "\tat com.example.billing.InvoiceController.create(InvoiceController.java:42)",
            "INFO  c.e.billing.InvoiceController : POST /invoices 201 in 35ms",
            "fail: Microsoft.AspNetCore.Server.Kestrel[13] Connection id \"0HN4\" unhandled exception",
            '{"level":50,"time":1789558704751,"msg":"database connection refused"}',
            "WARN  o.h.engine.jdbc.spi.SqlExceptionHelper : SQL Warning Code: 0",
        ]

        def lines():
            n = 0
            while not closed.is_set():
                msg = samples[n % len(samples)]
                n += 1
                stamp = f"{datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%S}Z"
                stream = "stderr" if msg.startswith(("ERROR", "java.", "\tat ", "fail:")) else "stdout"
                yield json.dumps({"TimeStamp": stamp, "Log": msg, "Stream": stream})
                closed.wait(0.15)
        return lines(), closed.set, "mock"
