"""Log viewer: search, level chips, pause badge, readable JSON, jump to a time, masked markdown copy."""
import re

from rich.text import Text
from test_ui import make_app, run, wait_until
from textual.widgets import DataTable, Input, Log, Static

from acapilot import glyphs
from acapilot.logs import badge
from acapilot.ui.logs import LogScreen

SECRET = "hunter2-very-secret"


def _quiet_streams(app):
    """The mock stream stamps lines with the wall clock; tests feed their own fixed lines instead."""
    app.az.log_stream = lambda *a, **k: (iter(()), lambda: None, "Log Analytics, ~2-5 min delay")
    app.az.system_stream = lambda *a, **k: (iter(()), lambda: None, "test")


async def open_logs(app, pilot):
    _quiet_streams(app)
    assert await wait_until(pilot, lambda: app.screen.query_one("#apps", DataTable).row_count > 0), "apps never loaded"
    await pilot.press("l")
    assert await wait_until(pilot, lambda: isinstance(app.screen, LogScreen)), "log screen never opened"
    screen = app.screen
    assert await wait_until(pilot, lambda: any(lvl == "meta" for _t, lvl, _s in screen.history))
    return screen


def feed(screen, rows):
    """rows: (utc timestamp, level, message). Appears as an app line with a badge, like the real stream."""
    for stamp, level, message in rows:
        line = badge("app", "OUT")
        line.append_text(Text(f"{stamp} {message}"))
        screen._write(line, level, "app")


def stamps(n, start_minute=30, hour=4):
    for i in range(n):
        total = hour * 60 + start_minute + i
        yield f"2026-01-01 {total // 60:02d}:{total % 60:02d}:00"


async def fed(pilot, screen, rows):
    rows = list(rows)
    before = screen.n_all
    feed(screen, rows)
    log = screen.query_one("#log", Log)
    assert await wait_until(pilot, lambda: screen.n_all >= before + len([r for r in rows if r[1] != "meta"]))
    want = len(log.lines)
    assert await wait_until(pilot, lambda: len(log.lines) >= want and not screen._pending)


def status(screen):
    return str(screen.query_one("#crumbs", Static).content)


def chips(screen):
    return str(screen.query_one("#chips", Static).content)


async def type_in_box(pilot, screen, text, mode_key="slash"):
    await pilot.press(mode_key)
    assert await wait_until(pilot, lambda: screen.query_one("#box", Input).display and screen.focused is not None
                            and screen.focused.id == "box")
    box = screen.query_one("#box", Input)
    box.value = ""
    await pilot.press(*[("space" if c == " " else c) for c in text])
    assert await wait_until(pilot, lambda: box.value == text)
    return box


def test_search_highlights_and_n_steps_through_matches():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen = await open_logs(app, pilot)
            rows = [(ts, "info", f"request {i} ok") for i, ts in enumerate(stamps(150))]
            for at in (20, 70, 130):
                rows[at] = (rows[at][0], "info", f"request {at} Timeout talking to billing")
            await fed(pilot, screen, rows)
            log = screen.query_one("#log", Log)
            await type_in_box(pilot, screen, "timeout")
            await pilot.press("enter")
            assert await wait_until(pilot, lambda: "match 3/3" in status(screen)), status(screen)
            assert not screen.query_one("#box", Input).display
            lit = Text("2026-01-01 04:50:00 a Timeout b")
            screen.highlighter.highlight(lit)
            assert any("black on" in str(span.style) and (span.start, span.end) == (22, 29)
                       for span in lit.spans), lit.spans
            hits = [i for i, line in enumerate(log.lines) if "Timeout" in line]
            assert len(hits) == 3
            for pos in (1, 2, 3):
                line = hits[pos - 1]
                await pilot.press("n")
                assert await wait_until(pilot, lambda pos=pos: f"match {pos}/3" in status(screen)), status(screen)
                in_view = lambda line=line: log.scroll_y <= line <= log.scroll_y + log.size.height  # noqa: E731
                assert await wait_until(pilot, in_view), (line, log.scroll_y)
            await pilot.press("N")
            assert await wait_until(pilot, lambda: "match 2/3" in status(screen))
            assert screen._held and not log.auto_scroll, "jumping pauses following"
    run(scenario)


