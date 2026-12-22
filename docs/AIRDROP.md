# AirDrop

AirDrop does not use your Wi-Fi network. Apple devices talk over AWDL, their
own Wi-Fi link on channels 6, 44 and 149, and normal Wi-Fi drivers cannot do
that. MultiDrop brings its own **radio** for it. Flip the AirDrop switch: the
radio takes the Wi-Fi card, this computer shows up on iPhones, iPads and Macs
nearby, and when the time is up the card goes back.

What can your computer do? `multidrop airdrop check` (changes nothing), or just
flip the switch.

| | Wi-Fi cards | Normal Wi-Fi meanwhile |
|---|---|---|
| Linux | about 25: MediaTek MT7925, Intel 9260 to BE200, Realtek RTL88xx … ([list](https://github.com/t4t5/owly#supported-hardware)) | stays on or pauses, depending on the card |
| Windows 10/11 (64-bit) | MediaTek MT7920, MT7921 (AMD RZ608), MT7922 (AMD RZ616) and MT7925, built in | pauses |

No such card? iPhones reach the PC with the free LocalSend app.

## How well is it tested?

- **Linux → Mac:** done with a MediaTek MT7925, with the radio of earlier
  versions.
- **Windows:** new in 0.4, please treat it as experimental. Every change is
  tested on a real Windows in CI: the driver is built, signed, accepted, loaded
  and removed; whole sessions run with a pretended card; and a Windows and
  a Linux send each other files over `awdl0`, both ways. The part that talks to the chip builds on two
  projects that exchanged files with iPhones, one computer each, with an MT7921
  and an MT7925. The MT7922 (RZ616) takes the same commands as the MT7921, with
  firmware of its own.
  **We have not tried our own build with a real card and an iPhone yet.**

If you do, please [tell us](../../../issues/new/choose) how it went, also when it
just works.

## Windows

`MultiDrop-Setup.exe` offers AirDrop when it finds a card that can do it; the
**Set up** button in MultiDrop's window does the same later. With the portable
version, run `MultiDrop-AirDrop-Setup.exe` from the
[download page](../../../releases/latest). Windows asks for permission once.

While AirDrop is on, **this PC has no Wi-Fi** (Ethernet keeps working). To keep
that short, AirDrop turns itself off about 15 seconds after the last transfer, or
after 10 minutes if nothing comes; a running transfer may finish first
(`end_after_transfer = 0` under `[airdrop]` in the config keeps it on). The card
then gets its own driver back and Windows connects again. To Windows it is a
new card every time. MultiDrop saves and restores your Wi-Fi networks; it does
not touch a card with settings it could not restore, which are a fixed IP
address or DNS server, a company network with a user name, and networks set by
an administrator. Networks of these kinds that you are *not* connected to may
have to be set up again.

What the setup puts on the PC, and why:

- A **service**, `MultiDropRadio`. It lends the card out and gives it back. It
  only runs while AirDrop is on, and once when Windows starts, to see whether a
  crash or a power cut left the card behind. If the service is broken, a
  scheduled task does the same.
- A small **driver** for the card. It runs in user mode, so a mistake in it
  cannot crash Windows, and it is only used while AirDrop is on.
- A **certificate**, made on your PC, because Windows wants a driver to be
  signed. The driver is signed with it and the key is deleted right away, so
  nobody can sign anything else with it, us included.

*Settings → Apps → MultiDrop AirDrop radio* removes all of it.

**Wi-Fi does not come back?** Restart the PC. If that does not help, run this as
administrator:

```
"C:\Program Files\MultiDrop Radio\MultiDropRadio.exe" --give-back
```

and send us the logs from `C:\Program Files\MultiDrop Radio\data` (only
administrators can open it). Addresses and names of devices are left out of them,
but look through them first.

## Linux

The radio is a package of its own, because it is a system service:

- **Debian, Ubuntu:** `sudo apt install multidrop` from our repository brings it
  along. By hand: `multidrop-radio_*.deb` from the
  [download page](../../../releases/latest).
- **Fedora:** `sudo dnf install ./multidrop-radio-*.x86_64.rpm`, same place.
- **Others:** `packaging/radio-linux/build.sh install` builds and installs it
  (needs Rust 1.88 or newer).

No password is needed at your own screen. MultiDrop asks first if the normal
Wi-Fi has to pause. If the card shares its channel with your Wi-Fi and that is
on another channel than 6, 44 or 149, MultiDrop moves to the same network on one
of them for the session and back afterwards (`switch_channel = false` under
`[airdrop]` in the config turns that off).

`owly doctor` says more about your card: the service is
[Owly](https://github.com/t4t5/owly), built by us. If you have Owly installed
already, MultiDrop uses that one; an installed
[omdrop-owl](https://github.com/t4t5/omdrop-owl) keeps working too.

## On the iPhone

Set AirDrop to **Everyone for 10 Minutes**. “Contacts Only” does not work:
that needs an Apple identity, which MultiDrop does not have.

## Command line

```
multidrop airdrop check             can this computer do AirDrop?
multidrop airdrop on --minutes 30   in the running MultiDrop
multidrop airdrop off
multidrop airdrop run               without a running MultiDrop, in the foreground
```

Your card is not on the list and you know your way around C? See
[native/](../native/README.md): a new chip is one more backend there.
