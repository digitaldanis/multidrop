## MultiDrop

Share files, your screen and audio with devices nearby – Linux and Windows.

### New in 0.4.0

- **AirDrop without other programs** – MultiDrop brings its own radio now, on
  Windows and on Linux. nekodrop is not needed any more, and there is nothing
  to install by hand on Ubuntu and Debian.
- **AirDrop on Windows (experimental)** – for PCs with a **MediaTek MT7921
  (AMD RZ608), MT7922 (AMD RZ616) or MT7925** Wi-Fi card. Setup offers it when it finds one; later use *Set up* in
  the window. The PC has no Wi-Fi while AirDrop is on and gets it back
  about 15 seconds after the last transfer, also after a crash or a power cut. The driver, the service and
  transfers are tested on Windows with a pretended card, not yet with a real
  one and an iPhone, so please [tell us](https://github.com/digitaldanis/multidrop/issues/new/choose)
  how it goes. Other cards (Intel, Realtek) are not supported on Windows yet;
  if you used nekodrop with 0.3, stay on 0.3 for now. iPhones reach every PC
  with the LocalSend app, as before.
- **Sending from Windows** – the first search could take 15 seconds and find
  nobody, because the connection went out through the wrong network adapter.
- **AirDrop on Linux** – the new package `multidrop-radio` comes along with
  `apt install multidrop`; there is an .rpm for Fedora. An installed Owly or
  omdrop-owl keeps working.

What the radio puts on your PC and how to remove it:
[docs/AIRDROP.md](https://github.com/digitaldanis/multidrop/blob/main/docs/AIRDROP.md).
The radio builds on mtdrop, winawdl, awdl-windows, OWL, Owly and mt76. Thank
you!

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
(see README), or download both packages and run
`sudo apt install ./multidrop_*_all.deb ./multidrop-radio_*_amd64.deb`.

**Other Linux:** unpack `MultiDrop-linux-*.tar.gz` (or clone the repository) and run
`tools/install-desktop.sh --pin` – desktop app with Quick Share, LocalSend,
AirDrop (supported Wi-Fi card + `multidrop-radio`), AirPlay mirroring and audio.
The Python package (`.whl`/`.tar.gz`) contains the CLI and the background service.

Test status and limitations: see the README.
