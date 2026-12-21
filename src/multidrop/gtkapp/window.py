"""The window: nearby devices, AirDrop, mirroring and audio."""

from __future__ import annotations

from pathlib import Path

from .common import APP_ID, APP_NAME, PROTO, QR_DEVICE
from .toolkit import ADW, Banner, clear_box, in_thread, open_path, tray_host

from gi.repository import Adw, Gdk, GLib, Gtk  # noqa: E402

class DeviceBubble(Gtk.Box):
    def __init__(self, app, device: dict):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                         halign=Gtk.Align.CENTER, width_request=132)
        self.app = app
        self.device = device
        self.add_css_class("device")
        avatar = Adw.Avatar(size=76, text=device["name"], show_initials=not device.get("qr"))
        if device.get("qr"):
            avatar.set_icon_name("camera-photo-symbolic")
        self.append(avatar)
        name = Gtk.Label(label=device["name"], wrap=True, lines=2, justify=Gtk.Justification.CENTER,
                         ellipsize=3, max_width_chars=16)
        name.add_css_class("device-name")
        self.append(name)
        kinds = "Scan the QR code with the camera" if device.get("qr") else \
            " · ".join(PROTO.get(t["protocol"], t["protocol"]) for t in device["targets"])
        sub = Gtk.Label(label=kinds, wrap=True, justify=Gtk.Justification.CENTER,
                        max_width_chars=18)
        sub.add_css_class("caption")
        sub.add_css_class("dim-label")
        self.append(sub)
        self.progress = Gtk.ProgressBar(visible=False, margin_top=4)
        self.append(self.progress)
        self.set_tooltip_text("Drop files here or click")

        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", self.on_drop)
        self.add_controller(drop)
        click = Gtk.GestureClick()
        click.connect("released", lambda *_: app.pick_and_send(device))
        self.add_controller(click)

    def on_drop(self, _target, value, _x, _y) -> bool:
        paths = [f.get_path() for f in value.get_files() if f.get_path()]
        if paths:
            self.app.send(self.device, paths)
        return bool(paths)

