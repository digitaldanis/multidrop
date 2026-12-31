## MultiDrop

Share files, your screen and audio with devices nearby – Linux and Windows.

### New in 0.3.3

- **AirDrop on Linux: large files over a bad radio link** – after a gap in the
  radio the PC waited longer and longer before it sent again, up to two
  minutes, and the transfer looked frozen. It now tries again every second.
  That takes Linux 6.15 or newer (`uname -r`); on older ones it helps only a
  little. It is for links that lose packets and does not make a slow one
  faster. I could measure it only on a simulated link so far, not with an
  iPhone.
- **AirDrop on Linux: the percentage is real** – it counts what the phone has
  received, not what is waiting to be sent. Text and other files that shrink
  when packed still jump to 100 % at the end. A connection that is gone ends
  with an error after two minutes instead of hanging for a quarter of an hour.
- Receiving waits 60 s instead of 30 s for a sender that has gone quiet.
- Finding iPhones with 0.3.2 is confirmed with a real iPhone. Thanks
  @alexm8002 for testing and measuring all this (#39).

### New in 0.3.2

- **AirDrop on Linux: a new way to find iPhones** – MultiDrop only listened for
  devices that announce themselves, and what an iPhone announces does not
  arrive on Linux. It now also asks every device the radio hears, again and
  again until the phone is awake. So far this is tested with Owly's receiver
  in place of the phone, not with a real iPhone, so please tell us how it goes.
  Thanks @alexm8002 (#39).
- **AirDrop to a PC with Owly** works; Owly refused the connection before.
- **AirDrop: iPhones that change their address** are offered under the new one,
  and `multidrop devices --via airdrop` searches for 12 s instead of 4.
- **Security:** while AirDrop was on, somebody nearby could fill the memory and
  the disk of the PC with one small request, without you accepting anything.
  Such requests are refused now. Please update.
- Switching AirDrop off during a search also ends the Bluetooth wake-up.

### New in 0.3.1

- **Windows: MultiDrop did not start** and showed *no protocol could be
  started … winerror 10013*. Windows can block the ports MultiDrop uses,
  mostly on PCs with Hyper-V, WSL or Docker. MultiDrop now takes other ports
  by itself and phones still find it. If the window then says *Phones can't
  reach this PC yet*, click **Let phones connect** once (installing the update
  with `MultiDrop-Setup.exe` does it too).
- If MultiDrop really cannot start, it says why instead of showing a traceback.

### New in 0.3.0

- **AirDrop on Windows** – with a supported Wi-Fi card (most current Intel and
  MediaTek ones, several from Realtek) and the free program
  [nekodrop](https://github.com/zheznanohana/nekodrop) as the radio. Flip the
  AirDrop switch: MultiDrop says whether your card can do it and what is
  missing. This is new: the MultiDrop side is tested on Windows without an
  iPhone, so please tell us how it goes. Without such a card, iPhones use the
  LocalSend app as before.
- **AirDrop on Linux with about 25 Wi-Fi cards** instead of two, through
  [Owly](https://github.com/t4t5/owly): `tools/install-airdrop.sh`. Thanks
  @alexm8002 for pushing for this (#39). omdrop-owl keeps working.
- **An AirDrop switch** in the window, on both systems. AirDrop goes on and off
  in the running app, which used to restart itself for that; the Wi-Fi
  only changes channel when that is what stands in the way, and comes back
  even if MultiDrop crashes.
- **New look** – devices around you as in AirDrop, the rarely used things out
  of the way, usable with the keyboard, light and dark.
- Fixes: AirDrop reported "no Wi-Fi" when `iw` was not on the PATH; the Linux
  app could stop a second MultiDrop that was none of its business.
- Thanks @IvanChanPing for five fixes to AirDrop on Windows (#45–#49).

Details: [docs/AIRDROP.md](https://github.com/digitaldanis/multidrop/blob/main/docs/AIRDROP.md)

### New in 0.2.3

- **AirDrop: videos and Live Photos arrive** – iPhones send every part of a
  video or Live Photo and then never close the upload. MultiDrop waited
  forever; now it saves the files as soon as the whole archive is there, and
  gives up cleanly after 30 s without data. This may be why some transfers
  never finished (#39). Thanks @IvanChanPing (#43).
- **AirDrop: "Declined" on the iPhone** – when you decline, the iPhone now
  shows "Declined" instead of staying on "Waiting" (#42).
- **AirDrop: found faster** – the announcement tells iPhones that the PC has
  only an IPv6 address, so they stop waiting for an IPv4 one (#44).

### New in 0.2.2

- **AirDrop on non-English systems** – Wi-Fi detection failed when the
  system language wasn't English or German (for example Spanish or French),
  so starting AirDrop from the app stopped with "no active Wi-Fi
  connection". MultiDrop now reads NetworkManager's output in a fixed
  language. Thanks @AdrianUrtiz (#38) and @alexm8002 (#39).
- **AirDrop without Wi-Fi connection** – on Ethernet or with no Wi-Fi
  network connected, the app now starts AirDrop and leaves the Wi-Fi alone
  instead of failing.
- **AirPlay audio on Sonos confirmed** – playing the PC's sound on Sonos
  speakers now tested with real devices (AirPlay speakers in general work
  too).
- **Python 3.15** – receiving AirDrop archives failed because of a change in
  Python's gzip module; fixed.
- **Building omdrop-owl** – `tools/build-omdrop-owl.sh` links libm again
  (newer toolchains stopped with `undefined reference to symbol 'floor'`).
- 0.2.1 (below) was never published on its own; its changes are part of
  this release.

### New in 0.2.1

- **Windows: no more empty white window** – when the app window (WebView2)
  fails to start, MultiDrop closes it and opens in the browser instead; the
  notification area icon keeps working. When it starts with Windows, nothing
  opens.
- **winget** – manifest in `packaging/winget/`; `winget install multidrop`
  works once it is accepted into the winget catalog.

### New in 0.2.0

- **Windows installer** – `MultiDrop-Setup.exe` installs just for you, no admin
  rights, with Start menu entry, *Send to* and *Start with Windows*.
- **Windows app window** – MultiDrop opens in its own window, explains on first
  start how phones send to it and keeps receiving in the notification area.
- **Explorer "Send to"** – right-click files → *Send to* → *MultiDrop*, then
  click a device.
- **AirPlay on Windows** – mirror the screen to Apple TV, Macs and AirPlay
  TVs (with `MultiDrop-Setup.exe`), and play the PC's sound on AirPlay
  speakers.
- **Phones reach the PC without setup** – Windows asks once for a firewall
  rule that lets in devices on your local network only (any Wi-Fi, nothing
  from the internet). Uninstalling removes it.
- **Browser download follows the network** – the link and QR code move along
  when the PC switches Wi-Fi; optional https link.
- **Command line on Windows** – `multidrop send/devices/receive/share` talk to
  the running app; the test suite now runs on Windows in CI.
- **Security:** received file names could point outside the download folder
  (names starting with `//`, and drive letters or network paths on Windows).
  They now always stay inside it. Please update.
- Fixes: AirPlay calls that time out are cancelled cleanly; the browser
  download stops reliably after it expires or after too many wrong PINs;
  file names Windows doesn't allow (`CON`, `a?.txt`) no longer fail; the
  local API answers bad input with 400 instead of a server error.
- **iPhones:** use the free LocalSend app. Safari on many iPhones refuses the
  browser download on a home network.

**Windows:** run `MultiDrop-Setup.exe` (per-user install, no admin rights) or
the portable `MultiDrop.exe` (Quick Share, LocalSend, browser download,
Explorer "Send to", AirPlay audio to speakers; no screen mirroring). MultiDrop
opens in its own window and keeps receiving in the notification area when you
close it. Click **Yes** when Windows asks once, so phones on your Wi-Fi can
reach the PC.

**Ubuntu/Debian:** `sudo apt install multidrop` after adding the APT repository
(see README), or `sudo apt install ./multidrop_*_all.deb`.

**Other Linux:** unpack `MultiDrop-linux-*.tar.gz` (or clone the repository) and run
`tools/install-desktop.sh --pin` – desktop app with Quick Share, LocalSend,
AirDrop (supported Wi-Fi card + Owly), AirPlay mirroring and audio.
The Python package (`.whl`/`.tar.gz`) contains the CLI and the background service.

Test status and limitations: see the README.
