# Runtime support matrix

The Python and Node versions VibeSensor supports, and the files that pin them.
Other documents link here instead of naming versions.

| Where | Python | Node | Pinned or checked in |
|---|---|---|---|
| Native development, local tools, simulator | exactly [`.python-version`](../.python-version) (`3.13.5`) | major version of [`.nvmrc`](../.nvmrc) (`26`) | `make doctor` (`tools/dev/check_prerequisites.py`) |
| GitHub Actions, release builds | `.python-version` | `.nvmrc` | [`setup-python`](../.github/actions/setup-python/action.yml) and [`setup-backend`](../.github/actions/setup-backend/action.yml); workflows use these instead of calling `actions/setup-python` |
| Docker | image tag matches `.python-version` | image tags match `.nvmrc` | [`apps/server/Dockerfile`](../apps/server/Dockerfile), [`docker-compose.dev.yml`](../docker-compose.dev.yml); Dependabot does not track these tags |
| Server wheel | `>=3.13` | not needed | `requires-python` in [`apps/server/pyproject.toml`](../apps/server/pyproject.toml) |
| Raspberry Pi, installed by hand or from the image | the system `python3` of Raspberry Pi OS Lite (Trixie), `3.13.5`; must meet the wheel's floor | not needed | [`install_pi.sh`](../apps/server/scripts/install_pi.sh) checks it before creating the venv; image validation checks the image |

Python jobs run on `ubuntu-24.04`, not `ubuntu-latest`: `actions/setup-python`
publishes no Ubuntu 26.04 build of Python `3.13.5`. Move the runner label only
together with a pin that has builds for the new image.

## Changing a version

- **Python pin**: `.python-version`, the Dockerfile tag, and mypy's
  `python_version` in `apps/server/pyproject.toml` (when the minor changes).
- **Node pin**: `.nvmrc`, the Dockerfile and `docker-compose.dev.yml` tags.
- **Wheel floor**: `requires-python` and Ruff's `target-version` in
  `apps/server/pyproject.toml`. Ruff stays on the floor so that formatting never
  emits newer syntax. The floor cannot go above the Pi's system Python.
- **Raspberry Pi OS release**: the image build and
  [its README](../infra/pi-image/pi-gen/README.md).

Update this table in the same change.
