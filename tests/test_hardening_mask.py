"""Hardening: secret shapes in masking, keyed compare fingerprints, mock write parity, and safe env saves."""
import hashlib
import threading

import pytest
from test_ui import make_app, run, wait_until
from textual.widgets import DataTable, Input, Static

from acapilot import azure, compare, masking, mock
from acapilot.azure import AzureError
from acapilot.mock import MockAzure
from acapilot.ui.describe import DescribeScreen
from acapilot.ui.modals import ConfirmScreen, EnvEditScreen

SECRET = "S3cretValue123"


# ---- masking -------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text, kept", [
    (f"postgres://admin:{SECRET}@db.example.invalid:5432/orders", "postgres://admin:***@db.example.invalid"),
    (f"amqp://guest:{SECRET}@rabbit/vhost", "amqp://guest:***@rabbit"),
    (f"redis://:{SECRET}@cache:6379/0", "redis://:***@cache"),
    (f"failed to connect to mongodb+srv://app:{SECRET}@cluster0.example.invalid/db", "mongodb+srv://app:***@"),
])
def test_url_credentials_keep_scheme_user_and_host(text, kept):
    out = masking.redact(text)
    assert SECRET not in out and kept in out
    assert masking.looks_secret("DATABASE_URL", text)


@pytest.mark.parametrize("token, prefix", [
    ("ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8", "ghp_"),
    ("gho_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8", "gho_"),
    ("github_pat_11ABCDEFG0123456789_abcdefghijklmnopqrstuvwxyz0123456789", "github_pat_"),
    ("xoxb-1234567890-0987654321-AbCdEfGhIjKlMnOpQrStUvWx", "xoxb-"),
    ("xoxp-1234567890-0987654321-1122334455-abcdef0123456789", "xoxp-"),
    ("AKIAIOSFODNN7EXAMPLE", "AKIA"),
    ("sk-proj-Ab12Cd34Ef56Gh78Ij90Kl12Mn34", "sk-"),
    ("sk-Ab12Cd34Ef56Gh78Ij90Kl12Mn34Op56", "sk-"),
])
def test_known_token_prefixes_are_caught(token, prefix):
    assert masking.looks_secret("SOME_SETTING", token)
    assert masking.looks_secret("SOME_SETTING", f"token is {token} here")
    out = masking.redact(f"auth with {token} failed")
    assert token not in out and f"{prefix}***" in out


@pytest.mark.parametrize("value", [
    f"DefaultEndpointsProtocol=https;AccountName=st;AccountKey={SECRET}==;EndpointSuffix=core.windows.net",
    f"BlobEndpoint=https://st.blob.core.windows.net/;SharedAccessSignature=sv=2022-11-02&ss=b&sig={SECRET}",
    f"https://st.blob.core.windows.net/c/file?sv=2022-11-02&sp=r&sig={SECRET}",
    f"SharedAccessSignature={SECRET}",
])
def test_azure_storage_secrets_are_caught(value):
    assert masking.looks_secret("STORAGE", value)
    assert SECRET not in masking.redact(value)


@pytest.mark.parametrize("name, value", [
    ("PRICING_URL", "https://pricing-dev.example.invalid/api/v1?x=1"),
    ("DB_HOST_URL", "postgres://db.example.invalid:5432/orders"),
    ("REGISTRY", "https://user@registry.example.invalid/v2"),   # a user without a password is not a secret
    ("HEALTH", "https://host.example.invalid:8443/health@v2"),
    ("APP_VERSION", "1.0.109003"), ("RUNTIME", "v20.11.1-alpine"),
    ("CLIENT_ID", "3f2504e0-4f89-11d3-9a0c-0305e82c3301"),
    ("SERVER_PORT", "8080"), ("LISTEN", "0.0.0.0:3000"),
    ("TASK", "task-runner-1234567890abcdefghij"), ("LIB", "scikit-learn-1.4.2"),
    ("RISK_LEVEL", "risk-assessment-2026-v2-final"), ("BRANCH", "feature/ghp-cleanup"),
    ("EMAIL", "someone@example.invalid"), ("NOTE", "akiaiosfodnn7example lowercase is not a key"),
])
def test_ordinary_values_are_not_masked(name, value):
    assert not masking.looks_secret(name, value)
    assert masking.redact(value) == value


