"""The application: follows multidropd and connects tray, window and helpers."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from .common import APP_ID, APP_NAME, DEVICE_TTL, PROTO, human_size
from .screens import Mirror, doubletake_bin, is_mirror_target
from .service import Api, ApiError, Services
from .speakers import Speakers
from .toolkit import Dialog, in_thread, launch_uri, load_css, open_path, pick_files, tray_host
from .tray import Tray
from .window import Window

from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

class State:
    """What the tray and the window show."""

    def __init__(self, audio_ok: bool):
        self.alias = ""
        self.protocols: set[str] = set()
        self.download_dir = str(Path.home() / "Downloads")
        self.devices: list[dict] = []
        self.searching = False
        self.connected = False
        self.mirror_ok = doubletake_bin("doubletake") is not None
        self.mirror_error = ""
        self.screens: list[dict] = []       # AirPlay receivers with a screen
        self.streams: list[dict] = []       # doubletake's active streams
        self.audio_ok = audio_ok
        self.speakers: list[dict] = []      # AirPlay sinks
        self.audio_default = ""             # node.name of the default output

        self.airdrop: dict = {}             # multidropd's /api/airdrop

    @property
    def airdrop_state(self) -> str:
        return self.airdrop.get("state", "off")

    def airdrop_minutes_left(self) -> int | None:
        until = self.airdrop.get("until")
        return max(0, round((until - time.time()) / 60)) if until else None

    def playing_on(self) -> dict | None:
        return next((d for d in self.speakers if d["node"] == self.audio_default), None)

    def streaming(self) -> list[dict]:
        return [s for s in self.streams if s.get("state") in ("connecting", "streaming")]

    def headline(self) -> str:
        if not self.connected:
            return f"{APP_NAME} is starting …"
        return f"Visible as “{self.alias}”"


class MultidropApp(Adw.Application):
    def __init__(self, venv: Path, background: bool):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_OPEN)
        self.background = background        # start without a window
        self.services = Services(venv)
        self.api = Api(self.services.sock)
        self.mirror = Mirror()
        self.speakers = Speakers()
        self.state = State(self.speakers.ok)
        self.window: Window | None = None
        self.tray: Tray | None = None
        self.jobs: dict[str, str] = {}      # job id -> device name
        self.offer_dialogs: dict[str, Dialog] = {}
        self.last_search = 0.0
        self.minutes_left: int | None = None
        self.pin_asked: set[str] = set()
        self.airplay_caps: dict[str, dict] = {}
        self.device_seen: dict[str, tuple[float, dict]] = {}   # name -> (time, group)
        self.qr_dialog = None               # (job id, Dialog) while a QR code is shown

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        css = Gtk.CssProvider()
        load_css(css)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.hold()                         # lives on in the top bar
        try:
            self.tray = Tray(self)
        except GLib.Error as e:
            print(f"top bar icon unavailable: {e.message}", file=sys.stderr)
        if not tray_host():
            print("no StatusNotifier host: on GNOME install the extension "
                  "'AppIndicator and KStatusNotifierItem Support' for the top bar icon",
                  file=sys.stderr)
            self.background = False     # nothing to show it in
        self.services.ensure_daemon()
        GLib.timeout_add_seconds(1, self.tick)
        threading.Thread(target=self.event_loop, daemon=True).start()
        if self.state.mirror_ok:
            threading.Thread(target=self.mirror_loop, daemon=True).start()
        if self.state.audio_ok:
            threading.Thread(target=self.audio_loop, daemon=True).start()

    def do_activate(self) -> None:
        if not self.background or self.window is not None:
            self.show_window()
        self.background = False

    def do_open(self, files, _n, _hint) -> None:
        self.show_window()
        self.window.set_pending([f.get_path() for f in files if f.get_path()])
        self.refresh_devices()

    def show_window(self) -> None:
        if self.window is None:
            self.window = Window(self)
            if shot := os.environ.get("MULTIDROP_SNAPSHOT"):    # development aid
                GLib.timeout_add_seconds(8, self.snapshot, shot)
        self.window.present()
        if time.time() - self.last_search > 15:
            self.refresh_devices()

    def snapshot(self, path: str) -> bool:
        win = self.window
        paint = Gtk.WidgetPaintable(widget=win)
        snap = Gtk.Snapshot()
        paint.snapshot(snap, win.get_width(), win.get_height())
        node = snap.to_node()
        if node is not None:
            win.get_renderer().render_texture(node, None).save_to_png(path)
        return False

    def changed(self) -> None:
        if self.window is not None:
            self.window.update()
        if self.tray is not None:
            self.tray.rebuild()

    def toast(self, text: str, button=None, action=None) -> None:
        if self.window is not None and self.window.get_visible():
            self.window.toast(text, button, action)
        else:
            n = Gio.Notification.new(APP_NAME)
            n.set_body(text)
            self.send_notification(None, n)

    # daemon state

    def tick(self) -> bool:
        self.services.ensure_daemon()
        # Keep looking while the window is open: phones answer the BLE
        # wake-up with mDNS only after a few seconds, and only while visible.
        if self.window is not None and self.window.get_visible() \
                and time.time() - self.last_search > 12:
            self.refresh_devices()
        left = self.state.airdrop_minutes_left()
        if left != self.minutes_left:
            self.minutes_left = left
            self.changed()
        return True

    def event_loop(self) -> None:
        """Follow the daemon's events; reconnects when it restarts."""
        since, pid = 0, None
        while True:
            now_pid = self.services.pid()
            if now_pid is None:
                if self.state.connected:
                    GLib.idle_add(self.on_disconnected)
                time.sleep(1)
                continue
            if now_pid != pid:
                try:
                    status = self.api.request("GET", "/api/status")
                except ApiError:
                    time.sleep(1)
                    continue
                since, pid = 0, now_pid
                connected_at = time.time()
                GLib.idle_add(self.on_status, status)
            try:
                for ev in self.api.events(since):
                    since = max(since, ev.get("seq", 0))
                    if ev.get("time", 0) >= connected_at - 2:   # not the replayed history
                        GLib.idle_add(self.on_event, ev)
            except (ApiError, OSError):
                pass
            time.sleep(0.5)

    def on_disconnected(self) -> bool:
        self.state.connected = False
        self.state.protocols, self.state.airdrop = set(), {}
        self.changed()
        return False

    def on_status(self, status: dict) -> bool:
        st = self.state
        st.connected = True
        st.alias = status.get("alias", "")
        st.download_dir = status.get("download_dir", st.download_dir)
        st.protocols = set(status.get("protocols", {}))
        st.airdrop = status.get("airdrop", {})
        self.changed()
        self.refresh_devices()
        return False

    def refresh_devices(self) -> None:
        if self.state.searching or not self.state.connected:
            return
        self.state.searching = True
        self.last_search = time.time()
        self.changed()
        timeout = 12 if "airdrop" in self.state.protocols else 8

        def done(result, error):
            self.state.searching = False
            if error is None:   # our own Quick Share/LocalSend advert is not a peer
                now = time.time()
                for d in result:
                    local = all(str(t.get("address", "")).startswith("127.")
                                for t in d["targets"])
                    if d["name"] != self.state.alias and not local:
                        self.device_seen[d["name"]] = (now, d)
                # Keep what this search missed; phones answer late.
                self.device_seen = {n: v for n, v in self.device_seen.items()
                                    if now - v[0] <= DEVICE_TTL}
                self.state.devices = sorted((v[1] for v in self.device_seen.values()),
                                            key=lambda d: d["name"].lower())
            self.changed()
        in_thread(lambda: self.api.request("GET", f"/api/devices?refresh=1&timeout={timeout}",
                                      timeout=timeout + 15), done)

    # sending

    def pick_and_send(self, device: dict) -> None:
        if self.window is not None and self.window.pending:
            paths = self.window.pending
            self.window.set_pending([])
            self.send(device, paths)
            return
        parent = self.window if self.window and self.window.get_visible() else None
        pick_files(parent, f"Send to {device['name']}",
                   lambda paths: self.send(device, paths))

    def send(self, device: dict, paths: list[str]) -> None:
        target = {"qr": True} if device.get("qr") else {"key": device["targets"][0]["key"]}

        def request():
            try:
                return self.api.request("POST", "/api/send", {"target": target, "paths": paths},
                                   timeout=60)
            except ApiError as e:
                # A daemon restarted since the search does not know the key;
                # Quick Share and LocalSend work by address.
                t = device["targets"][0]
                if "unknown device" not in str(e) or t.get("protocol") == "airdrop" \
                        or not t.get("address"):
                    raise
                return self.api.request("POST", "/api/send", {
                    "target": {"protocol": t["protocol"], "address": t["address"],
                               "port": t.get("port")}, "paths": paths}, timeout=60)

        def done(result, error):
            if error is not None:
                self.toast(f"Sending to {device['name']} failed: {error}")
            else:
                self.jobs[result["job"]] = device["name"]
                self.set_progress(device["name"], 0.0)
        in_thread(request, done)

    def set_progress(self, name: str, fraction: float | None) -> None:
        if self.window is None or name not in self.window.bubbles:
            return
        bar = self.window.bubbles[name].progress
        bar.set_visible(fraction is not None)
        if fraction is not None:
            bar.set_fraction(fraction)

    # events

    def on_event(self, ev: dict) -> bool:
        kind = ev.get("event")
        if kind == "started":
            self.state.protocols = set(ev.get("protocols", {}))
            self.changed()
        elif kind == "airdrop":
            self.on_airdrop(ev["airdrop"])
        elif kind == "progress" and ev.get("job") in self.jobs:
            size = ev.get("size") or 0
            self.set_progress(self.jobs[ev["job"]],
                              min(1.0, ev.get("done", 0) / size) if size else 0.0)
        elif kind == "qr" and ev.get("job") in self.jobs:
            self.show_qr(ev["job"], ev.get("svg") or "")
        elif kind == "qr_scanned":
            self.close_qr()
            self.toast(f"QR code scanned by {ev.get('device') or 'phone'}")
        elif kind in ("job_done", "job_failed", "job_cancelled"):
            if self.qr_dialog is not None and self.qr_dialog[0] == ev.get("job"):
                self.close_qr()
            name = self.jobs.pop(ev.get("job"), None) or ev.get("info", {}).get("to", "?")
            self.set_progress(name, None)
            if kind == "job_done":
                self.toast(f"Sent to {name}")
            elif kind == "job_failed":
                self.toast(f"Sending to {name} failed: {ev.get('error', '')[:160]}")
        elif kind == "offer":
            self.ask(ev["offer"])
        elif kind in ("offer_accepted", "offer_rejected", "offer_expired", "offer_withdrawn"):
            dlg = self.offer_dialogs.pop(ev.get("id") or ev.get("offer", {}).get("id"), None)
            if dlg is not None:
                dlg.close()
        elif kind == "file_received":
            path = ev.get("path", "")
            self.toast(f"Received {ev.get('file')} from {ev.get('from')}", "Show",
                       lambda: open_path(path, containing=True))
        elif kind == "message":
            text = ev.get("text") or ""
            if ev.get("kind") == "url" or text.startswith(("http://", "https://")):
                self.toast(f"Link from {ev.get('from')}: {text[:80]}", "Open",
                           lambda: launch_uri(text))
            elif text:
                self.toast(f"Text from {ev.get('from')}: {text[:120]}", "Copy",
                           lambda: Gdk.Display.get_default().get_clipboard().set(text))
        return False

    def show_qr(self, job: str, svg: str) -> None:
        self.close_qr()
        picture = Gtk.Picture(can_shrink=True, width_request=260, height_request=260)
        try:
            texture = Gdk.Texture.new_from_bytes(GLib.Bytes.new(svg.encode()))
            picture.set_paintable(texture)
        except GLib.Error as e:
            print(f"QR code: {e.message}", file=sys.stderr)
        frame = Gtk.Box(halign=Gtk.Align.CENTER)
        frame.add_css_class("qr")
        frame.append(picture)

        def answered(response):
            if self.qr_dialog is not None and self.qr_dialog[0] == job:
                self.qr_dialog = None
                if response == "cancel":
                    in_thread(lambda: self.api.request("POST", f"/api/jobs/{job}/cancel"))
        self.show_window()
        dlg = Dialog(self.window, "Scan with your Android phone",
                     "Open the camera or Quick Share on the phone and scan this code. "
                     "The transfer then starts without searching.",
                     [("cancel", "Cancel")], None, answered, extra=frame)
        self.qr_dialog = (job, dlg)
        dlg.present()

    def close_qr(self) -> None:
        if self.qr_dialog is not None:
            _job, dlg = self.qr_dialog
            self.qr_dialog = None
            dlg.close()

    def ask(self, offer: dict) -> None:
        # Desktop notifications from multidropd cover the case without window.
        if self.window is None or not self.window.is_active():
            return
        files = offer.get("files", [])
        what = files[0]["name"] if len(files) == 1 else f"{len(files)} items"
        body = f"{what} ({human_size(offer.get('total_size'))}) via " \
               f"{PROTO.get(offer['protocol'], offer['protocol'])}"
        if offer.get("pin"):
            body += f"\nCode: {offer['pin']}"
        def answered(response):
            if self.offer_dialogs.pop(offer["id"], None) is None:
                return
            in_thread(lambda: self.api.request("POST", f"/api/offers/{offer['id']}",
                                          {"accept": response == "yes"}))
        dlg = Dialog(self.window, f"{offer['from']} wants to send you something", body,
                     [("no", "Decline"), ("yes", "Accept")], "yes", answered)
        self.offer_dialogs[offer["id"]] = dlg
        dlg.present()

    # AirDrop

    def airdrop_on(self, minutes: int) -> None:
        """See first what this computer can do: ask if the Wi-Fi goes off
        meanwhile, explain if something is missing."""
        self.show_window()

        def checked(status, error):
            if error is not None:
                self.toast(f"AirDrop: {error}")
                return
            setup = status.get("setup") or {}
            if not setup.get("ready") and not setup.get("wrong_channel"):
                self.airdrop_help(setup.get("say") or "AirDrop is not available here.",
                                  setup.get("url"))
            elif setup.get("keeps_wifi") is False:
                Dialog(self.window, f"Turn AirDrop on for {minutes} minutes?",
                       "Your Wi-Fi card can do either AirDrop or normal Wi-Fi: the Wi-Fi is "
                       "off while AirDrop is on, and comes back by itself soon after a "
                       "transfer or when the time is up.",
                       [("cancel", "Cancel"), ("on", "Turn on")], "on",
                       lambda r: self.start_airdrop(minutes) if r == "on" else None).present()
            else:
                self.start_airdrop(minutes)
        in_thread(lambda: self.api.request("GET", "/api/airdrop"), checked)

    def start_airdrop(self, minutes: int) -> None:
        def done(_status, error):
            if error is not None:
                self.airdrop_help(str(error))
        in_thread(lambda: self.api.request("POST", "/api/airdrop",
                                           {"on": True, "minutes": minutes}, timeout=180), done)

    def airdrop_help(self, text: str, url: str | None = None) -> None:
        self.show_window()
        more = [("more", "How to get it")] if url else []
        Dialog(self.window, "AirDrop is not on", text, [("ok", "OK"), *more], None,
               lambda r: launch_uri(url) if r == "more" else None).present()

    def on_airdrop(self, status: dict) -> None:
        was, self.state.airdrop = self.state.airdrop_state, status
        self.state.protocols -= {"airdrop"}
        if status.get("ready"):
            self.state.protocols |= {"airdrop"}
        if status["state"] == "on" and was != "on":
            self.toast(status.get("note") or "AirDrop is on")
            self.refresh_devices()
        elif status["state"] == "off" and was in ("on", "stopping"):
            self.toast(status.get("error") or "AirDrop is off again")
        self.changed()

    def airdrop_off(self) -> None:
        in_thread(lambda: self.api.request("POST", "/api/airdrop", {"on": False}, timeout=120),
                  lambda _r, e: self.toast(f"AirDrop: {e}") if e is not None else None)

    # AirPlay audio

    def audio_loop(self) -> None:
        while True:
            try:
                self.speakers.ensure(self.services.logs)
                sinks, default = self.speakers.state()
                GLib.idle_add(self.on_audio, sinks, default)
            except (OSError, ValueError, subprocess.SubprocessError) as e:
                print(f"AirPlay audio: {e}", file=sys.stderr)
                time.sleep(10)
            time.sleep(3)

    def on_audio(self, sinks: list, default: str) -> bool:
        st = self.state
        if (sinks, default) != (st.speakers, st.audio_default):
            st.speakers, st.audio_default = sinks, default
            self.changed()
        return False

    def audio_on(self, sink: dict) -> None:
        def done(_r, error):
            self.toast(f"Audio now plays on {sink['name']}" if error is None
                       else f"Could not select {sink['name']}: {error}")
            if error is None:
                self.state.audio_default = sink["node"]
                self.changed()
        in_thread(lambda: self.speakers.play_on(sink), done)

    def audio_pc(self) -> None:
        def done(_r, error):
            self.toast("Audio back on this computer" if error is None
                       else f"Switching back failed: {error}")
        in_thread(self.speakers.back_to_pc, done)

    def audio_volume(self, sink_id: int, value: float) -> None:
        # Coalesce slider drags: only the last value of a burst is sent.
        self.pending_volume = (sink_id, value)
        if not getattr(self, "volume_timer", 0):
            def send():
                self.volume_timer = 0
                sid, val = self.pending_volume
                in_thread(lambda: self.speakers.volume(sid, val))
                return False
            self.volume_timer = GLib.timeout_add(150, send)

    # AirPlay screen mirroring

    def mirror_loop(self) -> None:
        """Keep doubletake running and follow its devices and streams."""
        caps: dict[str, dict] = {}
        caps_at = 0.0
        while True:
            try:
                if time.time() - caps_at > 30 and self.services.pid() is not None:
                    try:
                        found = self.api.request("GET", "/api/airplay?timeout=8", timeout=20)
                        caps = {k: d for d in found for k in (d["device_id"], d["ip"]) if k}
                        caps_at = time.time()
                    except ApiError:
                        pass
                self.airplay_caps = caps
                self.mirror.ensure(self.services.logs)
                devices = self.mirror.request("devices").get("devices") or []
                status = self.mirror.request("status")
                GLib.idle_add(self.on_mirror, devices, status.get("streams") or [], "")
            except ApiError as e:
                GLib.idle_add(self.on_mirror, [], [], str(e))
                time.sleep(8)
            time.sleep(2)

    def on_mirror(self, devices: list, streams: list, error: str) -> bool:
        st = self.state
        screens = sorted((d for d in devices if is_mirror_target(d, self.airplay_caps)),
                         key=lambda d: d["name"].lower())
        before = (st.screens, st.streams, st.mirror_error)
        st.screens, st.streams, st.mirror_error = screens, streams, error
        for s in streams:
            if s.get("state") == "pin_required" and s.get("device_ip") not in self.pin_asked:
                self.pin_asked.add(s.get("device_ip"))
                self.ask_pin(s)
        gone = {ip for ip in self.pin_asked if ip not in {s.get("device_ip") for s in streams}}
        self.pin_asked -= gone
        if (st.screens, st.streams, st.mirror_error) != before:
            self.changed()
        return False

    def mirror_start(self, device: dict) -> None:
        def done(result, error):
            if error is not None or not result.get("ok"):
                self.toast(f"Mirroring to {device['name']} failed: "
                           f"{error or result.get('error')}")
            else:
                self.toast(f"Mirroring to {device['name']} – pick the screen "
                           "in the system dialog if asked")
        in_thread(lambda: self.mirror.request("connect", target=device["ip"],
                                         port=device.get("port")), done)

    def mirror_stop(self, ip: str | None) -> None:
        in_thread(lambda: self.mirror.request("disconnect", target=ip),
                  lambda r, e: self.toast("Mirroring stopped" if e is None and r.get("ok")
                                          else f"Stopping failed: {e or r.get('error')}"))

    def ask_pin(self, stream: dict) -> None:
        ip = stream.get("device_ip")
        name = stream.get("device") or ip
        password = stream.get("credential_kind") == "password"
        entry = Gtk.PasswordEntry(show_peek_icon=True) if password else \
            Gtk.Entry(input_purpose=Gtk.InputPurpose.DIGITS, max_length=8)
        entry.set_activates_default(True)

        def answered(response):
            code = entry.get_text().strip()
            if response == "ok" and code:
                in_thread(lambda: self.mirror.request("connect", target=ip, pin=code),
                          lambda r, e: None if e is None and r.get("ok") else
                          self.toast(f"Code rejected: {e or r.get('error')}"))
            else:
                self.mirror_stop(ip)
        self.show_window()
        Dialog(self.window, f"Pair with {name}",
               "Enter the device's password." if password else
               "Enter the code shown on the TV.",
               [("cancel", "Cancel"), ("ok", "Connect")], "ok", answered,
               extra=entry).present()
        entry.grab_focus()

    def quit_all(self) -> None:
        """Ends AirDrop first, so the Wi-Fi is restored; multidropd stays."""
        self.mirror.stop()
        self.speakers.stop()
        if self.window is not None:
            self.window.set_visible(False)

        def gone(*_):
            self.release()
            self.quit()
        if self.state.airdrop_state == "off":
            gone()
        else:
            in_thread(lambda: self.api.request("POST", "/api/airdrop", {"on": False},
                                               timeout=120), gone)


def run(venv: Path, background: bool, files: list[str]) -> int:
    GLib.set_prgname(APP_ID)        # X11 WM_CLASS = StartupWMClass of the .desktop file
    GLib.set_application_name(APP_NAME)
    app = MultidropApp(venv, background)
    return app.run([sys.argv[0], *(str(Path(f).resolve()) for f in files)])
