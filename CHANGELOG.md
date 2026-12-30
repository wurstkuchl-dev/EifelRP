# Changelog

All notable changes to **EifelRP Career Edition** and to the original **EifelRP** it is based on. Versions with four numbers are releases of this edition.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and releases use Semantic Versioning (`v0.1.x` for bug fixes & tweaks, `v0.2.0`+ for major feature updates).

> **Updating EifelRP without losing your save:** Extract any new release ZIP directly over your existing `EifelRP` folder. Release archives never overwrite `data/eifel_rpg.db`, so your balance, garage, rank, NurbTaxi license, and FM Radio favorites stay intact.

---

## [0.3.0.6] - 2026-12-30 - Career Edition

Based on EifelRP v0.3.0.

### Fixed
- Online, the position came from the first car in the game's list of all cars, which can be another driver. The map, jobs and speed cameras then followed that car, and you seemed to move while standing still. Your own car is now found by where its tyres touch the road. If you start EifelRP while the game is paused online, the position appears as soon as you drive on.

## [0.3.0.5] - 2026-12-27 - Career Edition

Based on EifelRP v0.3.0.

### Added
- A warning tone when a passenger complains: a low, falling double tone for "too fast", hard cornering or braking, a hit barrier, leaving the track or driving the wrong way. It plays for passenger rides, NurbTaxi laps, group rides and towing with the customer on board, at most once every two seconds. Praise stays silent. The tone follows the "Sound alerts" switch and the alert volume. The passenger's remark after a speed camera stays silent, the camera has its own signal.

## [0.3.0.4] - 2026-12-23 - Career Edition

Based on EifelRP v0.3.0.

### Added
- Track rentals on the GP track: every lap there counts and is billed at 30 % of the Nordschleife lap of the same car, rounded to €10. A GP lap needs all gates in driving direction and at least 60 s. The time is shown in the message, on the rental card and on the receipt, but not saved: personal bests, the rival and the NurbTaxi license stay Nordschleife only. Your own cars get no laps there.
- Two more places to pick up and return a rental: the historic paddock (Historisches Fahrerlager) and the garages in the GP pit lane. The route button leads to the nearest one, and messages name it.

### Changed
- A vehicle transfer always starts at a garage, where you can switch into the customer's car right away. The hint on the phone names that garage. Pickups at delivery addresses are gone.
- Track rentals have no lap packs any more: booking is free and every lap is billed on its own, by the track it is driven on. A Nordschleife lap is billed once you pass T13, behind the turn-off to the GP track, so driving over there is free. A billed lap stays paid if you abort it. Laps never overdraw the account: if the balance does not cover one, it is neither billed nor counted, and a warning asks you to return the car. The rental card and the messages say in advance which lap the balance still covers. Renting needs the price of one GP lap. The pack discount, the extra lap and the overtime surcharge are gone. Returning the car without a single lap costs one GP lap, cancelling before the pickup is free.
- No rental fee overdraws the account: off-route fines, recovery tow, damage deductible and the minimum fee are capped at the balance and the rest is waived. On return the balance is used in the order minimum fee, damage, tow. Receipt and messages name both the amount due and the amount charged, the history stores what was charged.
- The rental card and the receipt list laps, best time and cost for each track.
- A rental from an older version keeps its paid laps: they are driven without a new booking, on either track, then each lap is billed.

### Fixed
- A test run broken off after the start goes back on the board for another manufacturer. It could land with the same one again.
- Turning onto the GP track after Tiergarten ends a Nordschleife lap. It used to keep running there. In your own car and in a rental the attempt is dropped without a failed lap or a message, an exam lap and a NurbTaxi run end with the reason "Turned onto the GP track".
- The close button of the rental receipt works again, and a car handed back away from the rental sites by switching cars is no longer called a clean return. Receipt and message show the damage points instead of 0.

## [0.3.0.3] - 2026-12-23 - Career Edition

Based on EifelRP v0.3.0.

