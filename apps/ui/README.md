# Web UI

Single-page TypeScript application that provides real-time vibration monitoring,
sensor management, run history, and car configuration. Communicates with the Pi
server over HTTP (REST) and WebSocket (live data).

## Tech Stack

- **TypeScript** — application logic
- **Preact + @preact/signals** — UI rendering plus shared reactive state
- **`src/poll.ts`** — interval + visibility polling for page stores
- **Vite** — build tool and dev server
- **Canvas chart renderer** — custom live spectrum visualization
- **Vitest + happy-dom** — canonical fast unit/integration test runner
- **Playwright** — browser smoke testing
- **CSS custom properties** — Material Design 3 inspired theming

## Setup

Use the supported Node line from
[docs/runtime_support_matrix.md](../../docs/runtime_support_matrix.md) before
running the UI commands below. Native frontend work follows [`.nvmrc`](../../.nvmrc).

```bash
cd apps/ui
npm ci
npm run lint         # Biome lint over the hand-written UI/config/test files
npm run lint:unused  # knip dead-file/dependency/export checks
npm run format:check # Biome formatter drift check
npm run dev          # Dev server on http://localhost:5173
npm run dev:open     # Same dev server, but opens the browser on local desktops
npm run dev:docker   # Docker-oriented wrapper: guarded npm ci + Vite
npm run build        # Production build to dist/
npm run typecheck    # Type check without emitting
```

From the repo root, `make setup` uses the shared UI bootstrap helper and records
the current `package-lock.json` marker after `npm ci`. For UI-only dependency
refreshes, use `npm ci` from this directory against the checked-in lockfile.
Only use `npm install` when you are intentionally adding or updating UI
dependencies so the resulting `package-lock.json` change is deliberate.

The source-mounted Docker dev stack calls `npm run dev:docker` inside the UI
container. It re-runs `npm ci` only when `node_modules` is missing or the
checked-in `package-lock.json` changes.

The Vite dev server proxies `/api`, `/ws`, and `/static` to
`http://127.0.0.1:8000` by default so you can use HMR without manually swapping
backend URLs. Override that backend target with `VITE_BACKEND_ORIGIN` when your
server is listening elsewhere.

The built output in `dist/` is copied to `apps/server/vibesensor/static/` for serving by FastAPI.
Use `python tools/build_ui_static.py` from the repo root to build and sync
in one step.

## Contract sync

The UI's backend contracts are generated TypeScript, committed to the repo:

