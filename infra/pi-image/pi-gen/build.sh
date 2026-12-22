#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

source "${SCRIPT_DIR}/lib/common.sh"
source "${SCRIPT_DIR}/lib/prereqs.sh"
source "${SCRIPT_DIR}/lib/mirror.sh"
source "${SCRIPT_DIR}/lib/app_artifacts.sh"
source "${SCRIPT_DIR}/lib/pi_gen_repo.sh"
source "${SCRIPT_DIR}/lib/stage_assembly.sh"
source "${SCRIPT_DIR}/lib/artifacts.sh"

init_pi_gen_env
validate_build_mode
ensure_output_dirs
apply_fast_mode
validate_first_user_credentials

# Check everything the build needs before its first slow step.
if [ "${BUILD_MODE}" != "image" ]; then
  require_app_prereqs
fi
if [ "${BUILD_MODE}" != "app" ]; then
  require_image_prereqs
  ensure_docker_available
  RASPBIAN_MIRROR="$(select_raspbian_mirror)"
  echo "Using Raspbian mirror: ${RASPBIAN_MIRROR}"
fi

if [ "${BUILD_MODE}" != "image" ]; then
  build_app_artifacts
fi
if [ "${BUILD_MODE}" = "app" ]; then
  exit 0
fi

require_prebuilt_app_artifacts
prepare_pi_gen_repo
prepare_pi_gen_stage
configure_incremental_build
run_pi_gen_build

EXPORTED_IMAGE="$(newest_image_artifact "${PI_GEN_DIR}/deploy")"
if [ -z "${EXPORTED_IMAGE}" ]; then
  echo "pi-gen exported no image_*${IMG_SUFFIX}*.zip to ${PI_GEN_DIR}/deploy"
  exit 1
fi
cp -f "${EXPORTED_IMAGE}" "${OUT_DIR}/"
FINAL_ARTIFACT="${OUT_DIR}/$(basename "${EXPORTED_IMAGE}")"
VERSION_INFO_FILE="${FINAL_ARTIFACT}.version.txt"

if [ "${VALIDATE}" = "1" ]; then
  "${SCRIPT_DIR}/validate-image.sh" "${FINAL_ARTIFACT}"
else
  echo "Skipping post-build mount/chroot validation (VALIDATE=0 or FAST=1)."
fi

write_version_info "${VERSION_INFO_FILE}" "${FINAL_ARTIFACT}"
prune_old_artifacts "${FINAL_ARTIFACT}" "${VERSION_INFO_FILE}"

echo "Final artifact: ${FINAL_ARTIFACT}"
echo "Version info: ${VERSION_INFO_FILE}"
if [ -n "${COPY_ARTIFACT_DIR}" ]; then
  mkdir -p "${COPY_ARTIFACT_DIR}"
  cp -f "${FINAL_ARTIFACT}" "${VERSION_INFO_FILE}" "${COPY_ARTIFACT_DIR}/"
  echo "Copied both to: ${COPY_ARTIFACT_DIR}"
fi
