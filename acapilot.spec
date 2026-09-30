# -*- mode: python ; coding: utf-8 -*-
"""Reproducible PyInstaller build for acapilot.

Usage (from repo root):
    pyinstaller acapilot.spec

Produces a single-file console executable: dist/acapilot(.exe)

No package resources (no .tcss/.png/.svg) exist in src/acapilot — all
Textual styling is inline Python (see ui/app.py CSS string) — so no extra
`datas=[...]` entries are needed today. If binary assets are added later,
list them here explicitly and re-run this build.
"""
from PyInstaller.utils.hooks import collect_all

block_cipher = None

# Textual ships its own PyInstaller hook data (fonts/metadata); pull it in
# explicitly so nothing is missed across PyInstaller/Textual version bumps.
textual_datas, textual_binaries, textual_hidden = collect_all("textual")

a = Analysis(
    ["entry_point.py"],
    pathex=["../src"],
    binaries=textual_binaries,
    datas=textual_datas,
    hiddenimports=textual_hidden + [
        "acapilot",
        "acapilot.cli",
        "acapilot.azure",
        "acapilot.config",
        "acapilot.inventory_cache",
        "acapilot.logs",
        "acapilot.models",
        "acapilot.terminal",
        "acapilot.debug",
        "acapilot.mock",
        "acapilot.util",
        "acapilot.updates",
        "acapilot.diagnose",
        "acapilot.compare",
        "acapilot.crash",
        "acapilot.doctor",
        "acapilot.evidence",
        "acapilot.branding",
        "acapilot.constants",
        "acapilot.ui",
        "acapilot.ui.app",
        "acapilot.ui.apps",
        "acapilot.ui.chrome",
        "acapilot.ui.describe",
        "acapilot.ui.detail",
        "acapilot.ui.compare",
        "acapilot.ui.diagnose",
        "acapilot.ui.logs",
        "acapilot.ui.modals",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    cipher=block_cipher,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="acapilot",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
