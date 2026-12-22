# Car Library

The bundled cars: which gear ratios and tires each one has, and how sure we are. One JSON
row is one exact vehicle configuration (variant, gearbox, model years). The rows are the only
source: the wizard's picker is derived from them at runtime.

- Data: `apps/server/vibesensor/data/vehicle_configurations/<brand>/<model_family>/<generation>.json`,
  for example `bmw/5_series/G30.json`.
- Loader: `vibesensor/settings/vehicle_configurations.py`. Picker: `settings/car_library.py`.
- Rules and sources: `tools/car_library/`.

## Changing the data

1. Edit the shard. Put a value in only with its source; leave it out rather than guess.
2. Check it: `python tools/car_library/validate_vehicle_library.py`. The app does not run these
   rules at startup; `apps/server/tests/settings/test_car_library_validation.py` fails CI on bad
   data, so it cannot silently empty the library on a device.
3. After a larger change, `python tools/car_library/car_library_stats.py` prints the coverage
   numbers for the table in [user_journeys.md](user_journeys.md) §4.

For validation while you type, point your editor at
`tools/car_library/car_library_validation/data/vehicle_configuration_shard.schema.json`, a JSON
Schema of the file format. It is an editor aid: the loader is what CI enforces, so change both
together.

## Shard format

```json
{
  "definitions": {
    "notes": {"n1": "<repeated note>"},
    "evidence_ref_sets": {"e1": ["source_pack:source-id"]},
    "tire_setups": {
      "standard_18": {
        "confidence": "official_exact",
        "front": {"width_mm": 225, "aspect_pct": 45, "rim_in": 18},
        "rear":  {"width_mm": 255, "aspect_pct": 40, "rim_in": 18},
        "default_axle_for_speed": "rear",
        "evidence_refs_ref": "e1"
      }
    }
  },
  "defaults": {"brand": "BMW", "model_code": "G20"},
  "configurations": [
    {
      "id": "...",
      "drivetrain": {"confidence": "...", "value": "RWD", "notes_ref": "n1", "evidence_refs_ref": "e1"},
      "tires": {
        "default_ref": "standard_18",
        "options": [{"name": "Sport 19", "setup_ref": "standard_18"}]
      }
    }
  ]
}
```

- `configurations` is required. `defaults` is merged into every row, the row's own keys winning.
- `definitions` holds what rows of this file share. A ref (`notes_ref`, `note_ref`,
  `evidence_refs_ref`, `default_ref`, `setup_ref`) is replaced by its entry; a `setup_ref` option
  can override single keys. Definitions stay inside the file so that one generation can be read on
  its own.
- An unknown ref, an unknown top-level key or a missing field is an error. One bad shard makes the
  whole library load empty.
- `evidence_refs` name sources in `tools/car_library/car_library_validation/data/car_sources/`,
  which does not ship with the app.

Every fact in a row carries its own `confidence`, evidence and notes:

| Confidence | Meaning |
|---|---|
| `official_exact`, `official_derived` | from the manufacturer's sheet, or calculated from it |
| `reputable_secondary_crosschecked` | from good secondary sources that agree |
| `family_default` | taken from the model family; the user is asked to confirm it |
| `unverified` | no good source; the user is asked to confirm it |
| `user_confirmed` | set on a saved car when the owner enters it |

`configuration_confidence` sums up the row. `order_reference_trust` (in the statistics) counts only the
fields the order math uses: tires, final drive and top gear. Notes are for source caveats and open research about
this car, not for the history of the data.

## Data conventions

**Model years.** A row covers every model year in which its gearbox, top gear and final drive stay
the same. When a sheet changes one of them, the new state gets its own row; a later standard tire
is a tire option instead. A change valid from January-July counts from that year, a later one from
the next, with the exact month in a note. Rows of one variant with the same gearbox name must not
overlap in years.

**Bodies.** An estate is its own model with its own generation code, such as
`5 Series Touring (G31, 2017-2023)` with `type` `Wagon`: its sheets give it its own tires and
sometimes its own final drive.

**Missing ratios.** The driven final drive and `ratios.top_gear_ratio` are optional, but a row
without one must have an `unresolved` item that names it and says why. The picker serves `null`, the
wizard saves the car without it, and the checks that need it are not testable. Without a top gear
the engine is checked only from measured RPM.

