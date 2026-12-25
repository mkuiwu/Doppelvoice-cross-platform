#!/usr/bin/env bash
set -euo pipefail

APP=${1:?usage: scripts/verify_macos_bundle.sh path/to/Doppelvoice.app}
[[ -d "$APP" ]] || { echo "App bundle not found: $APP" >&2; exit 1; }
[[ -x "$APP/Contents/MacOS/Doppelvoice" ]] || { echo "App executable missing" >&2; exit 1; }

bundle_id=$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$APP/Contents/Info.plist")
[[ "$bundle_id" == "${MACOS_BUNDLE_IDENTIFIER:-com.mkuiwu.doppelvoice}" ]] || {
    echo "Unexpected bundle identifier: $bundle_id" >&2; exit 1;
}
file "$APP/Contents/MacOS/Doppelvoice" | grep -q 'Mach-O' || {
    echo "App executable is not a macOS Mach-O binary" >&2; exit 1;
}

if codesign --verify --strict "$APP" 2>/dev/null; then
    echo "codesign: valid"
    codesign --display --verbose=4 "$APP" 2>&1 | sed -n '1,12p'
else
    echo "codesign: unsigned development artifact"
fi
echo "bundle: valid ($bundle_id)"
