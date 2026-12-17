# Changelog

All notable changes to **EifelRP Career Edition** and to the original **EifelRP** it is based on. Versions with four numbers are releases of this edition.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and releases use Semantic Versioning (`v0.1.x` for bug fixes & tweaks, `v0.2.0`+ for major feature updates).

> **Updating EifelRP without losing your save:** Extract any new release ZIP directly over your existing `EifelRP` folder. Release archives never overwrite `data/eifel_rpg.db`, so your balance, garage, rank, NurbTaxi license, and FM Radio favorites stay intact.

---

## [Unreleased]

## [0.2.0.1] - Career Edition, not released yet

Based on EifelRP v0.2.0.

### Added
- Regular guests and car insurance, both can be switched off in Settings.
- German interface, console messages and GPS voice. Language follows Windows and can be changed in Settings.
- Notice about new Career Edition releases at startup.
- EifelRP no longer starts a second time while another EifelRP, including the original, is already running.
- Experimental VR support via OpenKneeboard: `start_vr.bat`, `tools/openkneeboard_setup.py` and `/vr.html`.
- Installation guide and README in English and German, third-party notices.

### Fixed
- Special quests locked for Tier 4 and Tier 5 cars, including the Sub-7:45 Master Lap.
- Phone cut off on the right and at the bottom with Windows scaling above 100 %.

---

## [0.2.0] - 2026-12-15

### Added
- **GPS Voice (beta) — Turn-by-Turn Navigation:** Offline spoken navigation powered by bundled natural **Female** and **Male** neural voice packs (Apache 2.0 Kokoro-82M OGG audio, zero extra downloads), speed-scaled turn & roundabout callouts, chained turns, recalculating alerts, and arrival announcements.
- **EifelOS Modern 3D Sat-Nav Maps (Everywhere):** The entire Maps app now uses the unified modern 3D driving sat-nav look across Free Roam cruising, custom waypoints, Courier, Passenger Rides, Special Quests, NurbTaxi, and Nordschleife BTG / Exam laps — with an edge-to-edge tilted 3D perspective camera behind a custom rear-angled GT coupe avatar, outlined indigo-violet route ribbon, top pine-emerald turn card with original SVG arrows and an attached `"Then"` follow-up maneuver pill (switching automatically to a crimson Nordschleife section & stopwatch card during active NurbTaxi / Exam / BTG Quest runs), floating right-rail circular controls (live rotating compass, Places/Gas search, 1-tap voice mute, World/Satellite toggle, and Full Route Overview toggle), and a contextual bottom Trip Dock.
- **Click-and-Drag Phone Repositioning:** Grab and drag the phone's top status bar (or outer bezel) anywhere across your screen or multi-monitor setup to place it wherever it best fits your HUD; your exact relative position is saved automatically (`Custom (Dragged)` in Settings, with 1-click preset reset via **Screen Anchor**).
- **Independent Text Size Slider (`85%` – `145%`):** Added a live **Text Size** slider right under **Phone Scale** in Settings so you can make every phone screen, turn banner, and map POI/camera label much larger and easier to read from across a sim rig without enlarging the phone overlay window.
- **FM Radio Auto-Ducking & Voice Settings:** FM Radio automatically ducks to 25% while GPS voice speaks and restores cleanly afterward; added `GPS Voice (beta)` toggle, `GPS Voice Style` (`Female` / `Male` with live preview), and `GPS Voice Volume` slider in Settings (automatically silenced during timed Nordschleife / NurbTaxi laps and when Alt-Tabbed).
- Displayed the current EifelRP version number (`v0.2.0`) in the launcher console banner, terminal window title, and `/api/health` endpoint.

