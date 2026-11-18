"""Log streaming, recent logs, log tails and the az CLI helpers of AzureClient, without network or az."""
import io
import os
import subprocess

import pytest
import requests

from acapilot.azure import AzureClient, AzureError
from acapilot.models import AppInfo

SUB, RG, NAME = "sub1", "rg1", "web"
APP_ID = f"/subscriptions/{SUB}/resourceGroups/{RG}/providers/Microsoft.App/containerApps/{NAME}"
EVENT = f"https://host.example.io/subscriptions/{SUB}/resourceGroups/{RG}/containerApps/{NAME}/eventstream"
TLS = "TLS certificate verification failed; REST endpoint skipped"


def make_app(event_stream=EVENT):
    return AppInfo(id=APP_ID, name=NAME, env="env", rg=RG, sub=SUB, location="x", prov="", running="",
                   latest="", ready="", fqdn="", event_stream=event_stream)


class Resp:
    def __init__(self, payload=None, status=200):
        self._payload, self.status_code, self.headers = payload or {}, status, {}
        self.text = str(payload)

    def json(self):
        return self._payload


def make_client(mode="auto", routes=None, ca_bundle=None):
    """AzureClient whose _call is answered from `routes`: {substring of url: payload | Exception}."""
    az = AzureClient.__new__(AzureClient)
    az.log_mode, az.ca_bundle, az._http = mode, ca_bundle, object()
    az.opened, az.calls_made = [], []

    def call(method, url, *a, **kw):
        az.calls_made.append((method, url))
        for key, value in (routes or {}).items():
            if key in url:
                if isinstance(value, Exception):
                    raise value
                return Resp(value)
        raise AzureError(f"404 NotFound: {url}")
    az._call = call
    return az


def stub_rest(monkeypatch, az, results):
    """results: list of (lines | Exception) used in order for each _open_rest_stream call."""
    queue = list(results)
    closed = []

    def fake(session, url, token, container, tail, fmt):
        az.opened.append((url, token, container, tail, fmt))
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return iter(item), lambda: closed.append(url)
    monkeypatch.setattr(AzureClient, "_open_rest_stream", staticmethod(fake))
    return closed


def stub_az(monkeypatch, az, stream=None, recent=None):
    def fake_stream(*a, **kw):
        if isinstance(stream, Exception):
            raise stream
        return iter(stream or ["az line"]), lambda: None

    def fake_recent(*a, **kw):
        if isinstance(recent, Exception):
            raise recent
        return recent if recent is not None else ["az recent"]
    monkeypatch.setattr(az, "_az_stream", fake_stream, raising=False)
    monkeypatch.setattr(az, "_az_recent", fake_recent, raising=False)


REPLICA = {"properties": {"containers": [{"name": "c1", "logStreamEndpoint": "https://r.example/logstream?x=1"}]}}
TOKEN = {"properties": {"token": "tok"}}
FULL_ROUTES = {"/replicas/": REPLICA, "getAuthToken": TOKEN, f"{NAME}?api": {"properties": {}}}


# ---- log_stream ---------------------------------------------------------------------------------------------
def test_auto_uses_replica_endpoint_first(monkeypatch):
    az = make_client(routes=FULL_ROUTES)
    stub_rest(monkeypatch, az, [["a", "b"]])
    lines, close, label = az.log_stream(make_app(), "rev", "rep", "c1")
    assert label == "replica endpoint" and list(lines) == ["a", "b"]
    url, token, container, tail, fmt = az.opened[0]
    assert url == "https://r.example/logstream?x=1" and token == "tok" and container == "c1" and tail == 200


def test_auto_falls_to_app_event_stream_url(monkeypatch):
    az = make_client(routes=FULL_ROUTES)
    stub_rest(monkeypatch, az, [AzureError("403 Forbidden"), ["x"]])
    statuses = []
    _, _, label = az.log_stream(make_app(), "rev", "rep", "c1", tail=5, on_status=statuses.append)
    assert label == "app event stream"
    assert az.opened[1][0] == (f"https://host.example.io/subscriptions/{SUB}/resourceGroups/{RG}/containerApps/"
                               f"{NAME}/revisions/rev/replicas/rep/logstream")
    assert any("replica endpoint failed" in s for s in statuses)


