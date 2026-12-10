# -*- mode: python ; coding: utf-8 -*-
"""Reproducible PyInstaller build for acapilot.

Usage (from repo root):
    pyinstaller acapilot.spec

Produces a single-file console executable: dist/acapilot(.exe)

The SVG is editable source art; the ICO is applied to the Windows executable
at build time and is not a runtime package resource.
"""
import os

from PyInstaller.utils.hooks import collect_all

block_cipher = None

# Textual ships its own PyInstaller hook data (fonts/metadata); pull it in
# explicitly so nothing is missed across PyInstaller/Textual version bumps.
textual_datas, textual_binaries, textual_hidden = collect_all("textual")

a = Analysis(
    [os.path.join(SPECPATH, "entry_point.py")],  # noqa: F821 - SPECPATH is defined by PyInstaller
    # SPECPATH is the folder holding this spec (the repo root), so the build works from any working directory.
    pathex=[os.path.join(SPECPATH, "src")],  # noqa: F821
    binaries=textual_binaries,
    datas=textual_datas,
    hiddenimports=textual_hidden + [
        "acapilot",
        "acapilot.cli",
        "acapilot.ca_bundle",
        "acapilot.imagepin",
        "acapilot.glyphs",
        "acapilot.loganalytics",
        "acapilot.detectors",
        "acapilot.azure",
        "acapilot.backend",
        "acapilot.ai",
        "acapilot.config",
        "acapilot.audit",
        "acapilot.governance",
        "acapilot.insights",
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
        "acapilot.handoff",
        "acapilot.executors",
        "acapilot.revdiff",
        "acapilot.stall",
        "acapilot.crash",
        "acapilot.masking",
        "acapilot.shapes",
        "acapilot.doctor",
        "acapilot.evidence",
        "acapilot.branding",
        "acapilot.constants",
        "acapilot.ui",
        "acapilot.ui.audit",
        "acapilot.ui.app",
        "acapilot.ui.apps",
        "acapilot.ui.chrome",
        "acapilot.ui.describe",
        "acapilot.ui.detail",
        "acapilot.ui.compare",
        "acapilot.ui.handoff",
        "acapilot.ui.revdiff",
        "acapilot.ui.diagnose",
        "acapilot.ui.insights",
        "acapilot.ui.logs",
        "acapilot.ui.modals",
        "acapilot.ui.restart",
        "acapilot.ui.operations",
        "acapilot.envedit",
        "acapilot.logreport",
        "acapilot.ui.logsearch",
        "acapilot.ui.columns",
        "acapilot.ui.commands",
        "acapilot.ui.freshness",
        "acapilot.viewstate",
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
    icon=os.path.join(SPECPATH, "assets", "acapilot.ico"),  # noqa: F821 - defined by PyInstaller
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