### Changed
- Vehicle Transfer offers are at most one tier above your best own car. Rolling new special jobs by hand has the same 20 minute in-game cooldown as passenger rides, the refill after a finished job stays free.
- Cancelling after the pickup counts as a failure: the clean streak is lost, damage to a transfer car is charged and a passenger leaves a 1.0★ rating. Cancelling before the pickup, a test run or a NurbTaxi lap is still free, but breaking off a test run after the start sets the works contract of that client back to zero (see Works contract).
- Pay uses the lower car tier multiplier of accepting and arriving, so accepting in a GT and driving in the starter car no longer pays GT rates.
- While a dealer test drive is open, quests and rentals are refused as well. All accept buttons are disabled and a banner leads to the garage, also in Garage → Rentals.
- Vehicle transfers: if the customer refuses the car at 30 damage or more, the damage is charged like a cancellation after the pickup (3 % of base pay per point, up to the base pay). Wrecking the car is no longer cheaper than cancelling.
- An accepted job shows the pay as "€520 (incl. 2×)" in every app (special jobs, courier, passengers, NurbTaxi). Roadside Assistance shows the time bonus on its own line, and the line follows your position: from less than 1 km away there is none.
- Track rentals: a confirmed Nordschleife lap uses up a paid lap even if it is aborted (leaving the track, teleport, ending the exam, restarting EifelRP). With no laps left, the next lap is billed as overtime, including consecutive exam laps.

### Added
- A rival: Jonas R. from Adenau, a new contact in Messages, races you for the best Nordschleife time in every car class (T1 to T5). As long as you have no lap in a class he names a target time. After your first one his time is 3 % faster. Beat it and he congratulates through gritted teeth, then answers seven play sessions later with a time at most 1.5 % below yours, as long as you own a car of that class. Times count in tenths as shown, and a tie is not a win. A play session is one start of EifelRP with at least 1 km driven in Eifel Free Roam. Only valid laps in your own cars count, no rentals, test drives or transfer cars. He mocks a speed camera ticket or a lost clean streak at most once a day. His conversation shows a duel card with both times per class, who leads and by how much. Existing saves keep their best laps and get one introduction message. New setting `rival` ("Rival" under Settings, on by default), a career reset starts the duel from scratch.
- Every bank booking has a category: wages, vehicle sales, refunds, fines, refueling, repairs and damage, rentals, vehicle purchases or other. The summary in EifelBank adds up by category, so special jobs count as wages (and are no longer listed as "Deposit") and rental fines as fines. It has one line for all wages instead of one each for courier, passengers, NurbTaxi and quests. The free starter car counts as a vehicle purchase there. Bookings of existing saves are sorted once, amounts stay the same. The save format changes to schema 11, with a backup before it.
- Tours in the Courier app (badge "Tour · 3 stops"): one pickup, then two or three deliveries. The second one pays 15 % more, the third 30 %. Every delivery is paid at once and has its own deadline. Clean bonus, time bonus and streak come once with the last delivery, for the whole tour, and the tour counts as one job. Cancelling on the way keeps the paid deliveries and costs the streak. "↻ New" in the Courier app also rolls a new tour.
- Offers show pay per km (with your current car tier and clean streak, marked "incl. streak"), the approach from your position and a follow-up job that starts within 600 m of the destination.
- New app Nearby Jobs: all open jobs of every app in one list, sorted by distance, pay or pay per km, with a filter for each kind. It is the first app on the home screen. The map can mark the starting points of all open jobs (Places & Legend).
- Pay breakdown for every finished job: tap an entry in History or open the payout in EifelBank. Payouts from before this version show the total only. The save format changes to schema 10.
- Diagnostics page (Settings > Diagnostics): age of the last tick, last error, connected devices, version, save format and size, with a "Copy error report" button that strips user names, paths and the pairing token. If the server stops ticking for about 10 seconds, the cause is written to `data/eifelrp_errors.txt`.
- Automatic save backups in `data/backups/`: once a day at the first start, before a career reset and before an update. The last five are kept. If the backup before a reset fails, nothing is reset.
- Built-in update: when a newer release of this edition exists, a small window at startup offers Update now, Later or Skip this version (browser-only and VR start ask in the console). The ZIP comes only from this project's GitHub releases and is checked against a published SHA-256 checksum. The save is backed up to `data/backups/` and the old program files to `data/update/`, a failed update is rolled back. New setting Updates (OFF, Ask, Automatic) and start option `--no-update`. Git checkouts only get the notice. Releases before this one have to be updated by hand once.
- Regular guests also come from Group Ride and Roadside Assistance: every passenger and every customer rates you and is remembered, across all apps. Happy ones return more often and pay up to 30 % more, a group pays the average of its passengers. Setting people down on the way counts as 1.0★ here too. In a group everyone rates only what happened since getting in, and roadside customers without a tow rate how long they waited (5.0★ if you were already next to the car when accepting, less with damage or a ticket). Open offers of people who stopped booking go to someone else.
- Works contract for test runs: the client remembers your points. From three runs above 80 points on the pay rises by 10 %, one more good run each for 20 % and 30 %, and a level once reached stays. Below 50 points the client pauses for five jobs and the count starts again. Cancelling a running test or too much damage only starts the count again. Elena and Marco write only when a level changes or someone stops booking. The Regular Guests setting covers both. The new Regulars tab in the Rides app lists everyone who has rated you and every manufacturer with level, pay extra, last result and pause. Fixed untranslated German stop lines on special job cards.
- Special Jobs app with four new job types: Roadside Assistance (timed, sometimes with towing), Test Run (three scored driving tasks on a loop), Vehicle Transfer (a dealer car from A to B, damage reduces pay, 30 damage fails the job) and Group Ride (two or three passengers, needs enough seats, paid per passenger). They count towards rank and clean streak.
- Dealer test drive: any car you do not own, free for 5, 10 or 15 minutes of driving. The clock only runs while you drive it. Damage and overtime are charged, then a summary offers to buy the car.

