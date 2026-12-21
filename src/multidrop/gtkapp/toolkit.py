"""GTK helpers and widgets that work with old and new versions."""

from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

CSS = """
.radar-ring {
  border-radius: 999px;
  padding: 14px;
  background: alpha(@accent_bg_color, 0.10);
  animation: radar 2.6s ease-out infinite;
}
@keyframes radar {
  from { box-shadow: 0 0 0 0 alpha(@accent_bg_color, 0.35); }
  to   { box-shadow: 0 0 0 34px alpha(@accent_bg_color, 0); }
}
.device {
  padding: 14px 10px 10px 10px;
  border-radius: 20px;
  transition: background 150ms;
}
.device:hover { background: alpha(currentColor, 0.06); }
.device:drop(active) {
  background: alpha(@accent_bg_color, 0.16);
  box-shadow: inset 0 0 0 2px @accent_bg_color;
}
.device-name { font-weight: 600; }
.pill {
  padding: 3px 11px;
  border-radius: 999px;
  font-size: 0.85em;
  background: alpha(currentColor, 0.07);
  color: alpha(currentColor, 0.55);
}
.pill.on { background: alpha(@success_color, 0.16); color: @success_color; }
.qr { background: white; padding: 12px; border-radius: 12px; }
.pending-bar { background: alpha(@accent_bg_color, 0.12); padding: 8px 14px; }
flowboxchild { border-radius: 20px; }
"""

# --- compatibility: GTK 4.6+ / libadwaita 1.1+ (Ubuntu 22.04, Debian 12,
# Fedora, Arch, openSUSE); newer widgets only where available.
ADW = (Adw.get_major_version(), Adw.get_minor_version())
GTK = (Gtk.get_major_version(), Gtk.get_minor_version())
if os.environ.get("MULTIDROP_OLD_GTK"):     # development aid: exercise the fallbacks
    ADW, GTK = (1, 1), (4, 6)


def in_thread(fn, done=None) -> None:
    """Run fn() in a thread; done(result, error) back on the GTK thread."""
    def work():
        try:
            result, error = fn(), None
        except Exception as e:      # shown to the user, never fatal
            result, error = None, e
        if done is not None:
            GLib.idle_add(lambda: done(result, error) and False)
    threading.Thread(target=work, daemon=True).start()


def launch_uri(uri: str) -> None:
    try:
        Gio.AppInfo.launch_default_for_uri(uri, None)
    except GLib.Error as e:
        print(f"cannot open {uri}: {e.message}", file=sys.stderr)

def open_path(path: str, containing: bool = False) -> None:
    if containing:
        # FileManager1: Nautilus, Dolphin, Nemo, Caja, Thunar select the file.
        try:
            Gio.bus_get_sync(Gio.BusType.SESSION).call_sync(
                "org.freedesktop.FileManager1", "/org/freedesktop/FileManager1",
                "org.freedesktop.FileManager1", "ShowItems",
                GLib.Variant("(ass)", ([Gio.File.new_for_path(path).get_uri()], "")),
                None, Gio.DBusCallFlags.NONE, 3000, None)
            return
        except GLib.Error:
            path = str(Path(path).parent)
    launch_uri(Gio.File.new_for_path(path).get_uri())

class Dialog:
    """Adw.AlertDialog (1.5+) or Adw.MessageDialog."""

    def __init__(self, parent, heading: str, body: str, responses: list[tuple[str, str]],
                 suggested: str | None = None, on_response=None, extra=None):
        if ADW >= (1, 5):
            self.dlg = Adw.AlertDialog(heading=heading, body=body)
        else:
            self.dlg = Adw.MessageDialog(transient_for=parent, heading=heading, body=body,
                                         modal=True)
        self.parent = parent
        for rid, label in responses:
            self.dlg.add_response(rid, label)
        if suggested:
            self.dlg.set_response_appearance(suggested, Adw.ResponseAppearance.SUGGESTED)
            self.dlg.set_default_response(suggested)
        self.dlg.set_close_response(responses[0][0])
        if extra is not None and ADW >= (1, 2):
            self.dlg.set_extra_child(extra)
        if on_response:
            self.dlg.connect("response", lambda _d, r: on_response(r))

    def present(self) -> None:
        if ADW >= (1, 5):
            self.dlg.present(self.parent)
        else:
            self.dlg.present()

    def close(self) -> None:
        if ADW >= (1, 5):
            self.dlg.force_close()
        else:
            self.dlg.close()

def pick_files(parent, title: str, on_paths) -> None:
    if GTK >= (4, 10):
        dialog = Gtk.FileDialog(title=title)

        def chosen(dlg, result):
            try:
                files = dlg.open_multiple_finish(result)
            except GLib.Error:
                return              # cancelled
            paths = [f.get_path() for f in files if f.get_path()]
            if paths:
                on_paths(paths)
        dialog.open_multiple(parent, None, chosen)
        return
    chooser = Gtk.FileChooserNative(title=title, transient_for=parent,
                                    action=Gtk.FileChooserAction.OPEN, select_multiple=True)

    def response(dlg, code):
        if code == Gtk.ResponseType.ACCEPT:
            files = dlg.get_files()
            paths = [files.get_item(i).get_path() for i in range(files.get_n_items())]
            if any(paths):
                on_paths([p for p in paths if p])
        dlg.destroy()
        pick_files.keep.discard(dlg)
    chooser.connect("response", response)
    pick_files.keep.add(chooser)    # the native chooser needs a live reference
    chooser.show()
pick_files.keep = set()

def load_css(provider) -> None:
    if hasattr(provider, "load_from_string"):
        provider.load_from_string(CSS)
    else:
        provider.load_from_data(CSS.encode(), -1)

def clear_box(box) -> None:
    if hasattr(box, "remove_all"):
        box.remove_all()
        return
    while (child := box.get_first_child()) is not None:
        box.remove(child)

class Banner(Gtk.Revealer):
    """Adw.Banner look-alike for libadwaita < 1.3."""

    def __init__(self, on_click):
        super().__init__()
        bar = Gtk.Box(spacing=12)
        bar.add_css_class("pending-bar")
        self.label = Gtk.Label(hexpand=True, xalign=0, wrap=True)
        self.button = Gtk.Button()
        self.button.connect("clicked", lambda *_: on_click(self))
        bar.append(self.label)
        bar.append(self.button)
        self.set_child(bar)

    def set_title(self, text: str) -> None:
        self.label.set_label(text)

    def set_button_label(self, text: str) -> None:
        self.button.set_label(text)

    def set_revealed(self, on: bool) -> None:
        self.set_reveal_child(on)

def tray_host() -> bool:
    """A StatusNotifier host runs (KDE, XFCE, Cinnamon, MATE, Budgie,
    GNOME with the AppIndicator extension)."""
    try:
        r = Gio.bus_get_sync(Gio.BusType.SESSION).call_sync(
            "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
            "NameHasOwner", GLib.Variant("(s)", ("org.kde.StatusNotifierWatcher",)),
            None, Gio.DBusCallFlags.NONE, 2000, None)
        return bool(r.unpack()[0])
    except GLib.Error:
        return False
