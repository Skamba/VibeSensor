# User journeys and expectation setting

This document describes who uses VibeSensor, what each of them knows, and the
end-to-end journeys the software must support, from unboxing to a re-test after
a repair. It is written as the **target state**. Where today's code does
something different, a short **Today:** note says so and names a gap id
(`J01`…) from [user_journey_gaps.md](user_journey_gaps.md), which also names
the work package that fixes it. When a work package lands, its PR removes the
gap from the tracker and rewrites the matching **Today:** note.

Use it when you change the car wizard, the speed-source or readiness logic, the
diagnosis source checks, or the report wording. The rule of thumb: **the
software asks only for what it needs, tells the user what each missing piece
costs, never fills a gap with a silent default, and never claims more than the
recording tested.**

---

## 1. Personas

Three personas cover the product. They are based on what owners can actually
find on or about their car and on what workshops ask for when they receive a
vibration complaint.

### P1 — Owner with a vibration and no technical data (primary)

- Knows make, model and roughly the year. Can read the tire size off the
  sidewall or the placard in the driver's door jamb, which tire makers call
  the most reliable source because it shows the size the car was built
  around ([Continental](https://continentaltire.com/learn/how-read-your-tire-sidewall),
  [TireGrades](https://tiregrades.com/learn/where-to-find-tire-size/)).
- Does **not** know the final-drive ratio or gear ratios. On European cars there
  is no axle code on the door sticker, unlike US trucks
  ([GarageGuide](https://garageguide.blog/how-to-figure-out-axle-ratio)). Finding
  it takes a VIN decoder and a parts catalogue (for BMW, RealOEM/ETK), or
  reading a code stamped on the differential
  ([E46 Fanatics](https://www.e46fanatics.com/threads/final-drive-ratio.1320710/),
  [SRS concept](https://srs-concept.com/bmw-differentials-gear-set-easy-identification/)).
- Has a phone and the VibeSensor kit. The kit's bill of materials
  (`hardware/README.md`) has no GPS receiver and no OBD adapter.
- Describes the problem the way a workshop asks about it: where it is felt
  (steering wheel, seat), at what speed, and whether it changes when
  accelerating or coasting
  ([Tire Review](https://www.tirereview.com/diagnosing-vibration-issues/),
  [Nissan worksheet](http://www.nissantechnicianinfo.mobi/htmlversions/Spring_2012/Vibration.html)).
- **Needs:** an answer they can act on (wheel/tire, driveline or engine, and
  where), plus a clear statement of what was *not* checked. They should not be
  asked for numbers they cannot find.

### P2 — Enthusiast who knows some specs or owns an OBD-II dongle

- Knows the tire size, often the gearbox, and sometimes the final drive from a
  forum or a VIN decoder.
- May own a cheap ELM327 dongle. Every EU petrol car first registered from
  2001 and every diesel from 2004 has an EOBD port within reach of the driver
  ([Wikipedia: OBD](https://en.wikipedia.org/wiki/On-board_diagnostics),
  [OBDLink](https://obdlink.nl/en/what-is-eobd)), and ELM327 Bluetooth adapters
  are the common consumer tool ([Car Scanner](https://www.carscanner.info/choosing-obdii-adapter/)).
  Many of these dongles are Wi-Fi rather than Bluetooth. VibeSensor only
  supports Bluetooth, because the Pi's Wi-Fi runs the hotspot.
- **Needs:** to know what the extra data buys. Measured RPM makes the engine
  check independent of gear and final drive. An exact final drive makes a
  driveline "ruled out" trustworthy. Partial knowledge must still be useful.

### P3 — Mechanic or tire shop receiving the report

- Works from symptoms: speed range, where it is felt, and the order and
  frequency of the vibration. Workshops use an electronic vibration analyser
  (for example GM's EVA) to get first/second-order wheel, driveshaft and engine
  frequencies ([MOTOR](https://www.motor.com/magazine-summary/fixing-vexing-vibrations-march-2018/),
  [Saab WIS: EVA](https://saabwisonline.com/9-4x/2011/1-service/saab-service-ww/technical-description/electronic-vibration-analyzer-eva-description-and-operation),
  [Tire Review: driveshaft orders](https://www.tirereview.com/driveshaft-vibration-order-identifying-and-calculating-vibration-frequencies/)).
- **Needs:** the test conditions with their provenance. That means whether RPM
  was measured or estimated (and the top-gear assumption), whether the ratios
  came from the owner, the library, or nowhere, the speed source, and the
  sensor positions. It also needs what was ruled out versus what was not
  testable. This is what page 2 of the PDF is for
  ([report_pipeline.md](report_pipeline.md)).

---

## 2. Expectation-setting principles

These are the rules the software follows. Each gap in
[user_journey_gaps.md](user_journey_gaps.md) breaks at least one of them.

1. **Ask for the minimum; explain each field.** The minimum is the car
   identity (any brand, free text allowed) and the tire size. Final drive and
   top gear are optional. Every field says what it enables ("Final drive: needed
   to check the propshaft/driveline; leave empty if unknown") and where to find
   it.
2. **Prefill whatever the library knows, with its provenance.** A library value
   carries its confidence (`official_exact` … `unverified`) from the picker to
   the saved car, the run metadata, the diagnosis and the report.
3. **Never substitute a silent default.** A missing reference stays missing.
   The source it would have tested becomes "couldn't test: <what's missing> —
   <how to add it>". Nothing in the analysis path reads a tire size, final
   drive or gear ratio unless a user or the library supplied it.
4. **Claim only what was tested.**
   - "Ruled out" needs trustworthy references *and* adequate speed coverage.
   - A family-default or unverified ratio, a manual fixed speed, or an
     estimated RPM gives a hedged ruled-out ("no match with the estimated final
     drive").
   - With no reference at all, the source is "not tested".
5. **State the limitation where it bites.** Estimated engine RPM assumes top
   gear for the whole drive. This is a kept limitation (owner decision); there
   is no gear-shift analysis. The guided-drive step, the live band label, the
   readiness line, the report conditions and the engine ruled-out sentence all
   say so.
6. **Readiness separates blockers from reduced capability.**
   - Blockers are things without which a recording is worthless: no sensors, no
     car, no live speed.
   - Reduced capability is reported in a "this run can test…" line and never
     blocks.
7. **One vocabulary in the UI and the PDF.** The same verdict, confidence
   (Strong/Moderate/Weak), ruled-out and couldn't-test wording appears in
   History and in the report.

---

## 3. Journeys

Each step lists four things:

- **Know/do:** what the user must know or do.
- **Prefill:** what the software fills in for them.
- **Tell:** what it tells them about the consequences.
- **Branches:** the failure and partial-information branches.

UI strings are named by their key in `apps/ui/src/i18n/catalogs/en.json`;
report strings by their key in `apps/server/vibesensor/data/report_i18n.json`.

### 3.1 First boot and connecting to the Pi hotspot

- **Know/do:** Power the Pi in the car. Join the Wi-Fi network `VibeSensor`,
  which is open by default (`ap.ssid` / `ap.psk` in
  `apps/server/vibesensor/app/config_defaults.py`,
  [configuration_reference.md](configuration_reference.md)). Open
  `http://10.4.0.1` (`infra/pi-image/pi-gen/README.md`).
- **Prefill:** The hotspot watchdog brings the AP back if it drops
  (`infra/pi-image/pi-gen/README.md`).
- **Tell (target):**
  - A printed card or label carries the SSID and the URL, ideally as a QR code.
  - The Pi answers captive-portal probes so the phone opens the UI by itself.
  - The UI explains that the phone may say "no internet". On some Android
    versions the phone otherwise keeps routing through mobile data or moves
    away from the network
    ([TechWiser](https://techwiser.com/fix-android-connected-to-wi-fi-but-no-internet/),
    [SafeSky](https://docs.safesky.app/books/safesky-pilot-playbook/page/using-mobile-internetdata-while-connected-to-a-wifi-network-iosandroid)).
  - **Today:** the captive portal and the hint exist. The printable card is
    `hardware/qr_card_example.pdf` for the stock network;
    `tools/hardware/make_qr_card.py` makes one for a custom `ap.ssid` /
    `ap.psk` ([hardware/README.md](../hardware/README.md)).
- **Branches:**
  - Port 80 is unavailable: the server does not start and logs the bind error;
    it never moves to another port (`docs/operational-runbooks.md`).
  - The operator sets `ap.psk` as the docs advise: sensors must be re-flashed
    from *Settings → Advanced → ESP Flash*, which writes the Pi's current `ap.ssid` /
    `ap.psk` into the sensor's NVS
    (`apps/server/vibesensor/updates/firmware/sensor_wifi_nvs.py`). Sensors
    flashed elsewhere only know the open `VibeSensor` network.

### 3.2 Flashing and adding sensors, assigning mounting locations

- **Know/do:**
  - Sensors (ATOM Lite + ADXL345) ship flashed. Re-flash over USB from
    *Settings → Advanced → ESP Flash* (`apps/ui/src/pages/esp_flash/EspFlash.tsx`).
    Auto-detect skips the Pi's own UART and a USB GPS receiver's chip (the
    ones `61-vibesensor-gps.rules` gives gpsd); select such a port to flash it.
  - Power the sensors and mount them.
  - In *Settings → Sensors* (`apps/ui/src/pages/sensors/Sensors.tsx`), place
    each sensor on a top-down car diagram: unplaced sensors are chips at the
    top ("3 sensors to place"), the next one is selected, *Identify* blinks
    its LED (`firmware/esp/README.md`), and a tap on a spot assigns it
    (`apps/ui/src/pages/sensors/placement_model.ts`). Every location the
    server accepts is a spot. Tapping a placed sensor selects it to move,
    unplace or (behind *More*, with a confirmation) remove it; a sensor the
    owner picked takes over an occupied spot and the one there becomes
    unplaced.
- **Prefill:**
  - A sensor's name is what it reports in its hello (else its MAC); placing
    it renames it after the location.
  - Only an assigned location places a sensor. A name such as "front-left"
    does not: until it is placed, Live's sensor coverage, the strongest
    signal and the spectrum legend show "front-left · unplaced"
    (`sensorLabel` in `apps/ui/src/sensor_locations.ts`), matching the
    server's `sensor_locations_missing` readiness count.
- **Tell (target):**
  - Recommended layouts and what each can do:
    - four wheel-area sensors plus one cabin sensor gives corner localisation;
    - wheels only;
    - cabin only cannot name a wheel;
    - one sensor gives the source type only.
  - Mounting rules: a rigid part near each wheel such as the knuckle or strut
    base (never the rotating wheel), with a firm fixing.
  - The readiness line repeats this. **Today:** the Sensors tab has a "Where to
    mount the sensors" panel (`MountingGuide` in
    `apps/ui/src/pages/sensors/Sensors.tsx`) with the layouts, the mounting
    rules and the current layout's consequence (`apps/ui/src/sensor_locations.ts`),
    open until a sensor is placed; the Live capability line repeats the
    consequence.
- **Branches:**
  - A sensor runs older firmware than the Pi's bundle: the selected sensor's
    card shows the firmware version the sensor reports and its
    `firmware_status` (up to
    date / outdated / status unknown, from
    `apps/server/vibesensor/domain/sensor_firmware.py`). While any sensor is
    outdated, a notice says the update needs a USB cable into the Pi and its
    *Update sensor firmware* button opens *Settings → Advanced → ESP Flash*. Sensors
    cannot be updated over Wi-Fi. The notice sits below the car diagram (beside
    it, under the sensor list, on a wide screen), so it never pushes the car
    off a phone screen; picking a sensor chip also scrolls the whole car into
    view.
  - A sensor has no location: readiness fails `sensor_locations_missing`
    (`_sensors_check` in
    `apps/server/vibesensor/recording/capture_readiness_evaluator.py`).
  - Frame loss: readiness blocks Start only while the live sensors lost more
    than 2 % of their frames over the last 10 s (`frame_loss_high`); a smaller
    loss is a warning (`recent_frame_loss`) and Start stays available (same
    function).
  - A late sensor: chunks sent before its clock syncs are dropped, and the
    sensor is aligned from its first synced chunk
    ([run_lifecycle.md](run_lifecycle.md), "Recording active").

### 3.3 Adding a car

Entry point: *Settings → Car → + Add Car*. This opens the four-step wizard
(Brand → Model → Variant → Specs) in
`apps/ui/src/pages/cars/CarWizard.tsx`, with its rules in `wizard_model.ts` and
its state in `wizard_store.ts`. The header shows the step and the picks so far
on one line, e.g. "BMW · X1 (F48, 2015–2022)" (`selectionTrail`); only
the step content scrolls, and each step starts at its top. On a phone the
"This car can test" and "Your car" card shows only on the specs step, below
the form.

#### 3.3a Library path (Audi or BMW, the brands included today)

- **Know/do:** Pick brand, model (one entry per generation, with its body
  type, code and model years, e.g. "X1 (F48, 2015–2022)"; the brand's list
  spans every body type, from `GET /api/car-library/models?brand=`), variant
  (engine/drivetrain, with its model years), then a tire option and a
  gearbox. Where an engine's gearbox data changed over the years, the
  variant is listed once per model-year period ("xDrive25d (2021–2022)"), so the
  variant step resolves the year (`_variants_for_generation` in
  `apps/server/vibesensor/settings/car_library.py`, `variantDetail` in
  `wizard_model.ts`, which leaves the years out of the detail line when the
  name already carries them).
- **Prefill:**
  - The model list shows the default tire size (`CarWizard.tsx`).
  - A brand or model list of 8 or more entries gets a type-to-filter field
    (`FilteredOptions` in `CarWizard.tsx`, `matchesFilter` in
    `wizard_model.ts`): every typed word must appear in the name or detail,
    ignoring case and accents; Enter picks the only match left, and an empty
    result points to the custom entry below.
  - The tire options come from the variant (`resolveTireOptions` in
    `wizard_model.ts`): the union of its rows' options, one per size
    (`_union_tire_options` in `apps/server/vibesensor/settings/car_library.py`).
  - Each gearbox row carries final drive, top gear and per-field confidence
    (`_gearbox_row_from_configuration` in `car_library.py`). A ratio the
    library row leaves unresolved is served as `null` without a confidence;
    the wizard leaves that field empty ("unknown"), never a default.
  - No tire option is preselected: the wheels are the user's pick, and Add
    Car stays disabled with "Pick your wheels above or type the tire size to
    add the car" until a tire size is set (`actionHint` in `wizard_model.ts`).
    The gearbox is preselected only when there is exactly one (`loadSpecs` in
    `wizard_store.ts`). Choosing a tire or a
    gearbox fills the specs form, so the user can change any value, for
    example for winter tires (`tireInputsFromOption` /
    `ratioInputsFromGearbox` in `wizard_model.ts`). The highlighted tire
    option follows the tire fields: a size edited to another option's size
    highlights that option and takes its source; a size no option has
    highlights none and is the user's (`tireOptionForInputs`).
- **Tell:**
  - Each gearbox option shows its final drive and top gear with a confidence
    chip: "exact" (official), "checked" (cross-checked secondary source),
    "estimate" (family default or unverified) or "unknown" (`gearboxParts` in
    `wizard_model.ts`, `ProvenanceChip` in `CapabilityList.tsx`). The specs
    form shows the same chip on each value; a typed value is "yours"
    (`specProvenance`).
  - When a kept value is an estimate, the action hint says what that does to
    the result, e.g. "Final drive is an estimate for this model family:
    driveline results will be marked as estimated" (`estimateNoteKey`,
    `settings.car.estimate.*`).
  - The side card (below the form on a phone) shows "This car can test" for
    the values on the form
    (`carCapabilities` in `apps/ui/src/capabilities.ts` looks the car up in
    `carCaptureCapabilities`, the table `make sync-contracts` generates from
    the server's one rule, `capture_capabilities` in
    `domain/capture_readiness.py`, which the Live capability line and the
    post-run source checks also use).
  - `requires_manual_confirmation` is set only when the final drive or top
    gear is weak (56 of 643 rows, see §4). A saved car's flag follows the
    same rule (`CarOrderReferenceStatus.requires_manual_confirmation`); it is
    derived on every load, so cars saved under the older rule (which also
    counted tire size and the gearbox name) no longer keep a stale `true`.
- **Branches:**
  - The library has no final drive for the gearbox (13 rows). The gearbox is
    still offered with `final_drive_ratio: null`
    (`_gearbox_row_from_configuration`) and its final drive chip reads
    "unknown"; the car saves without a final drive and the driveline is
    "couldn't test" until the user adds the value.
  - Library load fails: an error with Retry and "Continue with manual specs"
    (`CarWizard.tsx`).

#### 3.3b Manual path (any other brand, or a model the library lacks)

- **Know/do:** Type a brand and model, then enter the tire width, aspect
  and rim. Final drive and top gear are entered **if known**.
- **Prefill:**
  - A brand that is not in the library skips the library lists (no
    fetch) and says "No library data for {brand}: you'll enter the tire size
    yourself; final drive and top gear are optional" (`submitCustom` /
    `loadCurrentStep` in `wizard_store.ts`). A typed name that matches a
    library entry, in any case, uses the library.
  - Each field says what it enables and where to find it (tire: sidewall or
    door-jamb sticker; final drive: VIN decoder, differential tag or dealer;
    top gear: estimated RPM, which assumes top gear or D)
    (`settings.car.*_help`).
  - The tire size can be pasted as on the sidewall, e.g. "225/45 R18" or
    "P225/45ZR18 94W", and fills the three tire fields (`parseTireSize`);
    clearing it clears them. It stays in sync the other way too: once a tire
    pick, a library or saved-car prefill, or an edit of the three fields
    changes them, it shows their size, e.g. "225/55 R17"
    (`tireSizeText` in `wizard_store.ts`, `tireSizeFromInputs`).
  - Final drive and top gear are marked "(optional)", with a neutral
    "unknown" placeholder; "I don't know" clears the field.
- **Validation:** only the tire size is required; a ratio must be empty or
  a positive number (`firstInvalidField` / `canFinish`). Every number must lie
  within the range the analysis uses (`ANALYSIS_SETTINGS_BOUNDS`, exported to
  the UI as `analysisSettingsBounds`: width 100–500 mm, aspect 10–90 %, rim
  10–30 in, ratios 0.1–20); an out-of-range field says its range
  (`fieldRangeMessage`) and blocks Finish. The car and analysis-settings
  routes refuse such a value with a 422 naming the field instead of clamping
  it, so nothing is saved that the user did not type. Typed values are
  saved as `user_confirmed`, empty ratios as `null` with no confidence
  (`carRequest` in `wizard_model.ts`).
- **Tell:** the "This car can test" card updates as the user types:
  - tire only → wheel/tire;
  - plus final drive → driveline;
  - plus top gear → engine (RPM estimated from speed, assuming top gear);
  - a hint that an OBD-II adapter measures RPM without the ratios.
- **Branches:**
  - The user enters only the tire size: the car saves, and the driveline and
    engine show "couldn't test".

#### 3.3c Editing later

- Each car row shows its tire, final drive and top gear with a confidence
  chip, a compact "This car can test" list, and *Edit* (*Finish setup* on a
  car without a tire size) (`carRows` in
  `apps/ui/src/pages/cars/car_list_model.ts`).
- *Edit* reopens the specs step prefilled with the saved values and their
  provenance (`openEditor` in `wizard_store.ts`, `editTarget` in
  `wizard_model.ts`). Saving sends only the changed values to
  `PUT /api/settings/cars/{id}` (`editRequest`, `saveCarEdits` in
  `cars_store.ts`); a cleared ratio is sent as `null` and unset. The server
  marks each edited value `user_confirmed` and keeps the others' provenance
  (`update_car` in `apps/server/vibesensor/settings/car_settings.py`).
- A car saved with different front and rear tires says so in the editor;
  changing the size there sets one size on all four wheels.
- Runs recorded under the old values keep them and History shows "car
  settings changed" (`car_settings_changed_warning` in
  `apps/server/vibesensor/summary/run_context_warning.py`).
- **EVs and PHEVs:** a library row carries its powertrain (`fuel_type`:
  ICE, PHEV or EV). Where the library does not say (a car entered by hand, or
  a saved car without one), the specs step asks "Powertrain" (*Petrol or
  diesel*, *Plug-in hybrid*, *Electric*, or *Not sure*, which is analysed as a
  combustion-engine car) and the editor sends it with `PUT` (`asksPowertrain`,
  `wizardFuelType` in `wizard_model.ts`). For an EV the specs step hides the
  top gear, labels the final drive "Reduction ratio", and names the driveline
  family "Electric motor" and the engine "not applicable" in "This car can
  test" (`carCapabilities`, `capabilityFamilyKey` in
  `apps/ui/src/capabilities.ts`). A library EV row has no top gear (the
  reduction ratio is its final drive), and a saved EV car keeps none
  (`Car` in `apps/server/vibesensor/domain/car.py`), so an EV asks for
  confirmation only when its reduction ratio is an estimate. See §5.3 for
  what the powertrain changes in the analysis.
- **Drive layout:** a library variant carries its drive layout (FWD, RWD or
  AWD); the car takes it, and the gearbox's final-drive axle while its final
  drive is kept. Where the library does not say (a car entered by hand, or
  editing a saved car), the specs step asks "Driven wheels"
  (*Front-wheel drive*, *Rear-wheel drive*, *All-wheel drive*, or *Not sure*
  while the car has none), with a hint that xDrive, quattro, 4MOTION or
  4MATIC mean all-wheel drive (`asksDriveLayout`, `wizardDriveLayout` in
  `wizard_model.ts`). The car row shows it under "Drive layout" ("Not set"
  when unknown). Cars saved before the layout or the powertrain existed get
  them from their library row on the next start (`with_library_fields` in
  `apps/server/vibesensor/settings/car_library.py`); others stay unknown.
- **Engine:** a library variant carries its engine profile (layout and
  cylinder count, read from its engine text); the car takes it. Where the
  library does not say (a car entered by hand, or editing a saved car) and
  the car is not an EV, the specs step asks "Engine" (*Inline-3* to
  *Inline-6*, *V6* to *V12*, *Flat-4/6 (boxer)*, *W12*, *Rotary, 2 rotors*,
  or *Not sure* while the car has none), with a hint that the engine decides
  which rhythm the analysis listens for (`asksEngine`, `wizardEngine` in
  `wizard_model.ts`). The car row shows it under "Engine" ("Not set" when
  unknown; no row for an EV). Saved library cars without one get it from
  their library rows on the next start, like the drive layout; unknown keeps
  the engine checked at E1 and E2 only.
  See §5.3 for what the layout changes in the advice.

#### 3.3d After adding

The "Car added" banner on the Car tab offers the next setup step: "Next:
speed source" opens *Settings → Speed Source* and "Back to setup" returns to
Live (`afterAddActions` in `apps/ui/src/pages/cars/Cars.tsx`). A deep link to
a Settings tab opens it at its top (`navigate` in `app_store.ts`).

### 3.4 Choosing a speed source

Entry point: *Settings → Speed Source*
(`apps/ui/src/pages/speed_source/SpeedSource.tsx`). Until the user picks a
source, it is OBD-II when an adapter is paired and GPS otherwise
(`SpeedSourceConfig` in `apps/server/vibesensor/speed/speed_source_config.py`):
pairing an adapter makes it the source, and unpairing goes back to GPS. A
source the user saved is never changed (`speedSourceChosen`). Settings saved
before the choice was recorded count GPS as not chosen.

| Source | Hardware | What it enables | What it cannot do |
|---|---|---|---|
| GPS | A USB GPS receiver read through gpsd ([configuration_reference.md](configuration_reference.md)). It is listed as an alternative in the [hardware BOM](../hardware/README.md), and the Pi 3 A+ has a single USB port ([Pishop](https://www.pishop.us/product/raspberry-pi-3-model-a-plus-512mb-ram/)) that USB internet also uses. | Live speed for wheel and driveline orders; sweeps; coast-down. | RPM is estimated from ratios, assuming top gear. |
| OBD-II | A **Bluetooth** ELM327 adapter paired with the Pi (`settings.speed.obd_caption`). Wi-Fi dongles cannot be used. | Live speed *and measured RPM*. With measured RPM the engine is testable without tire size or final drive (`build_source_checks` in `apps/server/vibesensor/analysis/diagnosis/source_checks.py`). | Nothing extra: readiness needs fresh RPM, not the ratios. |
| Manual | None. | Only a test held at that one fixed speed (`apps/server/vibesensor/speed/speed_resolution.py`). | Sweeps, amplitude vs speed, and the coast-down check. Every sample is treated as being at the set speed. |

- **Tell (target):** each choice explains what it enables, using the table
  above. Choosing manual shows "Only for a steady-speed test at exactly this
  speed. Results will be hedged." **Today** the captions say this, and a "What
  each source can do" table (`settings.speed.compare.*`) repeats the table
  above.
- **Show:** the summary names the saved choice ("Selected", the same badge as
  its card) apart from where the speed comes from right now ("Live speed now":
  the live source and its speed, "Waiting for GPS", the typed-in speed, the
  fallback and why, or "None" and why; `liveSourceText` in
  `speed_source_model.ts`). A save says "Saved" with the new choice. The stale
  timeout and the live source diagnostics sit under a closed "Advanced"
  disclosure, which opens by itself when the stale timeout needs fixing.
- **Branches:**
  - GPS selected with no receiver or no fix: readiness waits for a live reading
    (`_reference_check` in `capture_readiness_evaluator.py`). When gpsd has
    never seen a receiver, the page, the Live setup panel and the spectrum say
    "No GPS receiver found — plug in a USB GPS receiver or switch to OBD-II"
    (`gpsReceiverMissing` in `apps/ui/src/speed_source.ts`).
  - Live data goes stale with a manual fallback set: the Live view shows the
    fallback and readiness says so, but a recording never stores it: those rows
    have no speed (`gps_unaligned` / `obd2_unaligned`), the analysis leaves them
    out of order matching, and from 5 % of the run the report says how long the
    speed was missing ("GPS speed was missing for 12 s of the recording",
    `speed_missing`). Runs recorded before this still carry
    `fallback_manual`, which the report names "entered by hand"
    (`SPEED_SOURCE_FALLBACK_MANUAL`). The Live speed readout, the capability
    note and the Speed source summary name why the fallback is shown (the same
    "No GPS receiver found" text, "GPS has no fix yet", or "No live OBD-II
    speed"; `fallbackReasonKey` in `apps/ui/src/speed_source.ts`) instead of
    calling it a manual override.
  - Scanning for or pairing an OBD-II adapter: the Pi 3 A+ shares one radio
    between Wi-Fi and Bluetooth, so a scan or pairing briefly interrupts sensor
    data. The page says so (`settings.speed.obd_scan_interrupts`), scans only
    when asked, and the server refuses both with 409 while recording
    (`create_obd_admin_routes` in `apps/server/vibesensor/web/settings/obd.py`).
    The frames lost meanwhile are marked as expected loss
    (`SensorRegistry.expecting_frame_loss`) and do not raise a sensor
    frame-loss warning.

### 3.5 Pre-drive readiness

Backend: `CaptureReadinessTracker` → `evaluate_capture_readiness` in
`apps/server/vibesensor/recording/capture_readiness_evaluator.py`. It runs
three checks:

- `sensors_ready`
- `reference_ready`
- `speed_stable`

The UI renders it in `apps/ui/src/pages/dashboard/readiness.ts` and
`dashboard_model.ts`.

- **Target:**
  - Block only on: no live sensors, unassigned locations, no active car, and
    no working speed source.
  - Show a capability line, for example "This run can test: wheels/tires ✓ ·
    driveline ~ (final drive is a library estimate) · engine ~ (RPM estimated,
    top gear only)", with a link to fix each item (J20).
  - Show the sensor layout consequence (J21).
  - Allow Start while parked, so the run covers pulling away and low speeds.
    The steady-speed dwell becomes advice for the steady-hold step.
- `reference_ready` needs only an active car and a working live speed (OBD-II
  also fresh RPM); missing references never block. The readiness payload
  carries a non-blocking `capabilities` field (`_capabilities` in
  `apps/server/vibesensor/recording/capture_readiness_evaluator.py`, which
  applies `capture_capabilities` in `domain/capture_readiness.py` with the
  live speed source and OBD-II RPM) for the capability line.
- **Today:** as the target. `speed_stable` only warns (a "Tip" for the hold
  step), so Start is enabled while parked, with "You can start now and drive
  off". The capability line (`capabilityModel` in
  `apps/ui/src/pages/dashboard/readiness.ts`) shows each family as tested,
  estimated (weak library ratios, top-gear RPM) or not tested, with a fix
  button. With a typed-in speed it shows nothing as tested and says the
  matching only holds at exactly that speed.
- **First run:** until the car, speed source and sensor steps all pass, Live
  opens with a setup checklist (`setupModel` in `dashboard_model.ts`,
  `#liveSetup`): Car → Speed source → Sensors, each with its status and a
  button to the fix ("Place 3 sensors" counts the unplaced ones). Other
  readiness problems (frame loss, a stale feed) never reopen it. Until a
  sensor or a run is live, the overview tiles and the spectrum stay hidden.
- **Action bar:** one next action from the same readiness
  (`actionBarModel`, `#liveActionBar`): the next setup step, then Start
  (greyed out with the reason while blocked), red with the elapsed time and
  Stop while recording, then Open History (with Start as the second button)
  after Stop. On a phone it is pinned to the bottom of the screen above the
  safe-area inset; on a laptop it closes the recording card. The header keeps
  only the Connected and readiness pills; while recording the readiness pill
  turns red with the elapsed time. Unit and language live in
  *Settings → General*.

### 3.6 Recording: free drive and guided drive

- **Free drive:** Press Start and drive.
  - Recording auto-stops after 30 minutes
    (`apps/server/vibesensor/recording/lifecycle_state.py`), with the notice
    `dashboard.logging.auto_stopped_max_duration`.
  - It also auto-stops with `no_data_timeout` when the sensors stay silent for
    a minute ([run_lifecycle.md](run_lifecycle.md)). From 5 s of silence Live
    shows `dashboard.logging.sensor_silent` (check battery and range, and how
    long until the stop); after the stop it shows
    `dashboard.logging.auto_stopped_no_data`. Both sit in the sticky header so a
    phone in a holder shows them wherever the page is scrolled.
  - While recording, the Start tap also keeps the screen on
    (`apps/ui/src/keep_awake.ts`): a Screen Wake Lock on secure pages, else a
    muted inline looping video (the NoSleep.js technique, since the Pi serves
    plain http). Neither is guaranteed, so the action bar also shows the
    one-line `dashboard.logging.keep_awake_hint` unless a wake lock holds the
    screen; its *How?* disclosure (`dashboard.logging.keep_awake_detail`) says
    to set auto-lock to Never.
- **While driving:** Live names the strongest sensor by mg averaged over 5 s,
  the report's ranking, and says "About equal at n sensors" when the next is
  within 1.15x, as the report calls that a tie; a healthy car on a real road
  mostly reads about equal at the wheels. A peak in an order band is not the
  order: "Orders heard" (`#liveOrdersHeard`) names the orders the last 10 s
  of spectra hear at their own line, by the report's rule, and where ("T1 at
  Front Left Wheel"), else "None in the last 10 s"; a band's label in the
  spectrum adds "heard at …". Its detail says the report decides after the
  drive ("The live view and the report" in [metrics.md](metrics.md)).
- **Guided drive (optional):** a tire warm-up, then four steps posted to
  `/api/recording/guided-phase` (`dashboard.guided.*` strings).
  0. Warm-up, before recording (`#guidedWarmUp`,
     `dashboard.guided.warm_up.*`): drive about 20 km (about 15 minutes),
     mostly above 40 km/h (`GUIDED_WARM_UP_KM`, `GUIDED_WARM_UP_MINUTES`,
     `GUIDED_WARM_UP_ABOVE_KMH`). Tires flat-spotted by overnight parking
     shake at the wheel orders and fade over the first ~20 km
     ([simulator_realism.md](simulator_realism.md) "Parking flat spots");
     below about 38 km/h that comb can read as a Strong engine or driveline
     fault ([metrics.md](metrics.md)). The whole run is analyzed, so the
     warm-up is not a recorded step and has no number: the parked preview
     says to drive it before pressing Start, and once recording the start
     button reads "Tires are warm: start guided test" under a check that says
     to stop and record again if the tires were not warmed up before the run
     began. Free recordings do not ask for it.
  1. Sweep from 50 to 120 km/h (`GUIDED_SWEEP_FROM_KMH` /
     `GUIDED_SWEEP_TO_KMH` in the dashboard's `dashboard_model.ts`).
  2. Hold at the worst speed for about 20 s.
  3. Coast down in neutral by about 30 km/h.
  4. Firm stops: only where it is safe and there is no traffic behind, brake
     firmly (a brisk stop at traffic lights, not an emergency stop) from about
     80 to 20 km/h, three times (`GUIDED_BRAKE_FROM_KMH`,
     `GUIDED_BRAKE_TO_KMH`, `GUIDED_BRAKE_STOPS`). The step shows "n of 3 firm
     stops counted" live, then says the test can be finished.

  Built for a solo driver with the phone in a holder:
  - While parked, Live previews the steps with their full instructions
    (`#guidedPreview`, collapsed by default), so they can be read before
    setting off.
  - Once recording, the warm-up check and its start button sit in the
    recording card. From then on
    the step in progress is a large card in the sticky header
    (`#guidedStepCard`): "Step n of N · title", a short instruction
    (`dashboard.guided.<step>.short`), the firm-stop count, and the Next /
    Finish button. It stays on screen wherever the page is scrolled, and Next
    is far from Stop. The recording card keeps the full instruction of each step.
  - Stop during a guided step asks first (`dashboard.guided.confirm_stop`),
    so a tap meant for Next does not end the run; without a step in progress,
    Stop stops straight away.
  - With Manual as the speed source, no step can show in the run: each needs
    a changing live speed, and the firm stops need the speed to drop. The
    panel says so (`dashboard.guided.typed_in_note`) with a "Change speed
    source" button, and Start guided test is not offered. A run whose steps
    were tapped on a typed-in speed lists them in the report as "not
    checkable with a speed entered by hand" (`GUIDED_NOT_CHECKABLE_MANUAL`)
    rather than "tapped but not detected".

  The coast-down classifies the vibration as following road speed or engine
  speed (`coast_down_speed_dependence` in `diagnosis/speed_dependence.py`), and a contradicting coast-down
  downgrades the verdict (`contradicts_coast_test`).

  Brake judder is found from the firm stops of any drive: braking at 0.2 g or
  more for at least 2.5 s from 15 km/h up (see "Braking" in
  [analysis_pipeline.md](analysis_pipeline.md)). A drive without one says the
  brakes were not checked, and points to the guided firm stops. One stop from
  80 to 20 km/h at 0.2–0.35 g lasts 5–8.5 s; three give the brake
  check ample braking spectra. The step counts a stop by the analysis's own
  rule (`guided_brake_stops` in the recording status, from
  `recording/guided_brake_stops.py`), about 4 s after it ends, so a counted
  stop is one the analysis brakes in; a gentle slow-down or a short dab on the
  brakes does not count. The report lists the step as "firm stops" under the
  guided test.
- **Tell (target):**
  - The sweep and hold steps say "in top gear (or D) — engine checks assume top
    gear unless an OBD-II adapter measures RPM" (owner decision).
  - The live band labels read "E1 · Engine 1× (est., top gear)", led by the
    report's order code, and use measured RPM when OBD supplies it.
  - For EVs the coast-down step is skipped: the motor cannot be decoupled,
    and regenerative braking makes a lift-off coast no cleaner.
  - The live bands use fresh measured OBD-II RPM for the engine, and a
    missing reference blanks only its own family (`vehicle_orders_hz` in
    `apps/server/vibesensor/dsp/order_bands.py`). The engine bands are the
    active car's engine orders (an inline-6's E1 and E3, labelled "Engine 3x,
    firing"; E1 and E2 when the engine is not known).
  - **Today:** the guided steps and the band labels say it ("Engine 1x (est.,
    top gear)" / "(measured)"), and the spectrum's band status names what a
    blank family needs ("needs final drive", "needs top gear or OBD-II"). The
    report states it too (`RPM_ESTIMATED_TOP_GEAR`,
    `RULED_OUT_ESTIMATED_ENGINE_TOP_GEAR`). For an EV the guided drive is the sweep, the
    hold and the firm stops, without the top-gear sentence; its firm-stops
    step asks to set regenerative braking to its lowest level first, so the
    discs do the braking (`guidedTestModel` in
    `apps/ui/src/pages/dashboard/dashboard_model.ts`); the live spectrum
    labels the driveline band "Motor 1x" and draws no engine bands
    (`orderBands`, `bandStatus` in `spectrum_model.ts`).
- **Branches:**
  - A reload mid-run restores the guided panel ([run_lifecycle.md](run_lifecycle.md)).
  - Speed below 20 km/h or unstable before Start is only advice for the hold
    step; it does not disable Start.

### 3.7 Post-analysis and viewing results (History)

- After Stop, the run is queued for post-analysis
  ([run_lifecycle.md](run_lifecycle.md) §3). The Live page shows "Run … is
  being analyzed" and then "ready in History" (`dashboard.logging.*`).
- Run times in the History details (and the update and flash pages) read
  `YYYY-MM-DD HH:MM:SS` in the phone's local time in both languages, as the
  PDF writes its date (`formatDateTime` in `apps/ui/src/format.ts`). Counted
  texts read singular for one ("1 live sensor is active") through a key's
  `_one` variant (`translate` in `apps/ui/src/i18n.ts`).
- Each History card is titled with the short start time, the result and, for
  a fault, its level ("7 Oct 17:53 · Front-left wheel · Moderate"), with the
  car name and duration under it (`fmtShortTs`, `rowResult` in
  `history_model.ts`). The run ID appears only in the opened run's footer.
  Before the diagnosis loads the title says the run is being analyzed,
  recorded, or that the diagnosis is unavailable.
- An opened run starts with the PDF's page 1, built by the server
  (`build_owner_page` in `report/owner_page.py`, the `owner` field of
  `GET /api/history/{run_id}/insights`), so its wording, color (`tone`) and
  language are the PDF's: the likely-cause headline, the confidence level and
  its hint, the explanation, the car diagram with mg per location (only where
  the sensors were when the run found no vibration), the cheap
  check first, next step, "If that doesn't fix it" and "Check the fix"; for a
  no-fault run "What this test covered / Not covered"; for a run that could
  not check a cause, the steps that make the next run count. A run that could
  check no source at all (a hand-typed speed, no tire size, or a GPS/OBD-II
  speed missing for most of the drive) reads "No result" in the list, the
  detail and the PDF, in grey; never "hold the speed" or "no repair". A
  no-fault run never implies the car is fine for a source that was not
  testable. Brakes are checked only when the drive braked firmly from speed;
  coasting does not count.
- Under it, "More details" (collapsed) holds the findings (a T2 harmonic at
  the primary finding's location is folded into it as "Also at T2 …", not
  listed as a second cause), a "Checked / Couldn't check" block in the PDF's
  words with each matched, ruled-out, estimate-only and not-testable source,
  "Car references" (powertrain, drive layout, tire circumference, final drive,
  top gear ratio, engine layout and firing order, engine RPM source, as on PDF
  page 2) and the heatmap. The server words the checks and references
  (`checks` in the insights response, `build_history_checks` in
  `report/source_checks.py`). The heatmap places each sensor by the
  `location_code` the server adds to its `sensor_intensity_by_location` row;
  a location without a code is listed under the diagram by name. Run facts, reload, export and delete sit in a small footer; delete
  all runs is a quiet action at the end of the list and asks for
  confirmation.
- Each failing run-suitability check (speed variation, sensor coverage, frame
  integrity, …) is a warning banner at the top of the run detail, titled with
  the check and worded as its row on the PDF's data-quality page
  (`apps/server/vibesensor/report/run_quality.py`, used by both). A run
  warning that a failing check already states in full (the incomplete raw
  capture) is shown once, on the PDF too.

### 3.8 The PDF for owner and mechanic

`GET /api/history/{run_id}/report.pdf?lang=en|nl`
([report_pipeline.md](report_pipeline.md)).

- **Page 1 (owner):**
  - verdict and confidence;
  - a plain sentence;
  - what you feel: how much of what the sensor nearest the occupants
    measured the cause explains, and whether a workshop acts on that level;
  - a car diagram with a corner or zone;
  - the next step and a fallback step;
  - how to check the fix (re-run the test);
  - for a no-fault run, "What this test covered / Not covered".
- **Page 2 (mechanic):**
  - test conditions: tire and circumference, ratios, speed source, RPM
    measured or estimated, phases, guided steps, sensors;
  - the worksheet, the causes' levels where the driver sits against the
    workshop levels, and per-location mg;
  - ruled-out and not-testable sources;
  - the spectrum with T/P/E markers (E markers from measured RPM when OBD-II
    supplied it);
  - amplitude vs speed;
  - the shop request.
- **Tell:**
  - Every reference shows its provenance (`car_references` in
    `apps/server/vibesensor/report/car_references.py`, `PROVENANCE_*`): "Final
    drive 3.15 (car library, model-family estimate)", "Top gear ratio not
    provided", "Tire size 225/45R18, circumference 1.984 m (entered by you)",
    and "Engine RPM not measured; estimated from speed assuming top gear".
  - Brake judder (a wheel-rhythm vibration heard only while braking; see
    "Brake judder" in [analysis_pipeline.md](analysis_pipeline.md)) reads
    "brake judder from the brake discs on the front axle" (steering wheel)
    or "… rear axle" (seat and brake pedal). Its next step is to have those
    discs checked for runout and thickness variation, its cheap check is a few
    firm stops from about 100 km/h, and the shop request asks for disc runout
    on the hub, thickness variation, hub flange runout and the caliper slides.
    Wheels/tires are then ruled out "only while braking".
  - Ruled-out lines are hedged when they rest on estimates: a family-default
    or unverified library ratio gives `ruled_out_estimated` ("not
    conclusive"), estimated RPM gives "estimated for top gear; lower gears
    were not checked", and a manual speed gives "not testable".
  - A no-fault page 1 names what was checked, hedged where it rests on an
    estimate, and what was not. Its "Not covered" list comes from
    `source_checks` (`_source_coverage` in `report/coverage.py`): each untested or
    estimate-based source with how to close the gap ("Driveline: no
    final-drive ratio — add it to the car in Settings if you know it
    (optional)."), then the speeds and driving the run left out, and last
    "Never analysed: …" (`_never_analysed`): a misfiring engine's half
    order, a six-cylinder's firing rhythm (only while the engine is not
    known: a known engine's firing order is analysed), wheel-bearing hum and,
    without measured RPM, shaking at a standstill with the engine idling.
  - With a known engine the report speaks of its orders: "3 times per engine
    revolution (the inline-6's firing rhythm)", the conditions list "Engine:
    Inline-6, fires at E3" ("not known: E1 and E2 tested" without one), the
    spectrum marks E1 and "E3 firing", and the advice follows the order's role
    (firing: the engine and gearbox mounts plus a misfire/ignition read-out;
    built-in imbalance: the mounts).
  - Without measured RPM an engine order that sits on a wheel or propshaft
    order in top gear (a six-cylinder 8-speed's E3 on P2) names both: "Likely cause: the
    engine or its mounts (the engine bay), or the propshaft (P2)", Moderate at
    most. The description says why, the fallback step is the other cause's,
    page 2 asks the workshop to confirm with a neutral coast-down or OBD-II
    RPM first and lists the other source as "not told apart". Felt strongest
    at the rear, the propshaft is named first. The History card reads "Engine
    or driveline". A guided coast-down or OBD-II RPM
    through the gears names one.
  - Without measured RPM a propshaft order (and, on a car whose top gear is
    about 2 / final drive, a T2 wheel order) is also an engine order in some
    gear: page 1 says it can also be the engine, the level is Moderate at
    most with the neutral coast-down as the confirming check, and page 2
    lists the engine as "not told apart". A guided coast-down that stops it
    names the engine.

### 3.9 Re-test after a fix

- **Know/do:** Repeat the same drive with the same car, the same sensor
  positions and, ideally, the guided steps. Page 1 tells the user what a pass
  looks like.
- **Prefill:** The active car and sensor locations persist.
- **Tell:** No built-in before/after comparison (owner decision). If the car
  settings changed between runs, the older run shows "Vehicle profile settings
  changed after this run" (`report_i18n.json`).
- **Target addition (low priority):** let the user label a run ("before
  balance", "after balance") so the two runs are easy to find in History.

### 3.10 Updates

- *Settings → Advanced → System Update* updates from GitHub, either over temporary Wi-Fi
  credentials (the hotspot pauses) or over a USB internet uplink
  (`settings.update.hint`). One page holds the connection choice, the start
  button, the progress and the USB uplink details; the stage list stays folded
  until an update runs.
- Start is disabled only for real preconditions: no hotspot SSID on Wi-Fi, an
  unusable USB uplink, or an update already running. A degraded device (a
  degraded `/api/health` status, a write error, a startup error or a corrupt
  history DB) shows a "Background services" warning in the start checklist
  but keeps Start enabled, because updating is how a degraded device gets
  fixed.
- The updater installs into an A/B venv, smoke-tests it, and reverts
  automatically if the service is unhealthy after a restart.
- An update and an ESP flash never run at once: the server refuses either
  with 409 while the other runs (a flash also while a successful update's
  restart is pending), because an update replaces the firmware
  bundle a flash reads and its restart would cancel a flash mid-write
  (`apps/server/vibesensor/app/composition.py` wires the two checks).
- **Branch:** on the Pi 3 A+, the USB uplink and a USB GPS receiver compete for
  the single port; the BOM recommends a Bluetooth OBD-II adapter for that
  reason.

---

## 4. Car library coverage (bundled data)

Generated with `tools/car_library/car_library_stats.py` through the runtime
loader `load_vehicle_configurations()`. Re-run it before and after library data
changes and update this table.

| Metric | Value |
|---|---|
| Brands | Audi (233 rows), BMW (410 rows); market EU only |
| Exact configuration rows | 643 (ICE 576, PHEV 39, EV 28) |
| Picker models / generation codes / variants | 96 / 72 / 521 |
| Production years | 2008–2026 |
| Rows with tire options | 642 (1 has the default only) |
| Rows with driven final drive | 579 (90%); 64 without: Audi 8X 3, 8V 2, 8Y 4, B8 9, B9 3, C7 4, C8 3, D4 2, J1 4, GA 4, 8U 8, FZ 4, 8R 4, 4S 2, 8J 4, 8S 3; BMW I20 1 (each carries an `unresolved` final-drive note) |
| Rows with top gear | 567 of 615 non-EV rows (92%); the 28 EVs have none: the reduction ratio is the final drive; 48 non-EV rows without, each with an `unresolved` top-gear note |
| Rows with full gear sets | 421 (65%) |
| Tire confidence | official_exact 503 · reputable_secondary 44 · official_derived 6 · family_default 63 · unverified 27 |
| Driven final-drive confidence | official_exact 386 · official_derived 115 · reputable_secondary 22 · family_default 28 · unverified 28 · none 64 |
| Top-gear confidence | official_exact 467 · official_derived 21 · reputable_secondary 26 · family_default 29 · unverified 24 · none 76 (28 EVs, 48 unsourced) |
| Weak (family_default or unverified) | final drive 56/643 (9%), top gear 53/643 (8%), tire 90/643 (14%) |
| `order_reference_trust` | trusted 544 · approximate 64 · backlog_unverified 35 |
| `requires_manual_confirmation` | true 56, false 587 (true exactly when the driven final drive or top gear is weak) |
| Picker variants without any gearbox | 0 |
| Variants whose rows differ in tire options | 24 (the picker offers the union) |
| Model families split into several picker entries by year label | 0 (one entry per generation) |

**How confidence is surfaced today:**

- Per-field confidence shows as a chip on each gearbox option, on each value
  in the specs form and on each saved car's row (`provenanceTier` in
  `apps/ui/src/car_references.ts`).
- A weak final drive or top gear adds what it does to the result ("driveline
  results will be marked as estimated") to the wizard hint and the car row,
  with "Edit the car if you know the exact figures"
  (`estimateNoteKey` in `apps/ui/src/pages/cars/wizard_model.ts`).
- The status is stored on the car and copied into run metadata
  (`apps/server/vibesensor/recording/run_metadata_builder.py`). Analysis
  reads it: a weak final drive or top gear hedges the source checks to
  `ruled_out_estimated`, and the diagnosis `conditions` carry each
  reference's provenance. The powertrain (`fuel_type`, from the library or
  asked in the wizard) is kept on the car, the run and `conditions`, and
  decides how the engine is checked (§5.3).

**What could be prefilled but isn't** (data gaps; WP5 in
[user_journey_gaps.md](user_journey_gaps.md)):

- **Bodies:** 3 and 5 Series Touring exist (F31, G21; F11, G31, G61). Audi
  estates exist for the A4 Avant (B9 facelift), A6 Avant (C8), RS 4 Avant and
  RS 6 Avant; the older A4/A6 generations (B8, C7) have none, and estate cars
  are a large share of the EU fleet. The A5 (B9 facelift) has Coupé,
  Sportback and Cabriolet rows.
- **Generations:** none before ~2011 (no E90/E60/E84/E70, no Audi B7/8P/C6).
- **Model years:** several generations only have launch-year rows (F20
  2011–2012, G11 2016, F15 2014–2015). The picker takes a generation's years
  from its rows, so a 2015 F20 owner still sees "1 Series (F20, 2011-2012)".
  F10 and G30 now span 2011–2016 and 2017–2023, with a separate row per
  final-drive change.
- **Final drive:** missing on the rows counted in the table above. The
  `unresolved` notes say the manufacturer publishes split, conflicting or no
  values (the Q4 e-tron sheets from 2024 on and the facelifted e-tron GT
  sheets print no reduction ratio); do not invent one. Weak
  (family_default or unverified) on 56 rows. Those rows are where a single
  parts-catalogue lookup per transmission code upgrades many rows at once.

---

## 5. Capability matrix

What the software can diagnose, by what the user has. The tables are the
intended behaviour; deviations today are listed under each table with a gap id.

Legend:

- **✓** — tested: a "ruled out" or a finding is meaningful.
- **~** — tested with a caveat that must be printed.
- **✗** — couldn't test, with a reason.

### 5.1 References × speed source

| Tire | Final drive | Top gear | Speed source | Wheel/tire | Driveline | Engine |
|---|---|---|---|---|---|---|
| no | – | – | GPS | ✗ no tire size | ✗ | ✗ |
| no | – | – | OBD-II | ✗ no tire size | ✗ | ✓ measured RPM |
| yes | no | no | GPS | ✓ | ✗ no final drive | ✗ no RPM/gear |
| yes | no | no | OBD-II | ✓ | ✗ no final drive | ✓ measured RPM |
| yes | library, weak confidence | library, weak | GPS | ✓ | ~ "estimated final drive" | ~ "estimated ratios; RPM estimated, top gear only" |
| yes | yes (user or library-strong) | no | GPS | ✓ | ✓ | ✗ no gear ratio |
| yes | yes | yes | GPS | ✓ | ✓ | ~ "RPM estimated assuming top gear" |
| yes | yes | yes | OBD-II | ✓ | ✓ | ✓ measured RPM |
| any | any | any | Manual (fixed) | ~ a found cause is hedged; never ruled out | ~ same | ~ same |

**Today:**

- **Manual entry**, **library-estimate row** and **manual speed:** the car
  wizard and car list ("This car can test"), analysis, the report, History and
  the Live capability line match the table.

### 5.2 Sensor layout

| Layout | Source type | Location |
|---|---|---|
| One sensor (anywhere) | ~ source type (wheel/driveline/engine), with `single_sensor` as the weak reason, always shown (`weak_reasons_for` in `diagnosis/verdict.py`); a wheel or brake fault is Moderate at most | ✗ wheel/tire: "could not be pinned to one wheel (only the front-left wheel had a sensor)"; driveline: the zone the drive layout gives (tunnel, or a FWD car's front axle) |
| Cabin only (seat/trunk) | ✓ | wheel/tire: "could not be pinned to one wheel (felt strongest at the {zone})" |
| One wheel + cabin | ✓ (`single_wheel_sensor`, Moderate at most) | ✗ no corner or axle: the one wheel sensor feels every wheel (`fault_zone` in `diagnosis/zones.py`) |
| Four wheels (± cabin) | ✓ | ✓ corner / axle / all four; all four gets the neutral coast check, not an axle swap (`_confirm_check` in `report/owner_page.py`) |
| Engine bay / tunnel / transmission sensors | ✓ | ✓ driveline/engine zone (`fault_zone`) |

**Today:** as the table; the Sensors tab's mounting panel and the Live
capability line state the current layout's consequence.

### 5.3 Vehicle type

| Type | Wheel/tire | Driveline | "Engine" | Guided coast-down |
|---|---|---|---|---|
| ICE manual/automatic | per §5.1 | per §5.1 | per §5.1 (top gear / D) | valid |
| EV (single speed) | per §5.1 | motor-to-wheel reduction acts as the final drive | should read "motor order"; the motor stays coupled | invalid: neutral does not decouple the motor |
| PHEV/hybrid | per §5.1 | per §5.1 | ~ the engine may be off; RPM estimate is unreliable | ~ |

**Today:**

- **EV:** the engine check is `not_applicable` (reason `electric_car`), never
  "couldn't test" or "ruled out". The driveline order (wheel speed ×
  reduction ratio) is the motor's 1× and 2×, so that family is worded
  "Electric motor" in the report, History, the car wizard, the Live
  capability line and the spectrum. An EV has no top gear: library EV rows
  carry none and a saved EV car keeps none, so nothing (confirmation, the
  motor check, an RPM estimate) depends on one. The Audi e-tron GT's rear
  motor has a 2-speed gearbox; the library stores its official second-gear
  ratio (8.2:1), the gear the car normally drives in, as the one rear
  reduction ratio. In first gear (15.6:1: launch starts, or held in the
  dynamic driving mode) the rear motor turns 1.9 times faster, at an order
  the analysis does not model. The coast-down judges nothing
  (`speed_dependence` stays `null`), no engine markers are drawn, and the
  confirm step is a repeat drive instead of a neutral coast. The report's
  test conditions print "Powertrain: electric (EV)" and say plainly that the
  motor's electrical and gear-mesh orders are not analysed
  (`build_source_checks` and `_order_markers` in the `analysis/diagnosis/` package; `car_references` in `report/car_references.py`,
  `Wording.source_key` in `report/wording.py`). The motor's check names its
  reduction ratio, never a final drive ("Electric motor: not testable: no
  reduction ratio"; `_REASON_KEYS` in `report/source_checks.py`). Readiness reports the engine
  as `not_applicable` and an EV on OBD-II speed does not wait for RPM
  (`capture_readiness_evaluator.py`).
- **PHEV:** without OBD-II RPM, an engine no-match is `ruled_out_estimated`
  with reason `engine_may_be_off` ("not conclusive"), and readiness says
  `hybrid_estimated`. With OBD-II, a measured 0 rpm means the engine was off
  (it is never replaced by an estimate), and if the engine ran for less than
  35% of the measured samples the engine check is `not_testable` with reason
  `engine_not_running` (`_rpm_readings` in `diagnosis/references.py`,
  `effective_engine_rpm` in `_reference_resolution.py`). On a combustion car
  (or an unknown powertrain) a 0 rpm reading while driving is a bad reading,
  not an engine off: the RPM is estimated from speed as without OBD-II, and no
  hybrid wording is used.
- **Drive layout:** the run keeps the car's drive layout, and from it whether
  a propshaft drives the rear axle (FWD: none; RWD and AWD: one; an EV: none;
  an AWD plug-in hybrid whose final drive is on the front axle is e-AWD: none;
  `has_propshaft` in `apps/server/vibesensor/domain/drive_layout.py`). A
  driveline-order (P1/P2) fault then names the parts that turn at that order
  (`driveline_parts`), at wheel speed x final drive: front-wheel drive gets
  the gearbox output shaft, final-drive pinion and differential bearings and
  never a propshaft, centre bearing or rear differential, nor the drive
  shafts and CV joints, which turn at wheel speed (and P1/P2 read "per
  gearbox output-shaft turn"; a driveline order no axle dominates points at
  the driven axle, not the centre tunnel); rear-wheel drive keeps the
  propshaft advice and adds the rear differential to the shop request;
  all-wheel drive names both propshafts, the front one with the front
  differential pinion, the axle the sensors point to first. Without a layout
  the propshaft advice stays, the next step adds that on a front-wheel-drive
  car the gearbox output shaft, final-drive pinion and differential bearings
  are checked instead, and the test conditions say the layout
  was not provided. An EV keeps its motor wording whatever its layout; a
  dual-motor EV is AWD and only the motor whose reduction ratio is entered
  (the library's rear one) is analysed. History shows the same layout line,
  parts and wording (page 1 and the layout in "Car references" both from the
  server's view model).