def test_auto_falls_to_az_cli_when_rest_fails(monkeypatch):
    az = make_client(routes=FULL_ROUTES)
    stub_rest(monkeypatch, az, [AzureError("boom"), AzureError("boom2")])
    stub_az(monkeypatch, az, stream=["from az"])
    lines, _, label = az.log_stream(make_app(), "rev", "rep", "c1")
    assert label == "az CLI" and list(lines) == ["from az"]


def test_token_failure_falls_through_to_az(monkeypatch):
    az = make_client(routes={"getAuthToken": AzureError("401 nope")})
    stub_rest(monkeypatch, az, [])
    stub_az(monkeypatch, az)
    statuses = []
    _, _, label = az.log_stream(make_app(), "rev", "rep", "c1", on_status=statuses.append)
    assert label == "az CLI" and az.opened == []
    assert any("could not get log stream token" in s for s in statuses)


def test_rest_mode_never_tries_az(monkeypatch):
    az = make_client("rest", FULL_ROUTES)
    stub_rest(monkeypatch, az, [AzureError("e1"), AzureError("e2")])
    stub_az(monkeypatch, az, stream=["never"])
    with pytest.raises(AzureError) as err:
        az.log_stream(make_app(), "rev", "rep", "c1")
    assert "replica endpoint: e1" in str(err.value) and "az CLI" not in str(err.value)


def test_az_mode_skips_rest(monkeypatch):
    az = make_client("az", FULL_ROUTES)
    stub_rest(monkeypatch, az, [])
    stub_az(monkeypatch, az)
    _, _, label = az.log_stream(make_app(), "rev", "rep", "c1")
    assert label == "az CLI" and az.calls_made == []


def test_tls_failure_gives_actionable_message(monkeypatch):
    az = make_client(routes=FULL_ROUTES)
    stub_rest(monkeypatch, az, [AzureError(TLS), AzureError(TLS)])
    stub_az(monkeypatch, az, stream=AzureError("SSL: CERTIFICATE_VERIFY_FAILED"))
    statuses = []
    with pytest.raises(AzureError) as err:
        az.log_stream(make_app(), "rev", "rep", "c1", on_status=statuses.append)
    assert str(err.value).startswith("TLS certificate verification failed. Run `acapilot doctor`")
    assert any("REST TLS trust failed" in s for s in statuses)
    assert not any("replica endpoint failed" in s for s in statuses)


def test_all_sources_fail_joined_message(monkeypatch):
    az = make_client(routes=FULL_ROUTES)
    stub_rest(monkeypatch, az, [AzureError("one"), AzureError("two")])
    stub_az(monkeypatch, az, stream=AzureError("three"))
    with pytest.raises(AzureError) as err:
        az.log_stream(make_app(), "rev", "rep", "c1")
    # order: live stream endpoints, then Log Analytics (no workspace in these routes), then the az CLI
    message = str(err.value)
    assert message.startswith("replica endpoint: one | app event stream: two | Log Analytics: ")
    assert message.endswith(" | az CLI: three")


def test_log_stream_with_no_event_stream_and_no_replica_endpoint(monkeypatch):
    az = make_client("rest", {"getAuthToken": TOKEN})
    stub_rest(monkeypatch, az, [])
    with pytest.raises(AzureError, match="no log source available"):
        az.log_stream(make_app(event_stream=""), "rev", "rep", "c1")


# ---- system_stream ------------------------------------------------------------------------------------------
def test_system_stream_rest_then_az(monkeypatch):
    az = make_client(routes={"getAuthToken": TOKEN, f"{NAME}?api": {"properties": {"eventStreamEndpoint": EVENT}}})
    stub_rest(monkeypatch, az, [["ev1"]])
    lines, _, label = az.system_stream(make_app(), tail=7)
    assert label == "system events" and list(lines) == ["ev1"]
    assert az.opened[0][2:] == ("", 7, "json")

    az2 = make_client(routes={"getAuthToken": AzureError("no")})
    stub_rest(monkeypatch, az2, [])
    stub_az(monkeypatch, az2, stream=["sys"])
    _, _, label = az2.system_stream(make_app())
    assert label == "az CLI (system)"


