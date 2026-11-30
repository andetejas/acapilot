"""Ages shown in snapshot baselines must not depend on today's date."""
from acapilot import util


def test_static_mode_has_a_fixed_age_clock(monkeypatch):
    monkeypatch.setenv("ACAPILOT_STATIC", "1")
    assert util.age("2026-09-10T08:00:00Z") == "69d"
    assert util.deployed_text("2026-09-10T08:00:00Z").strip().startswith("69d ago")


def test_normal_mode_uses_the_real_clock(monkeypatch):
    monkeypatch.delenv("ACAPILOT_STATIC", raising=False)
    assert util.age("2020-01-01T00:00:00Z").endswith("d")
    assert int(util.age("2020-01-01T00:00:00Z")[:-1]) > 69
