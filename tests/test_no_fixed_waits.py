"""Guard: UI tests must wait for a condition, never for a fixed time.

Fixed `pilot.pause(<seconds>)` waits pass on a fast laptop and fail on slow Windows CI runners (this broke the
0.1.10-0.1.14 main builds). Use `await wait_until(pilot, lambda: ...)` from test_ui instead. The only allowed fixed
pause is a short settle before checking that something did NOT happen; mark it with `# settle:` and a reason.
"""
import pathlib
import re

FIXED = re.compile(r"pilot\.pause\(\s*(?!0\s*\))[0-9.]+\s*\)")   # pause(0) only yields to the event loop


def test_no_fixed_pauses_in_ui_tests():
    offenders = []
    for path in sorted(pathlib.Path(__file__).parent.glob("test_*.py")):
        if path.name == pathlib.Path(__file__).name:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if FIXED.search(line) and "# settle:" not in line:
                offenders.append(f"{path.name}:{number}: {line.strip()}")
    assert not offenders, ("Replace fixed waits with wait_until(pilot, condition) (or mark a negative-check settle "
                           "with '# settle: <reason>'):\n" + "\n".join(offenders))


TYPING = re.compile(r"pilot\.press\(\s*\*")


def test_typing_goes_through_type_into():
    """`pilot.press(*"text")` right after opening a box races with focus on slow runners (the keys land in another
    widget). Use `await type_into(pilot, "#input-id", "text")` from test_ui, which waits for focus and the value."""
    offenders = []
    for path in sorted(pathlib.Path(__file__).parent.glob("test_*.py")):
        if path.name == pathlib.Path(__file__).name:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if TYPING.search(line) and "def type_into" not in line:
                offenders.append(f"{path.name}:{number}: {line.strip()}")
    allowed = {"test_ui.py"}   # the helper itself presses the keys after waiting for focus
    offenders = [o for o in offenders if o.split(":")[0] not in allowed or "await pilot.press(*[" not in o]
    assert not offenders, "Type with type_into(pilot, selector, text):\n" + "\n".join(offenders)


UNCHECKED = re.compile(r"^\s*await wait_until\(")


def test_every_wait_is_asserted():
    """A wait_until that times out silently lets the test go on and fail somewhere confusing; assert it."""
    offenders = [f"{p.name}:{n}: {line.strip()}"
                 for p in sorted(pathlib.Path(__file__).parent.glob("test_*.py"))
                 for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if UNCHECKED.search(line)]
    assert not offenders, "Write `assert await wait_until(...)`:\n" + "\n".join(offenders)


EXPIRING_TOASTS = re.compile(r"\bapp\._notifications\b")
SLEEP = re.compile(r"\basyncio\.sleep\(")


def test_no_expiring_toasts_or_sleeps_in_tests():
    """`app._notifications` only holds toasts that have not expired yet: on a slow runner the toast can be gone
    before the assert. Check the permanent `app.notification_history` (entries have `.text`) instead. And
    `asyncio.sleep(...)` is a fixed wait in disguise: use wait_until."""
    offenders = [f"{p.name}:{n}: {line.strip()}"
                 for p in sorted(pathlib.Path(__file__).parent.glob("*.py")) if p.name != pathlib.Path(__file__).name
                 for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
                 if EXPIRING_TOASTS.search(line) or SLEEP.search(line)]
    assert not offenders, ("Use app.notification_history instead of the expiring toast list, and wait_until "
                           "instead of asyncio.sleep:\n" + "\n".join(offenders))
