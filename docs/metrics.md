# Metrics

What the numbers in VibeSensor mean, how they are computed and why their
thresholds sit where they do. Two units are shown to users: **dB** says how far a
vibration stands out of the noise, **mg** how strong it is.

## Vibration strength (dB)

```text
vibration_strength_db = 20 * log10((peak + eps) / (floor + eps))
eps = max(1e-9 g, 0.05 * floor)
```

- `peak`: RMS amplitude of the combined spectrum within 1.2 Hz on either side of
  the strongest peak.
- `floor`: the median of the spectrum away from its peaks. A spectrum so full of
  peaks that nothing is left uses its 20th percentile.
- The combined spectrum is `sqrt((x^2 + y^2 + z^2) / 3)` per frequency bin.

0 dB is a peak at noise level. A peak must reach 2.6 times the 20th percentile to
count as one.

`dsp/vibration_strength.py` is the only implementation. Classify a value with
`bucket_for_strength()`; do not compare dB with band limits elsewhere.

### One spectrum definition

The live tick and the raw replay compute a spectrum the same way: mean removed,
Hann window, no filter. A run can mix rows of both, so a filter on one side would
give those rows another floor. A 3-sample median filter on the live side once did:
it lowered a lossy sensor's floor by about 2 dB and raised its strength as much.

### Peak local floor

Each peak also keeps `local_floor_amp_g`: the median of the floor within 5 Hz of
it, or of every bin there when peaks crowd it. That is what the peak stands out
from where it sits, as in an ordered-statistic CFAR detector (Rohling, *IEEE
Trans. AES* 19(4), 1983). Only the unexplained-vibration check uses it; strength
and severity bands use the overall floor.

### Severity bands (l0-l5)

| Band | From (dB) | Called |
|------|-----------|--------|
| `l0` | below 8 | negligible |
| `l1` | 8 | light |
| `l2` | 16 | moderate |
| `l3` | 26 | elevated |
| `l4` | 36 | |
| `l5` | 46 | |

Each value is classified on its own, without hysteresis.

### Stored metric fields

Raw and per-sample accelerations are in g, stored strengths in dB. For the
database see [history_db_schema.md](history_db_schema.md).

| Field | Meaning |
|-------|---------|
| `vibration_strength_db`, `strength_bucket` | The strongest peak's strength and band |
| `dominant_freq_hz` | Its frequency |
| `strength_peak_amp_g`, `strength_floor_amp_g` | The two amplitudes behind the dB |
| `top_peaks` | Up to 8 peaks of the combined spectrum, at least 1.2 Hz apart: `hz`, `amp`, `vibration_strength_db`, `strength_bucket`, `local_floor_amp_g` (missing in old runs) |

A peak's `hz` lies between bins: the top of a parabola through the logarithms of
the peak bin and its neighbours. For a steady tone that is right to a few
hundredths of a bin.

## Diagnosis amplitude (mg)

Workshops compare vibration by its amplitude per location, so the diagnosis gives
amplitude at the diagnosed order in **mg** (0.001 g), always with the dB above
that location's floor.

**One scale: the peak of a tone.** Every mg in the diagnosis is the peak
amplitude of a steady tone, the three axes as a vector `sqrt(x^2 + y^2 + z^2)`.
That is what a vibration analyser reads and what workshop limits are given in. A
tone on one axis shows its own peak; the same peak on all three shows `sqrt(3)`
times it.

The spectrum reads such a tone lower: a Hann window spreads it over 1.5 bins
(Harris 1978), the level is an RMS over the 7 bins of the peak's band, and the
combined spectrum averages three axes. A tone of vector peak `A` reads
`A * sqrt(1.5 / (3 * 7))`, about `0.267 A`, at 800 Hz and 2048 samples. The mg
shown is the level divided by that factor, so a 30 mg tone reads a level of 8 mg
and shows as 30 mg. dB and ratios between locations do not depend on the scale.

**Per location** (`location_amplitudes`):

- With the raw samples, the amplitude is the order's own level read at its line in
  every window ("Order-tracked reads" in [order_tracking.md](order_tracking.md)).
  A sensor the order does not reach reads 0, whatever road noise it has. For
  brakes only the braking windows count.
