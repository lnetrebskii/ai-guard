# -*- mode: python ; coding: utf-8 -*-

import os


analysis = Analysis(["mac_app.py"])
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
        "CFBundleShortVersionString": "0.1.0",
        "CFBundleVersion": "1",
        "LSMinimumSystemVersion": "14.0",
        "CFBundleURLTypes": [{
            "CFBundleURLName": "Web links",
            "CFBundleTypeRole": "Viewer",
            "LSHandlerRank": "Alternate",
            "CFBundleURLSchemes": ["http", "https"],
        }],
    },
)
