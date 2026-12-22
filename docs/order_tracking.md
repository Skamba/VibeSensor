# Order Tracking

How VibeSensor turns speed into the frequencies the wheels, the driveshaft and the
engine shake at, and how the analysis decides that a drive really holds such an
order. The live spectrum's bands and the report use the same physics
(`domain/order_reference.py`, `dsp/order_bands.py`); the report's decision lives in
`analysis/orders/`. Paths on this page are under `apps/server/vibesensor/`. For the
steps around it see [analysis_pipeline.md](analysis_pipeline.md), for levels and
confidence [metrics.md](metrics.md).

## From speed to reference frequencies

`OrderReferenceSpec` holds the tires, the final drive, the gear ratio and their
uncertainties:

```text
wheel_hz      = speed_mps / tire_circumference_m
driveshaft_hz = wheel_hz * final_drive_ratio
engine_hz     = driveshaft_hz * gear_ratio
```

- A wheel sensor's order turns with the tires on its own axle (staggered tires turn
  the front and rear wheels at different rates).
- Each family needs only its own references: wheel orders the speed and tire size,
  driveshaft orders also the final drive. Engine orders come from fresh measured
  OBD-II RPM or, without it, from the final drive and the top gear. That estimate
  assumes top gear for the whole drive.
- Nothing has a default: a missing reference blanks only its own family live and makes
  that source "not testable" in the diagnosis.

### Tolerance bands

Report and live spectrum share one tolerance, `order_peak_tolerance_hz()`, so a peak
drawn inside a live band is a peak the report can count as an order match:

```text
tolerance_hz = max(0.5 Hz, predicted_hz * 8% * sqrt(path_compliance))
```

`path_compliance` is 1.5 for wheel orders (tire, hub and bushings broaden the peak:
about ±9.8 %) and 1.0 for driveshaft and engine orders.

`build_order_bands()` makes the live bands, each with the report's workshop code (T1,
P1, E2). Where the driveshaft's and the engine's first orders are closer than their
combined reference uncertainty they are drawn as one band, `driveshaft_engine_1x`
(`P1/E1`).

## Engine orders

An engine order `E<m>` is a vibration at *m* times the crankshaft speed (for a rotary,
the eccentric shaft). Which orders an engine excites follows from its layout and
cylinder or rotor count, plus a V or W engine's bank angle when known
(`EngineProfile`, `domain/engine_profile.py`). Library cars read the profile from
their engine text (`B58 3.0L I6 Turbo` is an inline-6); the owner of a custom car can
pick it. `ENGINE_ORDER_RULES` maps it to orders with roles:

| Rule (role) | Engines | Order |
|---|---|---|
| rotating | every engine | E1: the crank's own rotation (unbalanced rotating parts, crank pulley, flywheel) |
| firing | four-stroke piston (inline, V, flat, W) | E(n/2) for *n* evenly firing cylinders: twin E1, inline-3 E1.5, four E2, five E2.5, six E3, V8 E4, V10 E5, V12/W12 E6 |
| firing | rotary | E1 per rotor: each rotor fires once per eccentric-shaft turn (three faces, rotor at a third of shaft speed) |
| imbalance | inline-3 | E1: primary rocking couple |
| imbalance | inline-4 | E2: secondary free force (same order as its firing rhythm) |
| imbalance | V6, 90° bank angle | E1: primary rocking couple (cancelled where a balance shaft is fitted; VibeSensor does not record balance shafts) |
| imbalance | flat-4 | E2: secondary rocking couple |

Inline-6, flat-6, V12 and cross-plane V8 engines are inherently balanced and add no
imbalance row. Not modelled: flat-plane V8s (secondary force at E2; the profile does
not record the crank type), uneven-firing engines (half orders) and two-strokes (which
fire every turn). An engine without a profile is tested at E1 and E2, without a claim
about what E2 is. An EV has no engine orders; a PHEV has its combustion engine's.

A new engine type or order (such as the half-order misfire, E0.5) is a row in the
table, not new code.

The profile is stored with the run (`RunCarMetadata.engine_profile`), so a run is
analysed with the engine the car had when it was recorded. The report names each order's
role, and the advice follows it: firing means the mounts plus a misfire read-out,
imbalance means the mounts.

