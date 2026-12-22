rewrite_pi_gen_mirror_sources() {
  while IFS= read -r -d '' mirror_file; do
    sed -i \
      -E "s#http://raspbian\\.raspberrypi\\.com/raspbian/#${RASPBIAN_MIRROR}#g" \
      "${mirror_file}"
  done < <(grep -rlZ "http://raspbian\\.raspberrypi\\.com/raspbian/" "${PI_GEN_DIR}" || true)
}

patch_export_image_boot_size() {
  local export_prerun="${PI_GEN_DIR}/export-image/prerun.sh"

  if ! grep -Fxq 'BOOT_SIZE="$((512 * 1024 * 1024))"' "${export_prerun}"; then
    echo "Unexpected export-image/prerun.sh boot-size layout in ${export_prerun}"
    exit 1
  fi

  # Current Raspberry Pi kernel packages overflow the stock 512 MiB boot
  # partition during export-image upgrades, so keep the generated image bootfs
  # at 1 GiB until upstream sizing catches up.
  sed -i \
    's/^BOOT_SIZE="\$((512 \* 1024 \* 1024))"$/BOOT_SIZE="$((1024 * 1024 * 1024))"/' \
    "${export_prerun}"
}

patch_build_docker_base_image() {
  local build_docker="${PI_GEN_DIR}/build-docker.sh"

  # Upstream picks the i386 image on both 64-bit hosts and the native image for
  # the rest. An ARM host cannot resolve the i386 one, so leave it to the rest.
  if ! grep -Fxq '  x86_64|aarch64)' "${build_docker}" || \
    ! grep -Fxq '    BASE_IMAGE=docker.io/debian:trixie' "${build_docker}"; then
    echo "Unexpected build-docker.sh base-image selection in ${build_docker}"
    exit 1
  fi
  sed -i 's/^  x86_64|aarch64)$/  x86_64)/' "${build_docker}"
}

patch_setarch_without_32bit_support() {
  local common_script="${PI_GEN_DIR}/scripts/common"

  if [ "$(grep -c '^[[:space:]]setarch linux32 capsh ' "${common_script}")" != "2" ]; then
    echo "Unexpected setarch layout in ${common_script}"
    exit 1
  fi

  # Some hosted ARM runners have CPUs that cannot run 32-bit code. pi-gen then
  # runs armhf programs under qemu-arm, but its own setarch call still fails
  # there ("failed to set personality to linux32"). qemu-arm reports a 32-bit
  # machine by itself, so leave setarch out on such a host.
  sed -i \
    's/^\([[:space:]]\)setarch linux32 capsh /\1$(setarch linux32 true 2>\/dev\/null \&\& echo setarch linux32) capsh /' \
    "${common_script}"
}

refresh_stage0_bootstrap_keyring() {
  # Upstream pi-gen still ships an armhf bootstrap keyring whose Raspbian key
  # only has SHA-1 self-signatures, which makes trixie debootstrap reject the
  # InRelease signature on modern GnuPG policies.
  cp "${TEMPLATE_ROOT}/stage0-bootstrap-raspberrypi.gpg" "${PI_GEN_DIR}/stage0/files/raspberrypi.gpg"
}

prepare_pi_gen_repo() {
  if [ ! -d "${PI_GEN_DIR}/.git" ]; then
    git init -q "${PI_GEN_DIR}"
    git -C "${PI_GEN_DIR}" remote add origin https://github.com/RPi-Distro/pi-gen.git
  fi
  # PI_GEN_REF is a commit SHA (the pinned default) or a branch; GitHub serves
  # both to a shallow fetch. --force drops the previous run's patches.
  git -C "${PI_GEN_DIR}" fetch --depth 1 origin "${PI_GEN_REF}"
  git -C "${PI_GEN_DIR}" checkout -q --force --detach FETCH_HEAD

  rewrite_pi_gen_mirror_sources
  patch_export_image_boot_size
  patch_build_docker_base_image
  patch_setarch_without_32bit_support
  refresh_stage0_bootstrap_keyring
}

# pi-gen skips a stage with a SKIP file; stages 0-2 are only built once per
# pigen_work container.
configure_incremental_build() {
  local container=""

  container="$(docker ps -a --format '{{.Names}}' | grep -Fx pigen_work || true)"
  if [ -n "${container}" ] && [ "${CLEAN}" = "1" ]; then
    echo "CLEAN=1: removing previous pigen_work container"
    docker rm -v pigen_work >/dev/null
    container=""
  fi
  if [ -n "${container}" ]; then
    echo "Incremental build: skipping stage0/1/2 (set CLEAN=1 to rebuild from scratch)"
    touch "${PI_GEN_DIR}"/stage{0,1,2}/SKIP
  else
    echo "Full build: rebuilding all stages"
    rm -f "${PI_GEN_DIR}"/stage{0,1,2}/SKIP
  fi
}

run_pi_gen_build() {
  (
    cd "${PI_GEN_DIR}" || exit
    CONTINUE=1 PRESERVE_CONTAINER=1 ./build-docker.sh
  )
}
