# AirDrop on Windows (experimental)

**State: the MultiDrop side is written and tested without a radio. It has not
yet been tried end to end with an iPhone.** Reports are very welcome.

## Why it is hard

AirDrop does not use your Wi-Fi network. Apple devices talk to each other over
AWDL, their own Wi-Fi link, hopping between channels 6, 44 and 149. Windows
Wi-Fi drivers have no way to send or receive these frames, and there is no
Windows API for it. No app can change that on its own: something has to take
the Wi-Fi card away from the normal driver and drive it directly.

Such programs exist for a few cards. Each one is a separate project, tied to
one chip:

| Wi-Fi card | PCI ID | Radio program | Needs a USB adapter |
|---|---|---|---|
| Realtek RTL8852CE | `10ec:c852` | [winawdl](https://github.com/raph559/winawdl) | no |
| MediaTek MT7921 | `14c3:7961` | [mtdrop](https://github.com/jp10b/mtdrop) | no |

Read their own notes before installing one. Both are early research code that
their authors have run on one machine each. They install their own driver for
the Wi-Fi card, and **normal Wi-Fi is off while their radio is on**. MultiDrop
does not include, install, start or stop them.

Any other built-in card (Intel, Qualcomm, other Realtek and MediaTek chips)
has no such program today. There, iPhones reach the PC with the LocalSend app
or the browser download, as before.

## What MultiDrop does

All of these programs give Windows a network adapter called `awdl0` while
their radio runs. MultiDrop brings everything above it:

- the AirDrop receiver and sender (the same code as on Linux),
- the announcement on `awdl0`, so iPhones list the PC,
- the Bluetooth advertisement that makes nearby iPhones turn AirDrop on
  before you send (Windows' own Bluetooth, no driver).

MultiDrop looks for `awdl0` every few seconds. When it appears, AirDrop
starts; when it goes, AirDrop stops. Nothing to switch on in MultiDrop.

## Try it

1. Ask MultiDrop what your PC has:

   ```
   multidrop airdrop check
   ```

   It lists the network cards, says whether a radio program is known for one
   of them, and whether `awdl0` is up.
2. Install the radio program for your card and turn its radio on. If it has
   its own AirDrop receiver running too, the PC shows up twice on the iPhone;
   run only its radio and AWDL parts if it lets you.
3. Let AirDrop through the firewall once: `MultiDrop.exe --allow-network`
   from an administrator prompt (or the notice in MultiDrop's window).
   Installs from before this feature have a rule without AirDrop's port 8771.
4. On the iPhone set AirDrop to **Everyone for 10 Minutes**. The PC appears
   in the share sheet, and iPhones appear in MultiDrop's device list.

## Limits

- Only the cards in the table, and only as well as their radio program works.
- "Contacts Only" does not work: MultiDrop has no Apple identity.
- Bluetooth is needed to send. Receiving works without it.
- If `multidrop airdrop check` shows `awdl0` but the iPhone does not list the
  PC, please open an issue with the output and the radio program's log.