Sources: J. B. Heywood, *Internal Combustion Engine Fundamentals*, 2nd ed.
(McGraw-Hill, 2018), ch. 2 (one power stroke per cylinder per two crank turns);
C. F. Taylor, *The Internal-Combustion Engine in Theory and Practice*, vol. 2, rev. ed.
(MIT Press, 1985), ch. 8 "Engine balance" (forces and couples by layout); K. Yamamoto,
*Rotary Engine* (Toyo Kogyo, 1981), ch. 2 (one power impulse per rotor per
eccentric-shaft revolution).

### Engine order on a road-speed order (the hedge)

Without measured RPM, an engine order can sit within the tolerance of a wheel or
propshaft order. A six's E3 is 1.5 × top gear × P2: with a top gear of 0.64 that is
0.96 × P2 (and with a final drive near 3.1, E1 sits on T2). They are the same peaks,
and nothing in the spectrum tells them apart. The diagnosis then:

- keeps the found order and names the other in `alternative`: "the engine …, or the
  propshaft (P2)", with the other cause's step as the owner's fallback and a warning to
  the workshop to confirm before replacing parts;
- is never Strong;
- names the road-speed order first when the shake is strongest away from the engine;
- marks the other source's check `not_testable` / `same_rhythm_as_candidate`.

A neutral coast-down decides it: a shake that stops is the engine's, one that goes on is
the road-speed order's, and the candidate is relabelled to match. Measured RPM through
gear changes decides it too ("Engine tone through a near-1:1 gear").

#### Lower-gear comparison (design note, not built)

**Not built; it needs an owner decision,** because it is gear-shift analysis and the
settled decision is to assume top gear for the whole drive
([user_journey_gaps.md](user_journey_gaps.md)).

The idea: drive the same speeds one gear lower. A road-speed order keeps its ratio to
the speed; an engine order moves by the gear step (1.2-1.3 between an 8-speed's top two
gears), far outside the 8 % tolerance.

What it would take: a guided step "hold 70-100 km/h one gear below top" (a new
`GuidedPhaseName` with its wizard text, contracts and report wording), and the library's
`gear_ratios` copied into the car snapshot. Without the ratio, a tone that merely fades
in the lower gear would read as "engine". The neutral coast-down already decides the same
pair with no ratio and no new step.

**The direct-drive trap.** Many automatics have a gear of exactly 1.000 (6th on an
8-speed). There the crank turns at propshaft speed, so E1 is P1 and E2 is P2 for every
engine, and the step would "confirm" the road order it was meant to rule out. It must
never use a 1:1 gear.

## Testing the orders of a drive

`OrderAnalysisSession` (`analysis/orders/pipeline.py`) tests one hypothesis per order:
wheel 1x and 2x, driveshaft 1x and 2x, and each engine order of the car's profile.

