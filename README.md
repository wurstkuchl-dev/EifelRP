# EifelRP Career Edition

**English** · [Deutsch](README.de.md)

A career for the Eifel Free Roam in **Assetto Corsa EVO**: a smartphone on your screen with courier jobs, passengers, a garage, a bank account and sat-nav. This edition adds regular guests and a German version.

> **Unofficial extended version of [EifelRP](https://github.com/stralec/EifelRP) by stralec**, based on v0.3.0. Most of what you see here is their work. Please report problems with this edition [here](https://github.com/wurstkuchl-dev/EifelRP/issues), not to the original author.

![The phone: home screen, map, EifelBank and settings](docs/phone-en.png)

**[Download](https://github.com/wurstkuchl-dev/EifelRP/releases/latest)** · [Installation](INSTALL.md) · [Changelog](CHANGELOG.md) · [Contributing](CONTRIBUTING.md)

## What this edition adds

| Feature | What it does |
| :--- | :--- |
| **Regular guests** | Passengers remember your last ride. From 4.5★ they become regulars, book more often and pay up to 30 % more. Below 3★ they stay away until you have finished 5 more jobs. |
| **Special jobs** | A new phone app with four job types: **Roadside Assistance** (get there fast, help, sometimes tow), **Test Run** (a loop with three driving tasks, paid by score), **Vehicle Transfer** (deliver someone else's car without damage) and **Group Ride** (two or three passengers, needs enough seats). |
| **Dealer test drive** | Drive any car you do not own for 5, 10 or 15 minutes for free. Damage and overtime cost money. Afterwards you get a summary with a Buy button. |
| **German version** | Interface, console messages and GPS voice. The language follows Windows and can be changed under **Settings → Language**. |
| **Updates** | Asks at startup when a newer release of this edition exists and installs it if you agree. Your save is backed up first, the previous version is kept. Switch it to off or automatic in Settings. |
| **Only one at a time** | Refuses to start while another EifelRP, including the original, is running. |
| **VR (experimental)** | Map and phone in the headset via OpenKneeboard. Not tested in a headset yet. [Setup](INSTALL.md#vr-with-openkneeboard-experimental) |

**Fixed compared to v0.3.0:** The phone being cut off with Windows scaling above 100 %.

Regular guests can be switched off under **Settings**.

## Changes to the original

This edition stays as close to the original as possible, so new versions of EifelRP can be merged with Git. New features live in their own files. The original code is only touched where they hook in.

**What plays differently**

- **Passenger offers:** regular guests change who books you, how far they ride and how much they pay (up to 30 % more). Passengers you disappointed stay away for a while.
- **More jobs:** the special jobs are new and count towards rank and clean streak like courier and passenger jobs. The existing jobs are unchanged.
- **Test drive:** new at the dealer. You could always drive cars you do not own, the test drive adds a timer, costs and a summary.
- **Loopholes closed:** pay uses the lower car tier of accepting and arriving, cancelling after the pickup counts as a failure, a Nordschleife lap ends when you leave the track, speed cameras stay active during a NurbTaxi job until you are on the track, and rental laps are counted without a NurbTaxi license.
- **Safer:** other websites and unpaired devices can no longer reach the app, Wi-Fi access needs the token from the QR code.
- **Everything else is unchanged:** prices, garage and the jobs themselves work as in the original. Regular guests can be switched off in Settings. Details are in the [changelog](CHANGELOG.md).

**Files changed in the original**

| File | Change |
| :--- | :--- |
| `backend/server.py` | loads regular guests, special jobs, test drives, settings and the German console. Messages in the console are no longer cut after 90 characters. An error in one pass no longer stops the telemetry |
| `backend/database.py` | separate history for special jobs |
| `backend/ws_server.py` | checks where a request comes from, drops hanging connections |
| `backend/overlay.py` | refuses to start a second time, fits the phone to Windows scaling |
| `frontend/phone.html`, `frontend/index.html` | load the German texts, the new settings and the VR view |
| `frontend/phone.html`, `frontend/js/phone.js`, `frontend/phone.css` | Special Jobs app, dealer test drive, running special jobs on the map, home screen and dynamic island |
| `start_eifelrp.bat`, `start_browser_only.bat` | check for a new release of this edition at startup |
| `tools/build_release_zip.py` | names the archive after this edition, leaves out `.github` |
| `README.md`, `CHANGELOG.md`, `ROADMAP.md` | describe this edition |

**New files**

| File | Content |
| :--- | :--- |
| `backend/driving_record.py` | regular guests |
| `backend/career_jobs.py` | special jobs and test drives |
| `backend/pairing.py` | pairing token for Wi-Fi access |
| `backend/extras.py`, `frontend/js/extras.js` | edition version, language, switches in Settings |
| `backend/console_de.py`, `frontend/js/lang_de.js`, `frontend/audio/gps/de_*` | German console, interface and GPS voice |
| `backend/update_check.py`, `backend/update_apply.py` | update check at startup, download and install of a new release |
| `backend/single_instance.py` | protection against starting twice |
| `backend/webview_fit.py` | fix for Windows scaling above 100 % |
| `frontend/vr.html`, `frontend/js/vr_mode.js`, `start_vr.bat`, `tools/openkneeboard_setup.py` | VR via OpenKneeboard |
| `tools/gps_voice_de.py` | generates the German GPS voice |
| `INSTALL*.md`, `README.de.md`, `CONTRIBUTING.md`, `THIRD_PARTY_NOTICES.md`, `docs/`, `.github/` | documentation and issue templates |

The full list of changes per version is in the [Changelog](CHANGELOG.md).

## What EifelRP offers

- **Smartphone overlay:** slides up over the game, only in Eifel Free Roam. Works in fullscreen, borderless, windowed and on triple screens.
- **Sat-nav:** top-down map, satellite view, speed limit signs, speed camera warnings, turn-by-turn directions with voice, 27 marked places.
- **Economy:** you start with €5,000. Fuel, repairs and speeding tickets cost money.
- **Garage:** 77 cars in 5 tiers to buy and trade in, with a logbook for each car. The first starter car is free.
- **Track rentals:** rent a car you do not own and drive freely on the Nordschleife and the GP track. Booking and cancelling before the pickup are free. Every lap is billed on its own, a GP lap costs 30 % of a Nordschleife lap. A Nordschleife lap is billed once you pass T13, behind the turn-off to the GP track, so driving to the GP track is free. A billed lap stays paid even if you abort it. If your balance does not cover a lap, it is not billed and does not count, and you are asked to return the car. Returning the car without a single lap costs one GP lap. You pick it up and return it at the Touristenfahrten car park, in the historic paddock (Historisches Fahrerlager) or at the garages in the GP pit lane. Everywhere else off the tracks: more than 45 seconds on public roads cost €350, then €500 every minute, and the third time the car is taken back. Fines, tow, damage and the minimum fee take no more than your balance holds, the rest is waived. Your own cars get no laps on the GP track.
- **Jobs:** courier runs, passengers with star ratings, 8 special quests, and NurbTaxi after passing the exam on the Nordschleife.
- **Radio:** 11 regional stations, plus search for others.

The [original project](https://github.com/stralec/EifelRP#readme) describes these features in detail.

## Quick start

You need Windows 10 or 11, Assetto Corsa EVO 0.10 or newer and [Python 3.10 or newer](https://www.python.org/downloads/). Tick **"Add python.exe to PATH"** when installing Python.

1. [Download](https://github.com/wurstkuchl-dev/EifelRP/releases/latest) the file `eifelrp-career-v….zip` and extract it to a folder of your choice.
2. Double-click `start_eifelrp.bat` and leave the console window open.
3. Start the game and load **Eifel Free Roam**. The phone appears there.

Step by step, with help for common problems: **[Installation](INSTALL.md)**

## Controls

| Input | Action |
| :--- | :--- |
| `F10` | Show or put away the phone |
| `ALT+M` | Switch between using the mouse and driving |
| Right-click on the map | Set a destination |
| Drag the top bar of the phone | Move the phone |

Both keys can be changed under **Settings**.

## Ways to start

| What | How |
| :--- | :--- |
| Phone over the game | `start_eifelrp.bat` |
| Browser or second monitor | `start_browser_only.bat`, then open `http://127.0.0.1:8765/`. Needs no extra Python package |
| Real phone or tablet | **Settings → Real Phone (Wi-Fi QR)**, then scan the code. Or start with `start_eifelrp.bat --lan`. [Please read the note](INSTALL.md#on-a-real-phone-or-tablet) |
| Try it without the game | `start_eifelrp.bat --demo`. [Has its own save](INSTALL.md#try-it-without-the-game) |
| VR | `start_vr.bat` after the [setup](INSTALL.md#vr-with-openkneeboard-experimental) |

<details>
<summary>More options for <code>start_eifelrp.bat</code></summary>

| Option | Effect |
| :--- | :--- |
| `--start-hidden` | Start with the phone put away |
| `--always-show` | Show the phone even when the game is not in front |
| `--phone-key F9` | Different key for the phone |
| `--mouse-key ALT+P` | Different key for the mouse |
| `--pin-key F8` | Key that saves your current position as a place |
| `--no-beep` | No sound when saving a place |
| `--port 18800` | Different port. Skips the check for a second EifelRP |

</details>

## Safety and privacy

- **Reads only:** EifelRP reads the shared memory that the game provides. It does not change game files and does not write to the game.
- **Stays on your PC:** Your save is in the `data` folder. Unless you switch on Wi-Fi access (Settings or `--lan`), only your own PC can reach EifelRP.
- **Internet:** There is no account and no usage tracking. EifelRP loads maps, satellite images, search results, radio streams and the version number of the latest release from the services listed in [Third-party notices](THIRD_PARTY_NOTICES.md). As with any website, they see your IP address.
- **Updates:** With your consent (or unasked, if you set Updates to automatic) EifelRP downloads the ZIP of a newer release, only from the releases of `github.com/wurstkuchl-dev/EifelRP`, and replaces its own program files with it. The download is checked against a SHA-256 checksum published with the release. That protects against broken downloads, not against a taken-over GitHub account. Nothing in `data` is replaced. Switch it off with **Settings → Updates → OFF** or the start option `--no-update`. A folder with `.git` is never changed, it only gets the notice.

## Thanks and license

Thank you to [stralec](https://github.com/stralec) for EifelRP and for publishing it as open source.

Released under the [MIT License](LICENSE). Maps, voices and radio stations: [Third-party notices](THIRD_PARTY_NOTICES.md).

This is an unofficial fan project. It is not connected to or endorsed by Kunos Simulazioni, 505 Games or Nürburgring 1927 GmbH & Co. KG.