- `src/generated/http_api_contracts.ts` (from the FastAPI OpenAPI schema: its
  `components["schemas"]` types and a `routes` interface keyed
  `"METHOD /path/{param}"` with each route's query parameter names)
- `src/contracts/ws_payload_types.ts` (from the `LiveWsPayload` JSON Schema)
- `src/constants.ts` (from backend-owned shared constants)
- `tests/generated/history_fixtures.ts` (the History car diagrams and workshop checks the UI tests mock, built by `vibesensor.report`)
- `src/generated/health_codes.ts` (every degradation reason, subsystem and processing state `/api/health` can send, from `vibesensor.health.verdict` via `tools/config/generate_health_codes.py`; `tests/update_model.spec.ts` fails for a code without English and Dutch catalog text)

`make sync-contracts` (repo root) is the only regeneration entrypoint. It
exports the OpenAPI/JSON Schema documents, renders their schemas as
`components["schemas"][Name]` types in Python (`tools/config/sync_contracts.py`),
and rewrites the files above plus `docs/protocol.md`. It needs only the backend
venv (`make setup`). Run it after changing backend API payloads, WS payloads,
shared constants, or the health verdict's codes, and commit the result. CI's `integration` job
reruns it and fails on `git diff --exit-code`.

UI typecheck, tests, and builds use the committed files and need only Node.

## Code Quality

- `npm run lint` checks the hand-written TypeScript/TSX, config, and support
  scripts with Biome (recommended rules, including the a11y set for TSX). A
  focused test (`test.only`, `describe.only`) is an error
  (`noFocusedTests`), and the smoke config sets `forbidOnly` when `CI` is set.
- `npm run lint:unused` runs knip's dead-file, dependency, and cleaned-up unused
  export checks. Exported-type checks still stay out until their remaining
  signal is worth the extra noise.
- `npm run format:check` checks Biome formatter drift without rewriting files.
- `npm run format` rewrites the supported files when you want to apply the repo
  UI formatting locally.

Generated contract artifacts stay out of the lint/format path on purpose so the
source-of-truth export commands remain the only writers for those files.

## Architecture

`src/main.tsx` renders one Preact tree, `App` from `src/app.tsx`, into `#app`
and calls `startApp()`, which loads shared settings and connects the live feed.
The build is one JS bundle plus the lazily loaded Dutch catalog.

- **Shell** — `src/app.tsx` is the header, navigation, status pills, error
  banner, confirmation dialog, the
  Live/History/Settings views, and the settings tab strip. `src/app_store.ts`
  owns the shell state as module-level signals: active view and settings tab,
  `navigate()` (with per-view loaders registered through `onViewEnter()`),
  `showError()`, `requestConfirmation()`, and the persisted preferences.
- **Pages** — `src/pages/<page>/`: a `<Page>.tsx` component that reads its
  store's signals and calls its commands, a `<page>_store.ts` that owns signals,
  polling, and `api/*` calls, and pure helper modules with unit tests. Pages:
  `dashboard` (setup checklist, overview, recording and the action bar),
  `spectrum`, `history`, `cars` (list + add-car wizard), `analysis`,
  `speed_source`, `sensors`, `update` (Internet + Update tabs), `esp_flash`,
  `preferences` (the General tab: unit and language). `tests/page_boundaries.spec.ts` keeps pages from
  importing each other; the shell composes them (for example it passes
  `<Spectrum/>` into the dashboard and opens the wizard for its add-car prompt).
- **Jobs on the Pi** — the update and ESP flash pages differ in their steps and
  form only. `src/components/maintenance.tsx` holds what they show alike (badge,
  stage list, start and recovery checklist, log texts), and
  `src/maintenance_job.ts` starts and cancels a job once per double tap. Their
  texts are `settings.update.*` and `settings.esp_flash.*` under the same names.
- **Shared stores** outside `src/pages/`: `app_store.ts` (shell),
  `settings_store.ts` (cars, analysis tuning, speed source and its live status),
  and `live_store.ts` (sensors, selection, speed, spectra, location codes, link
  state, and `runsChanged`, which the dashboard bumps when a run starts, stops,
  or finishes so History reloads). Pure helpers sit beside them
  (`car_references.ts`, `capabilities.ts`, `speed_source.ts`,
  `sensor_locations.ts`).
- **Modals** — the confirmation and the add-car wizard are native `<dialog>`s
  shown through `useModalDialog()` (`src/modal_dialog.ts`): `showModal()`
  makes the page behind inert, Escape arrives as the dialog's `cancel` event,
  and focus returns to the element that opened it, or to a fallback when that
  element is gone or hidden (the wizard opened from Live returns to Add Car).
- **Text** — `src/i18n.ts` owns the single `t()` and the `lang` signal; the
  English catalog ships in the bundle and the Dutch one loads on demand.
  Components and models call `t()`, `fmt()` and `formatSpeed()` directly, so a
  language or unit switch re-renders what they show. A spec that only cares
  which text is picked mocks i18n with `tests/echo_i18n.ts`.

### Server state and polling

Each page store owns its server state as signals and calls the `api/*`
wrappers directly. Polling goes through `src/poll.ts`: `poll({ active,
intervalMs, load, onData, onError })` loads when `active` turns true and the
page is visible, re-polls after each result, and only delivers the latest
request's result, so a slow older response never overwrites newer data. Call
`refresh()` after a mutation instead of patching a cache. A failed request
throws `ApiError` (`src/api/http.ts`): `message` is the server's detail and
`status` the HTTP status, so callers branch on the status, not on the text. A
request that never reaches the server throws `NetworkError`, and
`errorMessage` (`src/app_store.ts`) shows it as catalog text, never the
browser's own English.

Every `api/*` wrapper calls the server through `apiJson({ route, params,
query, json, timeoutMs })` (or `apiUrl` for a link the browser opens), where
`route` is a key of the generated `routes` interface such as
`"POST /api/sensors/{sensor_id}/identify"`. The method comes from the key,
`params` must name every `{param}` in it, and `query` takes only the route's
query parameter names. So a route the server renames, drops or moves to another
method fails `tsc` once `make sync-contracts` regenerates the contracts; never
build an `/api` URL by hand.

### Live transport

- `src/ws.ts` owns the raw WebSocket lifecycle, reconnect/stale timers, and the
  latest raw payload signal.
- `src/live_transport.ts` (`startLive()`) mirrors the link state into
  `live_store`, validates and applies payloads at most once per animation frame
  and every 100 ms, keeps an unchanged spectrum frame by reference so the chart
  does not redraw, keeps the spectra of a push a
  lighter one (without `spectra`) supersedes before the apply, and sends the selected sensor
  once per connection and on every change.
- `?demo` skips the server: `startLive()` installs a demo car and applies the
  canned payload from `src/demo.ts`; recording-status polling stays off.

### Spectrum

Frames are prepared synchronously on the main thread (a handful of sensors at
a few frames per second is cheap).

- `pages/spectrum/spectrum_frame.ts` turns the live spectra into dB traces on
  one frequency axis and tweens between two frames; `scale.ts` holds the dB/mg
  conversion, the axis ranges and the ticks.
- `pages/spectrum/spectrum_chart.ts` draws the canvas: axes, traces, order
  bands, the focus marker and the cursor.
- `pages/spectrum/spectrum_store.ts` re-renders on every new spectra object and
  owns trace focus, reference bands, the inspector line, and the overlay; the
  text for those lives in the pure `spectrum_model.ts`.

### Conventions

- Use module-level `signal()`s in a store for state that outlives a render,
  `computed()` for anything derived, and component hooks only for transient
  local state. Keep `effect()` for imperative integrations: timers, polling,
  the canvas chart, the WebSocket.
- Put text and state derivations in pure modules and unit-test them; rendered
  behaviour belongs in the Playwright journeys.
- No pass-through wrappers, per-feature `*Ports`/`*Deps` interfaces, or
  facades for a single implementation. Test HTTP by faking the `api/*` module
  (or `tests/fetch_stub.ts` when the real request matters).
- Generated HTTP/WS contracts stay behind `api/*.ts` + `api/types.ts`,
  `live_payload.ts`; other code imports those, not `src/generated/` or
  `src/contracts/` directly.
- Shared visual state uses stable data/ARIA selectors such as `data-variant`,
  `data-choice-state`, `data-selected`, and `data-step-state` instead of
  variant class interpolation. `styles/app.css` only aggregates the per-surface
  stylesheets.

## Features

- **Live view** — overview, recording controls, and the multi-sensor spectrum
- **History view** — recorded runs with the diagnosis, PDF download, and ZIP export
- **Settings view** — car profiles (wizard with car library), analysis parameters, speed source, sensors, Internet, updates, ESP flashing
- **Auto theme** — follows system light/dark preference
- **Demo mode** — `?demo` shows canned live data without a server

## HTTP boundary tests

Tests of the `api/*` wrappers that need the real `fetch` path (status codes,
timeouts, request bodies) use `tests/fetch_stub.ts`: `stubFetch().use(route("GET
/api/health", () => json({...})))`. Unrouted requests fail loudly, and an
aborted signal rejects the call like a real `fetch`. Tests above the network
seam fake the `api/*` module instead, and Playwright journeys mock HTTP with
`page.route` and WebSocket traffic with the fake socket in `tests/smoke.helpers.ts`.

## Checking server payloads

The server builds its answers from the models the generated contracts come
from, and the Pi serves the UI and API of one release together. So most
responses are only typed (`src/api/types.ts`), not checked again. Two places
check, once, where the payload arrives, and only the fields the UI reads:

- `src/live_payload.ts` parses each live push with Valibot. Spectrum values get
  a plain finite-number loop instead of a schema per element, and a spectrum
  that does not line up with its frequency axis is dropped.
- `src/api/update.ts` checks the update, health and internet status: an update
  replaces the server under an open page, so these can come from another
  release. A bad answer reaches the page as an error.

Top-level `LiveWsPayload` fields:

- `schema_version` — current live-payload contract version.
- `server_time` — server UTC timestamp for the tick.
- `speed_mps` — resolved vehicle speed, or `null` when unavailable.
- `sensors` — current lightweight sensor snapshots (connectivity, identity, latest metrics metadata).
- `selected_sensor_id` — the sensor whose heavier per-sensor detail the UI is currently focused on, or `null`.
- `rotational_speeds` — derived wheel/driveshaft/engine speed estimates and current order-band context, or `null`.
- `spectra` — heavier FFT payload data; omitted on light ticks and present on heavy ticks.

Server-side WebSocket error frames are separate from `LiveWsPayload`. The
current error payload is `{"error": "payload_build_failed"}`, which indicates
the backend could not assemble the live update tick and sent an explicit error
frame instead of the normal payload.

## Test layers

The UI has complementary test layers; pick the one that matches the seam
under test.

| Layer | Runner | What it covers | Command |
|-------|--------|----------------|---------|
| **Unit** | Vitest (`happy-dom`) | Payload decoders, API wrappers, poll/ws helpers, the spectrum renderer, and each page's pure model — anything that does not require a real browser | `npm run test:unit` |
| **Smoke** | Playwright (Chromium) | User journeys per page against a real Vite dev server with mocked HTTP/WebSocket; file pattern `tests/smoke.*.spec.ts` | `npm run test:smoke` |

Vitest is the canonical fast test layer for pure logic; reach for it whenever
the test does not need a real browser. Playwright journeys cover what a user
does on each page.

```bash
npm run test:unit            # run the Vitest unit suite once
npm run test:unit:watch      # watch mode during local iteration
make ui-test                 # same unit suite from the repo root
```

Vitest auto-discovers `tests/**/*.spec.ts` and excludes the Playwright-owned
`smoke.*.spec.ts` files via [`vitest.config.ts`](./vitest.config.ts). New
logic-level tests should land as `tests/<feature>_*.spec.ts`. Page journeys
live in `tests/smoke.<page>.spec.ts`; `tests/smoke.critical.spec.ts` keeps the
cross-page boot/record/history flows (`npx playwright install chromium` once,
then `npm run test:smoke`). The journeys start a Vite dev server on port 4173,
or reuse one already there; set `PLAYWRIGHT_SMOKE_PORT` to run several
worktrees side by side. Journeys import `test` and `expect` from
`tests/smoke.helpers.ts`: its common routes answer every `/api` call a page
makes on boot with contract-shaped defaults, and an `/api` call that no route
answers fails the journey that made it, so nothing reaches a backend behind
the dev server's proxy. A journey handler answers what it owns and calls
`route.fallback()` for the rest.

## Unit tests

- Unit-test pure logic (validators, contracts, formatting, spectrum math,
  status text, car confidence, view-model builders) without a DOM where
  possible. Rendered behaviour belongs in the Playwright journeys.
- Wait on effects and requests with `vi.waitFor()` or fake timers, never with a
  real delay.

## Design Language

The UI follows the design system documented in
[docs/design_language.md](../../docs/design_language.md) — purple accent, minimal
flat aesthetic, token-driven styling.