**AWD axle ratios.** One published ratio for an all-wheel-drive car is stored as `final_drive_rear`
only; never copy it to the front (the validator rejects equal values on a non-EV). Both are set
only when the sheet lists both, as for electric cars with a motor per axle. A plug-in hybrid whose
engine drives only the front axle stores the gearbox's final drive as `final_drive_front`. The
picker says which axle a final drive belongs to (`final_drive_axle`), or `null` when an AWD sheet
does not.

**Gearboxes with two final drives.** Some dual-clutch and manual gearboxes have two output shafts,
each with its own final drive (Audi prints "final drive ratio 1-2 / 2-3"). They are not front and
rear ratios. Store the one behind the top gear, and only when the sheet's ratios show which that
is; otherwise store neither and add an `unresolved` item. BMW's sheets for the X1/X2 xDrive18d
six-speed manual print one final drive (4.059) but, from 07/2019, overall ratios whose gears V-VI do
not match it: there the stored value is overall top ratio ÷ top gear (`official_derived`).

**Electric cars.** No `top_gear_ratio`, and no `unresolved` item for it: the motor-to-wheel
reduction is the final drive. A dual-motor car is AWD with the rear motor's reduction; the front
motor's order is not analysed. The Audi e-tron GT's rear motor has two gears: its rows store second
gear (8.2:1), in which it normally drives, and note that first gear (15.6:1) is missing. Audi
publishes no ratio for the facelift.

**Staggered tires.** A setup has a `rear` size next to `front` when the sheet prints a mixed set. A
wheel sensor's orders use its own axle's tire; other sensors, the propshaft and the engine use the
axle `default_axle_for_speed` names (`rear` in these rows). BMW's mixed sets differ by about
0.1-0.7 % in diameter; the benchmark's staggered coupe by 3 %.

**Engine text.** `engine_name` reads
`<family code> <litres>L <layout> [Turbo|Supercharged] [Diesel] [PHEV]`, such as
`B47 2.0L I4 Turbo Diesel`, or `Electric Single Motor` / `Electric Dual Motor`. All rows of one
generation use the same text for the same engine. The layout decides the engine orders that are
tested ("Engine orders" in [order_tracking.md](order_tracking.md)); the bank angle is not on the
sheets and stays unknown. `engine_code` repeats the family code, else `<litres>L` or `Electric`. The
validator enforces this for the brands in `ENGINE_TEXT_BRANDS` (`_rules.py`); add a brand once its
rows follow it.

## The picker

- **Model**: one entry per generation, labelled with its code and years from the rows, such as
  `X1 (F48, 2015–2022)`.
- **Variant**: one entry per variant name. When two of its rows share a gearbox name (an xDrive25d
  of 2015-2020 and again of 2021-2022 with another final drive), it is offered once per model-year
  period, named with its years.
- **Gearbox**: every row is one gearbox option, so model, variant and gearbox together name exactly
  one row.
- **Tires**: the union of the variant's rows, one option per size; the best source wins.
- **Confirmation**: a gearbox asks the user to confirm its ratios exactly when the driven final
  drive or the top gear is `family_default` or `unverified`. A missing one is "couldn't test", not a
  value to confirm.

A saved car keeps a copy of the values, so changing the library never changes it. The exception is a
car that lacks its drive layout, fuel type or engine profile because it was saved before that field
existed. On load, `with_library_fields()` fills it in from the rows it was picked from, but only when
those rows agree. A car the library does not know keeps the field unknown. What the drive layout
decides (driven axles, whether there is a propshaft) is in `vibesensor/domain/drive_layout.py`.

## Validation rules

`tools/car_library/car_library_validation/_rules.py` checks each row for plausible ratios and tire
sizes, drivetrain badges, gearbox type, engine text, axle layout and missing-value notes;
`source_evidence.py` checks that every source ref exists. Two rules look across rows:

- `duplicate_vehicle_configuration`: two rows with the same names and the same order math.
- `near_duplicate_vehicle_configuration`: one name spelled two ways, with different math.

Either one fails. To keep an intentional case, add the rule, the row's `id` and a reason to
`data/allowlist.json` there.
