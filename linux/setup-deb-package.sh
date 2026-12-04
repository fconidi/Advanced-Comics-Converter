#!/bin/bash
# Build a Debian package from the canonical tree without rewriting source/assets.
set -euo pipefail

PROJECT_DIR=${BASH_SOURCE[0]%/*}
[[ "$PROJECT_DIR" != "${BASH_SOURCE[0]}" ]] || PROJECT_DIR=.
PROJECT_DIR=$(cd -P -- "$PROJECT_DIR" && printf '%s/' "$PWD")
PROJECT_DIR=${PROJECT_DIR%/}
PACKAGE_DIR="$PROJECT_DIR/advanced-comics-converter"
CONVERTER="$PACKAGE_DIR/usr/share/advanced-comics-converter/acc.py"

if [[ "$#" -gt 1 ]]; then
    printf 'Usage: %s [output.deb]\n' "$0" >&2
    exit 2
fi
for command in dpkg-deb gzip md5sum python3; do
    command -v "$command" >/dev/null 2>&1 || {
        printf 'Required build command is missing: %s\n' "$command" >&2
        exit 1
    }
done
VERSION=$(python3 "$CONVERTER" --version)
OUTPUT=${1:-"$PROJECT_DIR/advanced-comics-converter_${VERSION}_all.deb"}
if [[ "$OUTPUT" != /* ]]; then
    OUTPUT_DIR=$(cd -P . && printf '%s/' "$PWD")
    OUTPUT="${OUTPUT_DIR%/}/$OUTPUT"
fi
if [[ -e "$OUTPUT" || -L "$OUTPUT" ]]; then
    printf 'Output already exists; choose a new package path: %s\n' "$OUTPUT" >&2
    exit 1
fi
BUILD_DIR=$(mktemp -d "${TMPDIR:-/tmp}/acc-package.XXXXXX")
PACKAGE_TEMP=''
trap '[[ -z "$PACKAGE_TEMP" ]] || rm -f -- "$PACKAGE_TEMP"; rm -rf -- "$BUILD_DIR"' EXIT
STAGING_DIR="$BUILD_DIR/package"
cp -a -- "$PACKAGE_DIR" "$STAGING_DIR"
# Never package interpreter caches produced by local tests.
find "$STAGING_DIR" -type d -name __pycache__ -prune -exec rm -rf -- {} +
gzip -n -9 -c "$PROJECT_DIR/README.md" > "$STAGING_DIR/usr/share/doc/advanced-comics-converter/README.md.gz"
gzip -n -9 -c "$PROJECT_DIR/CHANGELOG.md" > "$STAGING_DIR/usr/share/doc/advanced-comics-converter/changelog.gz"
python3 - "$STAGING_DIR" "$VERSION" <<'PY'
from pathlib import Path
import re
import sys

root = Path(sys.argv[1])
control = root / 'DEBIAN/control'
installed_size = (sum(path.stat().st_size for path in (root / 'usr').rglob('*') if path.is_file()) + 1023) // 1024
text = re.sub(r'^Version: .*$', 'Version: ' + sys.argv[2], control.read_text(), flags=re.M)
text = re.sub(r'^Installed-Size: .*$', 'Installed-Size: ' + str(installed_size), text, flags=re.M)
control.write_text(text)
PY
(cd "$STAGING_DIR" && find usr -type f -print0 | LC_ALL=C sort -z | xargs -0 md5sum > DEBIAN/md5sums)
find "$STAGING_DIR" -type d -exec chmod 0755 {} +
find "$STAGING_DIR" -type f -exec chmod 0644 {} +
chmod 0755 "$STAGING_DIR/usr/bin/advanced-comics-converter" \
    "$STAGING_DIR/usr/share/advanced-comics-converter/advanced-comics-converter.sh"
BUILD_EPOCH=${SOURCE_DATE_EPOCH:-$(stat -c %Y "$CONVERTER")}
[[ "$BUILD_EPOCH" =~ ^[0-9]+$ ]] || {
    printf 'SOURCE_DATE_EPOCH must be a Unix timestamp.\n' >&2
    exit 2
}
find "$STAGING_DIR" -exec touch -h -d "@$BUILD_EPOCH" {} +
SOURCE_DATE_EPOCH="$BUILD_EPOCH" dpkg-deb --root-owner-group --build "$STAGING_DIR" "$BUILD_DIR/output.deb"
# Publish a complete artifact on the destination filesystem without overwriting.
OUTPUT_DIR=${OUTPUT%/*}
PACKAGE_TEMP=$(mktemp "$OUTPUT_DIR/.acc-package.XXXXXX.deb")
cp -- "$BUILD_DIR/output.deb" "$PACKAGE_TEMP"
chmod 0644 "$PACKAGE_TEMP"
ln -- "$PACKAGE_TEMP" "$OUTPUT"
printf 'Built %s\n' "$OUTPUT"
