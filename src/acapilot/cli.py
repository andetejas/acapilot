"""Command line entry point: flags, config file, debug log, then the UI."""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys

from . import __version__, branding, debug, glyphs
from . import config as config_mod


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="acapilot", description=f"{branding.APP_NAME} — {branding.TAGLINE}",
                                epilog=("Commands: acapilot doctor · acapilot report · acapilot audit · "
                                        "acapilot fix-certs · acapilot export-ca"))
    p.add_argument("-e", "--env", help="start filtered to environments containing this text")
    p.add_argument("-s", "--subscription", action="append", default=[],
                   help="subscription id or name to include (repeatable, default: all)")
    p.add_argument("--refresh", type=int, help="auto-refresh seconds (default 30, minimum 10)")
    p.add_argument("--parallel", type=int, help="parallel Azure API calls (default 4, maximum 32)")
    p.add_argument("--shell", help="command used by the shell action (default sh)")
    p.add_argument("--exec", dest="exec_mode", choices=("auto", "window", "inline"),
                   help="where a shell opens: auto (new tab, else here), window, inline")
    p.add_argument("--logs", choices=("auto", "rest", "la", "az"),
                   help="log source: auto (REST, then Log Analytics, then az CLI), rest, la (Log Analytics only), "
                        "or az")
    p.add_argument("--glyphs", choices=("auto", "unicode", "safe"),
                   help="chart and border characters: safe works in every Windows console font (auto: safe on Windows)")
    p.add_argument("--theme", choices=tuple(branding.PRESETS),
                   help="colour preset: default, high-contrast or mono (default: mono when NO_COLOR is set)")
    p.add_argument("--ca-bundle", help="PEM CA bundle for enterprise/private TLS certificates")
    p.add_argument("--update-source", help="Chocolatey source (name or URL) of the internal feed to check for updates")
    p.add_argument("--fresh", action="store_true",
                   help="start with a clean view: do not restore or save the remembered filters, sort and selection")
    p.add_argument("--no-update-check", action="store_true", help="do not look for a newer version at startup")
    p.add_argument("--read-only", action="store_true",
                   help="block restarts, shells and secret values everywhere")
    p.add_argument("--config", help=f"config file (default {config_mod.default_path()})")
    p.add_argument("--write-config", action="store_true",
                   help="write a starter config file and exit")
    p.add_argument("--debug", nargs="?", const="", metavar="PATH",
                   help=f"write a debug log (default {debug.default_path()})")
    p.add_argument("--mock", action="store_true", help="use fake data, no Azure needed")
    p.add_argument("--doctor", action="store_true",
                   help="check Azure CLI, sign-in, network, config and updates, then exit (same as: acapilot doctor)")
    p.add_argument("--live", action="store_true",
                   help="with doctor: read one real app (GET only) and compare Azure's answers with the demo data")
    p.add_argument("--app", metavar="NAME", default="",
                   help="with doctor --live: the app to read (default: the first one)")
    p.add_argument("--shapes", metavar="FILE", default="",
                   help="with doctor --live: write the field names and types seen (no values) to FILE")
    auth = p.add_mutually_exclusive_group()
    auth.add_argument("--login", action="store_true", help="run 'az login' and exit")
    auth.add_argument("--logout", action="store_true", help="run 'az logout' and exit")
    p.add_argument("--version", action="version", version=f"{branding.APP_NAME} {__version__}")
    return p


def resolve(args) -> config_mod.Config:
    """Config file first, command line flags on top."""
    cfg = config_mod.load(args.config)
    if args.env is not None:
        cfg.env = args.env
        cfg.env_forced = True   # plain attribute (not a config key): -e beats the remembered environment
    if args.subscription:
        cfg.subscriptions = args.subscription
    if args.refresh is not None:
        cfg.refresh = args.refresh
    if args.parallel is not None:
        cfg.parallel = args.parallel
    if args.shell is not None:
        cfg.shell = args.shell
    if args.exec_mode is not None:
        cfg.exec_mode = args.exec_mode
    if args.logs is not None:
        cfg.logs = args.logs
    if args.glyphs is not None:
        cfg.glyphs = args.glyphs
    if args.theme is not None:
        cfg.theme_preset = args.theme
    if args.ca_bundle is not None:
        cfg.ca_bundle = args.ca_bundle
    if args.update_source is not None:
        cfg.update_source = args.update_source
    if args.fresh:
        cfg.remember_view = False
    if args.no_update_check:
        cfg.check_updates = False
    if args.read_only:
        cfg.read_only = ["*"]
        cfg.show_secrets = False
    cfg.refresh = max(cfg.refresh, 10)
    cfg.parallel = max(1, min(cfg.parallel, 32))
    return cfg