# ---- compare fingerprints -------------------------------------------------------------------------------------
def _snap(value: str) -> str:
    env = [{"name": "DB_PASSWORD", "value": value}]
    app = {"properties": {"template": {"containers": [{"name": "c", "env": env}]}}}
    return compare.snapshot(app)["env"]["DB_PASSWORD"]


def test_fingerprint_is_keyed_and_not_the_plain_hash():
    shown = _snap("hunter2")
    assert shown.startswith("•")
    assert hashlib.sha256(b"hunter2").hexdigest()[:12] not in shown, "an unsalted hash can be brute-forced"
    assert len(compare._FINGERPRINT_KEY) == 32


def test_fingerprints_compare_within_a_session(monkeypatch):
    assert _snap("hunter2") == _snap("hunter2") and _snap("hunter2") != _snap("hunter3")
    rows = compare.diff({"env": {"P": _snap("a1")}}, {"env": {"P": _snap("a1")}})
    assert rows[-1].status == compare.SAME
    rows = compare.diff({"env": {"P": _snap("a1")}}, {"env": {"P": _snap("b2")}})
    assert rows[-1].status == compare.CHANGED
    before = _snap("hunter2")
    monkeypatch.setattr(compare, "_FINGERPRINT_KEY", b"another process" * 2)
    assert _snap("hunter2") != before, "a different session's key gives a different fingerprint"


# ---- mock write parity ----------------------------------------------------------------------------------------
@pytest.fixture
def quick(monkeypatch):
    calls = []
    monkeypatch.setattr(mock, "_sleep", calls.append)
    return calls


def _first(m: MockAzure):
    app_id = m.rows[0]["id"]
    return app_id, m.app(app_id)["properties"]["template"]["containers"]


def test_mock_writes_use_the_simulated_latency(quick):
    m = MockAzure()
    app_id, containers = _first(m)
    quick.clear()
    m.stop_app(app_id)
    m.start_app(app_id)
    m.set_env(app_id, containers[0]["name"], [])
    assert quick == [0.2, 0.2, 0.2]


@pytest.mark.parametrize("call", [
    lambda m: m.start_app("/nope"), lambda m: m.stop_app("/nope"), lambda m: m.set_env("/nope", "c", []),
    lambda m: m.app("/nope"),
])
def test_mock_unknown_app_raises_azure_error(quick, call):
    with pytest.raises(AzureError):
        call(MockAzure())


def test_mock_set_env_missing_container_raises_and_changes_nothing(quick):
    m = MockAzure()
    app_id, _ = _first(m)
    before = [r["name"] for r in m.revs[app_id]]
    with pytest.raises(AzureError, match="not found"):
        m.set_env(app_id, "no-such-container", [])
    assert [r["name"] for r in m.revs[app_id]] == before


def test_mock_set_env_creates_a_new_active_revision(quick):
    m = MockAzure()
    app_id, containers = _first(m)
    old = m.revs[app_id][0]
    old_env = list(containers[0]["env"])
    m.set_env(app_id, containers[0]["name"], [{"name": "ONLY", "value": "1"}])
    new = m.revs[app_id][0]
    assert new["name"] != old["name"] and new["name"].rsplit("v", 1)[1] == str(int(old["name"].rsplit("v", 1)[1]) + 1)
    assert new["properties"]["active"] and new["properties"]["trafficWeight"] == 100
    assert all(not r["properties"]["active"] for r in m.revs[app_id][1:]), "single-revision mode"
    assert old["properties"]["template"]["containers"][0]["env"] == old_env, "old revisions keep their template"
    assert m.app(app_id)["properties"]["template"]["containers"][0]["env"] == [{"name": "ONLY", "value": "1"}]
    assert m.rows[0]["latest"] == new["name"] == m.app(app_id)["properties"]["latestRevisionName"]


