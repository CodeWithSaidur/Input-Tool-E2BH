#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DEST="/opt/inputtool"
BIN_DEST="/usr/bin/inputtool"
DESKTOP_DEST="/usr/share/applications/inputtool.desktop"
ICON_DEST="/usr/share/icons/hicolor/scalable/apps/inputtool.svg"
XML_DEST="/usr/share/ibus/component/google-indic-input.xml"

REQUIRED_PKGS=(
    python3
    python3-tk
    python3-requests
    python3-gi
    gir1.2-gtk-3.0
    gir1.2-ibus-1.0
    python3-ibus-1.0
    ibus
    fonts-noto-core
)

missing_pkgs=()
for pkg in "${REQUIRED_PKGS[@]}"; do
    if ! dpkg -s "$pkg" >/dev/null 2>&1; then
        missing_pkgs+=("$pkg")
    fi
done

if [ "${#missing_pkgs[@]}" -gt 0 ]; then
    echo "Installing missing system packages: ${missing_pkgs[*]}"
    sudo apt-get update
    sudo apt-get install -y "${missing_pkgs[@]}"
fi

echo "Installing inputTool to $APP_DEST..."
sudo install -d -m 755 "$APP_DEST"
sudo install -m 755 "$SCRIPT_DIR/main.py" "$APP_DEST/main.py"
sudo install -m 755 "$SCRIPT_DIR/indic_ibus_engine.py" "$APP_DEST/indic_ibus_engine.py"
sudo install -m 644 "$SCRIPT_DIR/preview_bar.py" "$APP_DEST/preview_bar.py"

sudo install -m 755 "$SCRIPT_DIR/packaging/inputtool-launcher" "$BIN_DEST"
sudo install -Dm 644 "$SCRIPT_DIR/packaging/inputtool.desktop" "$DESKTOP_DEST"
sudo install -Dm 644 "$SCRIPT_DIR/packaging/inputtool.svg" "$ICON_DEST"

TMP_XML="$(mktemp)"
sed "s|/home/sabed/inputTool/indic_ibus_engine.py|$APP_DEST/indic_ibus_engine.py|g" \
    "$SCRIPT_DIR/google-indic-input.xml" > "$TMP_XML"
sudo install -Dm 644 "$TMP_XML" "$XML_DEST"
rm -f "$TMP_XML"

sudo update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
sudo gtk-update-icon-cache -f /usr/share/icons/hicolor >/dev/null 2>&1 || true

echo "Refreshing IBus component cache..."
sudo ibus write-cache --system >/dev/null 2>&1 || true
ibus write-cache >/dev/null 2>&1 || true
ibus restart >/dev/null 2>&1 || true

echo
echo "inputTool installed successfully!"
echo "  - Launch from Ubuntu App Grid ('inputTool') or run: inputtool"
echo "  - Switch languages inside inputTool or with Super+Space"
echo "  - Toggle Indic / English anytime with Ctrl+Tab"