def main(argv: list[str] | None = None) -> None:
    from . import crash
    crash.install_excepthook()
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["doctor"]:  # `acapilot doctor` reads better than a flag
        argv = ["--doctor", *argv[1:]]
    if argv[:1] == ["audit"]:
        sys.exit(_audit(argv[1:]))
    if argv[:1] == ["report"]:
        sys.exit(_report(argv[1:]))
    if argv[:1] == ["fix-certs"]:
        sys.exit(_fix_certs(argv[1:]))
    if argv[:1] == ["export-ca"]:
        _export_ca(argv[1:])
        return
    args = build_parser().parse_args(argv)
    if args.login or args.logout:
        _run_auth_command("login" if args.login else "logout")
        return
    if args.write_config:
        print(f"Config written to {config_mod.write_sample(args.config)}")
        return
    if args.debug is not None:
        print(f"Debug log: {debug.enable(args.debug or None)}")
    cfg = resolve(args)
    glyphs.configure(cfg.glyphs)
    if args.doctor:
        sys.exit(_doctor(args, cfg))
    branding.apply_theme(cfg.theme, cfg.theme_preset)

    if args.mock:
        from .mock import MockAzure
        az = MockAzure()
    else:
        try:
            from .azure import AzureClient
            az = AzureClient(cfg.ca_bundle or None, cfg.parallel)
            az.log_mode = cfg.logs
        except ImportError as exc:  # pragma: no cover
            sys.exit(f"Missing dependency ({exc.name}). Run:  pip install 'acapilot'")

    while True:
        from .ui.app import Acapilot
        app = Acapilot(az, cfg.env, cfg.subscriptions, cfg.refresh, cfg.parallel, cfg.shell,
                    args.mock, cfg.exec_mode, config=cfg)
        app.run()
        if not getattr(app, "theme_switch", ""):
            break
        _reload_ui(cfg, app.theme_switch)   # a theme was chosen inside the app: redraw with it, same sign-in
    if cfg.note:
        print(cfg.note)
    if app.return_code:
        sys.exit(app.return_code)


def _reload_ui(cfg, preset: str) -> None:
    """Apply a new theme and load the screens again, because they copy the colours when they are imported.

    Only the ui modules are dropped. The Azure client, the sign-in and the remembered filters and selection stay.
    """
    cfg.theme_preset = preset
    branding.apply_theme(cfg.theme, preset)
    for name in [m for m in sys.modules if m == "acapilot.ui" or m.startswith("acapilot.ui.")]:
        del sys.modules[name]


def _fix_certs(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="acapilot fix-certs", description=(
        "Make the az CLI trust the certificates Windows already trusts (for example a company proxy CA). "
        "Certificate verification stays on."))
    parser.add_argument("--check", action="store_true", help="only test; change nothing")
    parser.add_argument("--output", help="PEM destination (default: ~/.acapilot/ca-bundle.pem)")
    parser.add_argument("--config", help="config file to update (default: the standard location)")
    args = parser.parse_args(argv)
    from .ca_bundle import fix_certs
    return fix_certs(check_only=args.check, output=args.output, config_path=args.config)