class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title=APP_NAME,
                         default_width=820, default_height=640)
        self.app = app
        self.bubbles: dict[str, DeviceBubble] = {}
        self.pending: list[str] = []

        if ADW >= (1, 4):
            view = Adw.ToolbarView()
        else:
            view = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            view.add_top_bar = view.append
            view.set_content = lambda w: (w.set_vexpand(True), view.append(w))
        header = Adw.HeaderBar()
        self.title = Adw.WindowTitle(title="Nearby", subtitle="")
        header.set_title_widget(self.title)
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Search again")
        refresh.connect("clicked", lambda *_: app.refresh_devices())
        header.pack_end(refresh)
        folder = Gtk.Button(icon_name="folder-download-symbolic",
                            tooltip_text="Received files")
        folder.connect("clicked", lambda *_: open_path(app.state.download_dir))
        header.pack_end(folder)
        self.mirror_btn = Gtk.MenuButton(tooltip_text="Mirror screen (AirPlay)")
        self.mirror_btn.set_child(Adw.ButtonContent(icon_name="video-display-symbolic",
                                                    label="Mirror"))
        self.mirror_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2,
                                   margin_top=6, margin_bottom=6, margin_start=6,
                                   margin_end=6, width_request=260)
        pop = Gtk.Popover(child=self.mirror_list)
        pop.connect("show", lambda *_: self.fill_mirror_list())
        self.mirror_btn.set_popover(pop)
        header.pack_start(self.mirror_btn)
        self.audio_btn = Gtk.MenuButton(tooltip_text="Play audio via AirPlay")
        self.audio_btn.set_child(Adw.ButtonContent(icon_name="audio-speakers-symbolic",
                                                   label="Audio"))
        self.audio_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2,
                                  margin_top=6, margin_bottom=6, margin_start=6,
                                  margin_end=6, width_request=260)
        pop = Gtk.Popover(child=self.audio_list)
        pop.connect("show", lambda *_: self.fill_audio_list())
        self.audio_btn.set_popover(pop)
        header.pack_start(self.audio_btn)
        view.add_top_bar(header)

        if ADW >= (1, 3):
            self.banner = Adw.Banner()
            self.banner.connect("button-clicked", self.on_banner)
        else:
            self.banner = Banner(self.on_banner)
        view.add_top_bar(self.banner)

        self.pending_bar = Gtk.Revealer()
        bar = Gtk.Box(spacing=12)
        bar.add_css_class("pending-bar")
        self.pending_label = Gtk.Label(hexpand=True, xalign=0)
        bar.append(self.pending_label)
        cancel = Gtk.Button(label="Cancel")
        cancel.add_css_class("flat")
        cancel.connect("clicked", lambda *_: self.set_pending([]))
        bar.append(cancel)
        self.pending_bar.set_child(bar)
        view.add_top_bar(self.pending_bar)

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                                max_children_per_line=6, min_children_per_line=2,
                                column_spacing=8, row_spacing=8, valign=Gtk.Align.START,
                                halign=Gtk.Align.CENTER, margin_top=28,
                                margin_start=24, margin_end=24)
        self.empty = Gtk.Label(label="Looking for devices …", margin_top=24,
                               justify=Gtk.Justification.CENTER, wrap=True)
        self.empty.add_css_class("dim-label")
        devices = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, vexpand=True)
        devices.append(self.flow)
        devices.append(self.empty)
        scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.set_child(devices)
        body.append(scroll)

        radar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                        halign=Gtk.Align.CENTER, margin_bottom=18, margin_top=8)
        ring = self.ring = Gtk.Box(halign=Gtk.Align.CENTER)
        ring.add_css_class("radar-ring")
        ring.append(Gtk.Image(icon_name=APP_ID, pixel_size=52))
        radar.append(ring)
        hint = Gtk.Label(label="Drop files on a device to send them.")
        hint.add_css_class("dim-label")
        radar.append(hint)
        self.visible_label = Gtk.Label()
        self.visible_label.add_css_class("heading")
        radar.append(self.visible_label)
        pills = Gtk.Box(spacing=6, halign=Gtk.Align.CENTER)
        self.pills = {}
        for key, label in PROTO.items():
            pill = Gtk.Label(label=label)
            pill.add_css_class("pill")
            pills.append(pill)
            self.pills[key] = pill
        radar.append(pills)
        body.append(radar)

        self.toasts = Adw.ToastOverlay()
        self.toasts.set_child(body)
        view.set_content(self.toasts)
        self.set_content(view)
        # Like a Mac app: closing the window keeps the top bar icon. Without
        # a tray host (plain GNOME) closing ends the app (see on_close).
        self.set_hide_on_close(True)
        self.connect("close-request", self.on_close)
        self.update()

    def on_close(self, _win) -> bool:
        if not tray_host():
            GLib.idle_add(lambda: self.app.quit_all() and False)
        return False

    def fill_audio_list(self) -> None:
        st = self.app.state
        clear_box(self.audio_list)
        title = Gtk.Label(label="Play audio on", xalign=0, margin_start=6,
                          margin_bottom=4)
        title.add_css_class("heading")
        self.audio_list.append(title)
        if not st.audio_ok:
            note = Gtk.Label(label="PipeWire tools are missing\n(pipewire, wpctl, pw-dump)",
                             xalign=0, margin_start=6)
            note.add_css_class("dim-label")
            self.audio_list.append(note)
            return
        current = st.playing_on()

        def row(label: str, active: bool, action, icon: str) -> None:
            btn = Gtk.Button()
            btn.add_css_class("flat")
            box = Gtk.Box(spacing=10)
            box.append(Gtk.Image(icon_name=icon))
            box.append(Gtk.Label(label=label, xalign=0, hexpand=True))
            check = Gtk.Image(icon_name="object-select-symbolic")
            check.set_opacity(1 if active else 0)
            box.append(check)
            btn.set_child(box)
            btn.connect("clicked", lambda *_: (self.audio_btn.popdown(), action()))
            self.audio_list.append(btn)

        row("This computer", current is None, self.app.audio_pc, "computer-symbolic")
        for d in st.speakers:
            row(d["name"], current is d, lambda d=d: self.app.audio_on(d),
                "audio-speakers-symbolic")
        if not st.speakers:
            note = Gtk.Label(label="Looking for AirPlay speakers …", xalign=0,
                             margin_start=6)
            note.add_css_class("dim-label")
            self.audio_list.append(note)
        if current is not None:
            scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 1, 0.02)
            scale.set_draw_value(False)
            scale.set_margin_top(6)
            sink_id = current["id"]
            in_thread(lambda: self.app.speakers.volume(sink_id),
                      lambda v, e: scale.set_value(v if e is None else 1.0))
            scale.connect("value-changed", lambda sc: self.app.audio_volume(
                sink_id, sc.get_value()))
            box = Gtk.Box(spacing=8, margin_start=6, margin_end=6)
            box.append(Gtk.Image(icon_name="audio-volume-low-symbolic"))
            scale.set_hexpand(True)
            box.append(scale)
            box.append(Gtk.Image(icon_name="audio-volume-high-symbolic"))
            self.audio_list.append(box)

    def fill_mirror_list(self) -> None:
        st = self.app.state
        clear_box(self.mirror_list)
        title = Gtk.Label(label="Mirror screen", xalign=0, margin_start=6,
                          margin_bottom=4)
        title.add_css_class("heading")
        self.mirror_list.append(title)

        def row(label: str, sub: str, action, icon: str) -> None:
            btn = Gtk.Button()
            btn.add_css_class("flat")
            box = Gtk.Box(spacing=10)
            box.append(Gtk.Image(icon_name=icon))
            texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            texts.append(Gtk.Label(label=label, xalign=0))
            if sub:
                small = Gtk.Label(label=sub, xalign=0)
                small.add_css_class("caption")
                small.add_css_class("dim-label")
                texts.append(small)
            box.append(texts)
            btn.set_child(box)
            btn.connect("clicked", lambda *_: (self.mirror_btn.popdown(), action()))
            self.mirror_list.append(btn)

        if not st.mirror_ok:
            note = Gtk.Label(label="doubletake is missing.\nInstall it with\n"
                                   "multidrop-fetch-doubletake", xalign=0, margin_start=6)
            note.add_css_class("dim-label")
            self.mirror_list.append(note)
            return
        for s in st.streaming():
            ip = s.get("device_ip")
            row(f"Stop {s.get('device') or ip}",
                "mirroring" if s.get("state") == "streaming" else "connecting …",
                lambda ip=ip: self.app.mirror_stop(ip), "media-playback-stop-symbolic")
        busy = {s.get("device_ip") for s in st.streams}
        for d in st.screens:
            if d["ip"] not in busy:
                row(d["name"], d.get("model") or "", lambda d=d: self.app.mirror_start(d),
                    "video-display-symbolic")
        if not st.screens:
            note = Gtk.Label(label=st.mirror_error or "Looking for Apple TVs and "
                             "AirPlay TVs …", xalign=0, wrap=True, margin_start=6)
            note.add_css_class("dim-label")
            self.mirror_list.append(note)

    def on_banner(self, _banner) -> None:
        if self.app.state.airdrop_state == "on":
            self.app.airdrop_off()
        else:
            self.app.airdrop_on(30)

    def set_pending(self, paths: list[str]) -> None:
        self.pending = paths
        if paths:
            what = Path(paths[0]).name if len(paths) == 1 else f"{len(paths)} files"
            self.pending_label.set_markup(
                f"Send <b>{GLib.markup_escape_text(what)}</b> – click a device")
        self.pending_bar.set_reveal_child(bool(paths))

    def toast(self, text: str, button: str | None = None, action=None) -> None:
        t = Adw.Toast(title=GLib.markup_escape_text(text), timeout=5)
        if button and action:
            t.set_button_label(button)
            t.connect("button-clicked", lambda *_: action())
        self.toasts.add_toast(t)

    def update(self) -> None:
        st = self.app.state
        self.title.set_subtitle(st.headline())
        if st.playing_on():
            self.audio_btn.add_css_class("suggested-action")
        else:
            self.audio_btn.remove_css_class("suggested-action")
        if st.streaming():
            self.mirror_btn.add_css_class("suggested-action")
            self.mirror_btn.set_tooltip_text("Mirroring")
        else:
            self.mirror_btn.remove_css_class("suggested-action")
            self.mirror_btn.set_tooltip_text("Mirror screen (AirPlay)")
        self.visible_label.set_label(st.headline())
        for key, pill in self.pills.items():
            if key in st.protocols:
                pill.add_css_class("on")
            else:
                pill.remove_css_class("on")
        if st.airdrop_state == "on":
            left = st.airdrop_minutes_left()
            self.banner.set_title("AirDrop is on – Apple devices can see this computer"
                                  + (f" ({left} min left)" if left is not None else ""))
            self.banner.set_button_label("Turn off")
        elif st.airdrop_state in ("starting", "stopping"):
            self.banner.set_title(f"AirDrop is {st.airdrop_state} …")
            self.banner.set_button_label(None if ADW >= (1, 3) else "")
        else:
            self.banner.set_title("AirDrop is off – Quick Share and LocalSend are on")
            self.banner.set_button_label("Turn AirDrop on")
        self.banner.set_revealed(True)

        # Always offered: works even when a phone does not show up in the search.
        shown = st.devices + ([QR_DEVICE] if "quickshare" in st.protocols else [])
        keys = [d["name"] for d in shown]
        if keys != list(self.bubbles):
            clear_box(self.flow)
            old = self.bubbles
            self.bubbles = {}
            for d in shown:
                b = DeviceBubble(self.app, d)
                if d["name"] in old and old[d["name"]].progress.get_visible():
                    b.progress.set_visible(True)
                    b.progress.set_fraction(old[d["name"]].progress.get_fraction())
                self.bubbles[d["name"]] = b
                self.flow.append(b)
        self.empty.set_visible(not st.devices)
        self.ring.set_visible(not st.devices)       # the room belongs to the devices
        self.empty.set_label("Looking for devices …" if st.searching or not st.connected
                             else "No devices nearby yet.\nAndroid: Quick Share on “Everyone” · Samsung: "
                                  "QR code tile\nLocalSend: keep the app open · iPhone/Mac: "
                                  "turn AirDrop on")
