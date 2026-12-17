# EifelRP Career Edition

> **Unofficial extended version of [EifelRP](https://github.com/stralec/EifelRP) by stralec.** All core features come from the original project. Please report problems with this edition here, not to the original author.
>
> **Deutsch:** Die Oberfläche, die Meldungen und die Navi-Stimme gibt es hier auch auf Deutsch. Die Sprache richtet sich nach Windows und lässt sich im Handy unter **Einstellungen → Sprache** ändern.

Based on EifelRP v0.2.0.

## What this edition adds

- **Regular guests:** Passengers remember your last ride. From 4.5★ they become regulars, book more often and pay up to 30 % more. Below 3★ they stay away until you have finished 5 more jobs.
- **Car insurance:** A premium is due every 25 km, depending on car tier and driving record. Accident-free driving lowers it step by step to 40 %, every accident raises it, up to 250 %. Your class is shown in EifelBank.
- **German interface, console messages and GPS voice**, besides English.
- **Fixed:** Special quests that were locked for Tier 4 and Tier 5 cars, and the phone being cut off with Windows scaling above 100 %.
- **Update notice:** The launcher asks GitHub for a newer release of this edition at startup. It never downloads or installs anything by itself.
- **Experimental VR support:** Map and phone in the headset via OpenKneeboard, see [below](#vr-with-openkneeboard-experimental). Not tested in a headset yet.

Regular guests and insurance can be switched off under **Settings**.

**Coming from the original EifelRP?** Close it and copy all `eifel_rpg.db*` files from its `data` folder into the `data` folder of this edition. Keep your old folder as a backup. Do not run both at the same time.

## VR with OpenKneeboard (experimental)

The phone is a normal Windows window and does not appear in the headset. [OpenKneeboard](https://openkneeboard.com) can show it there as two tabs, **Map** and **Phone**.

> Not tested in a headset yet. OpenKneeboard itself calls DirectX 12 with OpenXR experimental, so crashes are possible. If the game crashes in VR, close OpenKneeboard and try again.

**Setup, once:**

1. Run `start_eifelrp.bat` once so everything is installed, then close it.
2. Install OpenKneeboard, start it once and close it again.
3. Open a command prompt in the EifelRP folder and run `py -3 tools\openkneeboard_setup.py`. This is a test run and only shows what would change. Add `--write` to apply it. Your settings are backed up first. The script places your first kneeboard, all other tabs and kneeboards stay. `--remove` takes the two tabs out again.
4. In OpenKneeboard, bind wheel buttons under **Settings → Input**: `Recenter VR` (most important), `Next tab` and `Show/hide`.

**Every drive:** Connect the headset, double-click `start_vr.bat`, then start the game in VR and load Eifel Free Roam. Look straight ahead and press `Recenter VR`. The phone should be at the lower left next to the wheel and grow while you look at it.

**Limits:** There is no mouse in VR, so accept jobs on the monitor. The VR tabs follow along. EifelRP must run on its default port 8765. Sound comes from the normal phone window.

---

# Original README

An external, strictly **read-only** smartphone overlay companion and career RP layer for **Assetto Corsa EVO (0.10)** Eifel Free Roam.

> **100% Read-Only & Multiplayer-Safe:** Reads Assetto Corsa EVO's official Windows shared memory (`FILE_MAP_READ` on `Local\acevo_pmf_*`) only. Zero DLL injection, zero DX12 hooking, zero game memory writes, and zero modifications to game files.

---

## Features

### Pull-Up Smartphone Overlay (`EifelOS`)
- Frameless Windows Edge WebView2 smartphone overlay that slides up over **Fullscreen, Borderless, Windowed, and Triple-Screen** setups.
- Automatically activates only inside **Eifel Free Roam** and hides cleanly on Alt+Tab, main menus, replays, or other game modes.
- Opens ready for mouse clicks by default (**Auto-Mouse on Open**), anchored at **Bottom-Left** so it never covers ACE's default bottom-right gauges (`F10` to show/hide, `ALT+M` to toggle click-through Driving Mode) — plus live **Phone Scale** & **Opacity** sliders, customizable in-app keybinds, selectable **Speed-Trap Sound** (*Radar Detector*, *Police Siren*, or *Off*), **GPS Voice (beta)**, a first-launch **Quick-Start Checklist**, and a **Driver Profile & Career Rank** screen.
- Optional `--lan` mode lets you open `EifelOS` on a real smartphone or tablet mounted to your sim rig.

### Live GPS Maps & Turn-by-Turn Routing
- **World Map** (ACE-styled OpenFreeMap vector roads, forests, buildings, and villages) + **Satellite** imagery toggle.
- Smooth auto-follow GPS with Heading-Up / North-Up toggle, manual pan with one-tap **Re-center**, and right-click anywhere to set a navigation waypoint.
- Bridge/underpass-aware road routing across the Eifel region + 27 pre-mapped POIs (gas stations, garages, restaurants, landmarks, and speed cameras).

### EifelBank Economy
- Persistent SQLite career starting at **€5,000**.
- **Speeding Tickets:** Progressive speed-camera fines and license points with a 4-second warning grace window (automatically disabled while driving on the Nordschleife).
- **Fuel & Repairs:** Automatic per-click pump billing when refueling at Eifel gas stations and repair billing on Garage repairs or `Esc → Car Reset`.
- Click any transaction to inspect full details, or open the **Summary** tab for net income/expense breakdowns.

### Zero-to-Hero Virtual Garage & Dealership
- 61 Assetto Corsa EVO cars across 5 tiers (7 Tier-1 starters, scaling payout multipliers up to `2.0×`).
- Tap any vehicle for full reference specs (HP, torque, weight, power-to-weight, drivetrain, gearbox, editable Performance Index, and per-car km/ticket stats).
- Buy, trade in (70% resale), or visit an in-game ACE garage to swap into your owned vehicles.

### Courier & Passenger Rides
- **Courier:** Short, Mid, Long, and Express deliveries across Eifel POIs with clean-delivery, time, and escalating **Clean-Driving Streak** bonuses (`+5%` per consecutive clean courier run/ride up to `+25%`).
- **Passenger Rides:** Chill Scenic, Business VIP, and Thrill Seeker passengers with live G-force / speed satisfaction meters, star ratings, off-road/wrong-way passenger reactions, and a 20-minute in-game refresh cooldown.

### Nordschleife BTG License & NurbTaxi
- Pull up to the **Touristenfahrten toll gates** to take the **€40/lap NurbTaxi Exam** — complete **3 clean Bridge-to-Gantry laps** (with live German corner names and consecutive-lap auto-recharge) to earn your license.
- Unlocks high-payout **NurbTaxi** clients (**Tourist Co-Drive**, **Trackday Hotlap**, and strict **VIP Pro Lap** with a 40-damage cap and `<2` off-track fault limit) with a 20-minute in-game client refresh cooldown.

### Messages & Special Quests
- Milestone-driven inbox messages from 4 Eifel contacts unlocking **8 Special Quests** (multi-stop deliveries, scenic tours, timed sprints, and Nordschleife challenges).

### EifelOS FM Radio
- **11 Local Eifel / Nürburgring FM Presets** (including **Radio Nürburgring @ RPR1. 87.7 FM**, SWR3, RPR1. Koblenz, SWR1 RP, bigFM, Rockland Radio, Radio Euskirchen, Antenne Koblenz, 1LIVE, WDR 2, and Deutschlandfunk) annotated with live GPS distance from your car.
- **GPS Local Station Discovery & Global Search:** Discover live stations around your car's GPS position, search any real-world city, ZIP code, station name, or genre, save favorites, or add custom `https://` stream URLs.
- Includes a **Home Screen mini-player & separate volume slider**, keeps streaming when the phone is pocketed (`F10`), and automatically pauses/resumes when Alt-Tabbing or leaving Free Roam (toggleable).

---

## Requirements

- **Windows 10 / 11** (Edge WebView2 Runtime is built into Windows 10/11)
- **Display:** Fullscreen, Borderless, Windowed, or Triple-Screen monitor *(no native VR overlay, see [VR with OpenKneeboard](#vr-with-openkneeboard-experimental))*
- **Python 3.10 or newer** — download from [python.org](https://www.python.org/downloads/) and check **"Add python.exe to PATH"**
- **Assetto Corsa EVO (0.10+)**

---

## Quick Start

You can place the `EifelRP` folder **anywhere** on your PC (e.g. `C:\Games\EifelRP` or your Desktop) — it does not need to live inside your Assetto Corsa EVO install or Documents folder.

1. **Download or clone** this repository to any folder on your PC.
2. **Double-click `start_eifelrp.bat`**.
   - On the first run, it automatically installs `pywebview` (the only external dependency) and downloads the local Eifel vector road map (~2–3 seconds).
3. **Launch Assetto Corsa EVO** and enter **Eifel Free Roam**.
   - The phone overlay activates automatically once you're on the map.

### Alternative Launch Modes

| Mode | Command / Launcher | Notes |
| :--- | :--- | :--- |
| **Smartphone Overlay** (default) | Double-click `start_eifelrp.bat` | Native pull-up smartphone overlay over ACE |
| **Real Phone / Tablet on Wi-Fi** | `start_eifelrp.bat --lan` | Prints your LAN URL (`http://<PC-IP>:8765/phone.html`) |
| **Browser-Only / 2nd Monitor** | Double-click `start_browser_only.bat` | Zero pip dependencies — open `http://127.0.0.1:8765/` |
| **Demo Mode (no game needed)** | `start_eifelrp.bat --demo` | Synthetic Eifel drive for testing UI & settings |

### Updating & Uninstalling

- **Updating (keep your save):** Extract the new release ZIP directly over your existing `EifelRP` folder and overwrite when prompted. Release archives never include `data/eifel_rpg.db`, so your balance, cars, rank, license, and FM Radio favorites stay intact.
- **Clean Uninstall:** EifelRP never modifies Assetto Corsa EVO or Windows Registry — just close the EifelRP window and delete your `EifelRP` folder. *(Optional: run `py -3 -m pip uninstall pywebview` in Command Prompt if you also want to remove the single Python package it installs.)*

---

## Controls & Hotkeys

| Input | Action |
| :--- | :--- |
| **`F10`** *(customizable in Settings)* | Slide smartphone **Up / Pocket Down** (opens clickable by default; FM Radio keeps playing while pocketed) |
| **`ALT+M`** *(customizable in Settings)* | Toggle **Driving Mode** (click-through) ↔ **Mouse Mode** (click, drag map, type search) |
| **Settings → Auto-Mouse on Open** | Enabled by default for 1-key mouse use (`F10` opens clickable, `F10` again hides & restores ACE focus) |
| **`Drag` Phone Top Bar** | Click & drag the top status bar to move the phone anywhere on screen (saves automatically; reset anytime via Settings → Screen Anchor) |
| **`Right-Click` on Phone Map** | Set a turn-by-turn GPS waypoint anywhere on the Eifel map |
| **`--pin-key F8`** *(optional CLI flag)* | Enable global quick-pin hotkey to drop custom POIs at your car's exact coordinates |

Additional CLI flags for `backend/overlay.py`:
- `--phone-key F10` / `--mouse-key ALT+M` — Override saved keybinds (`F6`–`F12`, `INSERT`, `HOME`, `END`, `PGUP`, `PGDN`, `PAUSE`, `ALT+P`, `ALT+M`, `ALT+O`)
- `--port 8765` — Change local server port
- `--start-hidden` — Launch pocketed (press `F10` when ready)
- `--always-show` — Keep overlay visible even when ACE isn't focused

---

## Project Structure

```text
EifelRP/
├── start_eifelrp.bat           # One-click launcher (auto-installs pywebview if needed)
├── start_vr.bat                # Career Edition: starts EifelRP and OpenKneeboard (VR)
├── start_browser_only.bat      # Zero-dependency browser dashboard launcher
├── requirements.txt            # Only pywebview>=5.0 (backend is pure Python stdlib)
├── backend/
│   ├── extras.py               # Career Edition: version, language & feature switches
│   ├── driving_record.py       # Career Edition: regular guests & insurance
│   ├── console_de.py           # Career Edition: German console messages
│   ├── update_check.py         # Career Edition: release notice at startup
│   ├── single_instance.py      # Career Edition: stops a second EifelRP from starting
│   ├── webview_fit.py          # Career Edition: fix for Windows display scaling
│   ├── overlay.py              # Native Windows Edge WebView2 pull-up smartphone host
│   ├── window_anchor.py        # Multi-monitor / triple-screen / Win32 window anchoring
│   ├── server.py               # Local HTTP + WebSocket companion server & telemetry loop
│   ├── telemetry.py            # Verified ACE 0.10 read-only shared-memory bridge
│   ├── database.py             # SQLite persistence (data/eifel_rpg.db)
│   ├── economy.py              # Speeding tickets, fuel pump billing & garage/reset repairs
│   ├── contracts.py            # Courier jobs, passenger rides & NurbTaxi contract engine
│   ├── nordschleife.py         # BTG lap tracker, €40 toll-gate exam & corner callouts
│   ├── garage.py               # Virtual dealership, ownership tracking & car tiers
│   ├── car_catalog.py          # 61 ACE 0.10 vehicle specs, tiers & payout multipliers
│   ├── messages.py             # NPC contacts, milestone messages & 8 special quests
│   ├── carplay.py              # Local Eifel FM presets & Radio Browser / Photon GPS sync
│   ├── eifel_vectors.py        # OpenFreeMap z=14 vector tile decoder & local cache
│   ├── router.py               # Layer-aware Eifel road router (bridges/underpasses)
│   ├── seed_pois.py            # 27 verified starter Eifel POIs
│   ├── hotkeys.py              # Win32 hotkey watcher & audio cue helpers
│   └── ws_server.py            # Pure-stdlib asyncio HTTP + RFC 6455 WebSocket server
├── frontend/
│   ├── phone.html / phone.css / js/phone.js   # EifelOS smartphone UI
│   ├── index.html / styles.css / js/app.js    # Full desktop second-monitor map dashboard
│   └── js/                     # Shared radar, vector map, tile layer & HUD modules
├── data/                       # Created at runtime: SQLite save DB & cached map vectors
└── tools/                      # Read-only shared-memory & directory inspection utilities
```

---

## Credits & Data Sources

- **Map Vectors & Geocoding:** [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors (`© OpenStreetMap`) via [OpenFreeMap](https://openfreemap.org/), [Photon](https://photon.komoot.io/), and Nominatim.
- **Aerial / Satellite Imagery:** 20 cm Digital Orthophotos (`rp_dop20`) © GeoBasis-DE / [LVermGeo Rheinland-Pfalz](https://www.lvermgeo.rlp.de/), licensed under [Data Licence Germany – Attribution 2.0 (`dl-de/by-2-0`)](https://www.govdata.de/dl-de/by-2-0).
- **Global Radio Directory:** [Radio Browser](https://www.radio-browser.info/) open community API, plus unmodified public streams from regional German broadcasters.
- **German GPS Voice (Career Edition):** Clips generated with [Piper](https://github.com/rhasspy/piper) using the voices `de_DE-kerstin-medium` and `de_DE-thorsten-medium`. According to their model cards, the underlying recordings are CC0.
- **GPS Voice Packs:** Offline natural Female & Male turn-by-turn voice clips synthesized using [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M) (Apache 2.0 License).

## Disclaimer

EifelRP is an unofficial, fan-made open-source companion tool and is not affiliated with, endorsed by, or connected to Kunos Simulazioni, 505 Games, or Nürburgring 1927 GmbH & Co. KG. EifelRP's source code is released under the [MIT License](LICENSE); third-party map data, imagery, and radio streams remain under their respective licenses and belong to their respective owners.

## License

Released free and open source under the [MIT License](LICENSE).
