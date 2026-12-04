[简体中文](../../README.md) | **English** | [繁體中文](./README.zh-TW.md) | [日本語](./README.ja.md) | [한국어](./README.ko.md)

# Kindle Screensaver Switcher

Put your own pictures on your Kindle's sleep screen. **Pick → frame → push**, three steps.

![Workbench](../screenshots/readme/workbench.png)

## Three-minute start

### 1. Install once

Double-click `install.bat`. Then **reopen** PowerShell so the `kss` command becomes available.

Requires Windows and Python 3; the installer tells you if Python is missing.

### 2. Connect the device

Double-click `start-workbench.bat`; the browser opens the workbench.

First time: open **Connection**, enter the Kindle's IP, click **Save and connect**.
Don't know the IP? Click **Search for device** and it scans your subnet.

> Prerequisites: the Kindle is jailbroken with SSH running (port 2222), and both devices
> are on the same Wi-Fi. See the [jailbreak & SSH guides](../advanced.md#八相关教程).

![Connection](../screenshots/readme/connection.png)

### 3. Change the picture

1. Open **Crop image** and click **Choose image**;
2. Drag the cyan box over the part you want (corners resize);
3. Set **Index** = which slot to replace, then click **Push to Kindle**.

![Crop tool](../screenshots/readme/crop.png)

Press the power button to sleep the device — the new picture is there. The original on the device is backed up before every push; undo with `kss rollback`.

## What do you want to do?

| I want to… | How |
|---|---|
| See what's on the device | **Device wallpapers** tab |
| Replace one of them | Set **Index** in the crop tab, push |
| Delete one | Select it in **Device wallpapers** → **Delete** (backed up first) |
| Undo the last operation | `kss rollback` |
| Export without pushing | **Export PNG** in the crop tab |
| Keep the whole image, letterboxed | Tick **Fit whole image** (no framing needed) |
| Colour device (ColorSoft) | Tick **Keep color**, plus **Color boost** for a closer match |
| Device won't connect | Press the power button, wait 30 s, click **Reconnect** |
| Prefer the command line | Type `kss` in PowerShell for the menu |

## FAQ

| Symptom | Cause and fix |
|---|---|
| Can't connect, port 2222 no response | Device is asleep. Wake it, wait 30 s, confirm same Wi-Fi |
| Push succeeded but sleep screen unchanged | Size mismatch. Run `kss conn` for the screen size; pick the right model or tick **Fit whole image** |
| Antivirus warns | The tool calls the bundled ssh/scp — a false positive; allow it |
| Two pictures flash in sequence | System saver and KOReader's own saver coexist; normal |
| Can it remove ads? | No. Removing Special Offers means bypassing a paid Amazon subscription; cancel it in your Amazon account |

More detail in [Advanced guide](../advanced.md).

## More docs

- [Advanced guide](../advanced.md): full CLI reference, workbench pages, size table, routes A/B, backups, glossary
- [Deploy to your own server](../server-deploy.md) / [Cloudflare Tunnel](../cloudflare-tunnel.md): access from outside
- [Jailbreak & SSH guides](../advanced.md#八相关教程)

## License

MIT License. For your own jailbroken device only; no jailbreak components, no ad removal, no vendor firmware.
