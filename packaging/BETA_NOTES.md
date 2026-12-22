## Test version: AirDrop on Windows without other programs

For PCs with one of these Wi-Fi cards: **AMD RZ616 / MediaTek MT7922**,
AMD RZ608 / MediaTek MT7921, MediaTek MT7920, MediaTek MT7925.

**Nobody has tried this with a real card and an iPhone yet, so you may be the
first.** The driver, the service and transfers pass our tests on Windows with
a pretended card. If you need your Wi-Fi right now, wait for the final version.

### How to test

1. Close nekodrop if it is running, and give the card back there.
2. Run `MultiDrop-Setup.exe` and leave **AirDrop** ticked. Windows asks for
   permission once.
3. On the iPhone: Settings → General → AirDrop → **Everyone for 10 Minutes**.
4. In MultiDrop, turn on the **AirDrop** switch. Your Wi-Fi goes off now, a
   network cable keeps working.
5. On the iPhone: Photos → Share → AirDrop → your PC. Then the other way
   round, from the PC to the iPhone.
6. About 15 seconds after the last transfer the Wi-Fi comes back by itself,
   after 10 minutes at the latest.

### Wi-Fi does not come back?

Restart the PC. If that does not help, run this as administrator:

```
"C:\Program Files\MultiDrop Radio\MultiDropRadio.exe" --give-back
```

*Settings → Apps → MultiDrop AirDrop radio* removes the radio completely.

### Tell us how it went

[Here](https://github.com/digitaldanis/multidrop/issues/new/choose), also when it
just works: your card, your Windows version, how far you got. If something
failed, the logs in `C:\Program Files\MultiDrop Radio\data` help a lot (open the
folder as administrator, look through them before you post them).
