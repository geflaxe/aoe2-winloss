#!/usr/bin/env bash
# Build the Windows "no-install" distribution: bundle Python's embeddable runtime
# with the app source, the overlays, the config template, and a double-click
# launcher. Runs on any OS -- it only downloads and copies, nothing is compiled.
#
# Not an operator CLI tool (this is a build helper), so spec-cli-tools does not apply.
# Error-handling stance: fail-fast.
set -euo pipefail

PY_EMBED_VERSION="${PY_EMBED_VERSION:-3.12.7}"
ARCH="amd64"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
BUILD="$ROOT/build"
NAME="aoe2-winloss"

VERSION="$(grep -oE '__version__[[:space:]]*=[[:space:]]*"[^"]+"' "$ROOT/aoe2winloss/__init__.py" \
           | grep -oE '[0-9]+\.[0-9]+\.[0-9]+')"
[ -n "$VERSION" ] || { echo "ERROR: could not read version from aoe2winloss/__init__.py" >&2; exit 1; }

DIST="$BUILD/$NAME"
ZIP="$BUILD/${NAME}-win-v${VERSION}.zip"

echo "Building $NAME v$VERSION Windows bundle (Python $PY_EMBED_VERSION $ARCH)"
rm -rf "$DIST" "$ZIP"
mkdir -p "$DIST/python"

# 1. Python embeddable runtime
EMBED_ZIP="$BUILD/python-embed.zip"
EMBED_URL="https://www.python.org/ftp/python/${PY_EMBED_VERSION}/python-${PY_EMBED_VERSION}-embed-${ARCH}.zip"
echo "  downloading $EMBED_URL"
curl -fsSL -o "$EMBED_ZIP" "$EMBED_URL"
# Use Python's stdlib zipfile (no external zip/unzip dependency).
python3 -m zipfile -e "$EMBED_ZIP" "$DIST/python"
rm -f "$EMBED_ZIP"

# 2. App files (source stays plain -> updates just replace these)
cp -r "$ROOT/aoe2winloss" "$ROOT/overlay" "$ROOT/webui" "$ROOT/schema" \
      "$ROOT/docs" "$ROOT/third-party-licenses" "$DIST/"
cp "$ROOT/aoe2-winloss" "$ROOT/settings.example.env" "$ROOT/LICENSE" "$ROOT/README.adoc" "$DIST/"
find "$DIST" -name '__pycache__' -type d -prune -exec rm -rf {} +
find "$DIST" -name '*.pyc' -delete

# 3. Double-click launcher (CRLF line endings for Windows). Exit code 42 (RESTART_EXIT_CODE)
#    means "quitting to be restarted by the updater" -> close the window instead of pausing,
#    so the old console does not linger while the updater relaunches a fresh one.
printf '%s\r\n' \
  '@echo off' \
  'cd /d "%~dp0"' \
  '"%~dp0python\python.exe" "%~dp0aoe2-winloss"' \
  'if %errorlevel% equ 42 exit' \
  'echo.' \
  'echo aoe2-winloss stopped. You can close this window.' \
  'pause' \
  > "$DIST/Start AoE2 Counter.bat"

# 4. Zip it (stdlib zipfile; no external zip needed)
( cd "$BUILD" && python3 -m zipfile -c "$(basename "$ZIP")" "$NAME" )
echo "Done: $ZIP"
ls -lh "$ZIP" | awk '{print "  size: " $5}'

# 5. Checksum -- a corruption check for the in-app updater and manual verification. Not an
#    authenticity control (a release-controlling attacker edits it too); see the "signed
#    releases" TODO. Format "digest  filename" so aoe2winloss.update parses it. Publish
#    SHA256SUMS as a release asset alongside the zip.
SUMS="$BUILD/SHA256SUMS"
( cd "$BUILD" && python3 - "$(basename "$ZIP")" > "SHA256SUMS" <<'PY'
import hashlib, sys
name = sys.argv[1]
h = hashlib.sha256()
with open(name, "rb") as f:
    for chunk in iter(lambda: f.read(1 << 16), b""):
        h.update(chunk)
print(f"{h.hexdigest()}  {name}")
PY
)
echo "  sha256: $(cut -d' ' -f1 "$SUMS")  ($SUMS)"