1. Orders without enough reference data are skipped.
2. `match_samples_for_hypothesis()` finds the order in each window: orders placed from
   the speed without the sensor's [fixed tones](#fixed-tones), then by the
   [order line](#order-lines) and the [order-tracked reads](#order-tracked-reads). An
   engine order placed from measured RPM keeps every peak: the revs repeat the same range
   in each gear, so a real engine order can look fixed against the speed.
3. The match rate at the sensors that hear the order ([heard matches](#heard-matches))
   must reach a minimum: 0.25, rising to 0.55 as the speed's standard deviation falls
   from 1.0 to 0.5 km/h. `compute_effective_match_rate()` can rescue a low rate through
   one speed band, one location or one driving phase, but an order that exists only
   through the rescue is at most Weak.
4. The matches must follow the prediction. An order's peaks move one-for-one with its
   predicted frequency; a resonance the prediction sweeps past stays put. The robust
   (Theil-Sen) slope of matched against predicted Hz must reach 0.5. On the simulator real
   orders score 0.8-1.3 and a 13 Hz body resonance crossed by T1 scores 0.0. It is judged
   only when the speed really changed (`trend_moves()`): at a steady speed an order and a
   fixed tone look the same.
5. `score_order_finding()` gives confidence and location. The location comes from the
   10 km/h speed bin whose matches carry the most amplitude in total, so a short stretch
   at an unusual speed cannot outvote the rest of the drive.
6. A wheel finding that is there only while braking is put down to the brakes
   ([Brake judder](#brake-judder)).
7. Findings that are another source's tone are dropped: a driveline order at least half of
   whose peaks are a wheel order's (its harmonics up to the sixth included), and orders
   that ride on another ("Engine tone through a near-1:1 gear").
8. A wheel finding with two nearly equally strong corners is split into one per corner.
9. `suppress_engine_aliases()` demotes an engine order that is really a wheel's:
   - it ranks below the best wheel order and is not clearly more confident;
   - or its RPM was estimated, it lands on a wheel order's peaks, and a wheel order is at
     least 6 dB louder at the wheel's corner. Such an order is a fixed multiple of the
     wheel's, and an engine fault does not excite the wheel's own orders. Confidence
     cannot settle this one: a wheel order is penalised for spreading into the cabin and
     the engine zone is not;
   - or it has no dominant location and a located wheel order is at least 9 dB louder at
     its corner (wider than 6 dB, because levels read on a speed sweep favour the
     slower-moving lower order by a few dB).

Ranking decides the source. Which of that source's orders the diagnosis names is a
separate choice: the louder one ("Diagnosed order" in [metrics.md](metrics.md)).

## Fixed tones

A body or seat resonance, a mirror buzz or an idle tone rings at one frequency whatever
the speed. While a road-speed order sweeps past it, the matcher would take it for the
order at every sensor that feels it, and where the drive lingers at the crossing speed it
reads as an order of its own.

The rule is in `dsp/fixed_tones.py`, shared with the live view. Per sensor, over the
moving spectra:

- Speeds are grouped in bins one order tolerance wide (8 %, log scale), so lingering at
  one speed weighs no more than sweeping past it. A bin needs at least 2 spectra.
- Only peaks 6 dB over their spectrum's floor count.
- A bin holds a tone that is in at least 75 % of its spectra.
- The tone is fixed when its bins span at least 1.5× in speed and it is held in at least
  80 % of the judged bins between them. An order and its harmonic meeting one frequency at
  two speeds is therefore not a tone.

Peaks within a tone's width (0.5 Hz or 2 %) are dropped before the speed-following orders
are matched.

The order-tracked reads skip only the fixed tones that **ring as a line**
(`ringing_tones()`), judged by the same three standard errors as an order. A broad
resonance that the peak picker also holds fixed (the wheel-hop hump) does not, so an
order crossing it is still read. A ringing tone reaches past its span by its main lobe
(two bins), or as far as the Hann window's sidelobes leak it to within 10 dB of the floor
(`k` bins away a tone passes `1 / (pi k (k² − 1))` of its level; Harris 1978), up to 40
bins. Without that, a pure 12 Hz tone 30 dB over the floor read as 95 mg of wheel order at
the trunk.

## Order lines

The road rings the car's structural modes (wheel hop, a seat, the body) as broad humps of
noise at the same frequency at every speed. A hump wider than an order's tolerance puts a
clear peak somewhere in that window in nearly every spectrum, at every sensor. The
tracking slope cannot tell, because matches are limited to the window around the
prediction and so follow it. The fixed-tone filter misses it too: it needs a narrow tone.

But an order is a **line**: its peak sits at one constant factor `k` times the prediction
(a slightly-off tire size or ratio) to within the speed reading's error. Peaks borrowed
from a hump scatter across the window. `orders/order_line.py` tests each sensor's clear
matches (6 dB over the floor), braking windows apart from the rest because firm braking
smears every line:

- `k` is the median of matched over predicted, from windows whose tolerance is at least 4
  line widths (above about 8 Hz for wheel orders, 10 Hz for the others). Matches under a
  hard pull get their own `k`: drive torque makes the driven wheels slip (about 3 % at
  3 m/s²).
- A match is on the line within 1.5 % of `k ×` its prediction, or half an FFT bin where
  that is wider.
- With under half of the group's clear matches on the line, the group has no line. A group
  needs 12 judged matches; sensors with fewer clear matches are tested together, since the
  line is at the same frequency everywhere.
- Once placed, the line holds every clear match, also those in windows too narrow to
  place it.

A window whose clear match is off the line holds something louder than the order could be
seen through. It is not a chance to hear the order, so it leaves both the match and the
possible counts. Dropping only the match would count against the order; keeping it as an
unheard match would let an order heard nowhere take the hump's level as its evidence.

On the benchmark's drives with a road-excited mode at an order, a real order's groups sit
at a median 85 % on the line (10th percentile about 60 %) and the hump's at 24 % (95th
percentile about 40 %). The line width and share come from simulated drives; real drives
with a known mode near an order are needed to confirm them.

## Order-tracked reads

A window keeps only its 8 strongest peaks. On a real road the wheel hop rings every wheel
sensor 30-37 dB over the band's floor around 12 Hz and fills those places with its own
local maxima, so an order drops out of the list where it is felt and matches a hump peak
where it is not. The analysis therefore reads each order's level at its own line, in every
window, whatever else the window holds (`analysis/orders/tracking.py`,
`dsp/window_spectrum.py`). The significance rule is `dsp/line_significance.py`, shared
with the live view.

The spectra come from the raw-capture replay after a run. They stay in memory beside the
peaks (`SensorFrame.spectrum`) and are never stored. A run without raw capture has no
reads and is judged on its ranked peaks.

**One read** (`WindowSpectrum.line_read()`):

- The line is at `k ×` the prediction, `k` as in "Order lines", taken from windows whose
  line held still within a peak's width (else 1).
- The band is the Hann main lobe, two bins (0.78 Hz) either side, which holds 99.95 % of a
  steady tone's power, widened by the stretch the line swept in the window:
  `f·|dv/dt|·T / (2v)` either side, `T` = 2.56 s. Braking from 100 km/h at 5 m/s² sweeps a
  45 Hz order ±10.4 Hz within one window: read at its centre it shows a quarter of its
  level, read over its sweep all of it.
- The floor is read in the 3 bins either side of the band and followed under it by a
  parabola `a + c·x²`, so the curve of a broad hump is floor and not level. A body mode
  6 Hz wide over a flat floor would otherwise add 8 % of the floor's power.
- The read is the band's power above that floor (`excess`, g²). Where the order is absent
  it is below zero about as often as above.
- A read that reaches a ringing tone or its leak is not taken. Neither is one whose band
  runs off the spectrum, which starts at 5.08 Hz: a wheel order below about 40 km/h
  (5.9 Hz) has no read.
- Two **control reads** of the same width, twice the read's reach either side, measure how
  much the floor alone scatters.

**Whether a sensor hears the order** (`TrackedCells`). Reads are grouped in cells: sensor,
10 km/h speed bin and driving phase (braking, the guided neutral coast-down, the rest),
each divided by its cell's median floor.

- A **sensor** hears the order where the median of its reads stands three standard errors
  over 0 (`SENSOR_STANDARD_ERRORS`). The median, because a pothole's few wild windows shift
  a mean far more than an order does. Three (one-sided 0.13 %), because a drive asks this
  of about ten orders at five sensors: about one drive in fifteen then has one absent
  sensor hear an order.
- A **driving phase** hears it at two standard errors, and a **cell** where its sensor and
  phase do and its median read stands 6 dB over its floor. The phase is asked too because a
  cell of a few windows stands clear by chance now and then.
- A wheel order is also heard where its braking windows alone pass (brake judder). Other
  orders are not: there it was a gear's tone that happened to sit on a stop's speeds.
- The standard error is `1.2533 · s / sqrt(n_ind)`: a median scatters `sqrt(pi/2)` times
  more than a mean (Rousseeuw & Croux, JASA 88(424), 1993).
- `s` is `1.4826 ×` the median distance of the **control** reads from their cell's median.
  The order's own reads would not do: a line's power beats with the floor under it, so they
  scatter more the stronger it is.
- `n_ind` counts overlapping windows as independent reads: `n / (1 + 2 Σ rho(k·hop)²)`,
  about `n / 5` at 0.25 s steps, with `rho` the Hann overlap correlation (Harris, *Proc.
  IEEE* 66(1), 1978; Welch, *IEEE Trans. Audio Electroacoust.* 15(2), 1967).

**The level at each sensor** (`TrackedCells.sensor_levels()`), over the cells at the speeds
the order was heard at, without the coast-down test:

- Each cell counts at its level **while the order is there**: the reads are split into
  blocks of two windows and those standing 6 dB clear are taken. A misfire present for half
  the drive reads its level, not half of it.
- `level_g` is the root of the read-weighted mean where that stands three standard errors
  out, else 0. `read_g` keeps the root either way.
- A sensor with fewer than 2 independent reads (one that dropped out) has no level at all: a
  0 would place the order at another sensor.
- A brake finding is read over the braking cells alone.

`Finding.sensor_levels` carries these to the diagnosis, the amplitude table and "What the
driver feels" ([metrics.md](metrics.md)). The diagnosis falls back to the median of the
matched peaks when a sensor with matched peaks has no reads, or when no sensor's level
stands out.

### What the reads decide

Where the run has spectra, each window's match comes from its read (`matching._tracked()`):

- In a cell that hears the order the window **matches**, clear and heard, whether or not
  the order ranked among the 8 peaks. The amplitude is the level plus the window's floor,
  added in power (`peak_scale_g()`), because a peak's band holds its floor too and the
  strength bands are on that scale. Without it an inline-4's E2 at 20 g sat 0.7 dB low and
  was found on 7 of 20 runs instead of 20.
- In a cell that does not, it keeps its ranked peak's match only where some sensor hears
  the order in that driving phase, and else does not match. A hump peak near the wheel
  order matches a healthy car at every corner in about a quarter of the windows in town.
- A window whose line could not be read keeps its ranked peak's match on a ringing tone,
  and at the spectrum's lower edge only at a sensor that hears the order in some phase.
- A window in the guided coast-down is judged by its ranked peak alone, as the coast test
  judges it: a cell there spans the shift into neutral, where an engine order still sounds
  for a window or two.

In scoring:

- **Location** uses each sensor's tracked level instead of its peaks, which are the order
  plus the hump under it. A sensor whose matches hear the order but whose reads do not
  stand out is placed by `read_g`. A sensor that does not hear it is **quiet** and ranks
  below every one that does, however loud the floor there is.
- A wheel order is put at a wheel only where a wheel sensor places it. Otherwise it is
  located where it is heard and scored as if no wheel sensor were fitted.
- An order heard only in its braking cells is rated over the braking windows; the windows
  between stops have no judder to match.

### Results and limits

On the [accuracy benchmark](testing.md#diagnosis-accuracy-benchmark) (seeds 1-6, CI rule),
from when this design landed:

| | CI configuration | Every case on the ISO 8608 road |
|---|---|---|
| Case and car runs that pass | 222 of 224 | 177 of 224 |
| Healthy runs (of 318) given a fault / a weak guess | 1 / 0 | 3 / 3 |
| Fault runs whose text and amplitude table name different places | 3 of 964 | 12 of 809 |

Judging on ranked peaks alone passed 158 of 224 on the road and gave 22 faults and 35 weak
guesses to healthy cars. On the physical-amplitude limit drives (1200 runs at steady
speeds) the tracked design finds the fault on 834 and names a wrong source or corner on 8,
against 796 and 37 (plus 35 weak guesses). The cost on the 30-minute benchmark drive is
about 3 s of post-analysis on x86, about 6 µs a read; the spectra take about 2 KB per
window.

Limits:

- Two orders whose lines share a band (an engine order on a wheel harmonic in one gear)
  read the same power.
- An order far under the floor beside its line is not heard. A mild front-left imbalance
  (113 mg at the knuckle) under the wheel-hop hump (about 1 g at motorway speed) reads
  −0.005 of the floor, where three standard errors over a sweep's 76 reads are about half
  the floor.
- On the hump a second corner's level can read up to a third high, so two faulty corners
  whose levels differ by under 2x can read "about as strong".
- Which sensors hear an order is decided by their matches, not their reads: one whose
  matches do not reach half the clearest sensor's share is quiet whatever its read.
- At 50 km/h an inline-4's E2 can still be matched as T2.

## Engine tone through a near-1:1 gear

With measured RPM, a gear near 1:1 puts E1 and E2 on P1 and P2, so a pull through the gears
could give P1/P2 findings the drive never carried. The other way round, a propshaft fault
can put its P2 tone in E3's window in 8th only. `pipeline.py` (`_rides_on_another_order()`)
drops such a finding when both hold:

- at least half of its matches have one of the other order's peaks within 8 % of its own
  predicted frequency, and
- under half of the other order's matches are in its window: that order went on through
  gears where this one did not follow.

A real fault keeps its own peaks in every gear, so the first condition fails.

## Heard matches

The matcher takes the nearest peak in the tolerance band whatever its level, so it also
lands on road noise. Each match is classified once, and every metric reads that
classification (`MatchedWindows.heard`). A match is **heard** when both hold:

- its peak is at least 6 dB over the floor of its own window, and
- it is at a sensor that hears the order: one where the order clears that bar at least half
  as often as at the sensor where it clears it most. A vibration fades with distance, so an
  engine tone only the front sensors hear is not diluted by the rear ones.

An order heard nowhere keeps all its matches as evidence, so a faint order is judged on what
there is.

| Consumer | Reads |
|----------|-------|
| Match rate the effective rate starts from | matches / possible windows at the heard sensors |
| Strength, frequency error, tracking correlation, sample count | heard matches |
| Corroboration count | the heard sensors, each but the clearest counted in full only from a share of 0.6 |
| Zone evidence rate | effective match rate × the heard share of the matches at the heard sensors |
| Tracking slope; matched speed range; enough matches and matched time for a finding | heard matches (all, when none is heard) |
| `presence_ratio` and per-location `presence` | heard matches over the moving samples |
| Coast-down `speed_dependence` | heard matches during and outside the coast-down |
| Level of one order over another | windows both matched where at least one is heard |

6 dB was chosen on the benchmark matrix; 8 dB turned a healthy sweep with a sensor on every
mount into a Moderate wheel fault on two seeds. The floor is the window's own and not the
run's median, so it follows road and speed. The 8 dB negligible cap in
[metrics.md](metrics.md) has a different role: it caps a finding, not which matches count.

## Brake judder

`brake_attribution.only_while_braking()` gives a wheel order to the `brakes` source when,
at the sensors that hear it, it is in at least half of the braking windows of the stops that
show it and in at most 10 % of the other windows at the same speeds (within 12 dB of its
braking level, at least 8 windows on each side). A stop that does not show it is left out,
because an EV or PHEV may have slowed on regeneration without touching the discs. An
unbalanced wheel shakes between the stops too and stays a wheel finding. More under "Brake
judder" in [analysis_pipeline.md](analysis_pipeline.md).

## The live view

The live view asks the report's question of the last 10 seconds: once a second it reads each
sensor's latest spectrum at every band's line and applies the same rule and thresholds
(`live/order_hearing.py`). It places the line at the prediction itself (`k = 1`), skips no
ringing tones, and shows an order once two verdicts in a row hear it. See "The live view and
the report" in [metrics.md](metrics.md). The report still decides.

## File map

| File | Responsibility |
|------|----------------|
| `domain/order_reference.py` | speed and car references to frequencies |
| `domain/engine_profile.py` | engine profile and the table of orders it excites |
| `dsp/order_bands.py` | shared tolerance, live band payloads |
| `dsp/window_spectrum.py` | a window's spectrum, one read at a line, the line's swept width |
| `dsp/line_significance.py` | whether reads stand out of the floor |
| `dsp/fixed_tones.py` | the fixed-tone rule |
| `analysis/orders/pipeline.py` | runs the whole pass |
| `analysis/orders/physics.py` | the hypotheses and each sample's predicted frequency |
| `analysis/orders/windows.py` | what every hypothesis reads of a drive, as columns |
| `analysis/orders/fixed_tones.py` | drops fixed tones, finds the ringing ones |
| `analysis/orders/order_line.py` | places the line, takes every window's read |
| `analysis/orders/tracking.py` | which sensors, cells and phases hear an order; levels; the tracking slope |
| `analysis/orders/matching.py` | each window's match and whether it is heard |
| `analysis/orders/match_accumulator.py` | a hypothesis's matched windows and evidence |
| `analysis/orders/match_rate.py` | minimum and rescued match rate |
| `analysis/orders/scoring.py`, `statistics.py`, `settings.py` | confidence, ranking and location, and their constants |
| `analysis/orders/heuristics.py` | engine-alias suppression, diffuse excitation |
| `analysis/orders/brake_attribution.py` | wheel order or brake judder |