### Removed
- Car insurance, including its switch in Settings and the card in EifelBank. It had little effect on the economy for a lot of complexity. Old saves keep working: past premiums stay in the bank history, no new ones are charged.

### Security
- Other websites open in a browser on the PC can no longer change your save: the server no longer allows cross-origin access and rejects changes and live connections that come from another site. Request bodies must be sent as `application/json`.
- The console no longer prints the pairing token: it shows the plain address and points to the QR code in Settings.
- Wi-Fi access needs pairing: the QR code and link carry a random token, stored in `data/lan_token.txt`. Devices without it are rejected, so **phones used before this version have to scan the code once more**. Switching Wi-Fi access off and on creates a new token and disconnects all devices. Only the PC can switch it.

### Fixed
- Opening a conversation in Messages shows the newest message instead of the oldest one.
- Offer cards round half tens like the payout, so the shown pay is no longer €10 off for some amounts.
- Stability: database access from worker threads is locked, a job is settled in one step and can only be paid once, a hanging phone connection is dropped and the phone reconnects after 5 seconds of silence. Telemetry is sent first, so one failing part no longer freezes map and phone.
- Nordschleife: a lap ends when you leave the track for more than 300 m, speed cameras are only off while you are actually on the track (not during a whole NurbTaxi job), and rental laps are counted without a NurbTaxi license.
- Special Jobs: a test run section with hardly any measured driving scores 0 instead of 100, a speed camera ticket makes a test run unclean, and towing pays the clean bonus only without damage and tickets.
- Roadside jobs keep their deadline and damage count running while you sit in a car that is not allowed.
- "Total earned" counts real income only, not rental refunds or car sales. Existing saves are not recalculated.
- Contacts unlock tier messages only for cars you own. Quest damage adds up across a Car Reset and only counts in Eifel Free Roam.
- Switching regular guests off and on keeps the same ride offers instead of rolling new ones around the cooldown.
- After a test drive or transfer, damage in that car is not billed as your own and does not break the streak until you change cars. A heavy wreck during a test drive no longer clears the streak either.
- A career reset clears a running test drive and its summary from the phone.
- The GPS trail shows the newest points again on long careers, and old quests stay unlocked after many messages.
- Quest rewards, rentals (booking, refund, extra and overtime laps, fines, return), test drive fees and car sales are each saved in one step with their state, so an error or crash in between can no longer pay or charge twice or lose the money of a sold car.
- Trail points older than the newest 20,000 per map are removed at start, so the save no longer grows without limit.
- The save is backed up to `data/backups/` before a database update, and the newest copy of each old format is kept. If the backup fails, the update is not started. An existing `data/eifel_rpg.v8.db` stays where it is.
- Damage in a car you just handed back is still not billed to you after restarting EifelRP, and a job that was already paid is no longer reported or counted again.
- Place names stay untranslated in history, bank, fuel display and notifications. Cancelling after the pickup names the consequences before you confirm, for a transfer with the amount.
- A phone with an outdated pairing link says to scan the QR code again and asks only every 10 s. The pairing token is removed from the address bar after loading.
- A phone connecting at the moment Wi-Fi access is switched off is disconnected too, and the remaining access errors are translated.
- Buying a car: a reservation is only cancelled if you can pay, and a car you are currently renting cannot be bought before you return it.
- German interface: radio titles, station and place names are no longer translated; a few texts that stayed English are now German.
- OpenKneeboard setup: `--remove` restores the previous VR position. The release ZIP contains only files tracked in git. Language settings appear even if the first request failed.
- Map, phone and speed display no longer freeze for good after an error in the telemetry loop. One failing step used to stop the stream silently until a restart. The loop now keeps running and writes the error to `data/eifelrp_errors.txt`.
- German interface: "Pick up at …" on courier jobs is translated as "Abholen: …" again, and the tow stop of a roadside job reads "Bring … zur Werkstatt".
- Special Jobs: crawling through the "steady pace" section of a test run no longer scores full points, a roadside job accepted right next to the stranded car has no time bonus to collect, and a Car Reset in the dealer's test drive car or a transfer car no longer bills a repair on top of the job's own damage charge.

