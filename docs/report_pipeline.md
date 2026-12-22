# Report Pipeline

A finished recording is analysed once, and the result is stored. The PDF and the History
page only word and draw that stored result: neither recomputes or re-judges anything.

- **Analysis** ([analysis_pipeline.md](analysis_pipeline.md)) stores a
  `PersistedAnalysis`. Its `diagnosis` block (contract:
  `summary/diagnosis_contracts.py`) is the single verdict: confidence level, order, zone,
  amplitudes per location, spectrum, source checks and test conditions.
- **Rendering** (`vibesensor.report`) runs on request. It never imports the analysis
  package (import-linter contract in `apps/server/pyproject.toml`).

```text
GET /api/history/{run_id}/report.pdf?lang=nl      web/history.py
  -> HistoryReportService.build_pdf()             report/service.py
     -> HistoryReportPdfCache                     run, language, analysis time, time zone, speed unit
     -> build_report_view(analysis, metadata)     report/view_model.py: every string and number
     -> render_report_pdf(view)                   report/pdf.py: layout only
```

History opens a run with the same page 1. `GET /api/history/{run_id}/insights` carries it as
`owner`, built by the same `build_owner_page()` as the PDF, plus `checks` ("Checked /
Couldn't check") and the localized warnings (`report/history_insights.py`), so the app never
words a verdict itself. `owner.result` titles the run in the list, `owner.tone` is the
verdict box color, and `owner.diagram` is the PDF's car diagram laid out for the app's label
size.

The language is the requested `lang`, else the run's. `vibesensor-report <history.db>
<run_id> [--lang en|nl] [--output file.pdf]` renders the same report from a stored run.

## Modules

Under `apps/server/vibesensor/report/`:

| Module | Role |
|---|---|
| `view_model.py` | stored analysis and `RunMetadata` to a `ReportView`: header, data quality, and the pages below |
| `owner_page.py`, `mechanic_page.py` | text and chart series of page 1 and page 2 |
| `coverage.py` | a no-fault run's verdict sentence, what it covered and what it did not |
| `source_checks.py` | how each source check reads: ruled out, or not testable and why |
| `car_references.py`, `felt.py` | the car references with their provenance; what the driver feels |
| `run_quality.py` | wording of the suitability checks, shared by the quality page and History |
| `wording.py`, `i18n.py` | language, speed unit, numbers and names; `tr()` over `data/report_i18n.json` |
| `car_diagram.py` | the car diagram's layout in millimetres, for the PDF and the app |
| `pdf.py`, `pdf_text.py` | ReportLab pages and charts; fonts, CJK, right-to-left text, wrapping |
| `service.py`, `cache.py` | loads the run and renders on demand; LRU cache of PDFs |

## Pages

Layout, colors and fonts are in [design_language.md](design_language.md). Below, `d` is the
`diagnosis` block; other names are fields of the stored analysis or `metadata`
(`RunMetadata`).

### 1. Owner page

| Element | Source | Rules |
|---|---|---|
| Car, tires, date | `metadata` | Date in the browser's time zone, else at the offset recorded with the run; "not verified" when the Pi clock was not set (`start_time_unverified`) |
| Speeds, duration, sensors | `speed_stats`, `duration_s`, `sensor_count_used` | "no live speed recorded" without a speed range |
| Verdict | `d.verdict`, `d.source`, `d.zone` | See the verdicts below |
| Confidence | `d.confidence_level` | The level word and what to do with it (Strong: go fix it; Moderate: do the cheap check first; Weak: don't buy parts, record again). Never a percentage |
| Description | `d.order_code`, `d.frequency_hz`, `d.reference_speed_kmh`, `d.location_amplitudes`, `d.speed_span`, `d.speed_dependence` | One sentence: what repeats, at which frequency and speed, and where. Adds what a guided coast-down showed, "only while braking" for brakes, and that it can also be the engine when a source check says `same_rhythm_as_candidate` |
| Weak reasons | `d.weak_reasons` | One or two plain sentences, no percentages |
| What you feel | `d.felt` | Fault and weak verdicts only: how much of the vibration nearest the seat this cause explains, and whether a workshop would act on it ("What the driver feels" in [metrics.md](metrics.md)) |
| Next step, fallback, cheap check, check the fix | `d.order_code`, `d.source`, `d.zone`, `d.driveline_parts`, `d.speed_dependence` | Fixed texts. A coast-down already done is not suggested again. A wheel fault whose zone is not a wheel names no wheel and asks for a sensor at each |
| Car diagram | `d.location_amplitudes`, `d.zone` | Dots sized by the ratio to the strongest location |

The verdicts:

- **Fault**: the cause, the next step, a fallback, and how to check the fix.
- **Weak evidence**: the hedged best candidate, why it is weak, and how to record again.
- **No fault**: names only the sources the run could check (hedged where the check rests on an
  estimate, "engine (top gear only)") and those it could not, never "your car is fine". "Not
  covered" lists each untested source with how to close the gap, then the speeds and driving
  left out, then what no run analyses. When a sensor may be loose, it says so and the box is
  amber, because a loose sensor can hide a fault.
- **No fault, with `d.unexplained_vibration`**: a sensor felt a vibration of 26 dB or more that
  no checked order explains. The headline is "Vibration found, but no checked cause explains
  it", never "No significant vibration found". It names the place where that vibration stood
  out most, not the strongest peak at any frequency, which at a wheel is mostly wheel hop.
- **No result**: the run could check nothing. The next step asks for what was missing (live
  speed, a GPS fix or the tire size), and the shop request says it neither indicates nor
  rules out a repair.

A no-fault run without unexplained vibration draws its sensors as small equal dots with no
level. Its levels are each sensor's strongest peak at any frequency, which on a wheel sensor
is the road's wheel hop (about 2 g at 130 km/h on every healthy car): beside "No significant
vibration" that would read as a fault twice the size of a real wheel imbalance.

Wording that depends on the car:

- A car without a propshaft (`d.conditions.propshaft` false) never reads "propshaft": P1 and
  P2 are per turn of the gearbox output shaft. `front_drive` parts are the output shaft, the
  final-drive pinion and the differential bearings, never drive shafts or CV joints, which
  turn at wheel speed. Without a known layout the propshaft step adds the front-wheel-drive
  alternative.
- For an EV the driveline reads "Electric motor", the engine "not applicable", the final
  drive "Reduction ratio", and the cheap check is a repeat drive instead of a neutral coast.

### 2. Workshop page

| Element | Source | Rules |
|---|---|---|
| Test conditions | `d.conditions`, `metadata.analysis_settings`, `phase_info.phase_pcts`, `d.guided_phases`, `d.guided_phases_undetected`, `sensor_locations` | Each reference with its provenance ("entered by you", "car library, model-family estimate", "not provided"); a live speed source that never gave a speed says so |
| Findings table | `d.order_findings[]` | One row per order, the diagnosed order first, then its source's others: Hz at the reference speed, km/h range, phases, presence, strongest location, level |
| What the driver feels | `d.felt.causes[]` | Level, share, and the workshop limit with its source |
| Amplitude per location | `d.location_amplitudes[]`, `d.amplitude_basis` | mg, dB over that location's noise floor, and the ratio to the strongest. "not detected" where the order did not reach. Without a diagnosed order: "Strongest peak, any frequency (95th percentile)", with a note on a no-fault run that these are the road's levels |
| Ruled out / not testable | `d.source_checks[]` | Each with a plain reason |
| Spectrum | `d.spectrum` | Recurring peaks at the strongest location, floor, order markers |
| Amplitude vs speed | `d.amplitude_vs_speed` | Only for a sweep of at least 30 km/h |
| Shop request | `d.source`, `d.order_code`, `d.driveline_parts` | What to ask for, per fault type, with limits |

### 3. Data quality

Suitability checks (`run_suitability[]`), warnings (`warnings[]`, without those a failing
check already states) and traceability (run id, sensor, firmware, sample rate, VibeSensor
version). When everything passes this is one footer line on page 2. Page 3 also takes the
charts when they do not fit on page 2.

### Units

- Strength in dB; amplitude at the diagnosed order in mg, next to its dB over the floor.
- Frequency in Hz with one decimal.
- Every speed, the test-drive tips and chart axis included, in the user's speed unit (km/h,
  km/u in Dutch, or m/s).
- Dutch uses a decimal comma.

## Adding report content

1. Compute a new diagnostic fact once, in the analysis, and store it in the `diagnosis`
   block. Bump `PERSISTED_ANALYSIS_SCHEMA_VERSION` when the contract gains a required field:
   stored runs are then re-analysed on startup.
2. Add the text to the module of its page, with `en` and `nl` strings in
   `data/report_i18n.json`.
3. Draw it in the page's function in `report/pdf.py`.
4. Cover it in `tests/report/test_report_view_model.py` (text) and `test_report_pdf.py`
   (rendered text), and open a rendered PDF to check long values.
