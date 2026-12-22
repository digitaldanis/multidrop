# What needs root

MultiDrop itself runs without root. Only these one-time steps need
administrator rights.

## AirDrop

The Wi-Fi radio for AirDrop is a separate program that you install once; see
[AIRDROP.md](AIRDROP.md). MultiDrop uses it as a normal user.

## System packages for the desktop app

`tools/install-desktop.sh` lists missing packages with the right command, e.g.
for Debian/Ubuntu:

```bash
sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 network-manager pkexec
sudo apt install gnome-shell-extension-appindicator          # top bar icon on GNOME
# screen mirroring (doubletake):
sudo apt install gstreamer1.0-plugins-base gstreamer1.0-plugins-good \
     gstreamer1.0-plugins-bad gstreamer1.0-plugins-ugly gstreamer1.0-libav \
     gstreamer1.0-pipewire pulseaudio-utils
```

## Firewall

With a firewall enabled, allow these on the local network:

| Port | Protocol | Purpose |
|---|---|---|
| 5353/udp | mDNS | finding devices (Quick Share, AirDrop, AirPlay) |
| 53317/tcp+udp | LocalSend | send, receive, discovery |
| 53318/tcp | Quick Share | receive |
| 53320/tcp | browser download | only while `multidrop share` runs |
| 8771-8775/tcp | AirDrop | only on `awdl0`, from `fe80::/64` |

If one of our ports is in use or blocked, MultiDrop takes the one 10000 below
(43317, 43318, 43320) and says so in its log.

Example with `ufw`: `sudo ufw allow from 192.168.0.0/16 to any port 53317:53318 proto tcp`
(and likewise for the other rows). On Windows the firewall asks when
MultiDrop.exe starts for the first time – allow "Private networks".
