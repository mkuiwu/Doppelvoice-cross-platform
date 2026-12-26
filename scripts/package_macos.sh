#!/usr/bin/env bash
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$ROOT"
PYTHON=${PYTHON:-python3}
APP_VERSION=${APP_VERSION:-$($PYTHON - <<'PY'
import tomllib
from pathlib import Path
print(tomllib.loads(Path("pyproject.toml").read_text())['project']['version'])
PY
)}
APP_BUILD=${APP_BUILD:-${GITHUB_RUN_NUMBER:-$APP_VERSION}}
ARCH=$(uname -m)
DIST_DIR="${DIST_DIR:-$ROOT/dist}"
WORK_DIR="${WORK_DIR:-$ROOT/build/macos}"
APP="$DIST_DIR/Doppelvoice.app"
ARCHIVE="$DIST_DIR/Doppelvoice-macOS-${ARCH}.zip"
DMG="$DIST_DIR/Doppelvoice-macOS-${ARCH}.dmg"

export APP_VERSION APP_BUILD
export MACOS_BUNDLE_IDENTIFIER="${MACOS_BUNDLE_IDENTIFIER:-com.mkuiwu.doppelvoice}"

rm -rf "$WORK_DIR" "$APP" "$ARCHIVE" "$DMG"
mkdir -p "$DIST_DIR"
"$PYTHON" -m PyInstaller --clean --noconfirm \
    --distpath "$DIST_DIR" --workpath "$WORK_DIR" \
    "$ROOT/doppelvoice-macos.spec"
[[ -d "$APP" ]] || { echo "PyInstaller did not produce $APP" >&2; exit 1; }

cp "$ROOT/LICENSE" "$APP/Contents/Resources/LICENSE"
cp "$ROOT/LICENSE-MIT.txt" "$APP/Contents/Resources/LICENSE-MIT.txt"
cp "$ROOT/NOTICE" "$APP/Contents/Resources/NOTICE"
cp "$ROOT/THIRD_PARTY_LICENSES.md" "$APP/Contents/Resources/THIRD_PARTY_LICENSES.md"

if [[ -n "${MACOS_SIGNING_IDENTITY:-}" ]]; then
    "$ROOT/scripts/sign_macos.sh" "$APP"
else
    echo "No MACOS_SIGNING_IDENTITY configured; producing an unsigned development artifact."
fi

"$PYTHON" "$ROOT/scripts/check_macos_startup.py" "$APP"
ditto -c -k --sequesterRsrc --keepParent "$APP" "$ARCHIVE"
shasum -a 256 "$ARCHIVE" | tee "$ARCHIVE.sha256"
hdiutil create -volname "Doppelvoice" -srcfolder "$APP" -ov -format UDZO "$DMG" >/dev/null
shasum -a 256 "$DMG" | tee "$DMG.sha256"
printf 'bundle_id=%s\nversion=%s\nbuild=%s\narch=%s\n' \
    "$MACOS_BUNDLE_IDENTIFIER" "$APP_VERSION" "$APP_BUILD" "$ARCH" \
    > "$DIST_DIR/Doppelvoice-macOS-${ARCH}.build-info.txt"
