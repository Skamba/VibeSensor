# User journeys

Who uses VibeSensor, what they know, and what the software must do for them from
unboxing to a re-test after a repair. Check it when you change the car wizard, the
speed source, readiness, the source checks or the report wording.

The software meets these journeys, except for the car-library gaps in §4, which
[user_journey_gaps.md](user_journey_gaps.md) tracks as J10 and J11. When code and
journey differ again, say so here in a **Today:** note and add the gap there.

The rule of thumb: **ask only for what is needed, say what each missing piece costs,
never fill a gap with a silent default, and never claim more than the recording
tested.**

## 1. Personas

### P1: Owner with a vibration and no technical data (primary)

- Knows make, model and roughly the year. Can read the tire size off the sidewall or
  the sticker in the driver's door jamb, the most reliable source because it shows
  the size the car was built around
  ([Continental](https://continentaltire.com/learn/how-read-your-tire-sidewall),
  [TireGrades](https://tiregrades.com/learn/where-to-find-tire-size/)).
- Does **not** know the final drive or gear ratios. European cars have no axle code on
  the door sticker, unlike US trucks
  ([GarageGuide](https://garageguide.blog/how-to-figure-out-axle-ratio)). Finding it
  takes a VIN decoder and a parts catalogue (for BMW, RealOEM/ETK), or a code stamped
  on the differential
  ([E46 Fanatics](https://www.e46fanatics.com/threads/final-drive-ratio.1320710/),
  [SRS concept](https://srs-concept.com/bmw-differentials-gear-set-easy-identification/)).
- Has a phone and the kit, which includes no GPS receiver and no OBD adapter
  ([hardware](../hardware/README.md)).
- Describes the problem as a workshop asks about it: where it is felt, at what speed,
  and whether it changes when accelerating or coasting
  ([Tire Review](https://www.tirereview.com/diagnosing-vibration-issues/),
  [Nissan worksheet](http://www.nissantechnicianinfo.mobi/htmlversions/Spring_2012/Vibration.html)).
- **Needs** an answer to act on (which source, and where) and a clear statement of what
  was *not* checked.

### P2: Enthusiast with some specs or an OBD-II dongle

- Knows the tire size, often the gearbox, sometimes the final drive.
- May own a cheap ELM327 dongle. EU petrol cars from 2001 and diesels from 2004 have the
  port within the driver's reach
  ([Wikipedia: OBD](https://en.wikipedia.org/wiki/On-board_diagnostics),
  [OBDLink](https://obdlink.nl/en/what-is-eobd),
  [Car Scanner](https://www.carscanner.info/choosing-obdii-adapter/)). Many dongles are
  Wi-Fi; VibeSensor supports only Bluetooth, because the Pi's Wi-Fi runs the hotspot.
- **Needs** to know what the extra data buys: measured RPM makes the engine check
  independent of gear and final drive, and an exact final drive makes a driveline
  "ruled out" trustworthy. Partial knowledge must still be useful.

### P3: Mechanic or tire shop receiving the report

- Works from speed range, where it is felt, and the order and frequency. Workshops use an
  electronic vibration analyser such as GM's EVA for this
  ([MOTOR](https://www.motor.com/magazine-summary/fixing-vexing-vibrations-march-2018/),
  [Saab WIS: EVA](https://saabwisonline.com/9-4x/2011/1-service/saab-service-ww/technical-description/electronic-vibration-analyzer-eva-description-and-operation),
  [Tire Review: driveshaft orders](https://www.tirereview.com/driveshaft-vibration-order-identifying-and-calculating-vibration-frequencies/)).
- **Needs** the test conditions and where each value came from: RPM measured or estimated,
  ratios from the owner or the library, speed source, sensor positions. And what was ruled
  out against what could not be tested. Page 2 of the PDF is for this reader.

## 2. Principles

1. **Ask for the minimum; explain each field.** The minimum is the car (any brand, free
   text allowed) and the tire size. Final drive and top gear are optional. Every field says
   what it enables and where to find it.
2. **Prefill what the library knows, with its provenance.** A value carries its confidence
   from the picker to the saved car, the run, the diagnosis and the report.
3. **Never substitute a silent default.** A missing reference stays missing, and what it
   would have tested becomes "couldn't test: what is missing, how to add it". The analysis
   uses only a tire size, final drive or gear ratio that the user or the library supplied.
4. **Claim only what was tested.** "Ruled out" needs trustworthy references *and* enough
   speed coverage. A weak library ratio or an estimated RPM gives a hedged "ruled out". A
   typed-in speed or a missing reference gives "not testable".
5. **State a limitation where it bites.** Estimated RPM assumes top gear for the whole drive
   (owner decision; there is no gear-shift analysis). The guided step, the live band label,
   the capability line, the report's conditions and its engine sentence all say so.
6. **Separate blockers from reduced capability.** A blocker is something without which a
   recording is worthless. Reduced capability is shown in "this run can test…" and never
   blocks.
7. **One vocabulary.** The verdict, the confidence (Strong, Moderate, Weak) and the "ruled
   out" and "couldn't test" wording are the same in History and in the PDF.

## 3. Journeys

### 3.1 First boot and connecting

The user powers the Pi in the car and joins its Wi-Fi network `VibeSensor`, open unless the
operator set `ap.psk` ([configuration_reference.md](configuration_reference.md)).

- The phone offers to "sign in" and opens the UI by itself (captive portal). Otherwise the
  address is `http://10.4.0.1`.
- A printed QR card carries the network and the address. The card for the stock network is
  `hardware/qr_card_example.pdf`; a custom network needs its own
  ([hardware](../hardware/README.md)).
- The UI explains that the phone may say "no internet". Some Android versions otherwise keep
  using mobile data or leave the network
  ([TechWiser](https://techwiser.com/fix-android-connected-to-wi-fi-but-no-internet/),
  [SafeSky](https://docs.safesky.app/books/safesky-pilot-playbook/page/using-mobile-internetdata-while-connected-to-a-wifi-network-iosandroid)).
- After setting a network key, every sensor must be flashed again from *Settings → Advanced →
  ESP Flash*, which writes the Pi's current network into it. A sensor flashed elsewhere only
  knows the open `VibeSensor` network.
- If the web port is taken, the server logs that and stops. It never moves to another port,
  because nobody would find it there.

### 3.2 Adding and placing sensors

Sensors come flashed. In *Settings → Sensors* the user places each one on a top-down car:
*Identify* blinks its LED, a tap on a spot assigns it.

- **Only an assigned location places a sensor.** One that is merely named "front-left" shows
  as "front-left · unplaced", and Start stays blocked until every live sensor has a spot.
- A sensor the user picked takes over an occupied spot; the other one becomes unplaced.
- The mounting guide gives the layouts and what each can do (§5.2), and the rules: a rigid part
  near each wheel such as the knuckle or strut base, never the rotating wheel, firmly fixed.
- **Older firmware than the Pi's bundle:** a notice says the update needs a USB cable into the
  Pi and links to ESP Flash. Sensors cannot be updated over Wi-Fi.
- Flashing skips the Pi's own serial port and GPS receivers when it looks for the sensor. A
  port the user selects is always flashed.

### 3.3 Adding a car

*Settings → Car → + Add Car*: Brand, Model, Variant, Specs.

#### Library path (Audi, BMW)

- There is one model entry per generation with its years, "X1 (F48, 2015–2022)". Where gearbox
  data changed over the years, the variant is listed once per period.
- Long lists have a filter: every typed word must match, ignoring case and accents.
- **No tire option is preselected.** The wheels on the car are the user's to say, and the car
  cannot be added without a tire size. A gearbox is preselected only when there is just one.
- Every value can be changed, for example for winter tires, and shows where it came from:
  "exact" (official), "checked" (cross-checked second source), "estimate" (model family or
  unverified), "unknown" or "yours".
- An estimate says what it does to the result: "driveline results will be marked as estimated".
- A gearbox without a final drive in the library is still offered, with that field empty.
- When the library cannot be loaded: Retry, or continue by hand.

#### Manual path (any other car)

- A brand the library lacks goes straight to the specs, and says so. A typed name that the
  library does have uses the library.
- The tire size can be typed as on the sidewall ("225/45 R18", "P225/45ZR18 94W").
- Only the tire size is required. A number outside the range the analysis uses is **refused, not
  clamped**, by the form and the server, so nothing is saved that the user did not type.
- "This car can test" updates while typing: the tire gives wheels, a final drive adds the
  driveline, a top gear adds the engine (RPM estimated). A hint says OBD-II measures RPM without
  the ratios.

#### What the car's type changes

The library gives these; where it does not, the form asks, with "Not sure" as an option:

- **Powertrain.** Not sure means a combustion engine. An EV has no top gear and its final drive
  is called "Reduction ratio".
- **Driven wheels,** with the hint that xDrive, quattro, 4MOTION and 4MATIC mean all-wheel
  drive. This decides which driveline parts the report names.
- **Engine** (cylinder layout). This decides which engine orders are analysed. Unknown means E1
  and E2 only.

A library car saved before one of these existed gets it at the next start.

#### Editing later

- An edited value becomes "yours"; the others keep their provenance. A cleared ratio is unset.
- A car with different front and rear tires says so; changing the size sets all four.
- Recorded runs keep the values they were recorded with, and History says that the car settings
  changed since.

### 3.4 Choosing a speed source

Until the user picks one, the source is OBD-II when an adapter is paired and GPS otherwise. A
source the user saved is never changed.

| Source | Needs | Enables | Limits |
|---|---|---|---|
| GPS | A USB receiver. The Pi 3 A+ has one USB port ([Pishop](https://www.pishop.us/product/raspberry-pi-3-model-a-plus-512mb-ram/)), which USB internet also uses | Live speed: wheel and driveline orders, sweeps, coast-down | RPM is estimated, assuming top gear |
| OBD-II | A **Bluetooth** ELM327 adapter paired with the Pi | Live speed *and* measured RPM: the engine is testable without tire size or ratios | Start waits for fresh RPM (not on an EV) |
| Manual | Nothing | Only a test held at exactly that speed | No sweep, amplitude over speed or coast-down. Every sample counts as that speed |

The page keeps the saved choice ("Selected") apart from where the speed comes from right now
("Live speed now").

- **GPS without a receiver** says "No GPS receiver found", which is something else than "no fix
  yet". Start waits for a live speed either way.
- **Live speed lost, with a manual fallback set:** the Live page shows the fallback and why, but
  the recording never stores it. Those rows have no speed and count for no order. From 5 % of
  the run the report says how long the speed was missing.
- **Scanning for or pairing an adapter** interrupts the sensors, because the Pi has one radio for
  Wi-Fi and Bluetooth. The page says so, both are refused while recording, and the lost data
  raises no sensor warning.

### 3.5 Before the drive

Start is blocked only by:

- no live sensor, or a live sensor without a location;
- no active car;
- no working speed: no live reading, a stale one, the fallback, or OBD-II without fresh RPM;
- sensor data that cannot be used: more than 2 % of frames lost in the last 10 s, or unreliable
  sensor timing.

The full rules are in [run_lifecycle.md](run_lifecycle.md#before-start-capture-readiness).

- **Start works while parked,** so that the run covers pulling away and low speeds. An unsteady
  or low speed is only a tip for the hold step.
- A capability line says what this run can test: each family as tested, estimated or not tested,
  with a button to fix it, and what the sensor layout can locate. With a typed-in speed it calls
  nothing tested.
- Until car, speed source and sensors are set up, Live opens with a three-step checklist. Other
  problems, such as frame loss, never bring it back.
- One action bar always shows the next thing to do: the setup step, Start, Stop with the elapsed
  time, then Open History. On a phone it stays at the bottom of the screen.

### 3.6 The drive

**Free drive.** Press Start and drive.

- Recording stops by itself after 30 minutes, and after a minute without data from any sensor.
  From 5 s of silence Live says to check battery and range, and how long is left.
- The page tries to keep the phone's screen on. That cannot be guaranteed over plain http, so it
  also says how to set the screen lock.
- Live names the strongest sensor and the orders heard now, on the report's scales, and says the
  report decides ("The live view and the report" in [metrics.md](metrics.md#the-live-view-and-the-report)).

**Guided drive (optional).** Made for a driver alone with the phone in a holder: the steps can be
read while parked, and during the drive the current step stays in view, with its button far from
Stop. Stop during a step asks first.

0. **Warm-up, before recording:** about 20 km (15 minutes), mostly above 40 km/h. Tires
   flat-spotted by parking shake at the wheel orders until they warm up
   ([simulator_realism.md](simulator_realism.md), "Parking flat spots"), and below about 38 km/h
   that can read as an engine or driveline fault. It has to come before Start, because the whole
   recording is analysed.
1. **Sweep** from 50 to 120 km/h in top gear (or D).
2. **Hold** about 20 s at the speed where it is worst.
3. **Coast down** in neutral by about 30 km/h. This tells road speed from engine speed. Skipped
   on an EV: neutral does not decouple the motor.
4. **Firm stops,** only where it is safe with nobody behind: three times from about 80 to 20 km/h,
   like a brisk stop at traffic lights. On an EV, with regeneration at its lowest, so that the
   discs do the braking. The page counts each stop about 4 s after it ends, by the analysis's own
   rule ("Braking" in [analysis_pipeline.md](analysis_pipeline.md#braking)), so a counted stop
   is one the report can use.

- Firm stops count in any drive, guided or not. Without one the report says the brakes were not
  checked.
- With a typed-in speed no step can be checked, so the guided drive is not offered.
- Reloading the page brings the guided step back.

### 3.7 Results in History

After Stop the run is analysed ([run_lifecycle.md](run_lifecycle.md#analysis-queue)); Live says when
it is ready.

- A run is titled with its time, result and level: "7 Oct 17:53 · Front-left wheel · Moderate".
- An opened run starts with page 1 of the PDF, in the same words and colors. Details, checks, car
  references and the heatmap are folded below it. A second order of the same fault at the same
  place is "Also at T2", not a second cause.
- **A run that could check nothing says "No result"** in grey, never "no repair needed". That is a
  typed-in speed, no tire size, or no live speed for most of the drive.
- A no-fault run never implies the car is fine for a source it could not test.
- Every failed quality check is a warning at the top, in the PDF's words, and stated once.

### 3.8 The PDF

Page 1 is for the owner: verdict, confidence, where, next step, fallback, and how to check the fix.
Page 2 is for the workshop: conditions with provenance, orders, amplitudes, what was ruled out and
what could not be tested, and what to ask for. The contents and rules are in
[report_pipeline.md](report_pipeline.md). What the reader must be told:

- **Where every value came from:** "Final drive 3.15 (car library, model-family estimate)", "Top gear
  ratio not provided", "Engine RPM not measured; estimated from speed assuming top gear".
- **What a no-fault run left out:** each untested source with how to close the gap, the speeds and
  driving not covered, and what is never analysed: misfires, wheel-bearing hum, a six-cylinder's
  firing rhythm when the engine is not known, and shaking at a standstill without measured RPM. For
  an EV: the motor's electrical and gear-mesh orders.
- **When two sources share a rhythm.** Without measured RPM, a six-cylinder's E3 can lie on the
  propshaft's P2. Page 1 then names both, Moderate at most, and the neutral coast-down or OBD-II as
  the way to tell them apart.
- **Brake judder:** the axle ("front": steering wheel, "rear": seat and pedal), and to check runout
  and thickness variation, the hub flange and the caliper slides before fitting new discs.

### 3.9 Re-test after a fix

Same drive, same car, same sensor positions, ideally the guided steps. The car and locations are still
set, and page 1 says what a pass looks like. There is no built-in before/after comparison (owner
decision). Not built, low priority: a label on a run ("before balance") to find the pair in History.

### 3.10 Updates

*Settings → Advanced → System Update*, over temporary Wi-Fi (the hotspot pauses) or USB internet.

- A degraded device can still be updated, because that is how it gets fixed. Only a missing network,
  an unusable USB connection or a running update disables Start.
- A new version that does not work is reverted by itself
  ([operational-runbooks.md](operational-runbooks.md#update-and-revert-checks)).
- An update and a sensor flash never run together: the update replaces the firmware a flash reads, and
  its restart would cut the flash off.
- On the Pi 3 A+, USB internet and a USB GPS receiver need the same port. The hardware list recommends
  a Bluetooth OBD-II adapter for that reason.

## 4. Car library coverage

From `tools/car_library/car_library_stats.py`. Run it before and after a data change and update this
table. "Weak" means `family_default` or `unverified`.

| Metric | Value |
|---|---|
| Rows | 643: Audi 233, BMW 410, EU market only; ICE 576, PHEV 39, EV 28 |
| Production years | 2008–2026 |
| Picker | 96 models, 72 generation codes, 521 variants, none without a gearbox |
| Rows with tire options | 642 (1 has the default only) |
| Rows with a final drive | 579 (90 %). The other 64 each carry an `unresolved` note |
| Rows with a top gear | 567 of 615 non-EV rows (92 %). The other 48 each carry an `unresolved` note |
| Rows with all gears | 421 (65 %) |
| Weak values | final drive 56 (9 %), top gear 53 (8 %), tire 90 (14 %) |
| Trust | trusted 544, approximate 64, unverified 35 |
| Cars that ask to confirm a value | 56 (weak final drive or top gear) |

**Today** the data has these gaps (J10, J11 in [user_journey_gaps.md](user_journey_gaps.md)):

- Audi and BMW only, and nothing before 2011 apart from the 2008 A4/A5 (B8).
- Avants only for the A4 (B9 facelift), A6 (C8), RS 4 and RS 6, while estates are a large share of the
  EU fleet.
- The F20, F21 and F01 have only launch-year rows, so the owner of a 2015 F20 sees "1 Series (F20,
  2011-2012)".
- Missing final drives are values the maker publishes split, conflicting or not at all, such as the
  Q4 e-tron from 2024. Do not invent one. One parts-catalogue lookup per transmission code would
  improve many weak rows at once.

## 5. Capability matrix

**✓** tested: a finding or a "ruled out" means something. **~** tested, with a caveat that is printed.
**✗** could not test, with the reason.

The car pages, the Live page and the report follow one rule, `capture_capabilities` in
`domain/capture_readiness.py`.

### 5.1 References and speed source

| Tire | Final drive | Top gear | Speed source | Wheel/tire | Driveline | Engine |
|---|---|---|---|---|---|---|
| no | any | any | GPS | ✗ no tire size | ✗ | ✗ |
| no | any | any | OBD-II | ✗ no tire size | ✗ | ✓ measured RPM |
| yes | no | any | GPS | ✓ | ✗ no final drive | ✗ no ratio |
| yes | no | any | OBD-II | ✓ | ✗ no final drive | ✓ measured RPM |
| yes | weak | weak | GPS | ✓ | ~ estimated final drive | ~ estimated ratios, top gear only |
| yes | yes | no | GPS | ✓ | ✓ | ✗ no gear ratio |
| yes | yes | yes | GPS | ✓ | ✓ | ~ RPM estimated, top gear only |
| yes | yes | any | OBD-II | ✓ | ✓ | ✓ measured RPM |
| yes | yes | yes | Manual | a cause found is hedged; nothing is ruled out | same | same |

### 5.2 Sensor layout

| Layout | Source | Location |
|---|---|---|
| One sensor | ~ always says one sensor was used; a wheel or brake fault is Moderate at most | ✗ no wheel. The driveline gets the zone the drive layout gives |
| Cabin only | ✓ | ✗ no wheel: "felt strongest at …" |
| One wheel and the cabin | ✓ Moderate at most for wheels and brakes | ✗ no corner or axle: one wheel sensor feels every wheel |
| Four wheels, with or without the cabin | ✓ | ✓ corner, axle or all four |
| Engine bay, tunnel or gearbox sensors | ✓ | ✓ engine and driveline zone |

### 5.3 Vehicle type

| Type | Driveline | Engine | Coast-down |
|---|---|---|---|
| Combustion | §5.1 | §5.1 | valid |
| EV | ✓ as "Electric motor" with the reduction ratio | not applicable | invalid |
| Plug-in hybrid | §5.1 | ~ without measured RPM: the engine may have been off | with care |

- **EV:** the motor turns at wheel speed times the reduction ratio, so its 1x and 2x are the driveline
  order. Only the motor whose ratio is entered is analysed (in the library, the rear one). The Audi
  e-tron GT's rear motor has two gears; the library stores the second (8.2:1), the one it normally
  drives in. In first gear (15.6:1) it turns 1.9 times faster, which is not modelled.
- **Plug-in hybrid:** a measured 0 rpm means the engine was off, see
  [Source checks](analysis_pipeline.md#source-checks).
- **Drive layout:** which parts a P1 or P2 fault points to depends on what turns at that order. A
  front-wheel-drive car has no propshaft, so it is the gearbox output, final-drive pinion and
  differential bearings. Never the drive shafts or CV joints, which turn at wheel speed. An AWD plug-in
  hybrid whose final drive is on the front axle has no propshaft either. Without a layout the report
  gives the propshaft advice and adds the front-wheel-drive alternative.
