#!/usr/bin/env python3
"""
Minimal Tkinter GUI to enable an Indic language and toggle Active/Inactive
mode globally with Ctrl + Tab.
"""

from __future__ import annotations

import ast
from pathlib import Path
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import font as tkfont, ttk

from indic_ibus_engine import (
    LANGUAGES,
    is_indic_mode_active,
    set_indic_mode_active,
)


APP_DIR = Path(__file__).resolve().parent
ENGINE_SCRIPT = APP_DIR / "indic_ibus_engine.py"
XML_DEST = Path("/usr/share/ibus/component/google-indic-input.xml")
GNOME_INPUT_SCHEMA = "org.gnome.desktop.input-sources"
ENGINE_PREFIX = "google-indic-"
LANG_NAMES = {
    spec.engine_name: spec.longname.split(" (")[0] for spec in LANGUAGES
}
LANG_FONTS = {
    "google-indic-as": "Noto Sans Bengali",
    "google-indic-bn": "Noto Sans Bengali",
    "google-indic-hi": "Noto Sans Devanagari",
}


def parse_input_sources(raw: str) -> list[tuple[str, str]]:
    """Parse `gsettings get org.gnome.desktop.input-sources sources` output."""
    text = raw.strip()
    if not text or text == "@a(ss) []":
        return []
    parsed = ast.literal_eval(text)
    return [(str(kind), str(name)) for kind, name in parsed]


def merge_input_sources(
    existing: list[tuple[str, str]],
    selected_engines: list[str],
) -> list[tuple[str, str]]:
    """Preserve non-Google-Indic sources and append selected Google Indic engines."""
    kept = [
        (kind, name)
        for kind, name in existing
        if not (kind == "ibus" and name.startswith(ENGINE_PREFIX))
    ]
    if not kept:
        kept = [("xkb", "us")]
    for engine_name in selected_engines:
        entry = ("ibus", engine_name)
        if entry not in kept:
            kept.append(entry)
    return kept


def format_input_sources(sources: list[tuple[str, str]]) -> str:
    """Format input sources as a GVariant string accepted by `gsettings set`."""
    return repr(sources)


def is_component_installed() -> bool:
    return XML_DEST.is_file()


def get_gnome_input_sources() -> list[tuple[str, str]]:
    try:
        out = subprocess.check_output(
            ["gsettings", "get", GNOME_INPUT_SCHEMA, "sources"],
            text=True,
            stderr=subprocess.DEVNULL,
        )
        return parse_input_sources(out)
    except Exception:
        return [("xkb", "us")]


