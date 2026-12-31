# AirDrop

AirDrop does not use your Wi-Fi network. Apple devices talk over AWDL, their
own Wi-Fi link on channels 6, 44 and 149, and `awdl0` is the network interface
it appears as. MultiDrop speaks AirDrop itself; a separate program, the
**radio**, has to provide `awdl0`. You install it once. After that the AirDrop
switch in MultiDrop does the rest: it starts the radio, announces this
computer, and gives the Wi-Fi card back when the time is up.

| | Radio | Wi-Fi cards |
|---|---|---|
| Linux | [Owly](https://github.com/t4t5/owly) (MIT) | about 25: MediaTek MT7925, Intel 9260 to BE200, Realtek RTL88xx … ([list](https://github.com/t4t5/owly#supported-hardware)) |
| Windows | [nekodrop](https://github.com/zheznanohana/nekodrop) (GPL-2.0) | Intel AX200 to BE211, MediaTek MT7902 to MT7927, several Realtek ([list](https://github.com/zheznanohana/nekodrop/blob/main/docs/COMPATIBILITY.md)) |

What does your computer have? `multidrop airdrop check` (read-only).

**Tested:** Linux → Mac with omdrop-owl on a MediaTek MT7925, and Linux →
iPhone with Owly on a Realtek RTL8922AE ([#39](../../../issues/39)): the
iPhone is found and small files arrive, a 5 MB video was still slow or got
stuck. The rest (nekodrop, the switch) is tested in CI without a radio: two MultiDrops
find each other and send a file over a real network interface, on Linux and on
Windows. Not yet tried: a Windows PC with nekodrop and an iPhone. If you do,
please [tell us](../../../issues/new/choose) how it went.

## Linux

```bash
tools/install-airdrop.sh        # Debian, Ubuntu, Fedora: downloads Owly, checks its SHA-256
yay -S owly                     # Arch
```

Then turn AirDrop on in MultiDrop. No password is needed at your own screen.
Whether the normal Wi-Fi stays on depends on the card; MultiDrop asks first if
it does not. If the card shares its channel with your Wi-Fi and that is on
another channel than 6, 44 or 149, MultiDrop moves to the same network on one
of them for the session and back afterwards (`switch_channel = false` under
`[airdrop]` in the config turns that off).

**Large files are slow?** Look at the channel first. In the test above a 5 MB
video did not get through on channel 6 with the Wi-Fi staying on, and did on
channel 44: Apple devices are on channel 6 only for a small part of the time.
The percentage is what the iPhone has really received, and `multidropd -v`
says after each transfer how many packets had to be sent again. Many of them
mean a bad radio link.

`owly doctor` says more about your card. An installed
[omdrop-owl](https://github.com/t4t5/omdrop-owl), which earlier versions of
MultiDrop used, keeps working.

## Windows

1. Turn AirDrop on in MultiDrop. It looks at your Wi-Fi card and says whether
   there is a radio for it.
2. Install [nekodrop](https://github.com/zheznanohana/nekodrop/releases/latest)
   and read its notes first: it replaces the driver of your Wi-Fi card while
   its radio runs. Its Start menu entry “restore Windows Wi-Fi” undoes that.
3. In nekodrop, turn **Allow receiving** off. Otherwise both programs receive
   and iPhones list this PC twice.
4. Turn AirDrop on in MultiDrop again. Say **Yes** when Windows asks to let
   phones connect.

MultiDrop contains no part of nekodrop. It asks nekodrop's service to switch
the radio on and off, over the service's local pipe, and nothing else.
[winawdl](https://github.com/raph559/winawdl) (Realtek RTL8852CE) and
[mtdrop](https://github.com/jp10b/mtdrop) (MediaTek MT7921) also bring up
`awdl0`: start their radio yourself, MultiDrop notices and serves AirDrop.

No radio for your card? iPhones reach this PC with the free LocalSend app.

## On the iPhone

Set AirDrop to **Everyone for 10 Minutes**. “Contacts Only” does not work:
that needs an Apple identity, which MultiDrop does not have.

### MultiDrop does not find the iPhone

- Unlock it and set AirDrop to Everyone again: after 10 minutes iOS goes back to
  “Contacts Only”.
- Bluetooth must be on, on both sides. MultiDrop wakes the phone with it. On
  Linux, BlueZ 5.77 or newer (`bluetoothctl --version`) wakes it faster.
- Give it time and search again. A sleeping phone can take 10 seconds or more.
- Linux: `ip -6 neigh show dev awdl0` lists the devices the radio hears. Nothing
  there: it does not hear the phone. To see what they answer, quit MultiDrop,
  run `multidrop -v airdrop run` in a terminal and `multidrop devices --via
  airdrop` in a second one, and look for `trying peer …` in the first.
- While MultiDrop searches or sends, the wake-up carries your Bluetooth adapter's
  address. `ble_connectable = false` under `[airdrop]` in the config uses a random
  one instead.

## Command line

```
multidrop airdrop check             can this computer do AirDrop?
multidrop airdrop on --minutes 30   in the running MultiDrop
multidrop airdrop off
multidrop airdrop run               without a running MultiDrop, in the foreground
```
