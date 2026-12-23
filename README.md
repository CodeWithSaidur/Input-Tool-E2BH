# inputTool

System-wide phonetic typing tool for **Assamese**, **Bengali**, and **Hindi** on Ubuntu (Wayland & X11 via IBus), with an instant bottom-center preview bar.

## Features
- **Instant preview + Google Input Tools suggestions:** Immediate local phonetic preview while Google Input Tools fetches ranked words, plus a persistent disk cache (`~/.cache/google-indic-cache.json`).
- **Inline typing:** Shows the selected language word directly at the cursor as you type; `Left` / `Right` Arrow or `1`–`6` or mouse click picks a word, `Space` / `Enter` commits.
- **Draggable rounded preview bar:** Anchored at bottom-center by default, using `Noto Sans Bengali` and `Noto Sans Devanagari`; drag to reposition (saved to `~/.config/google-indic-preview-pos.json`), double-click the `⋮⋮` grip to reset.
- **`Ctrl + Tab`:** Toggle Indic / English mode anytime (English mode passes keys through with zero preview).
- **`Ctrl + Space`:** Open all vowel matras, phalas, diacritics, and conjuncts for the active character in one row (`1..N`).
- **Native numerals & password safety:** Types `০-৯` / `०-९` when standalone, and automatically bypasses password/PIN fields.

---

## Ubuntu Deployment

### Option 1: Install via `.deb` package (recommended for distribution)
Build the `.deb` package:
```bash
./build_deb.sh
```
Install it on any Ubuntu system:
```bash
sudo apt install ./dist/inputtool_1.0.0_all.deb
ibus restart
```
Uninstall:
```bash
sudo apt remove inputtool
```

### Option 2: Direct system install / uninstall scripts
Install to `/opt/inputtool`, `/usr/bin/inputtool`, Ubuntu App Grid, and `/usr/share/ibus/component/`:
```bash
./install.sh
```
Uninstall cleanly:
```bash
./uninstall.sh
```

### Launch
- Open **inputTool** from the Ubuntu App Grid, or run:
  ```bash
  inputtool
  ```
- Select **Assamese**, **Bengali**, or **Hindi** in the window (single-select, auto-applies and activates).

---

## Development & Tests
```bash
python3 -m unittest -v test_indic_ibus_engine.py
```
