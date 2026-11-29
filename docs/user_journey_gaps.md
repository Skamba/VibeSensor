# User-journey gaps and work packages

Living tracker for the gaps between [user_journeys.md](user_journeys.md) (the
target state) and the code.

**How to maintain it:**

- Each work-package PR removes the gaps it fixes from this file, deletes the
  package from §2 when it is complete, and rewrites the matching **Today:**
  notes in [user_journeys.md](user_journeys.md).
- Evidence names files and functions, not line numbers.
- Delete this file (and its links) when the last gap is gone.

Owner decisions that bound the fixes (settled):

- Estimated engine RPM keeps assuming top gear for the whole drive. No
  gear-shift analysis; the limitation is stated clearly in the UI and report.
  (A lower-gear comparison to split an engine order from the road order it
  sits on is designed but not built, pending an owner decision:
  `docs/order_tracking.md` "Lower-gear comparison".)
- Final drive and top gear are optional; the tire size is the minimum.
- A missing reference gives "couldn't test", never a silent default.

Severity scale:

- **blocks**: the user cannot complete the journey, or would have to invent
  data.
- **misleads**: the user or mechanic is told something untrue or over-confident.
- **friction**: the journey works but is harder than it needs to be.

Ids from earlier reviews are given in brackets (F1–F4, B2).

---

## 1. Gap list (by severity)

### Blocks

None open.

### Misleads

None open.

### Friction

**J10 — Launch-year-only rows (data gap).**

Evidence:

- Generations with launch-year rows only: F20 2011–2012, F21 2012, F01
  2012. The picker shows a generation's years from its rows, so a 2015 F20
  owner sees "1 Series (F20, 2011-2012)". F10 (2011–2016), G30 (2017–2023),
  G11 (2016–2022), F15 (2014–2018), F26 (2014–2016), G06 (2020–2022) and the
  8 Series G14/G15/G16 (to 2021) are extended. No continuity source was
  found for the three that remain: the 01/2015 F20/F21 sheets list new
  engines, and the only later F01 source (BMW Canada 2015MY guide) prints a
  different third gear and no SWB diesel.

Fix: **Data:** extend the year ranges where the drivetrain did not change
(WP5).

**J11 — Coverage breadth and weak data (data gap).**

Evidence ([user_journeys.md](user_journeys.md) §4):

- Audi and BMW only.
- 3 and 5 Series Touring exist (F31, G21, F11, G31, G61). Avant only for the
  A4 (B9 facelift), A6 (C8), RS 4 and RS 6.
- No generation before about 2011.
- 12% of rows have a weak final drive and 11% a weak top gear.

Fix: see WP5.

---

## 2. Work packages (one PR each)

Dependency order:

- WP5 is the only package left.

### WP5 — Car-library data

- **Covers:** J10, J11.
- **Changes:**
  - Extend year ranges where the drivetrain did not change.
  - Add Touring and Avant bodies for the 3/5 Series and A4/A6.
  - Upgrade the weak final drives by transmission code from official
    catalogues.
  - Never invent values. Leave a field null with an `unresolved` note when it
    is unverifiable, as was done for the 8S TT rows.
- **Validation:** the car-library schema tests and
  `tools/car_library/car_library_stats.py` before and after; update the table
  in [user_journeys.md](user_journeys.md) §4.
- **Depends on:** nothing. Gearboxes with a null final drive are served.

---

## 3. Suggested order

WP5 at any time.
