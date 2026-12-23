#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
XML_SRC="$SCRIPT_DIR/google-indic-input.xml"
XML_DEST="/usr/share/ibus/component/google-indic-input.xml"

chmod +x "$SCRIPT_DIR/indic_ibus_engine.py"

# Ensure <exec> points to the current workspace path
TMP_XML="$(mktemp)"
sed "s|/home/sabed/inputTool/indic_ibus_engine.py|$SCRIPT_DIR/indic_ibus_engine.py|g" "$XML_SRC" > "$TMP_XML"

echo "Installing IBus component to $XML_DEST (requires sudo)..."
sudo install -m 644 "$TMP_XML" "$XML_DEST"
rm -f "$TMP_XML"

echo "Refreshing IBus component cache and restarting IBus..."
ibus write-cache --system 2>/dev/null || true
ibus write-cache 2>/dev/null || true
ibus restart

echo
echo "Done! Registered engines:"
ibus list-engine | grep -A1 "google-indic-" || true

echo
echo "To add a language to Ubuntu Input Sources (switch with Super+Space):"
echo "  1) Open Ubuntu Settings -> Keyboard -> Input Sources -> Add Input Source"
echo "  2) Search for e.g. 'Assamese (inputTool)', 'Bengali (inputTool)', or 'Hindi (inputTool)'"
echo
echo "Or enable via command line (example adding Bengali + Hindi alongside US English):"
echo "  gsettings set org.gnome.desktop.input-sources sources \"[('xkb', 'us'), ('ibus', 'google-indic-bn'), ('ibus', 'google-indic-hi')]\""