def test_bad_regex_toasts_and_escape_closes_only_the_box():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen = await open_logs(app, pilot)
            await type_in_box(pilot, screen, "re:(")
            await pilot.press("enter")
            assert await wait_until(pilot, lambda: any("regular expression" in n.text
                                                       for n in app.notification_history))
            assert screen._query is None and screen.query_one("#box", Input).display
            await pilot.press("escape")
            assert await wait_until(pilot, lambda: not screen.query_one("#box", Input).display)
            assert app.screen is screen, "esc in the box must not leave the log"
    run(scenario)


def test_ampersand_filters_lines_and_empty_input_clears():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen = await open_logs(app, pilot)
            await fed(pilot, screen, [(ts, "info", f"{'cart' if i % 3 == 0 else 'user'} event {i}")
                                      for i, ts in enumerate(stamps(30))])
            log = screen.query_one("#log", Log)
            await type_in_box(pilot, screen, "&cart")
            await pilot.press("enter")
            assert await wait_until(pilot, lambda: log.lines and all("cart" in line for line in log.lines))
            assert len(log.lines) == 10 and "filter: cart" in status(screen)
            assert "cart" in screen._visible_text() and "user" not in screen._visible_text()
            await pilot.press("slash")
            assert await wait_until(pilot, lambda: screen.query_one("#box", Input).value == "&cart")
            screen.query_one("#box", Input).value = ""
            await pilot.press("enter")
            assert await wait_until(pilot, lambda: any("user" in line for line in log.lines))
            assert "filter" not in status(screen)
    run(scenario)


def test_chips_count_levels_and_stay_in_sync_with_e():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen = await open_logs(app, pilot)
            ts = list(stamps(12))
            rows = ([(ts[i], "info", f"info-{i}") for i in range(6)]
                    + [(ts[6 + i], "error", f"error-{i}") for i in range(3)]
                    + [(ts[9 + i], "warn", f"warn-{i}") for i in range(2)]
                    + [(ts[11], "debug", "debug-0")])
            await fed(pilot, screen, rows)
            assert await wait_until(pilot, lambda: "[1 ALL 12]" in chips(screen)), chips(screen)
            text = chips(screen)
            assert "[2 ERR 3]" in text and "[3 WARN 2]" in text and "[4 INFO 7]" in text and "(debug 1)" in text, text
            log = screen.query_one("#log", Log)

            def only(token):
                shown = [ln for ln in log.lines if re.search(r"(info|error|warn|debug)-\d", ln)]
                return bool(shown) and all(token in ln for ln in shown)
            await pilot.press("2")
            assert await wait_until(pilot, lambda: only("error-")) and screen.errors_only
            await pilot.press("e")
            assert await wait_until(pilot, lambda: screen.level_filter == "all" and len(log.lines) >= 12)
            await pilot.press("e")
            assert await wait_until(pilot, lambda: screen.level_filter == "error" and only("error-"))
            await pilot.press("4")
            assert await wait_until(pilot, lambda: screen.level_filter == "info" and not screen.errors_only)
            assert any("debug-0" in ln for ln in log.lines) and not any("error-" in ln for ln in log.lines)
            chip_bar = screen.query_one("#chips")
            start, _end, level = chip_bar.ranges[2]
            await pilot.click("#chips", offset=(start + 2, 0))
            assert await wait_until(pilot, lambda: screen.level_filter == "warn")
            assert level == "warn"
            assert await wait_until(pilot, lambda: only("warn-"))
            await pilot.press("1")
            assert await wait_until(pilot, lambda: screen.level_filter == "all")
    run(scenario)


