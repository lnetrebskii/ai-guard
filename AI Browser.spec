# -*- mode: python ; coding: utf-8 -*-

import os
from pathlib import Path


version = (Path(SPECPATH) / "VERSION").read_text(encoding="utf-8").strip()


analysis = Analysis(
    ["mac_app.py"],
    datas=[(f"extension/{name}", "extension") for name in ("manifest.json", "rules.json", "worker.js")],
)
archive = PYZ(analysis.pure)
executable = EXE(
    archive, analysis.scripts, [], exclude_binaries=True,
    name="ai-guard", console=True, upx=False,
    codesign_identity=os.getenv("AI_GUARD_SIGNING_IDENTITY") or None,
)
files = COLLECT(executable, analysis.binaries, analysis.datas, name="ai-guard", upx=False)
app = BUNDLE(
    files,
    name="AI Browser.app",
    bundle_identifier="com.lnetrebskii.aiguard.browser",
    info_plist={
        "CFBundleDisplayName": "AI Browser",
        "CFBundleName": "AI Browser",
        "CFBundleShortVersionString": version,
        "CFBundleVersion": os.getenv("AI_GUARD_BUILD_NUMBER", "1"),
        "LSMinimumSystemVersion": "14.0",
        "CFBundleURLTypes": [{
            "CFBundleURLName": "Web links",
            "CFBundleTypeRole": "Viewer",
            "LSHandlerRank": "Alternate",
            "CFBundleURLSchemes": ["http", "https"],
        }],
    },
)
