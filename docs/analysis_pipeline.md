# Post-run analysis

What happens between Stop and the stored diagnosis, and the rules that decide
it. When the analysis runs, and what happens when it fails, is in
[run_lifecycle.md](run_lifecycle.md#analysis-queue). How orders are found is in
[order_tracking.md](order_tracking.md), the strength and confidence scales in
[metrics.md](metrics.md), the wording in [report_pipeline.md](report_pipeline.md).

```text
stored rows (at most 12,000)
  -> raw replay: recompute spectra, peaks and strength from the raw samples
  -> loose-mount check, driving phases, noise baseline
  -> findings: orders, other recurring peaks, missing references
  -> top causes -> diagnosis -> stored summary
```

- **There is one diagnosis.** It is stored with the run; History and the PDF both
  show it and never work out their own. Neither do they mix in the current car
  settings.
- A finished run is analysed again only when the stored format changed
  ([history_db_schema.md](history_db_schema.md#outdated-analyses)).
- The stored summary has codes and numbers, no sentences, so the report can be
  worded in any language.
- A run without a single vibration strength (shorter than one spectrum) becomes
  an error.
- A 30-minute drive with 4 sensors takes about 39 s on the Pi. What was measured,
  kept and rejected is in
  [multithreading_performance.md](multithreading_performance.md).

## Raw replay

The replay reads each row's own window from the raw file and computes its
spectrum exactly as the live tick does, so replayed and stored rows can be mixed
in one run. It keeps the spectra in memory only, for reading an order's level at
its line ("Order-tracked reads" in [order_tracking.md](order_tracking.md)).

A window that is missing, incomplete or not timed for certain
([time_alignment.md](time_alignment.md#raw-capture)) keeps its stored row, and
the run gets a warning. Loss of raw data is judged per sensor:

| | Warning | Error |
|---|---|---|
| Samples lost | 1 % | 5 % |
| Losses per minute (runs of 60 s and up) | 3 | 30 |
| Chunks lost to a full write queue | 10 | 100 |

The analysis metadata counts what was raw-backed. `raw_replay_confidence` is
`full` only when every window was and nothing was lost.

A live speed missing for 5 % of the run or more also gives a warning, with the
source and the seconds. So does a recording under 1 s.

## Columns instead of objects

A long drive has tens of thousands of windows and several peaks in each, so the
analysis never makes an object per sample. Every speed-up kept the stored
analysis byte-identical. To keep it so: meet groups in first-seen order, and keep
Python's `sum` over lists where float sums were added one at a time.

### Drive table

The run's samples and all their analysed peaks as flat columns, built once
(`analysis/drive_table.py`). A text column stores each distinct value once.

### Sample columns

One array per stored field the analysis reads (`recording/sample_columns.py`),
with NaN for a missing value. The replay writes its results into them. The drive
table shares these arrays.

### Order matches as columns

An order's matches stay columns too. Only the matches of a reported finding
become `OrderMatchObservation` objects.

## Braking

GPS and OBD-II do not report the brake pedal, so braking is read from the speed.
The car is braking when the speed

- falls at **0.2 g or more** (7.1 km/h per second). A car coasting in gear slows
  at about 0.05-0.1 g, up to 0.15 g in a low gear at high speed; a normal stop is
  0.2-0.4 g. Slower than 0.2 g cannot be told from coasting;
- does so for at least 2.5 s, about one spectrum. Interruptions of up to 1 s do
  not split a stop;
- drops at least twice in that time, so one GPS jump is not braking;
- is at least 15 km/h.

The slope is a least-squares fit over the readings within 2.5 s on either side.
A 1 Hz GPS arrives as a staircase that does not line up with the rows, so the
slope wobbles: by about 20 % with 1.5 s on either side, about 9 % with 2.5 s. The
code accepts from 0.19 g, so a stop at exactly 0.2 g is not lost to that.

The wide fit smears the ends of a stop, so a gentle one must last longer. With a
1 Hz GPS that is about 7.5 s at 0.2 g, 5.5 s at 0.25 g, 4.5 s at 0.3 g and 3 s at
0.4 g. This is why the guided test asks for stops from about 80 to 20 km/h
(5-8.5 s at 0.2-0.35 g).

### Brake judder

A disc of uneven thickness or with runout shakes the car at the wheel's own
order, but only with the brakes on. A wheel order is put down to the brakes when,
at the sensors that hear it:

- it is heard in at least half of at least 8 braking spectra, counting only the
  stops that show it: heard within 12 dB of the loudest stop's level in a quarter
  of the stop's spectra. An EV or hybrid may have made the other stops on
  regeneration alone; and
- while not braking at the same speeds, at least 8 spectra were measured and at
  most 10 % of them hear it within 12 dB of that sensor's braking level. Each
  sensor is compared with itself, because one across the axle may hear an
  imbalance faintly all the time.

Spectra that contain the start or end of a stop count for neither side. An
unbalanced wheel fails the second test. Below about 35 km/h a wheel's first order
is under the 5 Hz analysis limit, so those spectra are no chance to hear it and
do not count.

The brake finding keeps only its braking evidence. Its zone is an axle: front
discs are felt in the steering wheel, rear discs in the seat and pedal.

## Top-cause selection

Findings are grouped by source; wheel findings at different corners stay apart.
The best finding of each group stands for it. At most three are kept, and only
those within 15 points of the best score. The score is the confidence, times 1.0
when all its evidence is at a steady speed and 0.85 when none is.

Where a sensor in the cabin or trunk measured, the kept causes are then ordered
by what the driver feels ([metrics.md](metrics.md#what-the-driver-feels)).

## The diagnosis block

`summary["diagnosis"]` (`summary/diagnosis_contracts.py`) is the verdict and its
evidence. It is built from the first top cause that is a possible fault.

### Verdict and level

| Verdict | When |
|---------|------|
| `fault` | The cause is Strong or Moderate |
| `weak_evidence` | It is Weak, or the coast-down test contradicts it |
| `no_fault` | There is none, it is Weak and faint, or it is a faint wheel order that is about as strong at every corner: the imbalance every healthy car keeps after balancing |

Faint means under 16 dB, the moderate band
([metrics.md](metrics.md#severity-bands-l0-l5)).

Strong tells the owner to go and fix it, so these cap a cause at Moderate:

- it is faint, or felt about as strongly at several sensors;
- a wheel or brake cause with only one sensor, or one wheel sensor: it cannot say
  which corner or axle;
- it is strongest at a sensor that turned on its mount
  ([loose-mount check](metrics.md#loose-mount-check));
- it can also be another source at the same rhythm (below).

At most two weak reasons are shown, but always the one about too few sensors.

### Which order, at which speed

The top cause gives the source and level; the order shown is that source's
dominant one ([metrics.md](metrics.md#diagnosed-order)).

- The speed range is the 5th to 95th percentile of the speeds where the order was
  heard, so a few matches at the edge of the drive do not stretch it.
- `reference_speed_kmh` is the median speed in the 10 km/h band where the order is
  strongest: the highest mean amplitude over the floor, in a band with at least 3
  matches. A steady-speed match counts 3 times, one while speeding up or slowing
  down 0.3 times. It is a mean, not a total, so a long cruise does not win by its
  length.
- `frequency_hz` is that speed times the Hz per km/h measured in the same band.
  Over the whole drive that ratio would mix gears for an engine order.

Order rows are listed from Moderate up. The diagnosed source's other order is
always listed: T1 with T2 means something else to a mechanic than T1 alone.

### Zone

A corner is named only with sensors at two or more wheels, an axle only with
wheel sensors on both. A single wheel sensor feels a fault at any wheel, and
always strongest where it sits.

- **Wheel/tire:** the clearly dominant corner. Otherwise an axle when its two
  corners are within 1.5x of each other, `all_wheels` when three or more are.
- **Brakes:** the axle.
- **Engine:** always the engine bay.
- **Driveline:** the tunnel or gearbox when that sensor reads strongest, else the
  axle, else where the drive layout puts the shaft (without a propshaft: the final
  drive's axle).

`driveline_parts` names what to check first. This order turns at wheel speed times
final drive, so on a car without a propshaft it is the gearbox output and the
final-drive pinion, not the drive shafts or CV joints, which turn at wheel speed.
It is empty for an EV and without a drive layout.

### Source checks

Each of wheel/tire, driveline, engine and brakes gets a status, so the report
never clears something the run could not test.

| Status | Reasons |
|--------|---------|
| `candidate` | - |
| `ruled_out` | `no_matching_order`; `faint_only` (found, but only at the level of a healthy car; `no_fault` runs); `only_while_braking` (the wheels, when the brakes are the cause); `stayed_in_neutral` or `stopped_in_neutral` (coast-down test) |
| `ruled_out_estimated` | No match, but the check used an estimate: `estimated_final_drive` or `estimated_top_gear` (a weak car-library value), `top_gear_assumed` (engine speed estimated from road speed), `engine_may_be_off` (plug-in hybrid), `regen_braking` (brakes of an EV or hybrid) |
| `not_testable` | `no_tire_reference`, `no_drive_reference`, `no_engine_reference`; `manual_speed`; `speed_missing` (a live speed above 0 in under 35 % of the rows); `engine_not_running`; `no_braking` (under 2.5 s of it); `same_rhythm_as_candidate` |
| `not_applicable` | `electric_car`: the engine of an EV. Its motor turns at the driveline order, so that check covers it |

The less obvious ones:

- A typed-in speed is the same in every row, even on a desk, so finding no match
  proves nothing.
- On a plug-in hybrid a measured 0 rpm means the engine was off. If it ran in
  under 35 % of the readings it was not tested. In any other car 0 rpm while
  driving is a bad reading, and the engine speed is estimated instead.
- Regenerative braking slows an EV or hybrid at up to about 0.3 g, often without
  the discs, so a firm stop need not have tested them.

### Guided steps and the coast-down

The driver taps the steps, but only the speed shows whether one was done:

| Step | Done when |
|------|-----------|
| `sweep` | The speed covered at least 20 km/h |
| `hold` | It stayed within 6 km/h for 3 s, above 20 km/h |
| `coast_down` | It fell at least 10 km/h without braking |
| `brake` | The car braked |

Tapped steps that were not seen are listed in `guided_phases_undetected`. With a
typed-in speed none counts.

In neutral the engine drops to idle while the wheels keep turning. So
`speed_dependence` compares how often the order is heard during the coast-down
and in the rest of the run, at its main sensor: at 60 % or more it follows
`vehicle_speed`, at 30 % or less `engine_speed`, in between it is unknown. The
first 3 s are skipped, while the revs drop. A tone that stays at one frequency
while the speed falls does not count.

The result rules out the other side, even without a reference for it. When it
contradicts the diagnosis, the verdict becomes `weak_evidence`
(`coast_test_contradicts`). It is not worked out for an EV (no neutral that
decouples the motor), for brakes or with a typed-in speed.

### Engine alias

Without measured RPM the engine is assumed to be in top gear, but the car may
have been in any gear. In gear `g` the engine's `m`-th order turns `m x g x final
drive` times per wheel turn. So in some gear at or below top it can lie on a
wheel or propshaft order (within the 8 % tolerance): on P1 and P2 in every 1:1
gear, and on T2 in a car whose top gear is about 2 / final drive.

Such a wheel or driveline order is Moderate at most, and the engine check says
`same_rhythm_as_candidate`. The coast-down decides: when the order keeps going,
the cap is lifted. When it stops, the cause becomes the engine order it is in
that gear, which is a proper engine fault and no contradiction.

When the two already coincide in top gear, the diagnosis names both; see "Engine
order on a road-speed order (the hedge)" in
[order_tracking.md](order_tracking.md).

## Adding a step

Call it from `analyze_run()` in `analysis/run_analysis.py`. What the report needs
goes through the stored summary, usually the diagnosis block; the report never
works out analysis facts itself. A changed summary needs a new
[schema version](history_db_schema.md#outdated-analyses).