def test_system_stream_tls_and_generic_errors(monkeypatch):
    az = make_client(routes={"getAuthToken": TOKEN})
    stub_rest(monkeypatch, az, [AzureError(TLS)])
    stub_az(monkeypatch, az, stream=AzureError("ssl handshake"))
    with pytest.raises(AzureError, match="TLS certificate verification failed. Run"):
        az.system_stream(make_app())

    az = make_client("rest", {"getAuthToken": TOKEN})
    stub_rest(monkeypatch, az, [])
    with pytest.raises(AzureError, match="no system event source available"):
        az.system_stream(make_app(event_stream=""))

    az = make_client("rest", {"getAuthToken": TOKEN})
    stub_rest(monkeypatch, az, [AzureError("bad")])
    with pytest.raises(AzureError, match="system events: bad"):
        az.system_stream(make_app())


# ---- recent_logs --------------------------------------------------------------------------------------------
def test_recent_logs_rest_uses_follow_false_and_max_lines(monkeypatch):
    az = make_client(routes=FULL_ROUTES)
    closed = stub_rest(monkeypatch, az, [[f"l{i}" for i in range(10)]])
    out = az.recent_logs(make_app(), kind="console", revision="rev", replica="rep", container="c1", max_lines=3)
    assert out == ["l0", "l1", "l2"]
    assert az.opened[0][0] == "https://r.example/logstream?x=1&follow=false"
    assert closed


def test_recent_logs_system_uses_event_urls_with_question_mark(monkeypatch):
    az = make_client(routes={"getAuthToken": TOKEN, f"{NAME}?api": {"properties": {}}})
    stub_rest(monkeypatch, az, [["e"]])
    assert az.recent_logs(make_app()) == ["e"]
    assert az.opened[0][0] == EVENT + "?follow=false"


def test_recent_logs_falls_back_to_az(monkeypatch):
    az = make_client(routes={"getAuthToken": TOKEN})
    stub_rest(monkeypatch, az, [AzureError("x")])
    stub_az(monkeypatch, az, recent=["az1", "az2"])
    assert az.recent_logs(make_app(), kind="system") == ["az1", "az2"]


def test_recent_logs_all_fail(monkeypatch):
    az = make_client(routes={"getAuthToken": AzureError("denied")})
    stub_az(monkeypatch, az, recent=AzureError("no az"))
    with pytest.raises(AzureError) as err:
        az.recent_logs(make_app())
    assert "auth token: denied" in str(err.value) and "az CLI: no az" in str(err.value)
    az = make_client("rest", {"getAuthToken": TOKEN})
    stub_rest(monkeypatch, az, [])
    with pytest.raises(AzureError, match="no log source available"):
        az.recent_logs(make_app(event_stream=""))


# ---- log_tails ----------------------------------------------------------------------------------------------
def test_log_tails_one_token_for_many_containers(monkeypatch):
    az = make_client(routes={"getAuthToken": TOKEN})
    stub_rest(monkeypatch, az, [["a"], ["b"], ["c"]])
    targets = [("r", f"p{i}", f"c{i}", f"https://e/{i}") for i in range(3)]
    lines, errors = az.log_tails(make_app(), targets, max_lines=1, workers=1)
    assert errors == {} and set(lines) == {t[:3] for t in targets}
    assert sum(1 for m, u in az.calls_made if "getAuthToken" in u) == 1
    assert all(o[1] == "tok" for o in az.opened)


