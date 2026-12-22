#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

source "${SCRIPT_DIR}/lib/common.sh"
source "${SCRIPT_DIR}/lib/prereqs.sh"
source "${SCRIPT_DIR}/lib/artifacts.sh"
source "${SCRIPT_DIR}/lib/image_validation.sh"

init_pi_gen_env
ensure_output_dirs
require_validation_prereqs

ARTIFACT_PATH="${1:-}"
if [ -z "${ARTIFACT_PATH}" ]; then
  ARTIFACT_PATH="$(newest_image_artifact "${OUT_DIR}")"
  if [ -z "${ARTIFACT_PATH}" ]; then
    echo "No image artifact in ${OUT_DIR}"
    exit 1
  fi
fi

validate_image_artifact "${ARTIFACT_PATH}"
echo "Validation complete for: ${ARTIFACT_PATH}"