- Without them, or when no location stands out that way, it is the median of the
  peaks matched to the order there.
- The dB stand over the location's median floor, the same floor as everywhere
  else, so different runs and the live view can be compared. The floor beside the
  order's line would not do: one front-left imbalance read 6 dB there against
  34 dB live, and 35 dB over the location's floor.
- `location_dominant`: the first location is at least 1.5 times the next. The
  report then says "stronger there", otherwise "about as strong as".
- Two locations within 1.15 times of each other are a tie. The one the diagnosis
  names is then listed first, so that the text, the table and the car diagram
  agree.

**Without a diagnosed order** each location shows the 95th percentile of its
strongest peak at any frequency. At a wheel that is mostly the wheel hop, a broad
hump around 8-15 Hz that every car has: about 2.2 g per wheel and 0.15 g at the
seat for a healthy car at 130 km/h on a simulated road, more than a front-left
imbalance's T1 (about 1.1 g) there. So the report calls that table "Strongest
peak, any frequency", and the car diagram shows no levels.

**Over speed** (`amplitude_vs_speed`): the order's median per 5 km/h and location.
**Spectrum**: the peaks that recur in at least 20 % of the windows within 5 km/h
of the reference speed, at the strongest location.

### Unexplained vibration

`unexplained_vibration` marks a no-fault run where a sensor still felt something:
its location and level, or `null`. The report then says that a vibration was found
but not tied to a cause, never "No significant vibration found".

It is set when, at some sensor, the 95th percentile over its windows of the most
prominent peak reaches 26 dB (`l3`) over that peak's **local** floor. The overall
floor would flag every healthy car, because the wheel-hop hump stands 30-37 dB
over it. Measured on simulated drives:

| Drive | dB over local floor |
|-------|---------------------|
| Healthy car, smooth road | about 10 |
| Healthy car, realistic road (ISO 8608), residual imbalance or a seat mode | 13-16 |
| 13 Hz body resonance | 29 |
| EV motor order with no ratio entered | 37 |
| Fixed body resonances | 38 |

## Diagnosed order

The diagnosis names a source and one of its orders. The order decides the advice:
balancing fixes T1, not T2. So the label is the order that is really strongest,
not the one that ranked best. A harmonic often tracks slightly better than its
louder fundamental.

The two orders are compared in the windows where both matched and at least one is
heard, at the diagnosed location when at least 4 such windows exist there,
otherwise everywhere. The lower order wins unless the higher is at least **3 dB**
(1.4 times) louder. Without 4 shared windows the best-ranked order stays. Source
and level stay those of the best-ranked order; amplitude, frequency and speeds
are those of the labelled one.

In the simulator the margin is wide: a four-cylinder's E2 is about 9 dB over E1,
an inline-3's E1.5 about 8 dB over E1, and the second order of an imbalance
8-11 dB under its first.

## What the driver feels

Nobody records a drive unless they feel something. So the top causes are ranked by
what each one shakes where people sit, and compared with the levels workshops act
on (`analysis/felt_ranking.py`, stored as `diagnosis.felt`).

**The reference sensor** is the first of: driver seat, front passenger seat, rear
seats, trunk, propshaft tunnel. Workshops measure at the driver's seat track.
Wheel, subframe, engine and gearbox sensors never serve: they are on the other
side of the bushings and mounts that keep vibration out of the body. Without a
reference sensor, or without raw samples to read levels from, the ranking by
evidence stays.

**A cause's level** is the level of its orders there, added in power because
different frequencies do not interfere. The four wheels are one cause: the
reference cannot tell them apart. An order counts only when its line has at least
the power of the floor beside it (3 dB); below that it is part of the road's
rumble. On the benchmark, injected orders read 0.6-51 times their floor (19 in 20
over 3.2) and absent ones 0.5-0.9 times.

**Its share** is its power over that of all causes heard at overlapping speeds. A
cause at 100-120 km/h and one at 40-60 km/h can each be all you feel.

