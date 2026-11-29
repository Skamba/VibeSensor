---
applyTo: "infra/pi-image/**"
---
Pi image rules for `infra/pi-image`.

- `pi-gen/build.sh` stays a thin coordinator for `BUILD_MODE=app|image|all`. Host helpers belong in `pi-gen/lib/`, tracked stage/config sources in `pi-gen/templates/`, and post-build validation in `pi-gen/validate-image.sh`.
- Preserve the wheel-first, offline-first image flow: build app artifacts first, bake required packages/tools into the image, and keep hotspot bring-up independent of internet access or ad-hoc post-boot mutation.
- Root only executes root-owned code: units are rendered and root-side helpers installed by `apps/server/scripts/install_systemd_units.sh` (run in the chroot), never code from the service user's venv or a tree it can write. `lib/image_validation.sh` enforces this, and that the installer's `root-side.sha256` stamp matches the app's `ROOT_SIDE_DIGEST`; keep it in sync when root units change.
- Cold boot: `vibesensor.service` must not wait for `network-online.target`, and cloud-init runs on the first boot only (`vibesensor-cloud-init-off.service`); `assert_fast_boot_contract` in `lib/image_validation.sh` enforces both.
- The image boots headless (`templates/stage-vibesensor/01-headless-boot/`: gpu_mem=16, no KMS display driver, no camera autodetect); `assert_headless_boot_config` in `lib/image_validation.sh` enforces it.
- A hung Pi resets itself: systemd pings the SoC watchdog (`apps/server/systemd/vibesensor-watchdog.conf`, `dtparam=watchdog=on` in `config.txt`); `assert_hardware_watchdog` in `lib/image_validation.sh` enforces it.
- Do not move tracked stage/template content back into heredocs or runtime-generated files when `pi-gen/templates/` owns it.
- Validation: use the narrowest path: `BUILD_MODE=app ./infra/pi-image/pi-gen/build.sh` for packaged app artifacts, `BUILD_MODE=image ./infra/pi-image/pi-gen/build.sh` for image-stage logic, and `./infra/pi-image/pi-gen/validate-image.sh [artifact]` for existing artifacts. Use `BUILD_MODE=all` only when both layers changed.
