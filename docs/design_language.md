# Design Language

One flat, calm design with a purple accent for the web app (`apps/ui/`) and the PDF report
(`apps/server/vibesensor/report/pdf.py`), meant for a laptop, tablet or phone in the car.

## Color and theme

- The accent is purple: `#7c3aed` light, `#a78bfa` dark. It marks primary actions, active
  tabs, focus rings and highlights.
- Roles: `surface` and `surface-container` for backgrounds and cards, `on-surface` and
  `on-surface-variant` for text, `outline` and `outline-variant` for borders, `tertiary`
  (green) for success, `error` (red) for destructive actions and critical status.
- Web tokens are in `apps/ui/src/styles/tokens.css` (light) and `theme.css` (dark, following
  `prefers-color-scheme`). Report colors are constants at the top of `report/pdf.py`; the PDF
  is always light, for print.
- Use existing tokens and classes. Add a color only in the token files, never as a hex value
  in feature code, and do not give a page its own visual system.

## Components

- Buttons are flat, without gradients. `btn--primary` is the main action, green starts and red
  stops or destroys.
- Status pills carry their state in `data-variant` (`ok`, `warn`, `bad`, `muted`) and always
  say it in text too.
- Cards have a subtle border and no heavy shadow, on a full-bleed page.
- Tables have a strong header row on `surface-container-high` and thin separators.
- Chart line colors are in `apps/ui/src/pages/spectrum/spectrum_frame.ts` (purple first), the
  order-band fills in `spectrum_model.ts`.
- On touch screens up to 1024 px wide (`theme.css`), targets are at least 44 px and text and
  spacing grow.

## Content rules

- Show speeds through the helpers in `apps/ui/src/format.ts`, so they follow the km/h or m/s
  setting. Only the manual-speed input is always km/h.
- Strength numbers come from the server; the UI does not compute them.
- Never show a confidence percentage.
- Ranges use an en dash (`50–118 km/h`), and a non-breaking space keeps a unit with its number.

## PDF report

A4 portrait. What each page says is in [report_pipeline.md](report_pipeline.md#pages); how it
looks:

1. **Owner page**: a header band, then the verdict box with one confidence chip and one plain
   sentence. The box is green for no fault, amber for Moderate or for no fault with a loose
   sensor, red for Strong, and grey for weak evidence, unexplained vibration or no result.
   Below it the step boxes, with the car diagram beside them. Each level sits in a column
   beside the car and never overlaps another.
2. **Workshop page**: conditions grid, findings table (diagnosed row tinted), amplitude table,
   ruled-out list, charts and the shop-request box.
3. **Third page**: only when a check warns or the charts did not fit.

Text is DejaVu Sans, bundled in `vibesensor/data/fonts`, so names typed in Latin, Greek or
Cyrillic print as typed. Chinese, Japanese and Korean use the standard Adobe CJK fonts that
PDF viewers supply (poppler needs `poppler-data`). Hebrew and Arabic read right to left with
Arabic letters joined (`report/pdf_text.py`). Thai and the Indic scripts need a shaping engine
and their own fonts, so the report does not support them. A table heading must fit its column
unbroken; a longer typed name is broken to fit.

The renderer holds no text: every string goes through `tr(lang, KEY)` with English and Dutch in
`data/report_i18n.json`.

## Accessibility

- Keep focus rings visible (`:focus-visible`) and text contrast high on filled controls.
- Tabs and form controls must work from the keyboard.