**Ranking:** strongest first, then causes the reference does not measure. A Weak
cause stays behind every Strong or Moderate one. This can change which cause is
diagnosed: one the occupants feel more goes before one with better evidence. It
does not change what is found or its level.

`diagnosis.felt` follows the final diagnosis, so page 2 never weighs a cause page
1 rules out. A source that was ruled out is left out, and an engine order on the
same line as a wheel or propshaft order counts once, for the diagnosed source.

**Workshop limits**, a starting point to calibrate on real drives:

| Source | Workshop acts from | Normal up to | Basis |
|---|---|---|---|
| wheel/tire | 25 mg | - | GM bulletins 19-NA-240 and 20-NA-192 (NHTSA MC-10168200, MC-10181717): driver's seat track at 80-129 km/h after a 10 min warm-up. T1 on the Y axis consistently over 25 mg: service all wheels and tires (balance; road force under 30 lb front, 45 lb rear). Under 25 mg: look elsewhere |
| driveline, brakes | 25 mg | - | None published; the wheel limit, an assumption |
| engine | 12 mg | 2 mg | GM rough-idle diagnosis: 12 mg or more at the seat track points to the engine mounts, about 2 mg or less is normal. Measured at idle; for driving an assumption |

The limits are for one axis and `level_mg` is the vector of three, so a vibration
spread over the axes errs towards "workshop level".

**In the report.** Page 1 says how much of what the reference measured the cause
explains (nearly all from 90 %, most from 60 %, about half from 40 %, else part)
and whether a workshop acts on that level. Below the wheel limit it adds that the
workshop may find the wheels in balance, and to ask for a road-force check. A
no-fault run says nothing about it. The wheel-shop lines give what is checked
then: residual imbalance under 5 g per wheel, 3 g preferred (tire-shop practice;
balancers round to 5 g unless set to fine), and road force (GM: at most 18 lb on
passenger tires; Volvo: at most 65 N or 15 lb for a car with a complaint, against
120 N in production).

**Still to check on real drives:** whether the GM limits are peak or RMS (the
bulletins do not say; peak is assumed), how the trunk relates to the seat track,
and the driveline, brake and driving-engine limits.

## Confidence levels

Each finding has an internal score from 0 to 1. Users only see a level, defined by
what to do; no percentage is shown anywhere.

| Level | Score | Meaning for the owner |
|-------|-------|-----------------------|
| Strong | 0.70 and up | Go fix it. |
| Moderate | 0.40 and up | Do the cheap confirming check first. |
| Weak | under 0.40 | Don't buy parts; record the test again. |

An order's score adds how often it is heard, how closely it is on frequency, how
well it tracks the speed and how far it stands over the noise. The factors below
then lower it, or limit it (`analysis/orders/statistics.py`, with the values in
`analysis/orders/settings.py`).

**The inputs ramp.** Each penalty eases out over a short stretch past its limit,
so a small change in a drive moves the score a few hundredths and not a whole
level. Full penalty applies up to the limit; the easing is always beyond it. A step at
16 dB once more than doubled the score of a faint engine tone: 0.40 at 15.9 dB,
0.91 at 16.0 dB.

| What | Effect | Eases out over |
|------|--------|----------------|
| Under 8 dB (road noise near an order) | At most Weak (0.39), also after bonuses | 8-12 dB |
| Under 16 dB (light) | x0.8, so strength alone never makes it Strong | 16-19 dB |
| Heard barely often enough over the whole run | At most Weak | the next 0.15 of match rate |
| Speed nearly steady (spread under 2 km/h, range under 8 km/h) | x0.82 | 2-3 and 8-12 km/h |
| Speed constant (spread under 0.5 km/h) | x0.75, tracking does not count, and it must match in 55 % of windows instead of 25 % | 0.5-1.0 km/h |
| Wheel order equally strong at every corner | x0.70 (dominance under 1.05), else x0.80 | 1.05-1.15; gone 0.15 past the limit, 1.2 with two locations and 10 % more for each extra one |
| The same without wheel sensors, but clear in the cabin | x0.90 | 1.5-1.65 |
| Wheel order alike at every sensor in rate and level | x0.85, less 0.04 per sensor, not below x0.65 | amplitude ratio 2-3, rate range 0.15-0.30, mean rate 0.15 down to 0.05 |
| Location claimed with one or two sensors | x0.85 or x0.92 | grows with the claim |
| Few matches | x0.70 to x1.0 at 20 matches | - |
| Heard at a second and third sensor | up to x1.04 and x1.08 | share 0.5-0.6 of the clearest sensor |
| Heard in two or three driving phases | up to x1.03 and x1.06 | the next 0.10 of match rate |