def test_log_tails_per_container_az_fallback_and_error_map(monkeypatch):
    az = make_client(routes={"getAuthToken": TOKEN})
    stub_rest(monkeypatch, az, [AzureError("rest bad")])

    def recent(app, kind, rev, rep, cname, tail, max_lines):
        if cname == "bad":
            raise AzureError("az bad")
        return ["fallback"]
    monkeypatch.setattr(az, "_az_recent", recent, raising=False)
    targets = [("r", "p", "ok", "https://e/1"), ("r", "p", "bad", "")]
    lines, errors = az.log_tails(make_app(), targets, workers=1)
    assert lines[("r", "p", "ok")] == ["fallback"] and ("r", "p", "ok") not in errors
    assert lines[("r", "p", "bad")] == [] and errors[("r", "p", "bad")].endswith("az CLI: az bad")
    assert "Log Analytics" in errors[("r", "p", "bad")], "Log Analytics is tried before the az CLI"


def test_log_tails_token_error_is_reported_and_rest_mode_has_no_az(monkeypatch):
    az = make_client("rest", {"getAuthToken": AzureError("denied")})
    lines, errors = az.log_tails(make_app(), [("r", "p", "c", "https://e")])
    assert errors[("r", "p", "c")] == "auth token: denied"
    assert make_client().log_tails(make_app(), []) == ({}, {})
    az = make_client("rest")
    _, errors = az.log_tails(make_app(), [("r", "p", "c", "")])
    assert errors[("r", "p", "c")] == "no log source available"


# ---- _log_urls / _event_urls --------------------------------------------------------------------------------
def test_log_urls_build_both_sources():
    az = make_client(routes={"/replicas/": REPLICA, f"{NAME}?api": {"properties": {"eventStreamEndpoint": EVENT}}})
    urls = list(az._log_urls(make_app(event_stream=""), "rev", "rep", "c1"))
    assert [u[0] for u in urls] == ["replica endpoint", "app event stream"]
    assert urls[1][1].endswith(f"/containerApps/{NAME}/revisions/rev/replicas/rep/logstream")


def test_log_urls_missing_endpoints():
    az = make_client()   # every call 404s
    assert list(az._log_urls(make_app(event_stream=""), "r", "p", "c")) == []
    assert list(az._log_urls(make_app(event_stream="https://nosubs"), "r", "p", "c")) == []
    # container without logStreamEndpoint / other name is skipped, event stream taken from the app model
    az = make_client(routes={"/replicas/": {"properties": {"containers": [{"name": "other"}]}}})
    assert [u[0] for u in az._log_urls(make_app(), "r", "p", "c1")] == ["app event stream"]


def test_event_urls():
    az = make_client(routes={f"{NAME}?api": {"properties": {"eventStreamEndpoint": "https://live/subscriptions/x"}}})
    assert list(az._event_urls(make_app(event_stream="")))[0][1] == "https://live/subscriptions/x"
    assert list(make_client()._event_urls(make_app(event_stream=""))) == []
    assert list(make_client()._event_urls(make_app()))[0] == ("system events", EVENT)


# ---- _open_rest_stream --------------------------------------------------------------------------------------
class StreamResp:
    def __init__(self, status=200, raw=(), error=None, payload=None):
        self.status_code, self._raw, self._error, self._payload = status, raw, error, payload or {}
        self.text, self.closed = "body text", False

    def json(self):
        return self._payload

    def iter_lines(self):
        yield from self._raw
        if self._error:
            raise self._error

    def close(self):
        self.closed = True


class Session:
    def __init__(self, resp=None, error=None):
        self.resp, self.error, self.seen = resp, error, None

    def get(self, url, **kw):
        self.seen = (url, kw)
        if self.error:
            raise self.error
        return self.resp


def test_open_rest_stream_params_and_decoding():
    resp = StreamResp(raw=[b"one", b"", b"caf\xc3\xa9", b"bad\xff"])
    sess = Session(resp)
    lines, close = AzureClient._open_rest_stream(
        sess, "https://h/p/logstream?follow=false&x=1", "tok", "c1", 50, "json")
    url, kw = sess.seen
    assert url == "https://h/p/logstream" and kw["headers"] == {"Authorization": "Bearer tok"} and kw["stream"]
    assert kw["params"] == {"follow": "false", "x": "1", "tailLines": "50", "output": "json", "container": "c1"}
    assert list(lines) == ["one", "café", "bad�"] and resp.closed
    assert close == resp.close


