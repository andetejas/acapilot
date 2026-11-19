import pytest

from acapilot import envedit
from acapilot.azure import AzureClient, AzureError
from acapilot.mock import MockAzure

CONTAINERS = [{"name": "web", "env": [{"name": "A", "value": "1"}, {"name": "DB", "secretRef": "db-password"}]},
              {"name": "side", "env": []}]


def test_set_value_edit_add_and_copies():
    out = envedit.set_value(CONTAINERS, "web", "A", "2")
    assert out[0]["env"][0] == {"name": "A", "value": "2"} and CONTAINERS[0]["env"][0]["value"] == "1"
    added = envedit.set_value(CONTAINERS, "side", "NEW_ONE", "x", add=True)
    assert added[1]["env"] == [{"name": "NEW_ONE", "value": "x"}]


@pytest.mark.parametrize("args,kw,text", [
    (("web", "DB", "x"), {}, "secret"), (("web", "A", "x"), {"add": True}, "already exists"),
    (("web", "ZZ", "x"), {}, "does not exist"), (("nope", "A", "x"), {}, "not found"),
    (("web", "1BAD", "x"), {"add": True}, "Name may use"), (("web", "", "x"), {"add": True}, "required"),
    (("web", "A", "x" * 40000), {}, "longer"), (("web", "A", "a\x00b"), {}, "NUL")])
def test_set_value_rejects(args, kw, text):
    with pytest.raises(envedit.EnvEditError, match=text):
        envedit.set_value(CONTAINERS, *args, **kw)


def test_diff_and_display_masking():
    new = envedit.set_value(CONTAINERS, "web", "A", "2")[0]["env"] + [{"name": "N", "value": "v"}]
    changes = envedit.diff(CONTAINERS[0]["env"], new)
    assert [(c.kind, c.name, c.old, c.new) for c in changes] == [("edit", "A", "1", "2"), ("add", "N", None, "v")]
    assert envedit.diff([{"name": "X", "value": "1"}], []) == [envedit.Change("remove", "X", "1", None)]
    assert envedit.mask_for_display("API_KEY", "abc") == "***" and envedit.mask_for_display("PORT", "80") == "80"
    assert envedit.secret_looking("DB_PASSWORD", "x") and not envedit.secret_looking("PORT", "80")


def test_mock_start_stop_and_set_env():
    mock = MockAzure()
    app_id = mock.rows[0]["id"]
    mock.stop_app(app_id)
    assert mock.rows[0]["running"] == "Stopped" and mock.app(app_id)["properties"]["runningStatus"] == "Stopped"
    mock.start_app(app_id)
    assert mock.rows[0]["running"] == "Running"
    containers = mock.app(app_id)["properties"]["template"]["containers"]
    new = envedit.set_value(containers, containers[0]["name"], "SERVER_PORT", "9090")
    mock.set_env(app_id, containers[0]["name"], new[0]["env"])
    env = mock.app(app_id)["properties"]["template"]["containers"][0]["env"]
    assert {"name": "SERVER_PORT", "value": "9090"} in env


def _client(sent, app):
    az = AzureClient.__new__(AzureClient)
    az.app = lambda app_id: app
    az._call = lambda method, url, **kw: sent.append((method, url, kw))
    return az


def test_azure_start_stop_and_set_env_send_the_right_calls():
    sent = []
    az = _client(sent, {"properties": {"template": {"containers": [
        {"name": "web", "image": "i", "env": [{"name": "A", "value": "1"}]}, {"name": "side", "image": "j"}]}}})
    az.start_app("/id")
    az.stop_app("/id")
    az.set_env("/id", "web", [{"name": "A", "value": "2"}])
    assert sent[0][0] == "POST" and sent[0][1].startswith("https://management.azure.com/id/start?api-version=")
    assert sent[1][1].startswith("https://management.azure.com/id/stop?api-version=")
    method, url, kw = sent[2]
    assert method == "PATCH" and url.startswith("https://management.azure.com/id?api-version=")
    sent_containers = kw["json"]["properties"]["template"]["containers"]
    assert [c["name"] for c in sent_containers] == ["web", "side"]   # the whole array goes back
    assert sent_containers[0]["env"] == [{"name": "A", "value": "2"}] and sent_containers[0]["image"] == "i"
    with pytest.raises(AzureError, match="not found"):
        az.set_env("/id", "ghost", [])