def test_scrolling_away_pauses_with_a_badge_and_end_resumes():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen = await open_logs(app, pilot)
            await fed(pilot, screen, [(ts, "info", f"line {i}") for i, ts in enumerate(stamps(150))])
            log = screen.query_one("#log", Log)
            assert await wait_until(pilot, lambda: log.max_scroll_y > 0 and log.scroll_y >= log.max_scroll_y - 1)
            assert "paused" not in status(screen), "following at the bottom is not a pause"
            for key in ("end", "G"):
                log.scroll_to(y=0, animate=False)
                assert await wait_until(pilot, lambda: "|| paused - End to follow" in status(screen)), status(screen)
                await fed(pilot, screen, [("2026-01-01 08:00:00", "info", "late 1"),
                                          ("2026-01-01 08:00:01", "info", "late 2"),
                                          ("2026-01-01 08:00:02", "info", "late 3")])
                assert await wait_until(pilot, lambda: "|| paused - 3 new - End to follow" in status(screen)), \
                    status(screen)
                assert log.scroll_y < log.max_scroll_y - 10, "the view must not jump while paused"
                await pilot.press(key)
                assert await wait_until(pilot, lambda: "paused" not in status(screen)), status(screen)
                assert await wait_until(pilot, lambda: log.scroll_y >= log.max_scroll_y - 1)
                assert log.auto_scroll and not screen._held
    run(scenario)


def test_f_pauses_and_resumes_by_hand():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen = await open_logs(app, pilot)
            await fed(pilot, screen, [(ts, "info", f"line {i}") for i, ts in enumerate(stamps(10))])
            await pilot.press("f")
            assert await wait_until(pilot, lambda: "paused" in status(screen))
            await pilot.press("f")
            assert await wait_until(pilot, lambda: "paused" not in status(screen) and not screen._held)
    run(scenario)


def test_j_shows_json_lines_readable_but_copies_the_original():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen = await open_logs(app, pilot)
            raw = '{"level":"error","msg":"db down","code":5}'
            await fed(pilot, screen, [("2026-01-01 04:30:00", "error", raw)])
            log = screen.query_one("#log", Log)
            assert any(ln.endswith(raw) for ln in log.lines)
            await pilot.press("J")
            assert await wait_until(pilot, lambda: any(ln.endswith("ERROR db down code=5") for ln in log.lines))
            assert not any(raw in ln for ln in log.lines)
            assert raw in screen._visible_text()
            await pilot.press("y")
            assert await wait_until(pilot, lambda: raw in (app._clipboard or ""))
            await pilot.press("J")
            assert await wait_until(pilot, lambda: any(ln.endswith(raw) for ln in log.lines))
    run(scenario)


