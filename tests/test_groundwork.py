import os
import stat

from acapilot import viewstate
from acapilot.ui import commands, freshness
from acapilot.ui.columns import visible_columns


def test_columns_by_width():
    assert visible_columns(160) == ("status", "env", "name", "replicas", "image", "deployed", "deployer", "detail")
    assert visible_columns(120) == ("status", "env", "name", "replicas", "deployed", "detail")
    assert visible_columns(100) == ("status", "name", "replicas", "detail")
    assert "env" not in visible_columns(160, env_selected=True)


def test_columns_override_keeps_required():
    assert visible_columns(80, override=["name", "bogus", "image"]) == ("status", "name", "replicas", "image", "detail")


def test_parse_commands():
    assert commands.parse(":logs billing") == commands.Command("logs", "billing", ":logs billing")
    assert commands.parse("Q").verb == "quit"
    assert commands.parse("dev").verb == "" and commands.parse("dev").args == "dev"
    assert commands.parse("sub My Sub").args == "My Sub"


def test_match_apps_and_ambiguity():
    names = ["billing-api", "billing-worker", "orders", "billing"]
    assert commands.match_apps("billing", names) == (["billing"], False)
    top, ambiguous = commands.match_apps("bill", names)
    assert ambiguous and top[0] == "billing" and len(top) == 3
    assert commands.match_apps("zzz", names) == ([], False)


def test_complete():
    names = ["billing-api", "orders"]
    assert commands.complete("lo", names) == "logs"
    assert commands.complete("logs bil", names) == "logs billing-api"
    assert commands.complete("logs billing-api", names) == ""
    assert commands.complete("zzz", names) == ""


def test_freshness():
    assert freshness.ago(2) == "just now" and freshness.ago(12) == "12s ago"
    assert freshness.ago(125) == "2m ago" and freshness.ago(7300) == "2h ago" and freshness.ago(200000) == "2d ago"
    assert {freshness.spinner(i) for i in range(4)} == set("-\\|/")


def test_viewstate_roundtrip_and_hardening(tmp_path):
    path = tmp_path / "sub" / "v.json"
    assert viewstate.load(path) == {}
    assert viewstate.save({"env": "dev", "reverse": True, "evil": 1, "sort": 5}, path)
    assert viewstate.load(path) == {"env": "dev", "reverse": True}
    if os.name != "nt":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    path.write_text("not json")
    assert viewstate.load(path) == {}
    path.write_text('{"schema": 99, "view": {"env": "x"}}')
    assert viewstate.load(path) == {}
    assert viewstate.save({}, tmp_path / "missing" / ".." / "x.json") in (True, False)
