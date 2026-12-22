# Installation

**English** · [Deutsch](INSTALL.de.md) · [Back to the overview](README.md)

EifelRP is not installed like a normal program. You extract a folder and start it from there. The game stays unchanged.

- [Install](#install)
- [First drive](#first-drive)
- [Coming from the original EifelRP](#coming-from-the-original-eifelrp)
- [Update](#update)
- [Back up your save](#back-up-your-save)
- [If something does not work](#if-something-does-not-work)
- [Try it without the game](#try-it-without-the-game)
- [On a real phone or tablet](#on-a-real-phone-or-tablet)
- [VR with OpenKneeboard (experimental)](#vr-with-openkneeboard-experimental)
- [Uninstall](#uninstall)

## Install

**You need:** Windows 10 or 11, Assetto Corsa EVO 0.10 or newer, and an internet connection for the first start.

1. **Install Python**, version 3.10 or newer, from [python.org](https://www.python.org/downloads/). Tick **"Add python.exe to PATH"** on the first page of the setup. If you already have it, skip this step.
2. **[Download](https://github.com/wurstkuchl-dev/EifelRP/releases/latest)** the file `eifelrp-career-v….zip`, not "Source code".
3. **Extract it** to a folder you can write to, for example `C:\Games\`. Do not start it from inside the ZIP file and do not use `C:\Program Files`.
4. **Double-click `start_eifelrp.bat`.** If Windows shows a blue warning, click **More info → Run anyway**. Windows does this with many files from the internet.
5. The first start installs the Python package `pywebview` and downloads the road map. Leave the console window open, EifelRP runs in it.

To quit, close the console window.

## First drive

1. Start the game and load **Eifel Free Roam**. The phone only appears there. If it does not, press `F10`.
2. Open **Garage** on the phone and claim your free starter car.
3. Switch to the same car in the in-game garage. EifelRP only reads the game and cannot do that for you. Jobs stay locked while you drive a car you do not own.
4. Take a job under **Courier** or **Rides** and follow the map.

If clicks go to the game instead of the phone, press `ALT+M`. Size, position, keys and language are under **Settings**.

## Coming from the original EifelRP

You can take your progress with you:

1. Close the original EifelRP.
2. Extract this edition into its **own** folder, not over the original one.
3. Copy **all** files named `eifel_rpg.db*` from the `data` folder of the original into the `data` folder of this edition. There can be up to three, and they belong together.
4. Keep the old folder as a backup.

Never run both at the same time. This edition checks for that at startup, the original does not.

## Update

From the first release that contains the updater, EifelRP asks at startup when a newer release exists: **Update now**, **Later** or **Skip this version**. It downloads the ZIP from this project's GitHub releases, checks it, backs up your save to `data/backups/` and the old program files to `data/update/`, and replaces the program files. If anything fails, the old version is put back and starts as usual. Files you changed yourself are named before they are replaced. **Settings → Updates** switches between OFF, Ask and Automatic, `start_eifelrp.bat --no-update` skips the check once. To go one version back, copy the folder `data/update/vorher-<version>/` over the EifelRP folder; if the newer version converted your save, also [restore the backup](#back-up-your-save) `data/backups/eifel_rpg.<date>.vorher-<version>.db`.

By hand (needed once to get the updater, and always possible):

1. Close EifelRP and [back up your save](#back-up-your-save).
2. Download the new ZIP and extract it over the existing folder. The ZIP contains a folder named `EifelRP`, so extract it to the place where that folder is. Replace files when asked.

Your save and your settings stay, the ZIP does not contain any.

## Back up your save

Close EifelRP and copy **all** files named `eifel_rpg.db*` from the `data` folder to a safe place. The latest changes can be in a second file, so one file alone is not enough. To restore, delete the `eifel_rpg.db*` files in `data` and copy the saved ones back.

EifelRP also makes copies on its own, in `data/backups/`: at the first start of a day (`daily`), before a career reset (`reset`), before an update (`vorher-<version>`) and before a new version converts the save to a new format (`schema8` is the save before the conversion from format 8). The newest five are kept, plus the newest one of each `schema`. The file name contains date and time.

To restore such a copy:

1. Close EifelRP.
2. Delete `eifel_rpg.db-wal` and `eifel_rpg.db-shm` in `data`, if they exist.
3. Copy the backup into `data` as `eifel_rpg.db`, replacing the file there.

After a `schema` copy, start the old version: the new one would convert the save again. A file `data/eifel_rpg.v8.db` from an earlier version stays where it is and can be restored the same way.

To start over, use **Settings → Reset Career Progress**.

## If something does not work

| Problem | Solution |
| :--- | :--- |
| "Python 3.10 or newer was not found" | Install Python (step 1). If it is installed: Windows Settings → Apps → Advanced app settings → App execution aliases, turn off `python.exe` and `python3.exe` |
| "Could not install pywebview" | Check the internet connection and start again. Or use `start_browser_only.bat`, which does not need it |
| "EifelRP is already running" | Close the other console window, then start again |
| The phone does not appear | Is Eifel Free Roam loaded? Press `F10`. If that does not help, set the game to borderless |
| The phone disappears now and then | That is intended with Alt+Tab, in the main menu and in replays |
| The phone blinks in and out | Two copies are running. Close all EifelRP console windows and start one |
| Clicks go to the game | Press `ALT+M` |
| Jobs are locked, the car is marked "UNOWNED" | You are driving a car you do not own in EifelRP. Buy it on the phone or switch to your own in the in-game garage |
| The phone is too small or too large | **Settings → Phone Scale** and **Text Size** |
| No phone at all, whatever you try | Start `start_browser_only.bat` and open `http://127.0.0.1:8765/` on a second monitor |

Nothing helps? [Report the problem](https://github.com/wurstkuchl-dev/EifelRP/issues/new/choose) with the text from the console window. It can contain your Windows user name, so remove that first.

## Try it without the game

Open a command prompt in the EifelRP folder and run:

```bat
start_eifelrp.bat --demo
```

The phone then shows a simulated drive. The demo has **its own save** (`data/eifel_rpg_demo.db` and `data/pois_demo.json`), your career is not touched. You can delete these files at any time while EifelRP is closed. Settings such as language are shared with the real game.

## On a real phone or tablet

Open **Settings → Real Phone (Wi-Fi QR)** on the phone overlay, switch on Wi-Fi access and scan the code with the device. It has to be in the same network. Alternatively start with `start_eifelrp.bat --lan` and open the address shown in the console window. If Windows asks about the firewall, allow **private** networks only.

> Only devices opened through the QR code or the full link (it ends in `?pair=…`) get in. Each stays paired through a cookie. **Whoever has the link can operate EifelRP**, so do not share it or show it in a stream. To unpair every device, switch Wi-Fi access off and on again, then scan the new code. Only the PC itself can switch Wi-Fi access. The connection is not encrypted, and the setting **stays on after a restart** until you switch it off again. Use it at home only, not in public or shared networks.

## VR with OpenKneeboard (experimental)

The phone is a normal Windows window and does not appear in the headset. [OpenKneeboard](https://openkneeboard.com) can show it there as two tabs, **Map** and **Phone**.

> **Not tested in a headset yet.** OpenKneeboard itself calls games like this one (DirectX 12 with OpenXR) experimental, so crashes are possible. If you try it, please [tell us](https://github.com/wurstkuchl-dev/EifelRP/issues) how it went.

**Once:**

1. Run `start_eifelrp.bat` once so that everything is installed, then close it.
2. Install OpenKneeboard, start it once and close it again.
3. Open a command prompt in the EifelRP folder. The first command only shows what would change, the second one applies it:

   ```bat
   py -3 tools\openkneeboard_setup.py
   py -3 tools\openkneeboard_setup.py --write
   ```

   It backs up your OpenKneeboard settings first, adds the two tabs and places your **first** kneeboard at the lower left. Other tabs and kneeboards stay. `--remove` takes the two tabs out again.
4. In OpenKneeboard, set wheel buttons under **Settings → Input**: `Recenter VR` (the most important one), `Next tab` and `Show/hide`.

**Every drive:**

1. Connect the headset and double-click `start_vr.bat`. It starts EifelRP and then OpenKneeboard.
2. Start the game in VR and load Eifel Free Roam.
3. Sit normally, look straight ahead and press `Recenter VR`. The phone should be at the lower left next to the wheel and grow while you look at it.

| Problem | Solution |
| :--- | :--- |
| A tab is empty or shows an error | EifelRP was not running yet. Close OpenKneeboard and use `start_vr.bat` |
| "Another EifelRP version is already running" | Close the original EifelRP, then start again |
| The game crashes in VR | Close OpenKneeboard and try without it |
| No announcements | Click into the game window once |

**Limits:** There is no mouse in VR, so take jobs on the monitor, the headset follows. EifelRP has to run on its normal port 8765.

## Uninstall

1. Close EifelRP.
2. If you set up VR, run `py -3 tools\openkneeboard_setup.py --remove` first.
3. Delete the EifelRP folder. This also deletes your save.
4. Optional: remove the Python package with `py -3 -m pip uninstall pywebview`.
