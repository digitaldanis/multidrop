"""Top bar icon: StatusNotifierItem and com.canonical.dbusmenu."""

from __future__ import annotations

import os
from pathlib import Path

from gi.repository import Gio, GLib

from .common import AIRDROP_MINUTES, APP_ID, APP_NAME, PROTO
from .toolkit import open_path

SNI_XML = """<node>
  <interface name="org.kde.StatusNotifierItem">
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconName" type="s" access="read"/>
    <property name="IconThemePath" type="s" access="read"/>
    <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <property name="Menu" type="o" access="read"/>
    <method name="Activate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
    <method name="SecondaryActivate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
    <method name="ContextMenu"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
    <method name="Scroll"><arg type="i" direction="in"/><arg type="s" direction="in"/></method>
    <signal name="NewIcon"/><signal name="NewToolTip"/><signal name="NewStatus"><arg type="s"/></signal>
  </interface>
  <interface name="com.canonical.dbusmenu">
    <property name="Version" type="u" access="read"/>
    <property name="TextDirection" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconThemePath" type="as" access="read"/>
    <method name="GetLayout">
      <arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="as" direction="in"/>
      <arg type="u" direction="out"/><arg type="(ia{sv}av)" direction="out"/>
    </method>
    <method name="GetGroupProperties">
      <arg type="ai" direction="in"/><arg type="as" direction="in"/>
      <arg type="a(ia{sv})" direction="out"/>
    </method>
    <method name="GetProperty">
      <arg type="i" direction="in"/><arg type="s" direction="in"/><arg type="v" direction="out"/>
    </method>
    <method name="Event">
      <arg type="i" direction="in"/><arg type="s" direction="in"/>
      <arg type="v" direction="in"/><arg type="u" direction="in"/>
    </method>
    <method name="EventGroup">
      <arg type="a(isvu)" direction="in"/><arg type="ai" direction="out"/>
    </method>
    <method name="AboutToShow"><arg type="i" direction="in"/><arg type="b" direction="out"/></method>
    <method name="AboutToShowGroup">
      <arg type="ai" direction="in"/><arg type="ai" direction="out"/><arg type="ai" direction="out"/>
    </method>
    <signal name="LayoutUpdated"><arg type="u"/><arg type="i"/></signal>
    <signal name="ItemsPropertiesUpdated"><arg type="a(ia{sv})"/><arg type="a(ias)"/></signal>
  </interface>
</node>"""

