#!/bin/sh
set -eu

cd -- "$(dirname -- "$0")"
architecture=$(uname -m)
output="dist/$architecture"
export PYINSTALLER_CONFIG_DIR="${PYINSTALLER_CONFIG_DIR:-$PWD/build/cache}"
identity=${AI_GUARD_SIGNING_IDENTITY:-}
notary_profile=${AI_GUARD_NOTARY_PROFILE:-}
if [ -n "$notary_profile" ] && [ -z "$identity" ]; then
    printf '%s\n' 'Нотарификация требует сертификат Developer ID Application.' >&2
    exit 1
fi

uv run --no-project --python 3.13 \
    --with 'pyinstaller==6.22.3' \
    --with 'playwright>=1.51,<2' \
    --with 'pyobjc-framework-Cocoa' \
    pyinstaller --noconfirm --distpath "$output" 'AI Browser.spec'

app="$output/AI Browser.app"
zip="$output/AI-Browser-macOS-$architecture.zip"
if [ -n "$identity" ]; then
    driver="$app/Contents/Frameworks/playwright/driver/node"
    /usr/bin/codesign --force --options runtime --timestamp --sign "$identity" \
        --entitlements driver-entitlements.plist "$driver"
    /usr/bin/codesign --force --options runtime --timestamp --sign "$identity" "$app"
fi
/usr/bin/codesign --verify --deep --strict "$app"
/usr/bin/ditto -c -k --keepParent "$app" "$zip"
if [ -n "$notary_profile" ]; then
    /usr/bin/xcrun notarytool submit "$zip" --keychain-profile "$notary_profile" --wait
    /usr/bin/xcrun stapler staple "$app"
    /usr/bin/ditto -c -k --keepParent "$app" "$zip"
    /usr/sbin/spctl --assess --type execute "$app"
fi
/usr/bin/shasum -a 256 "$zip"
