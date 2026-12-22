# Contributing

## Setup

| Work | Use |
|---|---|
| UI, or a quick product check | Docker plus the simulator ([README.md](README.md#quick-start)) |
| Backend logic, tests, types | Native Python plus the simulator ([README.md](README.md#native-python--vite-recommended-for-backend-or-ui-iteration)) |
| Firmware | [firmware/esp/README.md](firmware/esp/README.md) and PlatformIO |
| Pi image or deployment | [apps/server/README.md](apps/server/README.md) and [infra/pi-image/pi-gen/README.md](infra/pi-image/pi-gen/README.md) |

`make doctor` checks the tools, `make setup` creates `.venv`, installs the UI
dependencies and enables the git hooks, and bare `make` lists every target.

- `make clean` removes build output, test caches and static UI; dependencies and
  local data stay.
- `make pristine` also removes every other ignored file (`.venv`, `node_modules`,
  image output, artifacts) but keeps the local secret files `.secrets.act` and
  `apps/server/wifi-secrets.env`. Run `make setup` afterwards.

## Workflow

1. Work on a branch, not on `main`.
2. Format Python with `make format`, the only supported formatter.
3. Run the checks that match your change while you work, and `make ci` before
   pushing. [docs/testing.md](docs/testing.md) says which check covers what and
   how to reproduce each CI job. When a CI job fails, run that suite locally
   instead of everything.
4. Changed an HTTP or WebSocket payload? Run `make sync-contracts`; see
   [apps/ui/README.md](apps/ui/README.md#contract-sync).
5. Update the documents your change makes wrong, in the same pull request. Keep a
   fact in one place and link to it.
6. Open the pull request, follow it with `gh pr checks <PR_NUMBER> --watch`, and
   merge only when the required checks are green.

## Hooks

`make setup` enables the hooks in `.githooks`; by hand:

```bash
git config core.hooksPath .githooks
```

The pre-commit and pre-push hooks run
[gitleaks](https://github.com/gitleaks/gitleaks) over staged changes and pushed
commits. Without gitleaks they print a warning and skip the scan; CI runs it on
every pull request. If it finds something, remove the secret or replace it with a
documented placeholder.

## Configuration

The server merges one YAML file, given with `--config` or `VIBESENSOR_CONFIG_PATH`,
over built-in defaults. Pass one of the presets instead of copying it:

| File | Purpose |
|---|---|
| `apps/server/config.dev.yaml` | Native dev: port 8000, GPS off |
| `apps/server/config.docker.yaml` | Docker: port 8000, GPS off |
| `apps/server/config.pi.yaml` | Pi, copied to `/etc/vibesensor/config.yaml` by the installer and the image build |

[docs/configuration_reference.md](docs/configuration_reference.md) lists every key.

## Setup troubleshooting

- **`make doctor` fails on Python or Node**: install the versions in
  [.python-version](.python-version) and [.nvmrc](.nvmrc). A `WARN` on Docker or
  PlatformIO only means those optional workflows are unavailable.
- **A `vibesensor-*` command is missing, or the install behaves strangely**:
  activate `.venv` (`. .venv/bin/activate`). If that does not help, delete `.venv`
  and run `make setup`; do not mix global and virtualenv installs.
- **npm fails after a Node version switch**: check `node --version`, delete
  `apps/ui/node_modules`, and run `npm --prefix apps/ui ci`, not `npm install`.
- **`docker compose` fails before the app starts**: check `docker info` and your
  Docker permissions first.
- **The Vite UI loads but `/api` or `/ws` fails**: the backend must be running on
  port 8000. Open the UI on http://127.0.0.1:5173; port 8000 is the API server.
