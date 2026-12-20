# EifelRP Roadmap

> *Community-driven development roadmap for **EifelRP** (Assetto Corsa EVO 0.10+ Eifel Free Roam). Priorities and version targets may shift based on player feedback and upcoming Kunos ACE updates.*

---

## `v0.3.0` — EifelRentals, Polish & Quality-of-Life *(Shipped 2026-12-18)*
- [x] **EifelRentals (Touristenfahrten Track Rentals):** New **Rentals** tab inside Garage offering every unowned Tier 2–5 dealership car for **1 / 2 / 4 Nordschleife BTG lap packs** (book ahead or quick-rent a car you're already sitting in at Touristenfahrten Garage), valid for BTG Personal Bests & NurbTaxi License Exam laps, with reset-proof proportional damage deductibles (`€0` clean return at `≤ 5` pts), `+1 Lap` add-ons, automatic car-swap returns, **EifelRentals SMS receipts** in Messages, and a live **Track-Only Geofence** warning & escalating fine system (`45 s` grace → `€350` → `€500` → repossession) if you take a rental car onto public Eifel roads
- [x] Smooth GPU-accelerated iOS/Android-style app transitions, layered modal/sheet animations, and real Back navigation history
- [x] Modular zero-build EifelOS frontend architecture (`frontend/js/phone/*`)
- [x] Complete **77-car Assetto Corsa EVO 0.10 Dealership roster** across all 28 manufacturers (while keeping the €0 Free Starter pool strictly locked to the original 7 starters)
- [x] Always-on Zero-to-Hero vehicle ownership (removed `Lock ON / OFF` bypass toggle) and mandatory speed cameras
- [x] Fixed false NurbTaxi / Nordschleife mid-lap teleport abort when pressing `Esc` while coasting in multiplayer Free Roam
- [x] Crisp top-down bird's-eye Sat-Nav Maps (World & Satellite), 4-arm Touristenfahrten & B258 roundabout exit-count fixes, highway overpass detour & off-ramp `Keep right/left` fixes, and automatic car following & smart re-center
- [x] Large live **German Speed Limit Sign**, **60 fps Motorsport G-Force Meter** (auto on Nordschleife, clickable toggle on public roads), & nearby speed-camera warning banner on the GPS map
- [x] **Per-Car Driving History Logbook** (odometer, clean km, top speed, tickets/fines, fuel/repair costs, career earnings, best BTG lap, favorite & recent runs per owned car)
- [x] **NurbTaxi Dispatch (`NT`) in Messages**, readable multi-line top notification banners, clean track-entry/exit NurbTaxi nav transitions, and **calibrated real-time Nordschleife corner callouts** across all 39 sections with speed-scaled forward lookahead
- [x] Stronger smooth **FM Radio voice ducking** (`12%` ease-out ramp), softer volume-scaled PCM notification chimes, & balanced `-15%` repair and speeding ticket schedules with a **€750** max ticket cap
- [x] Phone visual refresh (refined frosted glass cards, bespoke duotone icons, Home quick-status widget chips)
- [x] **Real Phone / Tablet Wi-Fi QR Code Pairing & Wireless PC Audio Remote** in Settings (live toggle, scannable SVG QR code, pinch-to-zoom / press-and-hold routing, gzipped map vectors, and synced wireless FM Radio control for your PC speakers/headset)

---

## `v0.4.0` — EifelBank, Real Estate & Living Eifel
- [ ] **Car Financing (EifelBank):** Buy dream cars on installments (activity/km-based payments so you're never punished for taking a break IRL)
- [ ] **Dynamic Insurance:** Recurring coverage tied to your driving record, speeding tickets, and wrecks (safe-driver discounts vs. high-risk premiums)
- [ ] **Purchasable Properties & Personal Garages:** Buy homes and private garages across Nürburg, Adenau, Meuspath, and surrounding Eifel villages
- [ ] **More Everyday Jobs & Multi-Stop Tours:** Local town deliveries, errands, food runs, strict timed runs, and multi-stop scenic passenger tours
- [ ] **Customizable Driver Profile & Expanded Social Texts:** Driver name/bio, richer location-based texts from Eifel contacts & car clubs, plus an opt-in **Lifestyle / Needs Mode** (strictly optional toggle, non-intrusive immersion cues)
- [ ] **Multi-Language Support (Phone UI & Mission/Story Text):** Settings language selector backed by simple community-editable JSON locale packs (starting with German, Italian, French, Spanish, etc. for the phone UI, courier/rides, and NPC messages/quests; additional spoken GPS voice packs held for later)

---

## `v0.5.0` — Multiplayer Social & Live Convoy Radar *(High-Impact Future Pillar)*
- [ ] **Opt-In EifelRP Cruise Rooms / Live Friends Radar:** Join a shared room code or server tag with other EifelRP drivers to see live moving car icons, driver names, and car models directly on the phone GPS map
- [ ] **Convoy Tools:** 1-tap *Navigate to Friend*, shared group meet-up pins / route syncing, and nearby EifelRP driver discovery
- [ ] **Native ACE Opponent Telemetry (Pending Kunos API):** As soon as Kunos exposes opponent positions/names in ACE shared memory or a local broadcast API, render all live multiplayer server drivers directly on the phone map

---

## Back Pocket / Hardware Exploration
- [ ] Native **VR Overlay** research & testing (OpenKneeboard / OpenXR / SteamVR Desktop Pin guide first)
- [ ] In-game ACE World Map (`M`) waypoint sync (if Kunos exposes active Free Roam waypoint coordinates in shared memory)