- **The order's own level counts**, the mean of its heard matches. Quiet sensors
  elsewhere do not hold back a fault that is loud at its own corner.
- **"Over the whole run" is before any rescue.** An order heard too seldom overall
  can still be found through its best speed band or location, but then it is at
  most Weak. In the benchmark every such order that would have scored higher was a
  secondary one, not the diagnosis. Brake judder is judged over the braking windows
  only.

### Engine and driveline: a zone, not a corner

A wheel fault sits at a corner, so evidence spread over the corners counts
against it. An engine or driveline order is expected left and right alike. It gets
the score of a clearly located order when its own evidence is good: the product of
five ramps (`_zone_credit`).

| Evidence | None at | Full at |
|----------|---------|---------|
| A second sensor hears it (share of the clearest one's windows). One sensor is a point, not a zone | 50 % | 60 % |
| How often it is heard | 40 % of windows | 50 % |
| Frequency match (error score) | 0.5 | 0.6 |
| Peaks shared with wheel orders | 50 % | 40 % |
| Strength | 13 dB | 19 dB |

Otherwise it keeps the corner penalties. That keeps road noise near an engine order
Weak on a fault-free run. These limits were tuned on the simulator.

**It must be not an alias of a wheel order.** Tires with a flat spot from parking,
or uneven ones, shake at all wheel orders at once. On a car whose E2 turns about 4
times and propshaft about 3 times per wheel turn, that read as a Strong engine or
a Moderate driveline fault on a healthy car. So for a driveline order, and for an
engine order without measured RPM, the wheel's 3rd to 6th orders count as wheel
peaks too, when they sit at exact multiples of a T1 heard in the same spectrum. A
driveline order with half or more of its peaks there is dropped.

Measured RPM needs no such check: the engine leaves the wheel's rhythm in any other
gear.

**Open limit:** below about 38 km/h T1 is under the 5 Hz limit, so this pattern is
not recognised. A town-only drive on flat-spotted tires can still read as a
propshaft or engine fault on such a car. That is why the guided test asks for a
tire warm-up before recording ([user_journeys.md](user_journeys.md) section 3.6).

### Score thresholds

Some limits stay steps, because they are counts, a choice between two explanations,
or a statement to the owner:

- An order needs at least the minimum match rate and must follow the speed (slope
  0.5 or more), or there is no finding. A finding surfaces from 0.25.
- From 0.40 an order claims its peaks, so they are not also listed as a separate
  peak.
- An engine order that ranks below the best wheel order and can be its alias gets
  x0.6. Both explain the same peaks, so their scores nearly tie and the side of the
  tie is the evidence. On the benchmark all 18 engine orders within 5 % of the tie
  were rightly suppressed in wheel-fault runs, and 20 of 27 kept in engine-fault
  runs; the other 7 runs still diagnosed the engine.
- A wheel finding with a second corner within 2 times is split into two findings,
  the second scoring the first divided by that ratio. Under 1.15 times it is a tie
  and one finding names both.
- Weak reasons have one edge each: intermittent under 50 % presence, a narrow speed
  range under 10 km/h. The scores below them ramp, so only the text changes.

A peak that is no order has the same kind of limits: at most 0.35 when spread over
the sensors (concentration 0.35, lifting to 0.45) and at most 0.40 under 8 dB
(lifting to 12 dB).

Engine and wheel scores follow different location rules, so their scores are not
compared to decide between them; their amplitudes are
([order_tracking.md](order_tracking.md)).

## Loose-mount check

`analysis/mount_tilt.py` warns when a sensor turned on its mount during the drive.
A firmly fixed sensor turns only with the car. One that sagged on a loose tie reads
gravity at an angle of its own. The check needs raw samples and three or more
sensors.

1. The mean of each raw window is that window's 0 Hz reading: gravity plus the
   car's acceleration. Windows under 25 km/h are left out, because parking with
   the front wheels at full lock (about 35 degrees) tilts a front knuckle about 8.5.
2. Each sensor's readings are averaged per 5 s (longer on a drive over 20 min, at
   most 240 stretches).