def get_active_ibus_engine() -> str:
    try:
        return subprocess.check_output(
            ["ibus", "engine"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except Exception:
        return "unknown"


class IndicManagerApp:
    """Minimal single-select language manager with Ctrl+Tab Active/Inactive toggle."""

    def __init__(
        self,
        root: tk.Tk,
        auto_start_engine: bool = True,
        poll_interval_ms: int = 400,
    ) -> None:
        self.root = root
        self.root.title("inputTool")
        self.root.geometry("460x165")
        self.root.minsize(420, 155)

        self.standalone_proc: subprocess.Popen[str] | None = None
        self.lang_vars: dict[str, tk.BooleanVar] = {}
        self.selected_engine: str | None = None
        self._switch_lock = threading.Lock()
        self._cached_engine: str = "unknown"
        self._last_mode_active: bool | None = None
        self._poll_interval_ms = poll_interval_ms

        self._build_ui()
        if auto_start_engine:
            self._ensure_standalone_if_needed()
        self._load_current_state()
        self.root.bind_all("<Control-Tab>", self._on_window_ctrl_tab)
        if self._poll_interval_ms > 0:
            self.root.after(self._poll_interval_ms, self._poll_mode_state)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_ui(self) -> None:
        header = ttk.Frame(self.root)
        header.pack(fill="x", padx=12, pady=(10, 4))

        bg = ttk.Style().lookup("TFrame", "background") or self.root.cget("bg")

        self.active_var = tk.StringVar(value="Active keyboard: ...")
        self.active_entry = tk.Entry(
            header,
            textvariable=self.active_var,
            state="readonly",
            relief="flat",
            borderwidth=0,
            highlightthickness=0,
            fg="#333",
            bg=bg,
            readonlybackground=bg,
            font=("Sans", 10),
        )
        self.active_entry.pack(fill="x")
        self._attach_copy_menu(self.active_entry)

        self.hotkey_var = tk.StringVar(
            value="Shortcut: Ctrl + Tab (Toggle Active Indic / Inactive English)"
        )
        self.hotkey_text = tk.Text(
            header,
            height=1,
            wrap="word",
            relief="flat",
            borderwidth=0,
            highlightthickness=0,
            fg="#555",
            bg=bg,
            font=("Sans", 10),
            cursor="xterm",
        )
        self.hotkey_text.pack(fill="x", pady=(2, 0))
        self.hotkey_text.bind("<Key>", self._readonly_text_key)
        self.hotkey_var.trace_add("write", self._sync_hotkey_text)
        self._sync_hotkey_text()
        self._attach_copy_menu(self.hotkey_text)

        lang_frame = ttk.LabelFrame(
            self.root, text="Enable Language (Ubuntu Input Switcher: Super + Space)"
        )
        lang_frame.pack(fill="both", expand=True, padx=12, pady=(6, 12))

        grid_frame = ttk.Frame(lang_frame)
        grid_frame.pack(fill="both", expand=True, padx=10, pady=8)

        style = ttk.Style()
        available_fonts = set(tkfont.families(self.root))

        for idx, spec in enumerate(LANGUAGES):
            var = tk.BooleanVar(value=False)
            self.lang_vars[spec.engine_name] = var
            label = f"{spec.longname.split(' (')[0]} ({spec.symbol})"
            font_family = LANG_FONTS.get(spec.engine_name)
            chk_kwargs: dict[str, object] = {}
            if font_family and font_family in available_fonts:
                style_name = f"Indic_{spec.language}.TCheckbutton"
                style.configure(style_name, font=(font_family, 10))
                chk_kwargs["style"] = style_name
            chk = ttk.Checkbutton(
                grid_frame,
                text=label,
                variable=var,
                command=lambda eng=spec.engine_name: self._on_language_toggled(eng),
                **chk_kwargs,
            )
            chk.grid(row=0, column=idx, sticky="w", padx=10, pady=4)

    def _sync_hotkey_text(self, *_args: object) -> None:
        self.hotkey_text.delete("1.0", tk.END)
        self.hotkey_text.insert("1.0", self.hotkey_var.get())

    @staticmethod
    def _readonly_text_key(event: tk.Event) -> str | None:
        ctrl_held = bool(event.state & 0x4)
        if ctrl_held and event.keysym.lower() in ("c", "a"):
            if event.keysym.lower() == "a":
                event.widget.tag_add(tk.SEL, "1.0", "end-1c")
                return "break"
            return None
        if event.keysym in (
            "Left",
            "Right",
            "Up",
            "Down",
            "Home",
            "End",
            "Shift_L",
            "Shift_R",
            "Control_L",
            "Control_R",
        ):
            return None
        return "break"

    def _attach_copy_menu(self, widget: tk.Entry | tk.Text) -> None:
        menu = tk.Menu(widget, tearoff=0)

        def copy_selection() -> None:
            try:
                if isinstance(widget, tk.Text):
                    text = widget.get(tk.SEL_FIRST, tk.SEL_LAST)
                else:
                    text = widget.selection_get()
            except tk.TclError:
                text = (
                    widget.get("1.0", "end-1c")
                    if isinstance(widget, tk.Text)
                    else widget.get()
                )
            self.root.clipboard_clear()
            self.root.clipboard_append(text)

        def select_all() -> None:
            if isinstance(widget, tk.Text):
                widget.tag_add(tk.SEL, "1.0", "end-1c")
            else:
                widget.select_range(0, tk.END)

        menu.add_command(label="Copy", command=copy_selection)
        menu.add_command(label="Select All", command=select_all)

        def show_menu(event: tk.Event) -> None:
            menu.tk_popup(event.x_root, event.y_root)

        widget.bind("<Button-3>", show_menu)

    def _ensure_standalone_if_needed(self) -> None:
        if is_component_installed():
            return
        if self.standalone_proc is not None and self.standalone_proc.poll() is None:
            return
        self.standalone_proc = subprocess.Popen(
            [sys.executable, str(ENGINE_SCRIPT)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
        )

    @staticmethod
    def _format_active_label(engine_name: str, mode_active: bool) -> str:
        if engine_name == "xkb:us::eng":
            return "Active keyboard: English (No preview)"
        lang = LANG_NAMES.get(engine_name, engine_name)
        if mode_active:
            return f"Active keyboard: {lang} (Active)"
        return f"Active keyboard: English / Inactive ({lang} paused)"

    def _load_current_state(self) -> None:
        active = get_active_ibus_engine()
        self._cached_engine = active
        mode_active = is_indic_mode_active()
        self._last_mode_active = mode_active
        self.active_var.set(self._format_active_label(active, mode_active))

        current_sources = get_gnome_input_sources()
        enabled_engines = [
            name for kind, name in current_sources
            if kind == "ibus" and name.startswith(ENGINE_PREFIX)
        ]
        self.selected_engine = (
            active
            if active.startswith(ENGINE_PREFIX)
            else (enabled_engines[0] if enabled_engines else None)
        )
        for engine_name, var in self.lang_vars.items():
            var.set(engine_name == self.selected_engine)

    def _poll_mode_state(self) -> None:
        if not self.root.winfo_exists():
            return
        mode_active = is_indic_mode_active()
        if mode_active != self._last_mode_active:
            self._last_mode_active = mode_active
            self._cached_engine = get_active_ibus_engine()
            self.active_var.set(
                self._format_active_label(self._cached_engine, mode_active)
            )
        self.root.after(self._poll_interval_ms, self._poll_mode_state)

    def _on_window_ctrl_tab(self, _event: tk.Event) -> str:
        if self.selected_engine:
            new_active = not is_indic_mode_active()
            set_indic_mode_active(new_active)
            if self._cached_engine != self.selected_engine and new_active:
                self._dispatch_switch(self.selected_engine, update_sources=False)
            else:
                self._last_mode_active = new_active
                self.active_var.set(
                    self._format_active_label(self._cached_engine, new_active)
                )
        return "break"

    def _on_language_toggled(self, engine_name: str) -> None:
        is_checked = self.lang_vars[engine_name].get()

        # Single-select: uncheck all other languages
        for name, var in self.lang_vars.items():
            if name != engine_name:
                var.set(False)

        self.selected_engine = engine_name if is_checked else None
        set_indic_mode_active(bool(self.selected_engine))
        self._dispatch_switch(self.selected_engine, update_sources=True)

    def _dispatch_switch(
        self, engine_name: str | None, update_sources: bool
    ) -> None:
        self.active_var.set(
            f"Switching to {LANG_NAMES.get(engine_name, engine_name)}..."
            if engine_name
            else "Switching to English..."
        )
        threading.Thread(
            target=self._apply_and_activate_worker,
            args=(engine_name, update_sources),
            daemon=True,
        ).start()

    def _apply_and_activate_worker(
        self, engine_name: str | None, update_sources: bool
    ) -> None:
        with self._switch_lock:
            error_msg: str | None = None
            try:
                sources = get_gnome_input_sources()
                if update_sources:
                    selected = [engine_name] if engine_name else []
                    sources = merge_input_sources(sources, selected)
                    subprocess.run(
                        [
                            "gsettings",
                            "set",
                            GNOME_INPUT_SCHEMA,
                            "sources",
                            format_input_sources(sources),
                        ],
                        check=True,
                        capture_output=True,
                        text=True,
                    )

                if engine_name:
                    target_index = next(
                        (i for i, item in enumerate(sources) if item == ("ibus", engine_name)),
                        len(sources) - 1,
                    )
                    ibus_target = engine_name
                else:
                    target_index = 0
                    ibus_target = "xkb:us::eng"

                subprocess.run(
                    ["gsettings", "set", GNOME_INPUT_SCHEMA, "current", str(target_index)],
                    capture_output=True,
                    text=True,
                )
                res = subprocess.run(
                    ["ibus", "engine", ibus_target],
                    capture_output=True,
                    text=True,
                )
                if res.returncode != 0:
                    error_msg = res.stderr.strip() or f"Failed to activate {ibus_target}"
            except subprocess.CalledProcessError as exc:
                error_msg = exc.stderr.strip() or str(exc)

        self.root.after(0, lambda: self._on_apply_done(error_msg))

    def _on_apply_done(self, error_msg: str | None) -> None:
        active = get_active_ibus_engine()
        self._cached_engine = active
        mode_active = is_indic_mode_active()
        self._last_mode_active = mode_active
        label = self._format_active_label(active, mode_active)
        if error_msg:
            self.active_var.set(f"{label} ({error_msg})")
        else:
            self.active_var.set(label)

    def _on_close(self) -> None:
        if self.standalone_proc is not None and self.standalone_proc.poll() is None:
            self.standalone_proc.terminate()
        self.root.destroy()


def main() -> int:
    root = tk.Tk()
    IndicManagerApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