class Tray:
    PATH = "/StatusNotifierItem"
    MENU = "/MenuBar"

    def __init__(self, app):
        self.app = app
        self.items: dict[int, dict] = {}
        self.actions: dict[int, callable] = {}
        self.layout: list = []
        self.revision = 1
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        info = Gio.DBusNodeInfo.new_for_xml(SNI_XML)
        self.bus.register_object(self.PATH, info.lookup_interface("org.kde.StatusNotifierItem"),
                                 self.on_call, self.on_get, None)
        self.bus.register_object(self.MENU, info.lookup_interface("com.canonical.dbusmenu"),
                                 self.on_call, self.on_get, None)
        self.name = f"org.kde.StatusNotifierItem-{os.getpid()}-1"
        Gio.bus_own_name_on_connection(self.bus, self.name, Gio.BusNameOwnerFlags.NONE,
                                       None, None)
        # The extension may start after us (or restart): register again.
        Gio.bus_watch_name_on_connection(self.bus, "org.kde.StatusNotifierWatcher",
                                         Gio.BusNameWatcherFlags.NONE,
                                         lambda *_: self.register(), None)
        self.rebuild()

    def register(self) -> None:
        self.bus.call("org.kde.StatusNotifierWatcher", "/StatusNotifierWatcher",
                      "org.kde.StatusNotifierWatcher", "RegisterStatusNotifierItem",
                      GLib.Variant("(s)", (self.name,)), None,
                      Gio.DBusCallFlags.NONE, -1, None, None)

    # menu model: list of (props, action, children)
    def rebuild(self) -> None:
        self.items.clear()
        self.actions.clear()
        next_id = iter(range(1, 10_000))

        def item(label="", action=None, children=None, **props):
            i = next(next_id)
            p = dict(props)
            if label:
                p["label"] = label
            self.items[i] = p
            if action:
                self.actions[i] = action
            return (i, [c for c in children or []])

        def sep():
            return item(type="separator")

        st = self.app.state
        menu = []
        menu.append(item(st.headline(), enabled=False))
        menu.append(sep())
        if st.devices:
            for d in st.devices[:12]:
                protos = " · ".join(PROTO.get(t["protocol"], t["protocol"])
                                    for t in d["targets"])
                menu.append(item(f"{d['name']}  —  {protos}",
                                 lambda d=d: self.app.pick_and_send(d)))
        else:
            menu.append(item("Looking for devices …" if st.searching
                             else "No devices nearby", enabled=False))
        menu.append(item("Search again", self.app.refresh_devices))
        menu.append(sep())
        if st.airdrop_state in ("on", "starting"):
            left = st.airdrop_minutes_left()
            label = "AirDrop on" + (f" ({left} min left)" if left is not None else "")
            menu.append(item(label, self.app.airdrop_off,
                             **{"toggle-type": "checkmark", "toggle-state": 1}))
        else:
            subs = [item(f"for {m} minutes", lambda m=m: self.app.airdrop_on(m))
                    for m in AIRDROP_MINUTES]
            menu.append(item("Turn AirDrop on", None, subs,
                             **{"children-display": "submenu"}))
        menu.append(sep())
        for stream in st.streaming():
            menu.append(item(f"Stop mirroring to {stream.get('device') or stream.get('device_ip')}", lambda ip=stream.get("device_ip"): self.app.mirror_stop(ip)))
        if st.mirror_ok:
            busy = {s.get("device_ip") for s in st.streams}
            subs = [item(f"{d['name']}" + (f"  —  {d['model']}" if d.get("model") else ""),
                         lambda d=d: self.app.mirror_start(d))
                    for d in st.screens if d["ip"] not in busy]
            if not subs:
                subs = [item("No AirPlay screens found", enabled=False)]
            menu.append(item("Mirror screen", None, subs,
                             **{"children-display": "submenu"}))
        if st.audio_ok:
            current = st.playing_on()
            radio = {"toggle-type": "radio"}
            subs = [item("This computer", self.app.audio_pc,
                         **radio, **{"toggle-state": int(current is None)})]
            subs += [item(d["name"], lambda d=d: self.app.audio_on(d),
                          **radio, **{"toggle-state": int(current is d)})
                     for d in st.speakers]
            label = "Play audio on" + (f": {current['name']}" if current else "")
            menu.append(item(label, None, subs, **{"children-display": "submenu"}))
        menu.append(sep())
        menu.append(item(f"Open {APP_NAME}", self.app.show_window))
        menu.append(item("Received files", lambda: open_path(st.download_dir)))
        menu.append(sep())
        menu.append(item("Quit", self.app.quit_all))
        self.layout = menu
        self.revision += 1
        self.bus.emit_signal(None, self.MENU, "com.canonical.dbusmenu", "LayoutUpdated",
                             GLib.Variant("(ui)", (self.revision, 0)))

    def props(self, i: int) -> dict:
        p = {"visible": True, "enabled": True, **self.items.get(i, {})}
        out = {}
        for k, v in p.items():
            if isinstance(v, bool):
                out[k] = GLib.Variant("b", v)
            elif isinstance(v, int):
                out[k] = GLib.Variant("i", v)
            else:
                out[k] = GLib.Variant("s", v)
        return out

    def node(self, i: int, children: list, depth: int) -> tuple:
        kids = [GLib.Variant("(ia{sv}av)", self.node(c, cc, depth - 1))
                for c, cc in children] if depth != 0 else []
        props = self.props(i) if i else {"children-display": GLib.Variant("s", "submenu")}
        return (i, props, kids)

    def find(self, i: int, nodes: list) -> list | None:
        for n, kids in nodes:
            if n == i:
                return kids
            if (found := self.find(i, kids)) is not None:
                return found
        return None

    def on_call(self, _bus, _sender, _path, iface, method, params, inv) -> None:
        a = params.unpack()
        if method in ("Activate", "SecondaryActivate"):
            self.app.show_window()
            inv.return_value(None)
        elif method in ("ContextMenu", "Scroll"):
            inv.return_value(None)
        elif method == "GetLayout":
            parent, depth = a[0], a[1]
            kids = self.layout if parent == 0 else (self.find(parent, self.layout) or [])
            inv.return_value(GLib.Variant("(u(ia{sv}av))", (
                self.revision, self.node(parent, kids, depth))))
        elif method == "GetGroupProperties":
            ids = a[0] or list(self.items)
            inv.return_value(GLib.Variant("(a(ia{sv}))", (
                [(i, self.props(i)) for i in ids if i in self.items],)))
        elif method == "GetProperty":
            v = self.props(a[0]).get(a[1])
            inv.return_value(GLib.Variant("(v)", (v or GLib.Variant("s", ""),)))
        elif method == "Event":
            if a[1] == "clicked":
                self.click(a[0])
            inv.return_value(None)
        elif method == "EventGroup":
            for i, ev, _d, _t in a[0]:
                if ev == "clicked":
                    self.click(i)
            inv.return_value(GLib.Variant("(ai)", ([],)))
        elif method == "AboutToShow":
            if a[0] == 0:
                self.app.refresh_devices()
            inv.return_value(GLib.Variant("(b)", (False,)))
        elif method == "AboutToShowGroup":
            inv.return_value(GLib.Variant("(aiai)", ([], [])))
        else:
            inv.return_dbus_error("org.freedesktop.DBus.Error.UnknownMethod", method)

    def click(self, i: int) -> None:
        action = self.actions.get(i)
        if action:
            GLib.idle_add(lambda: action() and False)

    def on_get(self, _bus, _sender, _path, iface, prop):
        icons = str(Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
                    / "icons")
        if iface == "com.canonical.dbusmenu":
            return {"Version": GLib.Variant("u", 3),
                    "TextDirection": GLib.Variant("s", "ltr"),
                    "Status": GLib.Variant("s", "normal"),
                    "IconThemePath": GLib.Variant("as", [icons])}.get(prop)
        return {"Category": GLib.Variant("s", "ApplicationStatus"),
                "Id": GLib.Variant("s", APP_NAME.lower()),
                "Title": GLib.Variant("s", APP_NAME),
                "Status": GLib.Variant("s", "Active"),
                "IconName": GLib.Variant("s", APP_ID + "-symbolic"),
                "IconThemePath": GLib.Variant("s", icons),
                "ToolTip": GLib.Variant("(sa(iiay)ss)", (
                    "", [], APP_NAME, self.app.state.headline())),
                "ItemIsMenu": GLib.Variant("b", False),
                "Menu": GLib.Variant("o", self.MENU)}.get(prop)