3. For each pair of stretches, the median turn of the other sensors is how far the
   car turned. Only pairs where that is 10 degrees or less count: a change of
   under 0.18 g, or 18 % in the road's grade.
4. A sensor that turned 8 degrees or more beyond that median is flagged.

What firm sensor offsets can add up to as the body rolls and the sensor warms:

| Turn a firm sensor may show | At most | Basis |
|---------------|------------|-------|
| Body against wheel carrier | 1.2° | roll 6.6°/g or pitch 3°/g, times 0.18 g (`simulator_realism.md`) |
| A front carrier steered at 25 km/h or more | 1.5° | at 0.18 g the bend's radius is 27 m: 6° of steer plus understeer, about a steering axis 14° from vertical |
| Sensor drift over 40 °C | 1.9° | ADXL345 offset drift ±0.4 mg/°C (x, y) and ±1.2 mg/°C (z) (ADI PCN 10_0327, Rev. B): about 33 mg across gravity at a 30° mounting |
| The same drift in the others' median | 1.9° | |
| Sum | 6.5° | 8° leaves a margin over it |

A sensor whose adhesive pad lets go at one corner reads 14 degrees. On the healthy
benchmark drives (bends, firm stops, 8 % hills, city) no sensor reads over 1.

A flagged sensor gives a warning in the report and History, a "Sensor mounting" row
in the quality table, and a Moderate cap on a cause strongest at it. A no-fault
verdict then names the sensor and turns amber, since a loose sensor can hide a
fault. A run without a finding gets no row, because it may not have been checked.

Not covered: the torque roll of a sensor on the engine or gearbox (a few degrees on
soft mounts under full load).

## The live view and the report

The Live page shows the same numbers on the same scales, over the last seconds. It
says so itself: the report decides after the drive.

- **mg.** Each sensor's `peak_mg` is its strongest peak on the report's scale. The
  chart draws each bin times `sqrt(3)`, so a tone's peak there reads the same mg. A
  broad hump reads lower on the chart, because `peak_mg` takes in its whole band.
- **Strongest signal** ranks sensors by mg, as the report does. By dB a quiet cabin
  sensor, with its low floor, came first on a healthy car. The level is averaged in
  power over 5 s, and within 1.15 times the page says "About equal at n sensors".
  On simulated drives a healthy car ties in 36-37 of 38 frames, while a front-left
  imbalance at 80-120 km/h names that wheel in every frame.
- **dB** is that of the strongest peak, which on a healthy wheel can be the road's
  hump. The report's order rows are the order's own.

**Which orders are heard.** A peak inside an order's band is not the order: the
wheel-hop hump falls in a wheel band at some speeds. So the Live page uses the
report's rule on recent data (`live/order_hearing.py`):

- Once a second it reads each sensor's spectrum at every order's line and beside
  it, and keeps 10 s of reads.
- A sensor hears an order when those reads stand three standard errors out of the
  scatter beside the line, and in the current 10 km/h band the line is 6 dB over
  the floor beside it.
- It must do so twice in a row. The report judges a drive once; a verdict every
  second would blink on by chance every few drives.
- A fixed tone (a blower, a pump, a buzzing mount) is skipped, by the report's rule.
  It can be recognised only once the drive has covered 1.5 times in speed; before
  that an order crossing it can show as heard for a few seconds.

On simulated drives with a realistic road no healthy drive heard any order, and
wheel, engine and propshaft faults were heard as T1, E2 and P1 where the report
finds them. With 5 sensors this costs about 1.2 ms a second on a PC.
