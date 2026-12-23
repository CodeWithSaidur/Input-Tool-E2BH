#!/usr/bin/env bash
set -euo pipefail

APP_DEST="/opt/inputtool"
BIN_DEST="/usr/bin/inputtool"
DESKTOP_DEST="/usr/share/applications/inputtool.desktop"
ICON_DEST="/usr/share/icons/hicolor/scalable/apps/inputtool.svg"
XML_DEST="/usr/share/ibus/component/google-indic-input.xml"

echo "Removing inputTool system files (requires sudo)..."
sudo rm -rf "$APP_DEST"
sudo rm -f "$BIN_DEST" "$DESKTOP_DEST" "$ICON_DEST" "$XML_DEST"

# Remove google-indic-* entries from GNOME input sources while keeping other layouts
if command -v gsettings >/dev/null 2>&1; then
    cleaned="$(python3 - <<'PY'
import ast, subprocess
try:
    raw = subprocess.check_output(
        ["gsettings", "get", "org.gnome.desktop.input-sources", "sources"],
        text=True,
        stderr=subprocess.DEVNULL,
    ).strip()
    sources = [] if raw in ("", "@a(ss) []") else ast.literal_eval(raw)
except Exception:
    sources = [("xkb", "us")]
kept = [(k, v) for k, v in sources if not (k == "ibus" and str(v).startswith("google-indic-"))]
if not kept:
    kept = [("xkb", "us")]
print(repr(kept))
PY
)"
    gsettings set org.gnome.desktop.input-sources sources "$cleaned" >/dev/null 2>&1 || true
    gsettings set org.gnome.desktop.input-sources current 0 >/dev/null 2>&1 || true
fi

sudo update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
sudo gtk-update-icon-cache -f /usr/share/icons/hicolor >/dev/null 2>&1 || true
sudo ibus write-cache --system >/dev/null 2>&1 || true
ibus write-cache >/dev/null 2>&1 || true
ibus restart >/dev/null 2>&1 || true

echo "inputTool has been uninstalled."
