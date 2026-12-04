"""revdiff: pick two revisions and show what differs between their templates."""
from acapilot import compare, revdiff


def rev(name, created, healthy="Healthy", image="acr.io/app:1", env=None, cpu="0.5", replicas=(1, 3), probes=None):
    container = {"name": "app", "image": image, "resources": {"cpu": cpu, "memory": "1Gi"},
                 "env": env if env is not None else [{"name": "LOG_LEVEL", "value": "info"}],
                 "probes": probes or []}
    return {"name": name, "properties": {
        "createdTime": created, "healthState": healthy, "active": True,
        "template": {"containers": [container], "initContainers": None,
                     "scale": {"minReplicas": replicas[0], "maxReplicas": replicas[1], "rules": None}}}}


REVS = [rev("app--v1", "2026-12-01T10:00:00Z"), rev("app--v2", "2026-12-02T10:00:00Z", healthy="Unhealthy"),
        rev("app--v3", "2026-12-03T10:00:00Z", healthy="Unhealthy", image="acr.io/app:3")]


def test_default_pair_is_the_newest_against_the_last_healthy_one():
    pair = revdiff.pick_pair(REVS)
    assert pair.names == ("app--v1", "app--v3")
    assert "not healthy" in pair.reason and "last healthy" in pair.reason


def test_a_healthy_newest_revision_is_compared_with_the_one_before_it():
    revs = [rev("a--1", "2026-12-01T00:00:00Z"), rev("a--2", "2026-12-02T00:00:00Z")]
    pair = revdiff.pick_pair(revs)
    assert pair.names == ("a--1", "a--2") and "one before it" in pair.reason


def test_without_any_healthy_revision_it_uses_the_previous_one_and_says_so():
    revs = [rev("a--1", "2026-12-01T00:00:00Z", healthy="Unhealthy"), rev("a--2", "2026-12-02T00:00:00Z", healthy=None)]
    pair = revdiff.pick_pair(revs)
    assert pair.names == ("a--1", "a--2") and "no healthy revision" in pair.reason


def test_one_revision_gives_no_pair():
    assert revdiff.pick_pair([rev("a--1", "2026-12-01T00:00:00Z")]) is None
    assert revdiff.pick_pair([]) is None
    assert revdiff.pick_pair(None) is None


def test_pair_for_a_selected_revision_and_stepping():
    assert revdiff.pair_for(REVS, "app--v2").names == ("app--v1", "app--v2")
    assert revdiff.pair_for(REVS, "app--v1") is None           # the oldest has nothing before it
    assert revdiff.pair_for(REVS, "nope") is None
    pair = revdiff.pick_pair(REVS)                              # v1 -> v3
    assert revdiff.step_newer(REVS, pair).names == ("app--v2", "app--v3")
    assert revdiff.step_newer(REVS, revdiff.step_newer(REVS, pair)) is None     # never the newer revision itself
    assert revdiff.step_older(REVS, pair) is None               # v1 is the oldest
    assert revdiff.step_older(REVS, revdiff.step_newer(REVS, pair)).names == ("app--v1", "app--v3")


def test_diff_shows_image_scale_resources_and_env_changes():
    older = rev("a--1", "2026-12-01T00:00:00Z", image="acr.io/app:1", cpu="0.5", replicas=(1, 3),
                env=[{"name": "LOG_LEVEL", "value": "info"}, {"name": "OLD", "value": "x"}])
    newer = rev("a--2", "2026-12-02T00:00:00Z", image="acr.io/app:2", cpu="1.0", replicas=(2, 5),
                env=[{"name": "LOG_LEVEL", "value": "debug"}, {"name": "NEW", "value": "y"}])
    rows = {(r.area, r.item): r for r in revdiff.diff_revisions(older, newer) if r.differs}
    assert rows[("image", "image")].left == "acr.io/app:1" and rows[("image", "image")].right == "acr.io/app:2"
    assert rows[("resources", "cpu")].status == compare.CHANGED
    assert rows[("scale", "min replicas")].right == "2" and rows[("scale", "max replicas")].right == "5"
    assert rows[("env", "LOG_LEVEL")].right == "debug"
    assert rows[("env", "OLD")].status == compare.ONLY_LEFT and rows[("env", "NEW")].status == compare.ONLY_RIGHT
    assert revdiff.headline(list(rows.values())) == "image, resources, scale (2), env (3)"
    areas = {row.area for row in revdiff.diff_revisions(older, newer)}
    assert areas <= set(revdiff.AREAS)                  # nothing about ingress, identity, secrets or traffic


def test_secret_values_are_masked_and_secret_references_show_the_name_only():
    older = rev("a--1", "2026-12-01T00:00:00Z", env=[{"name": "DB_PASSWORD", "value": "hunter2-old"},
                                                     {"name": "KEY", "secretRef": "key-v1"}])
    newer = rev("a--2", "2026-12-02T00:00:00Z", env=[{"name": "DB_PASSWORD", "value": "hunter2-new"},
                                                     {"name": "KEY", "secretRef": "key-v2"}])
    rows = revdiff.diff_revisions(older, newer)
    text = revdiff.report_text("billing-api", revdiff.Pair(older, newer, "test"), rows)
    assert "hunter2" not in text
    assert "masked" in text and "secret: key-v1" in text and "secret: key-v2" in text