def test_open_rest_stream_no_container_defaults():
    sess = Session(StreamResp())
    AzureClient._open_rest_stream(sess, "https://h/p", "t", "", 10, "text")
    assert sess.seen[1]["params"] == {"follow": "true", "tailLines": "10", "output": "text"}


def test_open_rest_stream_http_error_has_text_and_path():
    resp = StreamResp(404, payload={"error": {"code": "NotFound", "message": "no replica"}})
    with pytest.raises(AzureError) as err:
        AzureClient._open_rest_stream(Session(resp), "https://h/p/x", "t", "", 1, "json")
    assert "404 NotFound: no replica" in str(err.value) and "[h/p/x]" in str(err.value) and resp.closed


def test_open_rest_stream_tls_and_network_errors():
    with pytest.raises(AzureError, match="TLS certificate verification failed"):
        AzureClient._open_rest_stream(Session(error=requests.exceptions.SSLError("bad")), "https://h/p", "t", "", 1,
                                      "j")
    with pytest.raises(AzureError, match="network error at h: refused"):
        AzureClient._open_rest_stream(Session(error=requests.ConnectionError("refused")), "https://h/p", "t", "", 1,
                                      "j")


def test_open_rest_stream_mid_stream_disconnect():
    resp = StreamResp(raw=[b"first"], error=requests.ConnectionError("reset"))
    lines, _ = AzureClient._open_rest_stream(Session(resp), "https://h/p", "t", "", 1, "json")
    assert next(lines) == "first"
    with pytest.raises(AzureError, match="log stream disconnected: reset"):
        next(lines)
    assert resp.closed


# ---- az CLI helpers -----------------------------------------------------------------------------------------
def test_az_environment_ca_bundle_sources(monkeypatch):
    for var in ("ACAPILOT_CA_BUNDLE", "REQUESTS_CA_BUNDLE"):
        monkeypatch.delenv(var, raising=False)
    az = make_client(ca_bundle="/ca/a.pem")
    assert az._az_environment()["REQUESTS_CA_BUNDLE"] == "/ca/a.pem"
    az = make_client()
    assert "REQUESTS_CA_BUNDLE" not in az._az_environment()
    monkeypatch.setenv("ACAPILOT_CA_BUNDLE", "/env/b.pem")
    assert az._az_environment()["REQUESTS_CA_BUNDLE"] == "/env/b.pem"


def test_az_recent_command_line_and_parsing(monkeypatch):
    az = make_client(ca_bundle="/ca/a.pem")
    monkeypatch.setattr("acapilot.azure.shutil.which", lambda n: "/bin/az")
    seen = {}

    def run(cmd, **kw):
        seen["cmd"], seen["kw"] = cmd, kw
        return subprocess.CompletedProcess(cmd, 0, stdout="l1\n\n l2 \nl3\n", stderr="")
    monkeypatch.setattr("acapilot.azure.subprocess.run", run)
    out = az._az_recent(make_app(), "console", "rev", "rep", "", 999, 2)
    assert out == [" l2 ", "l3"]
    cmd = seen["cmd"]
    assert cmd[:3] == ["/bin/az", "containerapp", "logs"] and cmd[cmd.index("--tail") + 1] == "300"
    assert cmd[cmd.index("--type") + 1] == "console" and cmd[cmd.index("--follow") + 1] == "false"
    assert "--revision" in cmd and "--replica" in cmd and "--container" not in cmd
    assert seen["kw"]["env"]["REQUESTS_CA_BUNDLE"] == "/ca/a.pem"
    az._az_recent(make_app(), "system", "rev", "rep", "c", 10, 5)
    assert "--revision" not in seen["cmd"] and seen["cmd"][seen["cmd"].index("--type") + 1] == "system"


