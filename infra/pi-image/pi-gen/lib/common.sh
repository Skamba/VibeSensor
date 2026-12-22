# Settings and paths for build.sh and validate-image.sh, which set SCRIPT_DIR.
# shellcheck disable=SC2034  # The other pi-gen libraries read these globals.
init_pi_gen_env() {
  REPO_ROOT="$(cd "${SCRIPT_DIR}/../../.." && pwd)"
  TEMPLATE_ROOT="${SCRIPT_DIR}/templates"
  CACHE_DIR="${SCRIPT_DIR}/.cache"
  PI_GEN_DIR="${CACHE_DIR}/pi-gen"
  # Pinned upstream pi-gen commit (master on 2026-09-29). The build patches
  # upstream files by exact text, so following master let an upstream change
  # break unchanged main (weekly image, 2026-09-21). Bump deliberately: see README.
  PI_GEN_REF="${PI_GEN_REF:-c4f875735c109c658cd5ee99eaaaf70886a853b5}"
  STAGE_DIR="${PI_GEN_DIR}/stage-vibesensor"
  STAGE_STEP_DIR="${STAGE_DIR}/00-vibesensor"
  STAGE_REPO_DIR="${STAGE_STEP_DIR}/files/opt/VibeSensor"
  OUT_DIR="${SCRIPT_DIR}/out"
  APP_ARTIFACT_DIR="${OUT_DIR}/app-artifacts"
  APP_WHEEL_DIR="${APP_ARTIFACT_DIR}/wheels"
  IMG_SUFFIX="-vibesensor-lite"
  BUILD_MODE="${BUILD_MODE:-all}"
  VS_FIRST_USER_NAME="${VS_FIRST_USER_NAME:-pi}"
  VS_FIRST_USER_PASS="${VS_FIRST_USER_PASS:-vibesensor}"
  VS_WPA_COUNTRY="${VS_WPA_COUNTRY:-US}"
  VS_PYTHON_BIN="${VS_PYTHON_BIN:-python3}"
  SSH_FIRST_BOOT_DEBUG="${SSH_FIRST_BOOT_DEBUG:-0}"
  VALIDATE="${VALIDATE:-1}"
  # 1 lets an offline build ship (and validate) an image without the baseline
  # sensor firmware; such an image cannot flash a sensor until it has been online.
  ALLOW_MISSING_BASELINE_FIRMWARE="${ALLOW_MISSING_BASELINE_FIRMWARE:-0}"
  FAST="${FAST:-0}"
  COPY_ARTIFACT_DIR="${COPY_ARTIFACT_DIR:-}"
  CLEAN="${CLEAN:-0}"
  RASPBIAN_MIRROR="${RASPBIAN_MIRROR:-}"
}

require_cmd() {
  local cmd=""
  for cmd in "$@"; do
    if ! command -v "${cmd}" >/dev/null 2>&1; then
      echo "Missing required command: ${cmd}"
      exit 1
    fi
  done
}

escape_sed_replacement() {
  printf '%s' "$1" | sed -e 's/[\\/&]/\\&/g' -e 's/#/\\#/g'
}

render_template_file() {
  local template="$1"
  local output="$2"
  shift 2

  mkdir -p "$(dirname "${output}")"
  cp "${template}" "${output}"

  while [ "$#" -gt 0 ]; do
    local placeholder="$1"
    local value="$2"
    shift 2
    sed -i "s#${placeholder}#$(escape_sed_replacement "${value}")#g" "${output}"
  done
}