### Changed
- **Smarter Default Hotkeys & Screen Position (Fresh Installs):** Changed the default Show/Hide hotkey from `F9` (which opens ACE's Walking Mode) to **`F10`**, moved the Mouse/Drive toggle default to **`ALT+M`**, and set the default `Auto` screen anchor to **Bottom-Left** (still clamping to the center monitor on triples) so the phone doesn't cover ACE's default bottom-right speedometer/HUD cluster. Existing users keep their saved Settings and can change both anytime in the Settings app.
- Simplified **Speed-Trap Sound** in Settings by removing the separate `Sound Alerts` row and `OEM Gong` — `Speed-Trap Sound` now cleanly cycles between `Radar Detector`, `Police Siren`, and `Off`.
- Strictly enforced legal European counter-clockwise circulation (`50×` reverse penalty on all ring edges & internal chords) on all detected Eifel roundabouts, added the unmapped Nordschleife Touristenfahrten parking lot access driveway spine + off-road start-snap guard (preventing parking-lot exits from snapping onto B258 East and calling `"1st exit"`), and suppressed roundabout entry/exit flare callouts.
- Improved street-turn detection & forward-facing departure routing: EifelRP now honors your car's exact chassis heading even while parked (`0 km/h`) and blocks fake mid-road 180° backtracks so pinning a destination behind you routes **forward** around nearby roundabouts/streets (and clearly shows **`Make a U-turn`** in the top banner whenever a true U-turn is required), plus `≥ 34°` junction turns, short-span angle checks, and loop-safe route ribbon tracking on cloverleafs.

### Fixed
- **Automatic Port Fallback (`WinError 10013` / `10048`):** If Windows (Hyper-V / WSL) reserves port `8765` or another app is using it, EifelRP now automatically falls back across `18765 → 28765 → 38765 → OS-assigned free port`, passes the live bound port straight to the phone overlay & browser URLs, and prints the true bound port after startup.
- **3D Map Dragging Persistence:** Dragging/panning around with the mouse (or toggling Car-Up / North-Up) now stays smoothly in **3D Drive View** instead of snapping back to 2D — 3D view only switches to flat 2D when tapping **Show Full Route Overview**.
- **Touristenfahrten Teleport Guard:** Teleporting to Touristenfahrten no longer falsely arms a Nordschleife BTG track overlay — Nordschleife track GPS navigation now appears only during an active NurbTaxi run, paid License Exam, or BTG Special Quest.

---

## [0.1.1] - 2026-12-14

### Fixed
- Fixed a startup issue where `start_eifelrp.bat` and `start_browser_only.bat` could show garbled command errors (such as `'ocal'` or `'/d' is not recognized`) on certain Windows region/language settings.
- Fixed Python detection on Windows 10/11 when the Microsoft Store Python alias interferes or Python isn't first on `PATH` — the launchers now automatically find your installed Python 3.10+ instead of failing with a "Python was not found" error.

### Added
- Added quick **Updating & Uninstalling** instructions to `README.md`.

---

## [0.1.0] - 2026-12-13

Initial public release of **EifelRP** — a free, open-source, strictly read-only external smartphone overlay (`EifelOS`) and career RP companion for **Assetto Corsa EVO 0.10 Eifel Free Roam**.

### Added
- **Pull-Up Smartphone Overlay (`EifelOS`):** Frameless Edge WebView2 overlay supporting Fullscreen, Borderless, Windowed, and Triple-Screen setups; activates only in Eifel Free Roam and auto-hides on Alt+Tab, menus, replays, and other modes.
- **Customization & QoL:** Auto-Mouse on Open (`ON` by default), live **Phone Scale** & **Opacity** sliders, 16-key in-app **Keybind Picker** (`F9` / `F10` defaults plus `ALT+P` / `ALT+M` / `ALT+O`), **Sound Alerts** toggle, 3 selectable Web Audio **Speed-Trap Sounds** (*Radar Detector*, *OEM Gong*, *Police Siren*) with an independent **Alert Volume** slider, **Quick-Start Checklist**, **Driver Profile** with 6 sequential career ranks, and optional `--lan` real-phone mode.
- **Live GPS Maps & Routing:** ACE-styled OpenFreeMap World Map + 20 cm LVermGeo Rheinland-Pfalz DOP20 Satellite imagery (`dl-de/by-2-0`), auto-follow (`Car ↑` / `North ↑`), manual pan + **Re-center**, bridge/underpass-aware road routing, right-click waypoints, and 27 pre-mapped Eifel POIs.
- **EifelBank Economy:** Persistent SQLite save starting at €5,000, progressive speed-camera fines & license points with a 4-second braking grace window (suppressed on the Nordschleife), per-click gas station pump billing, Garage & `Esc → Car Reset` repair billing, detailed receipts, and Income/Expense Summary.
- **Zero-to-Hero Dealership & Virtual Garage:** 61 Assetto Corsa EVO vehicles across 5 tiers (7 Tier-1 starters, payout multipliers up to `2.0×`), spec cards with editable Performance Index, per-car km/ticket stats, and 70% trade-in resale.
- **Courier & Passenger Rides:** Short/Mid/Long/Express deliveries with escalating **Clean-Driving Streak** bonuses (`+5%` per consecutive clean finish up to `+25%`), plus Chill Scenic, Business VIP, and Thrill Seeker passenger rides with live satisfaction meters, off-road/wrong-way reactions, and a 20-minute in-game refresh cooldown.
- **Nordschleife BTG License & NurbTaxi:** €40/lap Touristenfahrten toll-gate exam (3 clean BTG laps with live German corner callouts) unlocking high-payout **NurbTaxi** runs (*Tourist Co-Drive*, *Trackday Hotlap*, and strict *VIP Pro Lap*).
- **Messages & 8 Special Quests:** Milestone-triggered texts from 4 Eifel contacts unlocking 8 one-off quests across the Eifel and Nordschleife.
- **EifelOS FM Radio:** 11 regional Eifel/Nürburgring FM presets (including Radio Nürburgring 87.7 FM), GPS Local Station Discovery & city/ZIP search (Radio Browser + Photon/Nominatim), custom `https://` streams, Home screen mini-player with separate volume slider, and toggleable auto-pause outside Free Roam.
