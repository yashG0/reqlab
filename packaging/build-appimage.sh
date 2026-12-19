#!/usr/bin/env bash
set -euo pipefail

# Build ReqLab as a Linux AppImage.
# Requirements: meson, ninja, python3, and appimagetool in PATH.

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BUILD_DIR="${ROOT_DIR}/build-appimage"
APPDIR="${BUILD_DIR}/AppDir"
OUT_DIR="${ROOT_DIR}/dist"

echo "==> Configuring and installing into AppDir"
rm -rf "${BUILD_DIR}"
mkdir -p "${APPDIR}" "${OUT_DIR}"

meson setup "${BUILD_DIR}/meson" "${ROOT_DIR}" --prefix=/usr
meson compile -C "${BUILD_DIR}/meson"
DESTDIR="${APPDIR}" meson install -C "${BUILD_DIR}/meson"

echo "==> Compiling GSettings schemas inside AppDir"
if command -v glib-compile-schemas >/dev/null 2>&1; then
  glib-compile-schemas "${APPDIR}/usr/share/glib-2.0/schemas"
fi

echo "==> Copying desktop entry and generating 256x256 PNG icon"
DESKTOP_SRC="${APPDIR}/usr/share/applications/me.yashgaurkar.ReqLab.desktop"
ICON_SRC="${APPDIR}/usr/share/icons/hicolor/scalable/apps/me.yashgaurkar.ReqLab.svg"

cp "${DESKTOP_SRC}" "${APPDIR}/me.yashgaurkar.ReqLab.desktop"
if command -v rsvg-convert >/dev/null 2>&1; then
  rsvg-convert -w 256 -h 256 "${ICON_SRC}" -o "${APPDIR}/me.yashgaurkar.ReqLab.png"
  rm -f "${APPDIR}/.DirIcon"
else
  echo "Warning: rsvg-convert not found; falling back to SVG icon." >&2
  cp "${ICON_SRC}" "${APPDIR}/me.yashgaurkar.ReqLab.svg"
  ln -sf "me.yashgaurkar.ReqLab.svg" "${APPDIR}/.DirIcon"
fi

echo "==> Creating AppRun launcher"
cat > "${APPDIR}/AppRun" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
export XDG_DATA_DIRS="${HERE}/usr/share:${XDG_DATA_DIRS:-/usr/local/share:/usr/share}"
export GSETTINGS_SCHEMA_DIR="${HERE}/usr/share/glib-2.0/schemas"
export REQLAB_PKGDATADIR="${HERE}/usr/share/reqlab"
export REQLAB_LOCALEDIR="${HERE}/usr/share/locale"
exec "${HERE}/usr/bin/reqlab" "$@"
EOF
chmod +x "${APPDIR}/AppRun"

echo "==> Packaging AppImage"
if ! command -v appimagetool >/dev/null 2>&1; then
  echo "appimagetool not found in PATH." >&2
  echo "AppDir is prepared at: ${APPDIR}" >&2
  echo "Install appimagetool and run: appimagetool \"${APPDIR}\" \"${OUT_DIR}/ReqLab-x86_64.AppImage\"" >&2
  exit 1
fi

ARCH="$(uname -m)"
ARCH="${ARCH}" appimagetool "${APPDIR}" "${OUT_DIR}/ReqLab-${ARCH}.AppImage"
echo "==> Created ${OUT_DIR}/ReqLab-${ARCH}.AppImage"
