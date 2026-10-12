"""The status engine: what each combination of Azure state means."""
import pytest

from acapilot.constants import PENDING
from acapilot.models import AppInfo


def app(**kw) -> AppInfo:
    base = dict(id="/id", name="app", env="dev", rg="rg", sub="sub", location="gwc",
                prov="Succeeded", running="Running", latest="r2", ready="r2", fqdn="", event_stream="")
    base.update(kw)
    return AppInfo(**base)


def rev(active=True, replicas=1, health="Healthy", running="Running", name="r2"):
    return {"name": name, "properties": {"active": active, "replicas": replicas,
                                         "healthState": health, "runningState": running}}


def test_starts_pending():
    assert app().status == PENDING


@pytest.mark.parametrize("revs, kw, expected", [
    ([rev()], {}, "UP"),
    ([rev(replicas=0)], {}, "IDLE"),
    ([rev(replicas=2), rev(replicas=1, name="r1")], {}, "UP"),
    ([rev()], {"latest": "r3", "ready": "r2"}, "REV-FAIL"),
    ([rev(health="Unhealthy")], {}, "UNHEALTHY"),
    ([rev(running="Failed")], {}, "FAILED"),
    ([rev(running="Degraded")], {}, "FAILED"),
    ([rev()], {"prov": "Failed"}, "FAILED"),
    ([], {}, "STOPPED"),
    ([rev()], {"running": "Stopped"}, "STOPPED"),
    ([rev(running="Activating")], {}, "DEPLOYING"),
    ([rev()], {"prov": "InProgress"}, "DEPLOYING"),
    ([rev(active=False)], {}, "STOPPED"),
])
def test_status_matrix(revs, kw, expected):
    a = app(**kw)
    a.apply_revisions(revs)
    assert a.status == expected


def test_replica_count_sums_active_revisions_only():
    a = app()
    a.apply_revisions([rev(replicas=2), rev(replicas=5, active=False, name="old")])
    assert a.replicas == 2


def test_failed_wins_over_rev_fail():
    a = app(latest="r3", ready="r2", prov="Failed")
    a.apply_revisions([rev()])
    assert a.status == "FAILED"


def test_primary_revision_prefers_most_replicas():
    a = app()
    a.apply_revisions([rev(replicas=1, name="r1"), rev(replicas=4, name="r2")])
    assert a.primary_revision() == "r2"


def test_from_graph_reads_image_and_env():
    a = AppInfo.from_graph({"id": "/id", "name": "svc", "env": "dev", "resourceGroup": "rg",
                            "subscriptionId": "sub", "image": "acr.io/team/svc:1.2.3",
                            "containerCount": 2})
    assert (a.image, a.container_count, a.env) == ("acr.io/team/svc:1.2.3", 2, "dev")
    tagged = AppInfo.from_graph({"deployedBy": "alex.lee@example.com"})
    assert tagged.deployed_by == "alex.lee@example.com"


def test_restart_is_confirmed_by_new_ready_replicas_and_times_out(monkeypatch):
    from acapilot.ui.restart import expire_restart, observe_restart, prepare_restart

    target = app()
    prepare_restart(target, "r2", ["r2-old"])
    assert not observe_restart(target, [({"name": "r2"}, [{
        "name": "r2-new",
        "properties": {"runningState": "Running", "createdTime": "2026-09-22T05:44:00Z",
                       "containers": [{"ready": False, "restartCount": 0}]},
    }], "")])
    assert target.restart_state == "restarting" and "0/1 ready" in target.restart_message
    assert observe_restart(target, [({"name": "r2"}, [{
        "name": "r2-new",
        "properties": {"runningState": "Running", "createdTime": "2026-09-22T05:44:00Z",
                       "containers": [{"ready": True, "restartCount": 0}]},
    }], "")])
    assert (target.restart_state == "restarted" and "replica new ready" in target.restart_message
            and "created 11:14 IST" in target.restart_message and "restarts 0 (before 0)" in target.restart_message)

    prepare_restart(target, "r2", ["r2-old"])
    monkeypatch.setattr("acapilot.ui.restart.time.monotonic", lambda: target.restart_deadline + 1)
    assert expire_restart(target)
    assert target.restart_state == "failed" and "3 minutes" in target.restart_message


def test_revision_suffix_drops_the_app_name():
    from acapilot.util import rev_suffix
    assert rev_suffix("ms-billing-service--0000123", "ms-billing-service") == "--0000123"
    assert rev_suffix("other--1", "ms-billing-service") == "other--1"
    assert rev_suffix("", "x") == "-"
