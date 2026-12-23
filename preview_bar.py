"""
Floating candidate preview bar (GTK3 over XWayland) for IBus.

Supports rounded borders (RGBA visual), default bottom-center placement,
and drag-and-drop repositioning with persistent saved coordinates.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Callable


POS_FILE = (
    Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    / "google-indic-preview-pos.json"
)
GRID_COLS = 9


def compute_bottom_center_position(
    mon_x: int,
    mon_y: int,
    mon_w: int,
    mon_h: int,
    win_w: int,
    win_h: int,
    bottom_margin: int = 48,
) -> tuple[int, int]:
    """Compute `(x, y)` centered horizontally near the bottom of the monitor."""
    x = mon_x + max(0, (mon_w - win_w) // 2)
    y = mon_y + max(0, mon_h - win_h - bottom_margin)
    return x, y


def clamp_position(
    x: int,
    y: int,
    mon_x: int,
    mon_y: int,
    mon_w: int,
    mon_h: int,
    win_w: int,
    win_h: int,
) -> tuple[int, int]:
    """Clamp `(x, y)` so the preview bar stays inside the monitor bounds."""
    max_x = mon_x + max(0, mon_w - win_w)
    max_y = mon_y + max(0, mon_h - win_h)
    return (
        max(mon_x, min(int(x), max_x)),
        max(mon_y, min(int(y), max_y)),
    )


class BottomPreviewBar:
    """Non-focus-stealing horizontal candidate bar with rounded corners & drag-drop."""

    _LANG_FONT = {
        "as": "Noto Sans Bengali",
        "bn": "Noto Sans Bengali",
        "hi": "Noto Sans Devanagari",
    }

    _CSS = b"""
    window.indic-preview-bar {
        background-color: transparent;
    }
    .indic-bar-frame {
        background-color: rgba(30, 41, 59, 0.96);
        border: 1px solid #475569;
        border-radius: 16px;
    }
    .indic-grip {
        color: #64748b;
        font-size: 13px;
        padding: 4px 4px 4px 2px;
    }
    .indic-header {
        color: #93c5fd;
        font-weight: bold;
        font-size: 13px;
        padding: 4px 8px;
    }
    .indic-sep {
        background-color: #475569;
        min-width: 1px;
        margin: 4px 2px;
    }
    .indic-cand {
        color: #f8fafc;
        font-size: 14px;
        padding: 4px 10px;
        border-radius: 10px;
    }
    .indic-cand-active {
        background-color: #2563eb;
        color: #ffffff;
        font-size: 14px;
        font-weight: bold;
        padding: 4px 10px;
        border-radius: 10px;
    }
    """

    def __init__(self, pos_path: Path | None = POS_FILE) -> None:
        # Force X11 (XWayland) backend even if GDK_BACKEND=wayland is set,
        # so window.move() positions reliably at bottom-center on GNOME Wayland.
        os.environ["GDK_BACKEND"] = "x11"

        import gi

        gi.require_version("Gdk", "3.0")
        gi.require_version("Gtk", "3.0")
        from gi.repository import Gdk, Gtk

        self._Gdk = Gdk
        self._Gtk = Gtk
        if hasattr(Gdk, "set_allowed_backends"):
            try:
                Gdk.set_allowed_backends("x11")
            except Exception:
                pass

        ok, _ = Gtk.init_check()
        if not ok:
            raise RuntimeError("GTK display initialization failed")

        self._pos_path = pos_path
        self._custom_pos: tuple[int, int] | None = self._load_saved_pos()
        self._drag_origin: tuple[float, float] | None = None
        self._drag_win_origin: tuple[int, int] | None = None
        self._dragging: bool = False
        self._pressed_cand_idx: int | None = None
        self._current_on_click: Callable[[int], None] | None = None

        provider = Gtk.CssProvider()
        provider.load_from_data(self._CSS)
        screen = Gdk.Screen.get_default()
        if screen is not None:
            Gtk.StyleContext.add_provider_for_screen(
                screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )

        self._window = Gtk.Window(type=Gtk.WindowType.POPUP)
        self._window.get_style_context().add_class("indic-preview-bar")
        if screen is not None:
            visual = screen.get_rgba_visual()
            if visual is not None:
                self._window.set_visual(visual)
                self._window.set_app_paintable(True)

        self._window.set_keep_above(True)
        self._window.set_accept_focus(False)
        self._window.set_focus_on_map(False)
        self._window.set_skip_taskbar_hint(True)
        self._window.set_skip_pager_hint(True)
        self._window.set_decorated(False)
        self._window.set_resizable(False)
        self._window.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
        )
        self._window.connect("button-press-event", self._on_window_press)
        self._window.connect("motion-notify-event", self._on_motion)
        self._window.connect("button-release-event", self._on_release)

        self._frame = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self._frame.get_style_context().add_class("indic-bar-frame")

        self._container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self._container.set_margin_top(6)
        self._container.set_margin_bottom(6)
        self._container.set_margin_start(10)
        self._container.set_margin_end(10)
        self._frame.pack_start(self._container, True, True, 0)
        self._window.add(self._frame)

    def _load_saved_pos(self) -> tuple[int, int] | None:
        if self._pos_path is None or not self._pos_path.is_file():
            return None
        try:
            data = json.loads(self._pos_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and "x" in data and "y" in data:
                return int(data["x"]), int(data["y"])
        except Exception:
            pass
        return None

    def _save_pos(self, pos: tuple[int, int] | None) -> None:
        if self._pos_path is None:
            return
        try:
            if pos is None:
                if self._pos_path.exists():
                    self._pos_path.unlink()
                return
            self._pos_path.parent.mkdir(parents=True, exist_ok=True)
            self._pos_path.write_text(
                json.dumps({"x": pos[0], "y": pos[1]}), encoding="utf-8"
            )
        except OSError:
            pass

    def show_candidates(
        self,
        header: str,
        candidates: list[str],
        cursor_pos: int,
        page_size: int,
        lang: str,
        on_click: Callable[[int], None] | None = None,
    ) -> None:
        Gtk = self._Gtk
        self._current_on_click = on_click
        for child in list(self._container.get_children()):
            self._container.remove(child)
            child.destroy()

        font_family = self._LANG_FONT.get(lang, "Sans")
        start = (cursor_pos // max(1, page_size)) * max(1, page_size)
        page_items = candidates[start : start + max(1, page_size)]
        multi_row = len(page_items) > 6

        top_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        grip = Gtk.Label(label="⋮⋮")
        grip.get_style_context().add_class("indic-grip")
        top_row.pack_start(grip, False, False, 0)

        if header:
            hdr_lbl = Gtk.Label(label=header)
            hdr_lbl.get_style_context().add_class("indic-header")
            top_row.pack_start(hdr_lbl, False, False, 0)
            if not multi_row:
                sep = Gtk.Separator(orientation=Gtk.Orientation.VERTICAL)
                sep.get_style_context().add_class("indic-sep")
                top_row.pack_start(sep, False, False, 2)

        def make_pill(idx_in_page: int, cand: str) -> object:
            abs_idx = start + idx_in_page
            ev_box = Gtk.EventBox()
            ev_box.set_visible_window(False)
            ev_box.add_events(
                self._Gdk.EventMask.BUTTON_PRESS_MASK
                | self._Gdk.EventMask.BUTTON_RELEASE_MASK
                | self._Gdk.EventMask.POINTER_MOTION_MASK
            )
            lbl = Gtk.Label()
            prefix = f"{idx_in_page + 1}. " if idx_in_page < 9 else ""
            lbl.set_markup(
                f'<span font_family="{font_family}">{prefix}{self._escape_markup(cand)}</span>'
            )
            cls = "indic-cand-active" if abs_idx == cursor_pos else "indic-cand"
            lbl.get_style_context().add_class(cls)
            ev_box.add(lbl)
            ev_box.connect(
                "button-press-event",
                lambda _w, ev, idx=idx_in_page: self._begin_press(ev, idx),
            )
            return ev_box

        if not multi_row:
            for idx_in_page, cand in enumerate(page_items):
                top_row.pack_start(make_pill(idx_in_page, cand), False, False, 0)
            self._container.pack_start(top_row, False, False, 0)
        else:
            self._container.pack_start(top_row, False, False, 0)
            grid = Gtk.Grid(column_spacing=4, row_spacing=4)
            for idx_in_page, cand in enumerate(page_items):
                grid.attach(
                    make_pill(idx_in_page, cand),
                    idx_in_page % GRID_COLS,
                    idx_in_page // GRID_COLS,
                    1,
                    1,
                )
            self._container.pack_start(grid, False, False, 0)

        self._frame.show_all()
        self._reposition()
        self._window.show()

    def _on_window_press(self, _widget: object, event: object) -> bool:
        if getattr(event, "button", None) == 1:
            if getattr(event, "type", None) == self._Gdk.EventType._2BUTTON_PRESS:
                self._custom_pos = None
                self._save_pos(None)
                self._reposition()
                return True
            self._begin_press(event, None)
        return True

    def _begin_press(self, event: object, cand_idx: int | None) -> bool:
        if getattr(event, "button", None) != 1:
            return False
        self._drag_origin = (float(event.x_root), float(event.y_root))
        self._drag_win_origin = self._window.get_position()
        self._dragging = False
        self._pressed_cand_idx = cand_idx
        return True

    def _on_motion(self, _widget: object, event: object) -> bool:
        if self._drag_origin is None or self._drag_win_origin is None:
            return False
        dx = event.x_root - self._drag_origin[0]
        dy = event.y_root - self._drag_origin[1]
        if not self._dragging and (abs(dx) > 4 or abs(dy) > 4):
            self._dragging = True
        if self._dragging:
            new_x, new_y = self._clamp_to_monitor(
                int(self._drag_win_origin[0] + dx),
                int(self._drag_win_origin[1] + dy),
            )
            self._custom_pos = (new_x, new_y)
            self._window.move(new_x, new_y)
        return True

    def _on_release(self, _widget: object, event: object) -> bool:
        if getattr(event, "button", None) != 1:
            return False
        was_dragging = self._dragging
        cand_idx = self._pressed_cand_idx
        self._drag_origin = None
        self._drag_win_origin = None
        self._dragging = False
        self._pressed_cand_idx = None

        if was_dragging:
            if self._custom_pos is not None:
                self._save_pos(self._custom_pos)
        elif cand_idx is not None and self._current_on_click is not None:
            self._current_on_click(cand_idx)
        return True

    def hide(self) -> None:
        self._drag_origin = None
        self._drag_win_origin = None
        self._dragging = False
        self._pressed_cand_idx = None
        self._window.hide()

    def get_position(self) -> tuple[int, int]:
        return self._window.get_position()

    def destroy(self) -> None:
        self._window.destroy()

    @staticmethod
    def _escape_markup(text: str) -> str:
        from gi.repository import GLib

        return GLib.markup_escape_text(text)

    def _monitor_and_size(
        self, resize: bool = True
    ) -> tuple[tuple[int, int, int, int], tuple[int, int]]:
        if resize:
            self._window.resize(1, 1)
        _min_req, nat_req = self._window.get_preferred_size()
        win_w = max(120, nat_req.width)
        win_h = max(36, nat_req.height)

        disp = self._Gdk.Display.get_default()
        if disp is None:
            return (0, 0, 1920, 1080), (win_w, win_h)
        mon = disp.get_primary_monitor() or disp.get_monitor(0)
        if mon is None:
            return (0, 0, 1920, 1080), (win_w, win_h)
        geom = mon.get_geometry()
        return (geom.x, geom.y, geom.width, geom.height), (win_w, win_h)

    def _clamp_to_monitor(self, x: int, y: int) -> tuple[int, int]:
        (mon_x, mon_y, mon_w, mon_h), (win_w, win_h) = self._monitor_and_size(
            resize=False
        )
        return clamp_position(x, y, mon_x, mon_y, mon_w, mon_h, win_w, win_h)

    def _reposition(self) -> None:
        (mon_x, mon_y, mon_w, mon_h), (win_w, win_h) = self._monitor_and_size()
        if self._custom_pos is not None:
            x, y = clamp_position(
                self._custom_pos[0],
                self._custom_pos[1],
                mon_x,
                mon_y,
                mon_w,
                mon_h,
                win_w,
                win_h,
            )
        else:
            x, y = compute_bottom_center_position(
                mon_x, mon_y, mon_w, mon_h, win_w, win_h
            )
        self._window.resize(win_w, win_h)
        self._window.move(x, y)
