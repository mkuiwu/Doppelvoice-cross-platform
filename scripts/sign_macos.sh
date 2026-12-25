#!/usr/bin/env bash
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
APP=${1:?usage: scripts/sign_macos.sh path/to/Doppelvoice.app}
IDENTITY=${MACOS_SIGNING_IDENTITY:?MACOS_SIGNING_IDENTITY is required for a signed build}
ENTITLEMENTS="$ROOT/macos/entitlements.plist"

[[ -d "$APP" ]] || { echo "App bundle not found: $APP" >&2; exit 1; }
[[ -f "$ENTITLEMENTS" ]] || { echo "Entitlements not found: $ENTITLEMENTS" >&2; exit 1; }

timestamp=(--timestamp=none)
if [[ "${MACOS_SIGNING_TIMESTAMP:-0}" == "1" ]]; then
    timestamp=(--timestamp)
fi

while IFS= read -r file; do
    if file "$file" | grep -q 'Mach-O'; then
        codesign --force --options runtime "${timestamp[@]}" --sign "$IDENTITY" "$file"
    fi
done < <(find "$APP/Contents" -type f -print0 | tr '\0' '\n' | sort -r)

codesign --force --options runtime "${timestamp[@]}" \
    --entitlements "$ENTITLEMENTS" \
    --sign "$IDENTITY" "$APP"
codesign --verify --verbose=4 --strict "$APP"
codesign --display --verbose=4 "$APP" 2>&1 | sed -n '1,12p'
