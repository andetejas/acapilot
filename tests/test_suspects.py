"""Suspect ranking: the differing items of two revisions, most suspicious first, every point with a reason."""
from test_revdiff import rev

from acapilot import revdiff


def _rank(old, new):
    return revdiff.rank(revdiff.diff_revisions(old, new))


def _items(suspects):
    return [s.row.item for s in suspects]


def test_a_new_image_outranks_a_replica_change():
    old = rev("a--1", "2026-12-01T00:00:00Z")
    new = rev("a--2", "2026-12-02T00:00:00Z", image="acr.io/app:2", replicas=(1, 5))
    ranked = _rank(old, new)
    assert _items(ranked)[0] == "image" and ranked[0].score > ranked[-1].score


def test_less_memory_is_a_stronger_suspect_than_more():
    old = rev("a--1", "2026-12-01T00:00:00Z", cpu="1")
    down = _rank(old, rev("a--2", "2026-12-02T00:00:00Z", cpu="0.25"))[0]
    up = _rank(old, rev("a--2", "2026-12-02T00:00:00Z", cpu="2"))[0]
    assert down.score > up.score and "went down" in down.reasons[0]


def test_a_removed_variable_and_a_service_address_score_higher():
    old = rev("a--1", "2026-12-01T00:00:00Z", env=[{"name": "DB_URL", "value": "x"}, {"name": "LOG", "value": "a"}])
    new = rev("a--2", "2026-12-02T00:00:00Z", env=[{"name": "DB_URL", "value": "y"}, {"name": "LOG", "value": "b"}])
    ranked = _rank(old, new)
    assert _items(ranked)[0] == "DB_URL" and any("another service" in r for r in ranked[0].reasons)
    gone = _rank(old, rev("a--2", "2026-12-02T00:00:00Z", env=[{"name": "DB_URL", "value": "x"}]))
    assert gone[0].row.item == "LOG" and "gone" in gone[0].reasons[0]


def test_an_untagged_image_and_a_scale_to_zero_are_called_out():
    old = rev("a--1", "2026-12-01T00:00:00Z")
    latest = _rank(old, rev("a--2", "2026-12-02T00:00:00Z", image="acr.io/app:latest"))[0]
    assert any("no fixed tag" in r for r in latest.reasons)
    zero = _rank(old, rev("a--2", "2026-12-02T00:00:00Z", replicas=(0, 3)))[0]
    assert any("scale to zero" in r for r in zero.reasons)


def test_a_single_difference_says_so_and_identical_revisions_rank_nothing():
    old = rev("a--1", "2026-12-01T00:00:00Z")
    only = _rank(old, rev("a--2", "2026-12-02T00:00:00Z", image="acr.io/app:2"))
    assert len(only) == 1 and "only difference" in only[0].reasons[-1]
    assert _rank(old, rev("a--2", "2026-12-02T00:00:00Z")) == []


def test_every_suspect_has_a_reason_and_a_bounded_score():
    old = rev("a--1", "2026-12-01T00:00:00Z", env=[{"name": "K", "secretRef": "s"}])
    new = rev("a--2", "2026-12-02T00:00:00Z", image="other.io/x", cpu="0.1", replicas=(0, 1),
              env=[{"name": "K", "secretRef": "t"}], probes=[{"type": "Liveness", "httpGet": {"path": "/", "port": 1}}])
    for s in _rank(old, new):
        assert s.reasons and 0 <= s.score <= 100 and s.level in ("high", "medium", "low")


def test_the_report_lists_where_to_look_first():
    old = rev("a--1", "2026-12-01T00:00:00Z")
    new = rev("a--2", "2026-12-02T00:00:00Z", image="acr.io/app:2")
    pair = revdiff.Pair(old, new, "test")
    text = revdiff.report_text("a", pair, revdiff.diff_revisions(old, new))
    assert "Where to look first" in text and "1. image" in text


# ---- the screen
from test_ui import make_app, run, wait_until  # noqa: E402
from textual.widgets import DataTable  # noqa: E402

from acapilot.ui.revdiff import RevDiffScreen  # noqa: E402


def test_t_ranks_the_differences_and_shows_the_top_suspect():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(180, 46)) as pilot:
            assert await wait_until(pilot, lambda: app.screen.query_one("#apps", DataTable).row_count > 0)
            app_id = next(i for i, s in app.az.scenario.items() if s == "revfail")
            table = app.screen.query_one("#apps", DataTable)
            table.move_cursor(row=table.get_row_index(app_id))
            await pilot.press("D")
            assert await wait_until(pilot, lambda: isinstance(app.screen, RevDiffScreen) and app.screen.pair)
            assert any(label == "Top suspect" for label, *_ in app.screen.info_rows())
            await pilot.press("t")
            assert await wait_until(
                pilot, lambda: app.screen.ranked and app.screen.query_one("#diff", DataTable).row_count > 1)
            await pilot.press("t")
            assert not app.screen.ranked
    run(scenario)
