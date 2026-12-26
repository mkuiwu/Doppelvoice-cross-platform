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

DRIVERS="$APP/Contents/Resources/doppelvoice/resources/drivers"
for file in LICENSE LICENSE-MIT.txt NOTICE THIRD_PARTY_LICENSES.md; do
    [[ -f "$APP/Contents/Resources/$file" ]] || { echo "License notice missing: $file" >&2; exit 1; }
done
[[ -f "$DRIVERS/source/BlackHole/LICENSE" && -f "$DRIVERS/source/adelvo/build_installer.sh" ]] || {
    echo "Bundled driver Corresponding Source missing" >&2; exit 1;
}
echo "6c5f888ff319fd7e486a91e8ce24f41a12f3d61bbf00ef46809362ad02ef6f93  $DRIVERS/MixDeskX-AudioDrivers-2.0.1.pkg" | shasum -a 256 -c >/dev/null
echo "429cf9151efa0024d0948553ce81332cc5df84c8e131af19138d444ec1bcb52d  $DRIVERS/MixDeskX-AudioDrivers-2.0.1-Uninstall.pkg" | shasum -a 256 -c >/dev/null

if codesign --verify --strict "$APP" 2>/dev/null; then
    echo "codesign: valid"
    codesign --display --verbose=4 "$APP" 2>&1 | sed -n '1,12p'
else
    echo "codesign: unsigned development artifact"
fi
echo "bundle: valid ($bundle_id)"