def test_identical_templates_say_so_and_name_what_is_not_covered():
    a, b = rev("a--1", "2026-12-01T00:00:00Z"), rev("a--2", "2026-12-02T00:00:00Z")
    rows = revdiff.diff_revisions(a, b)
    assert not any(row.differs for row in rows)
    text = revdiff.report_text("x", revdiff.Pair(a, b, "t"), rows)
    assert "same image" in text and "traffic change" in text
    assert revdiff.headline(rows) == "no differences in the template"


def test_revisions_with_null_parts_do_not_break_the_diff():
    bare = {"name": "a--1", "properties": {"createdTime": "2026-12-01T00:00:00Z", "template": None}}
    other = {"name": "a--2", "properties": None}
    assert revdiff.diff_revisions(bare, other) is not None
    assert revdiff.pick_pair([bare, other]).names[1] in ("a--1", "a--2")


def test_swap_turns_one_sided_rows_around():
    older = rev("a--1", "2026-12-01T00:00:00Z", env=[{"name": "OLD", "value": "x"}])
    newer = rev("a--2", "2026-12-02T00:00:00Z", env=[{"name": "NEW", "value": "y"}])
    rows = revdiff.swap(revdiff.diff_revisions(older, newer))
    by_item = {r.item: r for r in rows}
    assert by_item["OLD"].status == compare.ONLY_RIGHT and by_item["NEW"].status == compare.ONLY_LEFT


# ---- the screen
import pytest  # noqa: E402
from test_ui import make_app, run, wait_until  # noqa: E402
from textual.widgets import DataTable  # noqa: E402

from acapilot.ui.detail import AppScreen  # noqa: E402
from acapilot.ui.revdiff import RevDiffScreen  # noqa: E402


def _open_app(app, pilot, wanted):
    async def go():
        assert await wait_until(pilot, lambda: app.screen.query_one("#apps", DataTable).row_count > 0)
        app_id = next(i for i, s in app.az.scenario.items() if s == wanted)
        table = app.screen.query_one("#apps", DataTable)
        table.move_cursor(row=table.get_row_index(app_id))
        await pilot.press("enter")
        assert await wait_until(pilot, lambda: isinstance(app.screen, AppScreen) and not any(
            k.value == "__loading__" for k in app.screen.query_one("#replicas", DataTable).rows))
        return app_id
    return go()


def test_d_on_the_apps_list_compares_the_failed_revision_with_the_last_good_one():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(180, 46)) as pilot:
            assert await wait_until(pilot, lambda: app.screen.query_one("#apps", DataTable).row_count > 0)
            app_id = next(i for i, s in app.az.scenario.items() if s == "revfail")
            table = app.screen.query_one("#apps", DataTable)
            table.move_cursor(row=table.get_row_index(app_id))
            await pilot.press("D")
            assert await wait_until(pilot, lambda: isinstance(app.screen, RevDiffScreen) and app.screen.pair)
            assert "not healthy" in app.screen.pair.reason and "last healthy" in app.screen.pair.reason
    run(scenario)


def test_d_on_a_revision_row_compares_it_with_the_one_before():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(180, 46)) as pilot:
            app_id = await _open_app(app, pilot, "revfail")
            await pilot.press("D")
            assert await wait_until(pilot, lambda: isinstance(app.screen, RevDiffScreen) and app.screen.pair)
            screen = app.screen
            assert screen.pair.names[0] != screen.pair.names[1]
            assert "created before it" in screen.pair.reason       # the cursor was on the newest revision's row
            image = next(r for r in screen.rows if r.area == "image" and r.differs)
            assert image.left != image.right and image.status == compare.CHANGED
            shown = {key.value for key in screen.query_one("#diff", DataTable).rows}
            assert "area-image" in shown
            await pilot.press("s")
            assert await wait_until(pilot, lambda: screen.flipped)
            await pilot.press("a")
            assert await wait_until(pilot, lambda: screen.show_all)
            await pilot.press("left_square_bracket")        # only two revisions: nothing older
            assert await wait_until(pilot, lambda: any("no older revision" in n.text for n in app.notification_history))
            await pilot.press("escape")
            assert await wait_until(pilot, lambda: isinstance(app.screen, AppScreen))
            assert app_id in app.az.scenario
    run(scenario)


def test_an_app_with_one_revision_says_there_is_nothing_to_compare():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(180, 46)) as pilot:
            await _open_app(app, pilot, "up")
            await pilot.press("D")
            assert await wait_until(pilot, lambda: isinstance(app.screen, RevDiffScreen) and app.screen.loaded)
            assert app.screen.pair is None
            assert await wait_until(pilot, lambda: app.screen.query_one("#diff", DataTable).row_count == 1)
    run(scenario)


def test_the_diff_verb_and_its_aliases_are_known_commands():
    from acapilot.ui import commands
    for word in ("diff", "changed", "what"):
        assert commands.parse(f":{word} billing-api").verb == "diff"
    assert "diff" in commands.APP_VERBS


@pytest.mark.parametrize("flag", [False, True])
def test_the_diff_screen_works_when_azure_sends_nulls(flag):
    from acapilot.mock import MockAzure

    async def scenario():
        app = make_app()
        app.az = MockAzure(azure_nulls=flag)
        async with app.run_test(size=(180, 46)) as pilot:
            await _open_app(app, pilot, "revfail")
            await pilot.press("D")
            assert await wait_until(pilot, lambda: isinstance(app.screen, RevDiffScreen) and app.screen.pair)
            assert not any(n.severity == "error" for n in app.notification_history)
    run(scenario)
