#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PKG_NAME="inputtool"
VERSION="${1:-1.0.0}"
ARCH="all"
BUILD_ROOT="$(mktemp -d)"
STAGE="$BUILD_ROOT/${PKG_NAME}_${VERSION}_${ARCH}"
OUT_DIR="$SCRIPT_DIR/dist"
DEB_PATH="$OUT_DIR/${PKG_NAME}_${VERSION}_${ARCH}.deb"

trap 'rm -rf "$BUILD_ROOT"' EXIT

mkdir -p \
    "$STAGE/DEBIAN" \
    "$STAGE/opt/inputtool" \
    "$STAGE/usr/bin" \
    "$STAGE/usr/share/applications" \
    "$STAGE/usr/share/icons/hicolor/scalable/apps" \
    "$STAGE/usr/share/ibus/component" \
    "$OUT_DIR"

install -m 755 "$SCRIPT_DIR/main.py" "$STAGE/opt/inputtool/main.py"
install -m 755 "$SCRIPT_DIR/indic_ibus_engine.py" "$STAGE/opt/inputtool/indic_ibus_engine.py"
install -m 644 "$SCRIPT_DIR/preview_bar.py" "$STAGE/opt/inputtool/preview_bar.py"

install -m 755 "$SCRIPT_DIR/packaging/inputtool-launcher" "$STAGE/usr/bin/inputtool"
install -m 644 "$SCRIPT_DIR/packaging/inputtool.desktop" "$STAGE/usr/share/applications/inputtool.desktop"
install -m 644 "$SCRIPT_DIR/packaging/inputtool.svg" "$STAGE/usr/share/icons/hicolor/scalable/apps/inputtool.svg"

sed "s|/home/sabed/inputTool/indic_ibus_engine.py|/opt/inputtool/indic_ibus_engine.py|g" \
    "$SCRIPT_DIR/google-indic-input.xml" > "$STAGE/usr/share/ibus/component/google-indic-input.xml"
chmod 644 "$STAGE/usr/share/ibus/component/google-indic-input.xml"

cat > "$STAGE/DEBIAN/control" <<EOF
Package: ${PKG_NAME}
Version: ${VERSION}
Section: utils
Priority: optional
Architecture: ${ARCH}
Maintainer: inputTool <noreply@localhost>
Depends: python3 (>= 3.10), python3-tk, python3-requests, python3-gi, gir1.2-gtk-3.0, gir1.2-ibus-1.0, python3-ibus-1.0, ibus, fonts-noto-core
Description: Phonetic Assamese, Bengali, and Hindi input tool for Ubuntu
 System-wide IBus phonetic transliteration tool supporting Assamese,
 Bengali, and Hindi with instant local preview, Google Input Tools ranked
 suggestions, Ctrl+Tab Indic/English toggle, Ctrl+Space matra/conjunct
 picker, and a draggable bottom-center candidate bar.
EOF

cat > "$STAGE/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f /usr/share/icons/hicolor >/dev/null 2>&1 || true
fi
if command -v ibus >/dev/null 2>&1; then
    ibus write-cache --system >/dev/null 2>&1 || true
fi
exit 0
EOF
chmod 755 "$STAGE/DEBIAN/postinst"

cat > "$STAGE/DEBIAN/postrm" <<'EOF'
#!/bin/sh
set -e
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f /usr/share/icons/hicolor >/dev/null 2>&1 || true
fi
if command -v ibus >/dev/null 2>&1; then
    ibus write-cache --system >/dev/null 2>&1 || true
fi
exit 0
EOF
chmod 755 "$STAGE/DEBIAN/postrm"

if command -v desktop-file-validate >/dev/null 2>&1; then
    desktop-file-validate "$STAGE/usr/share/applications/inputtool.desktop"
fi

dpkg-deb --build --root-owner-group "$STAGE" "$DEB_PATH"
echo "Built package: $DEB_PATH"
