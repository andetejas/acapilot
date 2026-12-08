"""B: copy an evidence bundle for the selected app (read-only; the same text as `acapilot report --evidence`)."""
from __future__ import annotations

from .. import handoff
from ..models import AppInfo


def copy_bundle(app, target: AppInfo) -> None:
    """Read the app on a background thread, then copy the bundle. `app` is the running Textual app."""
    app.notify(f"Reading {target.name} for the evidence bundle...")
    az = app.az
    names = getattr(getattr(app, "config", None), "pipelines", None)
    names = names if isinstance(names, dict) else {}

    def work() -> None:
        try:
            text = handoff.bundle_text(handoff.collect(az, target, names))
        except Exception as exc:
            app.call_from_thread(app.notify, f"Could not build the bundle: {exc}", severity="error")
            return
        app.call_from_thread(app.copy_text, text, "evidence bundle")

    app.run_worker(work, thread=True, exit_on_error=False, group="handoff")
