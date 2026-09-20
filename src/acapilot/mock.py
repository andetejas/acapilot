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
        self.rows, self.revs = [], {}
        scenarios = ["up", "up", "idle", "revfail", "up", "unhealthy", "failed", "up"]
        i = 0
        for env in ("rfc-compass-cae-dev", "rfc-compass-cae-qa", "rfc-compass-cae-uat"):
            for name in ("customer-portal", "ms-billing-service", "ms-card-service",
                         "ms-iam-service", "ms-pricing-service", "ms-saxo-adapter"):
                s = scenarios[i % len(scenarios)]
                i += 1
                rg = env.replace("-cae-", "-rg-")
                app_id = f"/subscriptions/0000-mock/resourceGroups/{rg}/providers/Microsoft.App/containerApps/{name}"
                latest, ready = f"{name}--v{i + 1}", f"{name}--v{i}" if s == "revfail" else f"{name}--v{i + 1}"
                self.rows.append({"id": app_id, "name": name, "env": env, "resourceGroup": rg,
                                  "subscriptionId": "0000-mock", "location": "germanywestcentral",
                                  "prov": "Failed" if s == "failed" else "Succeeded", "running": "Running",
                                  "latest": latest, "ready": ready, "fqdn": f"{name}.mock.azurecontainerapps.io",
                                  "eventStream": "mock", "image": self._image(name, i), "containerCount": 1})
                reps = {"up": 2, "idle": 0, "revfail": 1, "unhealthy": 1, "failed": 0}[s]
                self.revs[app_id] = [{"name": ready, "properties": {
                    "template": self._template(name, i),
                    "active": True, "replicas": reps, "trafficWeight": 100, "createdTime": "2026-09-10T08:00:00Z",
                    "healthState": "Unhealthy" if s == "unhealthy" else "Healthy",
                    "runningState": "Failed" if s == "failed" else "Running"}}]
                if s == "revfail":
                    self.revs[app_id].append({"name": latest, "properties": {
                        "template": self._template(name, i + 1),
                        "active": False, "replicas": 0, "trafficWeight": 0, "createdTime": "2026-09-15T08:00:00Z",
                        "healthState": "Unhealthy", "runningState": "Failed"}})

    @staticmethod
    def _image(name, i):
        return f"acrrfccompass.azurecr.io/compass/{name}:1.0.1090{i:02d}"

    def _template(self, name, i):
        return {
            "containers": [{
                "name": name, "image": self._image(name, i),
                "resources": {"cpu": 0.5, "memory": "1Gi"},
                "env": [
                    {"name": "SPRING_PROFILES_ACTIVE", "value": "dev"},
                    {"name": "SERVER_PORT", "value": "8080"},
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
            "scale": {"minReplicas": 1, "maxReplicas": 5, "rules": [
                {"name": "http-scaler", "http": {"metadata": {"concurrentRequests": "50"}}}]},
            "volumes": [{"name": "config", "storageType": "Secret"}],
        }

    def app(self, app_id):
        time.sleep(0.1)
        row = next(r for r in self.rows if r["id"] == app_id)
        rev = self.revs[app_id][0]
        return {"id": app_id, "name": row["name"], "location": row["location"],
                "identity": {"type": "UserAssigned", "userAssignedIdentities": {
                    "/subscriptions/0000-mock/resourceGroups/rg/providers"
                    "/Microsoft.ManagedIdentity/userAssignedIdentities/id-compass": {}}},
                "systemData": {"createdBy": "pipeline@example.com", "createdAt": "2026-01-10T10:00:00Z",
                               "lastModifiedBy": "azure-devops-sp", "lastModifiedAt": "2026-09-15T08:00:00Z"},
                "properties": {
                    "provisioningState": row["prov"], "runningStatus": "Running",
                    "workloadProfileName": "Consumption", "latestRevisionName": row["latest"],
                    "latestReadyRevisionName": row["ready"], "outboundIpAddresses": ["20.1.2.3", "20.1.2.4"],
                    "configuration": {
                        "activeRevisionsMode": "Single",
                        "ingress": {"external": row["name"] == "customer-portal", "fqdn": row["fqdn"],
                                    "targetPort": 8080, "transport": "Auto", "allowInsecure": False,
                                    "traffic": [{"latestRevision": True, "weight": 100}],
                                    "ipSecurityRestrictions": [{"name": "office", "ipAddressRange": "10.0.0.0/8",
                                                                "action": "Allow"}]},
                        "secrets": [{"name": "db-password"},
                                    {"name": "servicebus-connection",
                                     "keyVaultUrl": "https://kv-compass-dev.vault.azure.net/secrets/sb-conn",
                                     "identity": "id-compass"}],
                        "registries": [{"server": "acrrfccompass.azurecr.io", "identity": "id-compass"}],
                        "dapr": {"enabled": False},
                    },
                    "template": _p(rev, "template"),
                }}

    def list_secrets(self, app_id):
        time.sleep(0.1)
        return {"db-password": "mock-P@ssw0rd!", "servicebus-connection": "Endpoint=sb://mock.servicebus.windows.net/"}

    def identity(self):
        return "you@example.com (mock)"

    def subscriptions(self, max_age=60.0):
        return [
            {"subscriptionId": "0000-mock", "displayName": "RFC-COMMON-NPRD-02 (mock)"},
            {"subscriptionId": "0001-mock", "displayName": "RFC-COMMON-PRD-01 (mock)"},
        ]

    def resource_groups(self, subscription_id):
        return sorted({row["resourceGroup"] for row in self.rows if row["subscriptionId"] == subscription_id})

    def graph(self, query, subs):
        time.sleep(0.2)
        return self.rows

    def revisions(self, app_id):
        time.sleep(0.05)
        return self.revs[app_id]

    def replicas(self, app_id, revision):
        rev = next(r for r in self.revs[app_id] if r["name"] == revision)
        name = app_id.rsplit("/", 1)[1]
        return [{"name": f"{revision}-7f9c{k}", "properties": {
            "runningState": "Running", "createdTime": "2026-09-16T06:00:00Z",
            "containers": [{"name": name, "ready": True, "restartCount": k, "runningState": "Running"}]}}
            for k in range(_p(rev, "replicas") or 0)]

    def restart_revision(self, app_id, revision):
        time.sleep(0.2)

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
                yield json.dumps({"TimeStamp": stamp, "Log": msg})
                closed.wait(0.15)
        return lines(), closed.set, "mock"
