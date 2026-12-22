# User-journey gaps

The gaps still open between [user_journeys.md](user_journeys.md), the target
state, and the code. A change that closes one removes it here and rewrites the
matching **Today:** note there. Name files and functions as evidence, not line
numbers. Delete this file and its links when the last gap is gone.

Owner decisions that bound the fixes:

- Estimated engine RPM assumes top gear for the whole drive. There is no gear-shift
  analysis; the UI and the report state the limitation. (A comparison with the lower
  gears is designed but waits for a decision:
  [order_tracking.md](order_tracking.md#lower-gear-comparison-design-note-not-built).)
- Final drive and top gear are optional; the tire size is the minimum.
- A missing reference gives "couldn't test", never a silent default.

Both open gaps are **friction**: the journey works but is harder than it needs to
be. Nothing blocks a journey or misleads the user. Both belong to one work
package, **WP5, car-library data**.

## J10: launch-year-only rows

F20 (2011-2012), F21 (2012) and F01 (2012) have rows for their launch years only.
The picker takes a generation's years from its rows, so the owner of a 2015 F20
sees "1 Series (F20, 2011-2012)". No source was found that shows the drivetrain
stayed the same: the 01/2015 F20/F21 sheets list new engines, and the only later
F01 source (the BMW Canada 2015MY guide) prints a different third gear and no
short-wheelbase diesel.

To close: extend the years where a source shows an unchanged drivetrain.

## J11: coverage breadth and weak data

- Audi and BMW only, and apart from the A4/A5 B8 (2008) no generation from before
  2011.
- Avants exist only for the A4 (B9 facelift), A6 (C8), RS 4 and RS 6.
- 9 % of rows have a weak final drive, 8 % a weak top gear and 14 % a weak tire
  size (`family_default` or `unverified`).

To close: add the missing A4 and A6 Avant generations, and upgrade weak final
drives by transmission code from official catalogues. Never invent a value: leave
it null with an `unresolved` note, as the 8S TT rows do. Gearboxes with a null
final drive are still offered.

Validate with the car-library tests, and run
`tools/car_library/car_library_stats.py` before and after to update the table in
[user_journeys.md](user_journeys.md) §4.