def test_az_recent_errors(monkeypatch):
    az = make_client()
    monkeypatch.setattr("acapilot.azure.shutil.which", lambda n: None)
    with pytest.raises(AzureError, match="az CLI not found"):
        az._az_recent(make_app(), "console", "", "", "", 1, 1)
    monkeypatch.setattr("acapilot.azure.shutil.which", lambda n: "az")

    def fail(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 3, stdout="", stderr="ERROR: nope\n")
    monkeypatch.setattr("acapilot.azure.subprocess.run", fail)
    with pytest.raises(AzureError, match="ERROR: nope"):
        az._az_recent(make_app(), "console", "", "", "", 1, 1)

    def boom(cmd, **kw):
        raise OSError("exec format")
    monkeypatch.setattr("acapilot.azure.subprocess.run", boom)
    with pytest.raises(AzureError, match="could not run az: exec format"):
        az._az_recent(make_app(), "console", "", "", "", 1, 1)


class FakeProc:
    def __init__(self, data=b"", code=0, running=False):
        self.stdout, self.pid, self._code, self._running = io.BytesIO(data), 4242, code, running
        self.killed = False

    def wait(self, timeout=None):
        return self._code

    def poll(self):
        return None if self._running else self._code

    def kill(self):
        self.killed = True


def test_az_stream_command_and_lines(monkeypatch):
    az = make_client(ca_bundle="/ca/a.pem")
    monkeypatch.setattr("acapilot.azure.shutil.which", lambda n: "/bin/az")
    seen = {}

    def popen(cmd, **kw):
        seen["cmd"], seen["kw"] = cmd, kw
        return FakeProc(b"one\r\n\ntwo\n", code=2)
    monkeypatch.setattr("acapilot.azure.subprocess.Popen", popen)
    lines, close = az._az_stream(make_app(), "rev", "rep", "c1", 500)
    assert list(lines) == ["one", "two", "ERROR az exited with code 2"]
    cmd = seen["cmd"]
    assert cmd[-6:] == ["--revision", "rev", "--replica", "rep", "--container", "c1"]
    assert cmd[cmd.index("--tail") + 1] == "300" and "--follow" in cmd
    assert seen["kw"]["env"]["REQUESTS_CA_BUNDLE"] == "/ca/a.pem" and seen["kw"]["env"]["PYTHONUNBUFFERED"] == "1"
    az._az_stream(make_app(), "", "", "", 5, kind="system")
    assert "--revision" not in seen["cmd"] and seen["cmd"][seen["cmd"].index("--type") + 1] == "system"


def test_az_stream_errors_and_close(monkeypatch):
    az = make_client()
    monkeypatch.setattr("acapilot.azure.shutil.which", lambda n: None)
    with pytest.raises(AzureError, match="az CLI not found"):
        az._az_stream(make_app(), "", "", "", 1)
    monkeypatch.setattr("acapilot.azure.shutil.which", lambda n: "az")

    def boom(cmd, **kw):
        raise OSError("denied")
    monkeypatch.setattr("acapilot.azure.subprocess.Popen", boom)
    with pytest.raises(AzureError, match="could not start az: denied"):
        az._az_stream(make_app(), "", "", "", 1)

    proc = FakeProc(running=True)
    monkeypatch.setattr("acapilot.azure.subprocess.Popen", lambda cmd, **kw: proc)
    # Windows kills az.cmd with taskkill (subprocess.run); elsewhere with os.killpg. Stub both so the fake
    # process is never handed to the real subprocess.run (which would use it as a context manager).
    run_calls, killed = [], []
    monkeypatch.setattr("acapilot.azure.subprocess.run", lambda cmd, **kw: run_calls.append(cmd), raising=False)
    monkeypatch.setattr("acapilot.azure.os.killpg", lambda pid, sig: killed.append((pid, sig)), raising=False)
    _, close = az._az_stream(make_app(), "", "", "", 1)
    close()
    if os.name == "nt":
        assert run_calls == [["taskkill", "/T", "/F", "/PID", "4242"]] and not killed
    else:
        assert killed == [(4242, 9)] and not run_calls

    if os.name != "nt":
        def gone(pid, sig):
            raise OSError("gone")
        monkeypatch.setattr("acapilot.azure.os.killpg", gone, raising=False)
        _, close = az._az_stream(make_app(), "", "", "", 1)
        close()
        assert proc.killed
