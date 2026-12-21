# EifelRP Career Edition

**English** · [Deutsch](README.de.md)

A career for the Eifel Free Roam in **Assetto Corsa EVO**: a smartphone on your screen with courier jobs, passengers, a garage, a bank account and sat-nav. This edition adds regular guests, car insurance and a German version.

> **Unofficial extended version of [EifelRP](https://github.com/stralec/EifelRP) by stralec**, based on v0.3.0. Most of what you see here is their work. Please report problems with this edition [here](https://github.com/wurstkuchl-dev/EifelRP/issues), not to the original author.

![The phone: home screen, map, EifelBank with insurance, and settings](docs/phone-en.png)

**[Download](https://github.com/wurstkuchl-dev/EifelRP/releases/latest)** · [Installation](INSTALL.md) · [Changelog](CHANGELOG.md) · [Contributing](CONTRIBUTING.md)

## What this edition adds

| Feature | What it does |
| :--- | :--- |
| **Regular guests** | Passengers remember your last ride. From 4.5★ they become regulars, book more often and pay up to 30 % more. Below 3★ they stay away until you have finished 5 more jobs. |
| **Special jobs** | A new phone app with four job types: **Roadside Assistance** (get there fast, help, sometimes tow), **Test Run** (a loop with three driving tasks, paid by score), **Vehicle Transfer** (deliver someone else's car without damage) and **Group Ride** (two or three passengers, needs enough seats). |
| **Dealer test drive** | Drive any car you do not own for 5, 10 or 15 minutes for free. Damage and overtime cost money. Afterwards you get a summary with a Buy button. |
| **Car insurance** | A premium is due every 25 km. Accident-free driving makes it cheaper step by step, every accident makes it more expensive. [Details](#car-insurance) |
| **German version** | Interface, console messages and GPS voice. The language follows Windows and can be changed under **Settings → Language**. |
| **Update notice** | Tells you at startup when a newer release of this edition exists. It never downloads or installs anything. |
| **Only one at a time** | Refuses to start while another EifelRP, including the original, is running. |
| **VR (experimental)** | Map and phone in the headset via OpenKneeboard. Not tested in a headset yet. [Setup](INSTALL.md#vr-with-openkneeboard-experimental) |

**Fixed compared to v0.3.0:** The phone being cut off with Windows scaling above 100 %.

Regular guests and insurance can each be switched off under **Settings**.

### Car insurance

You start in class SF 1. The current class, the price and the distance to the next premium are shown in EifelBank.

| Class | M2 | M1 | SF 0 | SF 1 | SF 2 | SF 3 | SF 4 | SF 5 | SF 6 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Premium** | 250 % | 200 % | 150 % | 100 % | 85 % | 70 % | 60 % | 50 % | 40 % |

| Car tier | 1 Starter | 2 Street | 3 Sport | 4 Super | 5 GT |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **100 % per 25 km** | €300 | €450 | €650 | €900 | €1,250 |

- **25 km without an accident:** one class better.
- **Accident:** one class worse right away. An accident means at least 40 points of new damage within 5 seconds. Further hits in the next 20 seconds belong to the same accident, small bumps do not count.

## Changes to the original

This edition stays as close to the original as possible, so new versions of EifelRP can be merged with Git. New features live in their own files. The original code is only touched where they hook in.

**What plays differently**

- **Passenger offers:** regular guests change who books you, how far they ride and how much they pay (up to 30 % more). Passengers you disappointed stay away for a while.
- **More jobs:** the special jobs are new and count towards rank and clean streak like courier and passenger jobs. The existing jobs are unchanged.
- **Test drive:** new at the dealer. You could always drive cars you do not own, the test drive adds a timer, costs and a summary.
- **Costs:** the insurance premium every 25 km is a new expense. Accidents make it more expensive. Rental cars are not insured by you, they have their own deductible.
- **Everything else is unchanged:** prices, courier jobs, garage, NurbTaxi, rentals and speed cameras work exactly as in the original. Regular guests and insurance can be switched off in Settings, then passenger jobs and costs are as in the original.

**Files changed in the original**

| File | Change |
| :--- | :--- |
| `backend/server.py` | loads insurance, regular guests, special jobs, test drives, settings and the German console. Messages in the console are no longer cut after 90 characters. An error in one pass no longer stops the telemetry |
| `backend/database.py` | separate history for special jobs |
| `backend/overlay.py` | refuses to start a second time, fits the phone to Windows scaling |
| `frontend/phone.html`, `frontend/index.html` | load the German texts, the new settings and the VR view |
| `frontend/phone.html`, `frontend/js/phone.js`, `frontend/phone.css` | Special Jobs app, dealer test drive, running special jobs on the map, home screen and dynamic island |
| `start_eifelrp.bat`, `start_browser_only.bat` | check for a new release of this edition at startup |
| `tools/build_release_zip.py` | names the archive after this edition, leaves out `.github` |
| `README.md`, `CHANGELOG.md` | describe this edition |

**New files**

| File | Content |
| :--- | :--- |
| `backend/driving_record.py` | regular guests and insurance |
| `backend/career_jobs.py` | special jobs and test drives |
| `backend/extras.py`, `frontend/js/extras.js` | edition version, language, switches in Settings |
| `backend/console_de.py`, `frontend/js/lang_de.js`, `frontend/audio/gps/de_*` | German console, interface and GPS voice |
| `backend/update_check.py` | update notice at startup |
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
- **Track rentals:** rent a car you do not own for 1, 2 or 4 laps of the Nordschleife.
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

## Thanks and license

Thank you to [stralec](https://github.com/stralec) for EifelRP and for publishing it as open source.

Released under the [MIT License](LICENSE). Maps, voices and radio stations: [Third-party notices](THIRD_PARTY_NOTICES.md).

This is an unofficial fan project. It is not connected to or endorsed by Kunos Simulazioni, 505 Games or Nürburgring 1927 GmbH & Co. KG.