def _report(argv: list[str]) -> int:
    """acapilot report APP: a postmortem draft (or --evidence for the evidence bundle) from a read-only snapshot."""
    p = argparse.ArgumentParser(prog="acapilot report",
                                description="Write a postmortem draft for one app from a read-only snapshot.")
    p.add_argument("app", help="container app name")
    p.add_argument("--evidence", action="store_true", help="write the evidence bundle instead of the postmortem draft")
    p.add_argument("--out", metavar="FILE", help="write to FILE instead of the screen (never overwrites)")
    p.add_argument("-s", "--subscription", action="append", default=[], help="subscription id or name (repeatable)")
    p.add_argument("-e", "--env", default="", help="environment name (or part of it) when several apps share the name")
    p.add_argument("--config", help="config file")
    p.add_argument("--ca-bundle", help="PEM CA bundle for enterprise/private TLS certificates")
    p.add_argument("--mock", action="store_true", help="use fake data, no Azure needed")
    args = p.parse_args(argv)
    cfg = config_mod.load(args.config)
    from . import handoff
    from .constants import APPS_QUERY
    from .models import AppInfo
    if args.mock:
        from .mock import MockAzure
        az = MockAzure()
    else:
        from .azure import AzureClient
        az = AzureClient(args.ca_bundle or cfg.ca_bundle or None, 2)
    try:
        subs = az.subscriptions()
        wanted = [x.lower() for x in args.subscription]
        ids = [s["subscriptionId"] for s in subs
               if not wanted or s["subscriptionId"].lower() in wanted or s.get("displayName", "").lower() in wanted]
        name = args.app.replace("'", "")
        rows = az.graph(f"{APPS_QUERY}| where name =~ '{name}'", ids)
    except Exception as exc:
        print(f"Could not list apps: {exc}", file=sys.stderr)
        return 1
    rows = [r for r in rows if str(r.get("name", "")).lower() == args.app.lower()
            and args.env.lower() in str(r.get("env", "")).lower()]
    if not rows:
        print(f"No app named {args.app!r} found.", file=sys.stderr)
        return 1
    if len(rows) > 1:
        found = ", ".join(sorted(str(r.get("env") or "-") for r in rows))
        print(f"{len(rows)} apps are named {args.app!r} (environments: {found}); use -e or -s to pick one.",
              file=sys.stderr)
        return 1
    names = getattr(cfg, "pipelines", None)
    snap = handoff.collect(az, AppInfo.from_graph(rows[0]), names if isinstance(names, dict) else {})
    text = handoff.bundle_text(snap) if args.evidence else handoff.postmortem_text(snap)
    if not args.out:
        print(text, end="")
        return 0
    try:
        with open(args.out, "x", encoding="utf-8") as handle:
            handle.write(text)
    except FileExistsError:
        print(f"{args.out} already exists; choose another name.", file=sys.stderr)
        return 1
    print(f"Wrote {args.out}")
    return 0


def _audit(argv: list[str]) -> int:
    from . import audit

    parser = argparse.ArgumentParser(prog="acapilot audit", description="Read the local action audit log.")
    parser.add_argument("--since", default="7d", help="time window: hours, days or weeks (default: 7d)")
    args = parser.parse_args(argv)
    try:
        rows = audit.read(audit.parse_duration(args.since))
    except (OSError, ValueError) as exc:
        sys.exit(f"Could not read the audit log: {type(exc).__name__}: {exc}")
    if not rows:
        print(f"No audit events in the last {args.since}.")
        return 0
    for row in rows:
        print(f"{row['timestamp']}  {row.get('actor', 'unknown')}  {row['action']}  "
              f"{row['outcome']}  {row['resource']}")
    return 0


def _export_ca(argv: list[str]) -> None:
    parser = argparse.ArgumentParser(prog="acapilot export-ca", description="Export Windows' trusted CA certificates.")
    parser.add_argument("--output", help="PEM destination (default: ~/.acapilot/ca-bundle.pem)")
    args = parser.parse_args(argv)
    from .ca_bundle import export_windows_ca_bundle

    try:
        path, count = export_windows_ca_bundle(args.output)
    except OSError as exc:
        sys.exit(f"Could not export Windows CA certificates: {exc}")
    print(f"Exported {count} trusted certificates to {path}")
    print(f"Set ca_bundle = '{path}' in your config, or pass --ca-bundle '{path}'.")


def _doctor(args, cfg) -> int:
    from . import doctor

    def make_client():
        if args.mock:
            from .mock import MockAzure
            return MockAzure()
        from .azure import AzureClient
        return AzureClient(cfg.ca_bundle or None, 2)
    return doctor.run(cfg, args.config, make_client, live=args.live, live_app=args.app, shapes_file=args.shapes)

def _run_auth_command(action: str) -> None:
    az = shutil.which("az")
    if not az:
        sys.exit("Azure CLI ('az') was not found on PATH. Install it, then run 'az login'.")
    try:
        result = subprocess.run([az, action], check=False)
    except OSError as exc:
        sys.exit(f"Could not run Azure CLI: {exc}")
    if result.returncode:
        sys.exit(f"'az {action}' failed with exit code {result.returncode}.")


if __name__ == "__main__":  # pragma: no cover
    main()