def test_mock_set_env_checks_expected_containers(quick):
    m = MockAzure()
    app_id, containers = _first(m)
    m.set_env(app_id, containers[0]["name"], [], expected_containers=containers)   # matches: applied
    stale = containers
    with pytest.raises(AzureError, match="Changed in Azure meanwhile"):
        m.set_env(app_id, stale[0]["name"], [{"name": "X", "value": "1"}], expected_containers=stale)
    assert m.app(app_id)["properties"]["template"]["containers"][0]["env"] == []


# ---- env edit UI: one save at a time, whole-template concurrency check --------------------------------------------
async def open_env(app, pilot):
    assert await wait_until(pilot, lambda: app.screen.query_one("#apps", DataTable).row_count > 0)
    await pilot.press("d")
    assert await wait_until(pilot, lambda: isinstance(app.screen, DescribeScreen) and app.screen.data is not None)
    screen = app.screen
    await pilot.press("4")
    envs = screen.query_one("#envs", DataTable)
    assert await wait_until(pilot, lambda: envs.row_count > 1)
    return screen, envs


def rows(envs):
    return {str(envs.get_row_at(i)[1]): str(envs.get_row_at(i)[2]) for i in range(envs.row_count)}


def notified(app, text):
    return any(text in entry.text for entry in app.notification_history)


def crumbs(screen):
    return str(screen.query_one("#crumbs", Static).render())


async def edit_and_confirm(app, pilot, screen, envs, name, value, back=True):
    envs.move_cursor(row=next(i for i in range(envs.row_count) if str(envs.get_row_at(i)[1]) == name))
    await pilot.press("e")
    assert await wait_until(pilot, lambda: isinstance(app.screen, EnvEditScreen) and app.screen.focused is not None)
    app.screen.query_one("#env-value", Input).value = value
    await pilot.press("enter")
    assert await wait_until(pilot, lambda: isinstance(app.screen, ConfirmScreen))
    await pilot.press("y")
    if back:   # not when a second review screen can open before the next poll (see the concurrency test)
        assert await wait_until(pilot, lambda: app.screen is screen)


def add_sidecar(az):
    """Give every mock app a second container, so a change to the *other* container can race the edit."""
    for revs in az.revs.values():
        for rev in revs:
            rev["properties"]["template"]["containers"].append(
                {"name": "sidecar", "image": "registry.example.invalid/sidecar:1",
                 "env": [{"name": "SIDECAR_MODE", "value": "a"}]})


def test_a_second_change_cannot_start_while_saving():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen, envs = await open_env(app, pilot)
            az, release, writes = app.az, threading.Event(), []
            real = az.set_env

            def held_set_env(*args, **kwargs):
                writes.append(args)
                release.wait(60)
                return real(*args, **kwargs)
            az.set_env = held_set_env
            await edit_and_confirm(app, pilot, screen, envs, "SERVER_PORT", "9090")
            assert await wait_until(pilot, lambda: writes and "saving..." in crumbs(screen))
            for key in ("e", "a", "ctrl+z"):
                app.notification_history.clear()
                await pilot.press(key)
                assert await wait_until(pilot, lambda: notified(app, "Saving the previous change..."))
                assert app.screen is screen, f"{key} must not open a dialog while saving"
            release.set()
            assert await wait_until(pilot, lambda: notified(app, "Saved. New revision"))
            assert await wait_until(pilot, lambda: rows(envs).get("SERVER_PORT") == "9090")
            assert len(writes) == 1 and "saving..." not in crumbs(screen) and not screen._saving
    run(scenario)