## [0.3.0.2] - 2026-12-20 - Career Edition

Based on EifelRP v0.3.0.

### Changed
- Demo mode (`--demo`) uses its own save, `data/eifel_rpg_demo.db` and `data/pois_demo.json`. It used to write demo rides, messages and fines into the real career save.

## [0.3.0.1] - 2026-12-20 - Career Edition

Based on EifelRP v0.3.0. Version 0.2.0.1 was never released, its changes are part of this one.

### Added
- Regular guests and car insurance, both can be switched off in Settings.
- Rental cars from v0.3.0 are not covered by your insurance: no premium distance and no accidents while a rental is active, their own deductible applies.
- German interface, console messages and GPS voice. Language follows Windows and can be changed in Settings.
- Notice about new Career Edition releases at startup.
- EifelRP no longer starts a second time while another EifelRP, including the original, is already running.
- Experimental VR support via OpenKneeboard: `start_vr.bat`, `tools/openkneeboard_setup.py` and `/vr.html`.
- Installation guide and README in English and German, third-party notices.

### Fixed
- Console messages from contacts are shown in full instead of being cut after 90 characters.
- Phone cut off on the right and at the bottom with Windows scaling above 100 %.

---

## [0.3.0] - 2026-12-18

### Added
- **NurbTaxi Dispatch in Messages & Readable Multi-Line Banners:** Added a dedicated **NurbTaxi Dispatch (`NT`)** thread in the **Messages** app (appearing automatically once you take a NurbTaxi run) that saves full step-by-step guest briefings & rules on accept, Gantry drop-off instructions, complete post-run BTG/rating/payout receipts, and exact abort reasons — and upgraded top phone notification banners to wrap cleanly up to 3 lines with longer reading time so messages are never cut off mid-sentence.
- **EifelRentals — Touristenfahrten Track Rentals:** Added a dedicated **Rentals** tab inside **Garage** where you can rent any unowned Tier 2–5 dealership vehicle for **1 / 2 / 4 Nordschleife BTG lap packs** (book ahead and switch into the car at Touristenfahrten Garage for automatic activation, or 1-tap quick-rent a car you're already seated in). Rentals count toward BTG Personal Bests and NurbTaxi License Exam laps (while street Courier, Passenger Rides, and NurbTaxi passenger jobs remain owned-car only), track reset-proof cumulative damage for a fair proportional deductible (`€0` clean return if `≤ 5` pts), support `+1 Lap` add-ons and automatic car-swap returns, send live **EifelRentals SMS messages** in the **Messages** app (booking confirmations, key pickup notices, tracker alerts, and full post-ride session summaries), and enforce a live **Track-Only Geofence** with a `45 s` countdown banner in Dynamic Island, Home, Maps, and Garage (`€350` → `€500` → repossession) if you take a rental car onto public Eifel roads.
- **Per-Car Driving History Logbook:** Tapping any owned car in **Garage → My Cars** now reveals its complete **Driving Logbook** — live odometer, clean km percentage, recorded top speed (`km/h`), speeding tickets & fines, fuel & repair costs, career earnings, best Nordschleife BTG lap, Top Run highlight, and recent runs history.
- **Real Phone / Tablet Wi-Fi QR Code Pairing & Wireless PC Audio Remote:** Open **Settings → Real Phone (Wi-Fi QR)** to enable local Wi-Fi access live with zero restart, scan the built-in QR code from your iPhone or Android camera, pinch-to-zoom and press-and-hold to route on touchscreens, and use your mounted phone as a synced wireless FM Radio remote for your PC headset/speakers (preventing duplicate phone-speaker audio when the PC overlay is running), backed by gzipped map vectors and automatic live-sync fallback.
- **Large Live German Speed Limit Sign, Circular G-Force Meter & Camera Alert HUD:** Added an authentic, high-contrast German StVO circular Speed Limit Sign (`50` / `70` / `100` km/h) with an integrated live speed pill and attached **Speed Camera Warning / Braking Countdown** banner in the bottom-left of the Maps app — automatically swapping to a smooth **60 fps Motorsport G-Force Meter** (crosshair reticle, glowing G-ball, and fixed red live G readout) while on the Nordschleife, and clickable on public roads to stay swapped on the G-Force Meter until clicked back.
- **Complete 77-Car Assetto Corsa EVO 0.10 Dealership Roster:** Added all remaining ACE 0.10 vehicles across 28 manufacturers — **Mazda RX-7 Spirit R Type A (FD)**, **Morgan Super 3**, **Renault 5 GT Turbo**, **Mini John Cooper S Mk VI**, **Alfa Romeo 75 1.8 Turbo Evoluzione**, **Caterham Seven Academy Racer**, **Ford Escort RS Cosworth**, **Lancia Delta HF Integrale Evoluzione II**, **Mercedes-Benz 190E 2.5-16 Evo II**, **Peugeot 205 T16**, **Honda NSX-R (NA1)**, **Toyota Supra Turbo RZ (Mk IV)**, **Porsche 911 Turbo 3.6 (964)**, **Audi R8 V10 Performance quattro**, **Dallara EXP**, and **Audi R8 LMS GT2** (plus updated **Lamborghini Huracán Super Trofeo EVO2** to match ACE's actual car) — while keeping the **€0 Free Starter** pool strictly locked to the original **7 starter cars**.
- **Phone UI Visual Refresh & Home Quick Widgets:** Refined EifelOS frosted-glass cards with subtle top-edge specular depth, upgraded bespoke duotone vector app icons across the 3×3 Home grid, and added a compact 3-chip Home quick-status strip (**Clean Streak**, **NurbTaxi License**, and **Garage Count**).
- **Smooth App Transitions & Real Back History:** Switching between the Home screen and apps now uses crisp GPU-accelerated zoom animations, jumping between apps (e.g., Courier → Maps or Vehicle → Driver Profile) uses smooth push/pop slide transitions, and tapping Back (`‹` or bottom dock Back) steps back through your actual screen history instead of always jumping straight to Home.
- **Smooth Sheets, Modals & Tactile Feedback:** Places search, POI inspect cards, Vehicle Spec sheets, Bank receipt sheets, Message threads, Wi-Fi QR pairing, and confirmation modals now slide/pop cleanly in the visible viewport even on scrolled pages, with subtle press feedback on icons, dock controls, tabs, and cards.

### Changed
- **Rebalanced Repairs & Speeding Tickets (-15% + €750 Ticket Cap):** Lowered garage / `Esc → Car Reset` repair billing by **15%** (`€2.13/pt`, `€42.50` min, `€1,020` cap — auto-migrating existing saves), reduced all Blitzer speeding ticket tiers by **15%** (`€25`–`€595` up to `+70 km/h`), and added a hard **€750** maximum cap on extreme speeding fines.
- **Driver Profile Missions Breakdown Clarity:** Updated the `Missions Done` tile to match app names (`courier`, `rides`, `taxi`, `quests`) across two balanced lines so all four mission types add up cleanly at a glance.
- **Clearer Special Quest Tier Labels:** Updated Special Quest tier badges and car requirement messages in **Messages** to clearly show exact garage tiers (`T2+ (Street)`, `T3+ (Sport)`, `T4+ (Supercar)`) and fixed `super` / `gt` tier matching against the dealership catalog.
- **Stronger FM Radio Voice Ducking & GPS Voice Smoothness:** FM Radio now smoothly eases down to `12%` right before GPS voice prompts begin (`140 ms` fade-down) and gently fades back up (`520 ms` fade-up with a `180 ms` chained-turn hold tail), paired with tighter neural OGG clip cadence and click-free gain envelopes.
- **Crisp Top-Down Bird's-Eye Sat-Nav Maps:** Replaced the tilted 3D perspective camera with a clean, razor-sharp 1:1 top-down bird's-eye driving map across both **World** and **Satellite** styles — keeping the modern turn-by-turn banner, right-rail controls, bottom Trip Dock, directional route chevrons, higher-sharpness satellite caching with instant parent-tile fallback, and clean GT coupe avatar.
- **Always-On Career Vehicle Ownership:** Removed the `Lock ON` / `Lock OFF` bypass button from the Garage header so Zero-to-Hero vehicle ownership is always enforced cleanly.
- **Modular EifelOS Frontend Architecture:** Split `frontend/js/phone.js` into focused zero-build ES modules under `frontend/js/phone/` (`formatters.js`, `map_artwork.js`, `audio_alerts.js`, `gps_voice.js`, `fm_radio.js`, `transitions.js`) for cleaner maintenance and faster future feature development, and prevented redundant map canvas clears when switching back to Maps.
- Explicitly set `.js`/`.css` MIME types in `backend/ws_server.py` so ES module imports always load cleanly regardless of Windows registry associations.

### Fixed
- **NurbTaxi Lap Navigation & Real-Time Nordschleife Corner Callouts:** Accepting a NurbTaxi mission away from the circuit auto-routes you to the Touristenfahrten Gate and immediately cancels road routing & silences street GPS voice the instant you reach the gate/parking lot (switching cleanly into Track Mode with zero `"Recalculating"` prompts on the entry chute); finishing at Döttinger Höhe Gantry uses direct track-exit guidance (`Pull into Devil's Diner`) instead of routing onto the public roundabout; and all 39 Nordschleife corner zones (including **Brünnchen → Eiskurve → Pflanzgarten → Stefan-Bellof-S → Schwalbenschwanz → Kleines Karussell → Galgenkopf**) were recalibrated to exact real-world centerline coordinates with speed-scaled forward lookahead so turn names update crisply as you enter each corner.
- **Highway Overpass Detours & Off-Ramp Voice/Banner Prompts:** Fixed grade-separated highway interchanges (such as the B257 / L92 Quiddelbach–Müllenbach overpass) routing through-traffic down a slightly shorter off-ramp/on-ramp loop instead of staying straight over the bridge, and added shallow off-ramp fork detection so legitimate highway exits reliably show and speak **`Keep right`** / **`Keep left`**.
- **Roundabout Exit-Count Accuracy:** Fixed off-by-one roundabout exit numbering across Eifel — including the B258 / Historisches Fahrerlager roundabout and the 4-arm Touristenfahrten / Devil's Diner roundabout (mapping its missing North *Ticketverkauf* exit so exiting the parking lot toward Nürburg / Barweiler accurately calls the **3rd exit**) — by evaluating physical exits across each complete roundabout ring in strict counter-clockwise angular order and filtering stitched one-way entry ramps and micro-stubs.
- **Softer Notification Chimes & Settings Polish:** Replaced harsh full-volume Windows system beeps on incoming messages/alerts with smooth volume-scaled soft chimes tied to **Alert Volume**, moved **Real Phone (Wi-Fi QR)** right below **Phone Opacity**, removed the unused **Test Peek Notification** row, and renamed **"Pocket Phone"** to **"Hide Phone"**.
- **Map Auto-Follow & Smart Re-Center:** Opening Maps or clearing/finishing a waypoint now automatically re-engages live car following, tapping the Compass button while unfollowed immediately snaps back to your car, and dragging the map while driving (`≥ 8 km/h`) automatically re-centers after `7.5 s` of inactivity.
- **NurbTaxi / Nordschleife False Teleport on Escape Menu (Multiplayer):** Pressing `Esc` mid-lap while your car keeps coasting in multiplayer Free Roam no longer falsely triggers `Teleport detected mid-lap` on resume — EifelRP now tracks smooth on-track coasting during pause (advancing sectors and lap time fairly) while still catching real World Map / pit teleports.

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