def test_t_jumps_to_a_time_in_ist():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen = await open_logs(app, pilot)
            # 04:30 UTC is 10:00 IST; one line a minute
            await fed(pilot, screen, [(ts, "info", f"minute {i}") for i, ts in enumerate(stamps(150))])
            log = screen.query_one("#log", Log)
            await type_in_box(pilot, screen, "99:99", "t")
            await pilot.press("enter")
            assert await wait_until(pilot, lambda: any("Type a time" in n.text for n in app.notification_history))
            assert screen.query_one("#box", Input).display
            screen.query_one("#box", Input).value = ""
            await pilot.press(*"1115")
            await pilot.press("enter")
            target = next(i for i, ln in enumerate(log.lines) if "2026-01-01 05:45:00" in ln)
            assert await wait_until(pilot, lambda: abs(log.scroll_y + log.size.height // 2 - target) <= 1), \
                (log.scroll_y, target)
            assert screen._held and not screen.query_one("#box", Input).display
            assert any("11:15:00 IST" in n.text for n in app.notification_history)
    run(scenario)


def test_capital_y_copies_masked_markdown_and_plain_y_stays_raw():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen = await open_logs(app, pilot)
            ts = list(stamps(4))
            await fed(pilot, screen, [(ts[0], "info", "started"), (ts[1], "error", f"login failed password={SECRET}"),
                                      (ts[2], "warn", "slow"), (ts[3], "error", "boom")])
            await pilot.press("Y")
            assert await wait_until(pilot, lambda: "Logs:" in (app._clipboard or "")), app._clipboard
            md = app._clipboard
            assert SECRET not in md and "Masked: yes" in md
            assert screen.target.name in md and screen.replica in md and "Log Analytics, ~2-5 min delay" in md
            assert "01 Jan 10:00:00 - 10:03:00 IST" in md, md
            assert "total 4" in md and "error 2" in md and "warn 1" in md and "info 1" in md
            assert "Filters" not in md and "started" in md
            await pilot.press("2")
            assert await wait_until(pilot, lambda: screen.level_filter == "error")
            await pilot.press("Y")
            assert await wait_until(pilot, lambda: "level: errors only" in (app._clipboard or "")), app._clipboard
            assert "started" not in app._clipboard and "total 2" in app._clipboard
            await pilot.press("1")
            await pilot.press("y")
            assert await wait_until(pilot, lambda: SECRET in (app._clipboard or "")), "plain y stays unmasked"
    run(scenario)


def test_keys_typed_in_the_box_are_text_not_commands():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen = await open_logs(app, pilot)
            await fed(pilot, screen, [(ts, "info", f"line {i}") for i, ts in enumerate(stamps(150))])
            log = screen.query_one("#log", Log)
            before = log.scroll_y
            word = "jkGntJYe1"
            box = await type_in_box(pilot, screen, word)
            assert box.value == word and screen.level_filter == "all" and not screen.humanize
            assert log.scroll_y == before and app.screen is screen
            await pilot.press("escape")
            assert await wait_until(pilot, lambda: not box.display)
    run(scenario)


def test_chips_and_pause_badge_use_only_drawable_characters():
    async def scenario():
        app = make_app(glyphs="safe")
        async with app.run_test(size=(160, 40)) as pilot:
            screen = await open_logs(app, pilot)
            await fed(pilot, screen, [(ts, "info", f"line {i}") for i, ts in enumerate(stamps(150))])
            await fed(pilot, screen, [("2026-01-01 08:00:00", "debug", "dbg")])
            screen.query_one("#log", Log).scroll_to(y=0, animate=False)
            assert await wait_until(pilot, lambda: "paused" in status(screen))
            for text in (chips(screen), status(screen)):
                assert all(glyphs.drawable(ch) for ch in text), [c for c in text if not glyphs.drawable(c)]
            assert "|| paused" in status(screen) and "[1 ALL" in chips(screen)
    run(scenario)


def test_jump_survives_a_late_scroll_to_end():
    """On a slow runner Textual's own queued scroll-to-end can run after our jump; the jump must still win."""
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen = await open_logs(app, pilot)
            rows = [(ts, "info", f"request {i} ok") for i, ts in enumerate(stamps(150))]
            rows[20] = (rows[20][0], "info", "request 20 Timeout talking to billing")
            await fed(pilot, screen, rows)
            log = screen.query_one("#log", Log)
            await type_in_box(pilot, screen, "timeout")
            await pilot.press("enter")
            assert await wait_until(pilot, lambda: "match 1/1" in status(screen)), status(screen)
            real_scroll_to, late = log.scroll_to, []

            def scroll_to_then_late_end(*args, **kwargs):
                real_scroll_to(*args, **kwargs)
                if not late:   # once: a scroll-to-end that Textual queued earlier and runs after our jump
                    late.append(1)
                    log.call_after_refresh(lambda: log.scroll_end(animate=False))
            log.scroll_to = scroll_to_then_late_end
            await pilot.press("n")
            hit = next(i for i, line in enumerate(log.lines) if "Timeout" in line)
            assert await wait_until(pilot, lambda: log.scroll_y <= hit <= log.scroll_y + log.size.height), \
                (hit, log.scroll_y)
            await pilot.pause(0.3)
            assert log.scroll_y <= hit <= log.scroll_y + log.size.height, "a later scroll moved the view away"
    run(scenario)