def test_change_to_another_container_is_detected_before_writing():
    async def scenario():
        app = make_app()
        add_sidecar(app.az)
        async with app.run_test(size=(160, 40)) as pilot:
            screen, envs = await open_env(app, pilot)
            az, writes, state = app.az, [], {"armed": True}
            real_app, real_set = az.app, az.set_env

            def racing_app(app_id):
                if state["armed"]:
                    state["armed"] = False   # someone changes the sidecar between review and save
                    az.revs[app_id][0]["properties"]["template"]["containers"][1]["env"].append(
                        {"name": "OTHER_TEAM", "value": "x"})
                return real_app(app_id)

            def counting_set(*args, **kwargs):
                writes.append(kwargs)
                return real_set(*args, **kwargs)
            az.set_env = counting_set
            envs.move_cursor(row=next(i for i in range(envs.row_count) if str(envs.get_row_at(i)[1]) == "SERVER_PORT"))
            await pilot.press("e")
            assert await wait_until(pilot, lambda: isinstance(app.screen, EnvEditScreen) and app.screen.focused)
            app.screen.query_one("#env-value", Input).value = "9090"
            await pilot.press("enter")
            assert await wait_until(pilot, lambda: isinstance(app.screen, ConfirmScreen))
            az.app = racing_app
            await pilot.press("y")
            assert await wait_until(pilot, lambda: notified(app, "Changed in Azure meanwhile - reloaded"))
            assert await wait_until(pilot, lambda: isinstance(app.screen, ConfirmScreen))
            assert writes == [], "nothing may be written before the second review"
            await pilot.press("y")
            assert await wait_until(pilot, lambda: notified(app, "Saved. New revision"))
            assert "expected_containers" in writes[0]
            assert await wait_until(pilot, lambda: rows(envs).get("SERVER_PORT") == "9090")
            assert rows(envs).get("OTHER_TEAM") == "x", "the other container's change must survive"
    run(scenario)


def test_backend_concurrency_error_reloads_and_reviews_again():
    async def scenario():
        app = make_app()
        add_sidecar(app.az)
        async with app.run_test(size=(160, 40)) as pilot:
            screen, envs = await open_env(app, pilot)
            az, state = app.az, {"armed": True}
            real_set = az.set_env

            def racing_set(app_id, container, env, expected_containers=None):
                if state["armed"]:   # the race lands between the UI's fresh read and the write
                    state["armed"] = False
                    az.revs[app_id][0]["properties"]["template"]["containers"][1]["env"] = []
                return real_set(app_id, container, env, expected_containers=expected_containers)
            az.set_env = racing_set
            # the reload opens a second review at once, so "back on the env screen" may never be seen
            await edit_and_confirm(app, pilot, screen, envs, "SERVER_PORT", "9090", back=False)
            assert await wait_until(pilot, lambda: notified(app, "Changed in Azure meanwhile - reloaded"))
            assert await wait_until(pilot, lambda: isinstance(app.screen, ConfirmScreen))
            assert not notified(app, "Saved. New revision")
            await pilot.press("y")
            assert await wait_until(pilot, lambda: notified(app, "Saved. New revision"))
            assert await wait_until(pilot, lambda: rows(envs).get("SERVER_PORT") == "9090")
            assert "SIDECAR_MODE" not in rows(envs)
    run(scenario)


def test_backend_without_the_keyword_still_saves():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen, envs = await open_env(app, pilot)
            real_set = app.az.set_env
            app.az.set_env = lambda app_id, container, env: real_set(app_id, container, env)
            await edit_and_confirm(app, pilot, screen, envs, "SERVER_PORT", "9191")
            assert await wait_until(pilot, lambda: notified(app, "Saved. New revision"))
            assert await wait_until(pilot, lambda: rows(envs).get("SERVER_PORT") == "9191")
    run(scenario)


def test_uncertain_write_says_so_and_rereads(monkeypatch):
    class Uncertain(AzureError):
        pass
    monkeypatch.setattr(azure, "AzureWriteUncertain", Uncertain, raising=False)

    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen, envs = await open_env(app, pilot)
            az, reads = app.az, []
            real_app = az.app

            def counting_app(app_id):
                reads.append(app_id)
                return real_app(app_id)

            def timed_out(*args, **kwargs):
                raise Uncertain("the connection dropped after the request was sent")
            az.app, az.set_env = counting_app, timed_out
            await edit_and_confirm(app, pilot, screen, envs, "SERVER_PORT", "9090")
            assert await wait_until(pilot, lambda: notified(app, "The change may have been applied. "
                                                                 "Re-reading the app..."))
            assert await wait_until(pilot, lambda: len(reads) >= 2), "the fresh read before the write, then the reload"
            assert not notified(app, "Nothing was changed") and not screen._saving
            assert screen.prev_env is None
    run(scenario)
