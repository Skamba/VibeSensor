# Checks a built image; the first check that fails ends the script with a message.

fail() {
  echo "Validation failed: $*"
  exit 1
}

# require -f|-d|-x <path>
require() {
  test "$1" "$2" || fail "missing $2"
}

# The installed vibesensor package in the image's venv (its lib/python* directory).
installed_app_dir() {
  local lib_dirs=("$1"/opt/VibeSensor/apps/server/.venv/lib/python*)
  printf '%s\n' "${lib_dirs[0]}/site-packages/vibesensor"
}

read_supported_python_floor_from_pyproject() {
  local pyproject_path="$1"
  local floor
  floor="$(
    sed -n 's/^requires-python = ">=\([0-9][0-9]*\.[0-9][0-9]*\)"$/\1/p' "${pyproject_path}" | head -n 1
  )"
  if [ -z "${floor}" ]; then
    return 1
  fi
  printf '%s\n' "${floor}"
}

read_env_file_value() {
  local env_file="$1"
  local key="$2"
  awk -F= -v key="${key}" '
    $1 == key {
      print substr($0, index($0, "=") + 1)
      found = 1
      exit
    }
    END {
      exit(found ? 0 : 1)
    }
  ' "${env_file}"
}

python_version_meets_floor() {
  local actual_version="$1"
  local floor="$2"
  local actual_major actual_minor floor_major floor_minor
  IFS=. read -r actual_major actual_minor _ <<<"${actual_version}"
  IFS=. read -r floor_major floor_minor <<<"${floor}"

  if ! [[ "${actual_major}" =~ ^[0-9]+$ && "${actual_minor}" =~ ^[0-9]+$ ]]; then
    return 1
  fi
  if ! [[ "${floor_major}" =~ ^[0-9]+$ && "${floor_minor}" =~ ^[0-9]+$ ]]; then
    return 1
  fi

  if [ "${actual_major}" -gt "${floor_major}" ]; then
    return 0
  fi
  if [ "${actual_major}" -lt "${floor_major}" ]; then
    return 1
  fi
  [ "${actual_minor}" -ge "${floor_minor}" ]
}

assert_wheel_static_data_contract() {
  local root_mnt="$1"
  local first_vehicle_shard=""
  local venv_data_dir
  venv_data_dir="$(installed_app_dir "${root_mnt}")/data"
  require -d "${venv_data_dir}"

  require -f "${venv_data_dir}/report_i18n.json"
  require -d "${venv_data_dir}/vehicle_configurations"

  first_vehicle_shard="$(
    find "${venv_data_dir}/vehicle_configurations" -type f -name "*.json" -print -quit
  )"
  if [ -z "${first_vehicle_shard}" ]; then
    fail "no vehicle configuration shards found under ${venv_data_dir}/vehicle_configurations"
  fi

  if [ -d "${root_mnt}/opt/VibeSensor/apps/server/vibesensor" ]; then
    fail "source tree still present at ${root_mnt}/opt/VibeSensor/apps/server/vibesensor"
  fi
}

# install_systemd_units.sh copies apps/server/root-helpers here; root units
# and the privileged helper run only these root-owned copies.
ROOT_HELPER_DIR=/usr/local/lib/vibesensor

unit_value() {
  local unit_file="$1" key="$2"
  sed -n "s/^${key}=//p" "${unit_file}" | tail -n 1
}

# vibesensor.service runs with NoNewPrivileges=true, so sudo cannot work from
# it. Its root commands go through vibesensor-privileged.socket instead; check
# that the socket, the helper unit, and the scripts they run line up.
assert_privileged_helper_contract() {
  local root_mnt="$1"
  local unit_dir="${root_mnt}/etc/systemd/system"
  local scripts_dir="${root_mnt}${ROOT_HELPER_DIR}"
  local socket_unit="${unit_dir}/vibesensor-privileged.socket"
  local helper_unit="${unit_dir}/vibesensor-privileged@.service"
  local server_unit="${unit_dir}/vibesensor.service"
  local script="" unit=""

  for script in vibesensor_privileged_helper.py vibesensor_update_allowlist.sh vibesensor_obd_admin.py; do
    require -x "${scripts_dir}/${script}"
  done
  for unit in "${socket_unit}" "${helper_unit}" "${server_unit}"; do
    require -f "${unit}"
  done
  if [ ! -L "${unit_dir}/sockets.target.wants/vibesensor-privileged.socket" ]; then
    fail "vibesensor-privileged.socket is not enabled in sockets.target"
  fi
  if [ "$(unit_value "${server_unit}" NoNewPrivileges)" != "true" ]; then
    fail "vibesensor.service must keep NoNewPrivileges=true"
  fi
  if [ "$(unit_value "${socket_unit}" ListenStream)" != "/run/vibesensor-privileged.sock" ] || \
    [ "$(unit_value "${socket_unit}" Accept)" != "yes" ] || \
    [ "$(unit_value "${socket_unit}" SocketMode)" != "0600" ]; then
    fail "vibesensor-privileged.socket must listen on /run/vibesensor-privileged.sock with Accept=yes and SocketMode=0600"
  fi
  if [ "$(unit_value "${socket_unit}" SocketUser)" != "$(unit_value "${server_unit}" User)" ]; then
    fail "vibesensor-privileged.socket SocketUser does not match the vibesensor.service User"
  fi
  if [ "$(unit_value "${helper_unit}" ExecStart)" != "/usr/bin/python3 -I ${ROOT_HELPER_DIR}/vibesensor_privileged_helper.py" ] || \
    [ "$(unit_value "${helper_unit}" StandardInput)" != "socket" ]; then
    fail "vibesensor-privileged@.service must run the installed helper script on the socket"
  fi
  if [ -e "${root_mnt}/etc/sudoers.d/vibesensor-update" ]; then
    fail "stale ${root_mnt}/etc/sudoers.d/vibesensor-update (sudo cannot work under NoNewPrivileges)"
  fi
}

# Fail when a path root executes could be changed by the service user: it (or
# a directory above it) is not owned by the rootfs owner (root on an image) or
# is group/world-writable, or it lives in the service user's venv.
assert_root_owned_path() {
  local root_mnt="$1" path="$2" what="$3"
  local owner current hops=0 mode target
  owner="$(stat -c '%u' "${root_mnt}/etc")"
  case "${path}" in
    /opt/VibeSensor/apps/server/.venv | /opt/VibeSensor/apps/server/.venv/*)
      fail "${what} runs ${path} from the service user's venv"
      ;;
    /*) ;;
    *)
      fail "${what} runs relative path ${path}"
      ;;
  esac
  current="${path}"
  while true; do
    if [ ! -e "${root_mnt}${current}" ] && [ ! -L "${root_mnt}${current}" ]; then
      fail "${what} runs missing ${current}"
    fi
    local component="${current}"
    while [ -n "${component}" ]; do
      mode="$(stat -c '%u %a' "${root_mnt}${component}")"
      if [ "${mode%% *}" != "${owner}" ] || \
        { [ ! -L "${root_mnt}${component}" ] && [ $((8#${mode##* } & 8#022)) -ne 0 ]; }; then
        fail "${what} runs ${path}, but ${component} is writable by a non-root user (owner uid ${mode%% *}, mode ${mode##* })"
      fi
      component="${component%/*}"
    done
    if [ ! -L "${root_mnt}${current}" ]; then
      return 0
    fi
    hops=$((hops + 1))
    if [ "${hops}" -gt 8 ]; then
      fail "${what} runs ${path} through too many symlinks"
    fi
    target="$(readlink "${root_mnt}${current}")"
    case "${target}" in
      /*) current="${target}" ;;
      *) current="${current%/*}/${target}" ;;
    esac
  done
}

# Root must only execute root-owned code (never the service user's venv, the
# install tree, or a clone): check every command the root units run, the
# script a shell or Python interpreter runs, and the installed helper copies.
assert_root_executes_only_root_owned_code() {
  local root_mnt="$1"
  local unit_dir="${root_mnt}/etc/systemd/system"
  local release_helpers="${root_mnt}/opt/VibeSensor/apps/server/root-helpers"
  local unit="" line="" key="" prefix="" name="" helper="" interpreter="" user="" start_only=""
  local -a words=()

  for unit in "${unit_dir}"/vibesensor*.service; do
    name="${unit##*/}"
    user="$(unit_value "${unit}" User)"
    start_only="$(unit_value "${unit}" PermissionsStartOnly)"
    while IFS= read -r line; do
      key="${line%%=*}"
      line="${line#*=}"
      prefix="${line%%[!@:+!-]*}"
      line="${line#"${prefix}"}"
      # A unit with User= runs as that user, except "+"/"!" commands and, with
      # PermissionsStartOnly=true, everything but ExecStart.
      if [ -n "${user}" ] && [ "${user}" != "root" ] && [[ "${prefix}" != *[+!]* ]] && \
        { [ "${start_only}" != "true" ] || [ "${key}" = "ExecStart" ]; }; then
        continue
      fi
      read -ra words <<<"${line}"
      assert_root_owned_path "${root_mnt}" "${words[0]}" "${name}"
      interpreter="${words[0]##*/}"
      case "${interpreter}" in
        python3*)
          if [ "${words[1]:-}" != "-I" ]; then
            fail "${name} runs Python as root without -I (isolated mode)"
          fi
          assert_root_owned_path "${root_mnt}" "${words[2]:-}" "${name}"
          ;;
        sh | bash)
          if [ "${words[1]:-}" != "-c" ]; then
            assert_root_owned_path "${root_mnt}" "${words[1]:-}" "${name}"
          elif [[ "${line}" == *"/opt/VibeSensor/"* ]]; then
            fail "${name} runs an inline root shell command that uses the install tree"
          fi
          ;;
      esac
    done < <(grep -E '^Exec[A-Za-z]*=' "${unit}")
  done

  require -d "${release_helpers}"
  for helper in "${release_helpers}"/*; do
    if ! cmp -s "${helper}" "${root_mnt}${ROOT_HELPER_DIR}/${helper##*/}"; then
      fail "${ROOT_HELPER_DIR}/${helper##*/} is not an installed copy of root-helpers/${helper##*/}"
    fi
  done
  for helper in "${root_mnt}${ROOT_HELPER_DIR}"/*; do
    assert_root_owned_path "${root_mnt}" "${ROOT_HELPER_DIR}/${helper##*/}" "${ROOT_HELPER_DIR}"
  done
}

# install_systemd_units.sh stamps the manifest of the root side it installed;
# the server reports the root side as outdated unless its digest equals the
# ROOT_SIDE_DIGEST of the installed app (vibesensor/common/root_side.py). A
# fresh image must ship them matching.
assert_root_side_stamp_matches_app() {
  local root_mnt="$1"
  local stamp="${root_mnt}${ROOT_HELPER_DIR}/root-side.sha256"
  local module="" expected="" actual=""

  module="$(installed_app_dir "${root_mnt}")/common/root_side.py"
  require -f "${module}"
  expected="$(sed -n 's/^ROOT_SIDE_DIGEST: Final = "\([0-9a-f]\{64\}\)"$/\1/p' "${module}")"
  if [ ! -f "${stamp}" ]; then
    fail "missing ${ROOT_HELPER_DIR}/root-side.sha256 (install_systemd_units.sh did not finish)"
  fi
  actual="$(sha256sum <"${stamp}" | cut -c1-64)"
  if [ -z "${expected}" ] || [ "${actual}" != "${expected}" ]; then
    fail "installed root side digest ${actual} does not match the app's ROOT_SIDE_DIGEST ${expected:-(not found)}"
  fi
}

# Cold boot to a ready UI: the server must not wait for network-online.target
# (nothing upstream in a car; it only queued the server behind the hotspot),
# and cloud-init must run on the first boot only. The image ships it enabled
# for first-boot provisioning, with vibesensor-cloud-init-off.service turning
# it off afterwards.
assert_fast_boot_contract() {
  local root_mnt="$1"
  local unit_dir="${root_mnt}/etc/systemd/system"
  local off_unit="vibesensor-cloud-init-off.service"

  if grep -Eq '^(After|Wants|Requires)=.*network-online\.target' "${unit_dir}/vibesensor.service"; then
    fail "vibesensor.service must not wait for network-online.target"
  fi
  if [ -e "${root_mnt}/etc/cloud/cloud-init.disabled" ]; then
    fail "/etc/cloud/cloud-init.disabled is baked in; cloud-init must provision the first boot"
  fi
  if [ "$(unit_value "${unit_dir}/${off_unit}" ExecStart 2>/dev/null)" != "/usr/bin/touch /etc/cloud/cloud-init.disabled" ]; then
    fail "${off_unit} must touch /etc/cloud/cloud-init.disabled"
  fi
  if [ ! -L "${unit_dir}/cloud-init.target.wants/${off_unit}" ]; then
    fail "${off_unit} is not enabled in cloud-init.target"
  fi
}

# The server reports the packaged UI assets as verified only when the wheel's
# static/.vibesensor-ui-build.json names their hashes (app_artifacts.sh writes
# it with tools/build_ui_static.py, as the release build does).
assert_packaged_ui_build_record() {
  local root_mnt="$1"
  local static_dir=""

  static_dir="$(installed_app_dir "${root_mnt}")/static"
  require -d "${static_dir}"
  if ! "${VS_PYTHON_BIN:-python3}" "${REPO_ROOT}/tools/build_ui_static.py" --verify "${static_dir}"; then
    fail "packaged UI assets in ${static_dir} do not match their build record"
  fi
}

# The value of the last "<prefix>value" line in config.txt that applies to every
# board ([all] or no filter).
config_txt_value() {
  awk -v prefix="$2" '
    /^\[/ {section = $0; next}
    index($0, prefix) == 1 && (section == "" || section == "[all]") {
      value = substr($0, length(prefix) + 1)
      sub(/[[:space:]].*/, "", value)
    }
    END {print value}
  ' "$1"
}

# VibeSensor is headless (no HDMI, no camera): the minimum GPU split and no KMS
# display driver leave the most RAM to Linux on a 512 MB Pi 3 A+. gpu_mem=16
# boots the cut-down GPU firmware, so it must be on the boot partition.
assert_headless_boot_config() {
  local boot_mnt="$1"
  local config_txt="${boot_mnt}/config.txt"
  local gpu_mem=""
  local firmware=""

  require -f "${config_txt}"
  gpu_mem="$(config_txt_value "${config_txt}" gpu_mem=)"
  if [ "${gpu_mem}" != "16" ]; then
    fail "config.txt must set gpu_mem=16 for all boards (headless), got '${gpu_mem}'"
  fi
  if grep -Eq '^(dtoverlay=vc4-(f)?kms-v3d|max_framebuffers=)' "${config_txt}"; then
    fail "config.txt still enables the KMS display driver (dtoverlay=vc4-kms-v3d / max_framebuffers)"
  fi
  if grep -Eq '^camera_auto_detect=1' "${config_txt}"; then
    fail "config.txt still auto-detects cameras (camera_auto_detect=1)"
  fi
  for firmware in start_cd.elf fixup_cd.dat; do
    if [ ! -f "${boot_mnt}/${firmware}" ]; then
      fail "gpu_mem=16 needs ${firmware} on the boot partition"
    fi
  done
}

# The image must carry the baseline sensor firmware bundle, or it cannot flash a
# sensor until the Pi has been online once. ALLOW_MISSING_BASELINE_FIRMWARE=1
# (an offline build) turns a missing bundle into a warning.
assert_baseline_firmware() {
  local root_mnt="$1"
  local baseline="${root_mnt}/var/lib/vibesensor/firmware/baseline"
  local problem=""

  if [ ! -d "${baseline}" ]; then
    problem="no embedded baseline firmware bundle (${baseline})"
  elif [ ! -s "${baseline}/flash.json" ]; then
    problem="baseline firmware bundle has no flash.json manifest (${baseline})"
  fi
  if [ -z "${problem}" ]; then
    echo "Firmware baseline bundle validated OK"
    return 0
  fi
  if [ "${ALLOW_MISSING_BASELINE_FIRMWARE:-0}" = "1" ]; then
    echo "WARNING: ${problem}; first-boot flashing requires the online updater (ALLOW_MISSING_BASELINE_FIRMWARE=1)"
    return 0
  fi
  fail "${problem}; first-boot flashing would require the online updater. Rebuild online, or set ALLOW_MISSING_BASELINE_FIRMWARE=1 for an offline build."
}

# A hung kernel or PID 1 must reset the Pi instead of leaving it powered and
# useless: systemd pings the SoC watchdog (apps/server/systemd/vibesensor-watchdog.conf,
# installed by install_systemd_units.sh) and config.txt exposes it.
assert_hardware_watchdog() {
  local root_mnt="$1" boot_mnt="$2"
  local dropin="${root_mnt}/etc/systemd/system.conf.d/90-vibesensor-watchdog.conf"
  local config_txt="${boot_mnt}/config.txt"
  local runtime="" seconds="" watchdog=""

  if [ -f "${dropin}" ] && grep -Fxq '[Manager]' "${dropin}"; then
    runtime="$(unit_value "${dropin}" RuntimeWatchdogSec)"
  fi
  # The Pi's watchdog (bcm2835_wdt) supports at most 15 s.
  seconds="${runtime%s}"
  case "${seconds}" in
    ''|*[!0-9]*) seconds=0 ;;
  esac
  if [ "${seconds}" -lt 1 ] || [ "${seconds}" -gt 15 ]; then
    fail "${dropin} must set [Manager] RuntimeWatchdogSec to 1..15 s, got '${runtime}'"
  fi
  if [ -f "${config_txt}" ]; then
    watchdog="$(config_txt_value "${config_txt}" dtparam=watchdog=)"
  fi
  if [ "${watchdog}" != "on" ]; then
    fail "config.txt must set dtparam=watchdog=on for all boards, got '${watchdog}'"
  fi
}

# The checks below read the image mounted by validate_image_artifact: ROOT_MNT
# is its root filesystem.

assert_rootfs_binary() {
  local name="$1"
  local candidate=""
  for candidate in "/usr/bin/${name}" "/usr/sbin/${name}" "/bin/${name}" "/sbin/${name}"; do
    if [ -x "${ROOT_MNT}${candidate}" ]; then
      return 0
    fi
  done
  fail "missing executable '${name}' in rootfs PATH locations"
}

assert_rootfs_package() {
  local pkg="$1"
  if ! awk -v pkg="${pkg}" '
    BEGIN {in_pkg=0; ok=0}
    $0 == "Package: " pkg {in_pkg=1; next}
    /^Package: / && in_pkg {exit}
    in_pkg && $0 == "Status: install ok installed" {ok=1}
    END {exit(ok ? 0 : 1)}
  ' "${ROOT_MNT}/var/lib/dpkg/status"; then
    fail "package '${pkg}' is not installed in image rootfs"
  fi
}

# What the hotspot, Bluetooth OBD, GPS and USB tethering need from the OS.
assert_system_packages() {
  local name=""

  require -x "${ROOT_MNT}/usr/bin/nmcli"
  for name in rfkill bluetoothctl sdptool iw dnsmasq gpsd usbmuxd; do
    assert_rootfs_binary "${name}"
  done
  for name in gpsd bluez pi-bluetooth openssh-server libopenblas0-pthread libgfortran5 \
    usbmuxd python3-yaml libimobiledevice-1.0-6; do
    assert_rootfs_package "${name}"
  done

  if ! grep -R -n "ipheth" "${ROOT_MNT}/lib/modules"/*/modules.alias* "${ROOT_MNT}/lib/modules"/*/modules.builtin* >/dev/null 2>&1; then
    fail "kernel metadata does not advertise ipheth support"
  fi

  if [ -z "$(find "${ROOT_MNT}/usr/lib" -type f -name 'libopenblas*.so*' -print -quit)" ]; then
    fail "OpenBLAS runtime library not found in rootfs"
  fi
}

assert_system_files() {
  require -f "${ROOT_MNT}/etc/systemd/system/vibesensor-hotspot.service"

  if [ ! -f "${ROOT_MNT}/usr/lib/systemd/system/bluetooth.service" ] && \
    [ ! -f "${ROOT_MNT}/lib/systemd/system/bluetooth.service" ]; then
    fail "missing bluetooth.service systemd unit in the image rootfs"
  fi

  if ! grep -Fq 'rfkill unblock wifi || rfkill unblock all || true' \
    "${ROOT_MNT}/etc/systemd/system/vibesensor-hotspot.service"; then
    fail "hotspot service is missing the rfkill Wi-Fi preflight"
  fi

  require -f "${ROOT_MNT}/etc/systemd/system/vibesensor-hotspot-self-heal.service"

  # The journal must survive power cuts (apps/server/systemd/vibesensor-journald.conf).
  if [ "$(unit_value "${ROOT_MNT}/etc/systemd/journald.conf.d/90-vibesensor.conf" Storage 2>/dev/null)" != "persistent" ]; then
    fail "${ROOT_MNT}/etc/systemd/journald.conf.d/90-vibesensor.conf must set Storage=persistent"
  fi

  require -f "${ROOT_MNT}/usr/lib/systemd/system/usbmuxd.service"
  require -f "${ROOT_MNT}/usr/lib/udev/rules.d/39-usbmuxd.rules"

  if ! grep -q 'gpsdctl@%k.service' "${ROOT_MNT}/etc/udev/rules.d/61-vibesensor-gps.rules" 2>/dev/null; then
    fail "missing USB GPS hot-add rule ${ROOT_MNT}/etc/udev/rules.d/61-vibesensor-gps.rules"
  fi

  if [ "$(unit_value "${ROOT_MNT}/etc/systemd/system/vibesensor-hotspot-self-heal.service" ExecStart)" != \
    "/usr/bin/python3 -I ${ROOT_HELPER_DIR}/vibesensor_hotspot.py watchdog" ]; then
    fail "hotspot watchdog service must run ${ROOT_HELPER_DIR}/vibesensor_hotspot.py watchdog"
  fi

  require -d "${ROOT_MNT}/etc/vibesensor"

  if [ ! -d "${ROOT_MNT}/var/log/wifi" ] && [ ! -f "${ROOT_MNT}/etc/tmpfiles.d/vibesensor-wifi.conf" ]; then
    fail "missing /var/log/wifi and /etc/tmpfiles.d/vibesensor-wifi.conf"
  fi
}

# A/B venv slots: systemd paths route through .venv/bin -> current/bin -> slots/<version>/bin.
assert_venv_slot_layout() {
  local venv="${ROOT_MNT}/opt/VibeSensor/apps/server/.venv" slot=""

  if [ ! -f "${venv}/bin/python3" ] && \
    [ ! -f "${venv}/bin/python" ]; then
    fail "Python venv not built at ${venv}/bin"
  fi

  slot="$(readlink "${venv}/current" || true)"
  if [ "$(readlink "${venv}/bin" || true)" != "current/bin" ] || [ "${slot#slots/}" = "${slot}" ]; then
    fail "${venv} is not in the A/B slot layout (current -> slots/<version>, bin -> current/bin)"
  fi
  if [ ! -x "${venv}/${slot}/bin/vibesensor-server.app" ] || \
    ! head -n 1 "${venv}/${slot}/bin/vibesensor-server" | grep -q -- ' -IS$'; then
    fail "${venv}/${slot} is missing the boot-check launcher"
  fi
}

run_qemu_chroot() {
  sudo cp /usr/bin/qemu-arm-static "${ROOT_MNT}/usr/bin/"
  sudo chroot "${ROOT_MNT}" /usr/bin/qemu-arm-static "$@"
}

# The Python that the build recorded is the one the venv runs, and it meets the supported floor.
assert_python_runtime() {
  local python_runtime_info_path="${ROOT_MNT}/opt/VibeSensor/apps/server/.venv/.vibesensor-python-runtime.env"
  local rootfs_pyproject="${ROOT_MNT}/opt/VibeSensor/apps/server/pyproject.toml"
  local recorded_system_python="" recorded_system_python_version=""
  local recorded_venv_python="" recorded_venv_python_version="" actual_venv_python_version=""
  local recorded_supported_python_floor="" actual_supported_python_floor=""

  require -f "${python_runtime_info_path}"
  require -f "${rootfs_pyproject}"

  recorded_system_python="$(read_env_file_value "${python_runtime_info_path}" "system_python" || true)"
  recorded_system_python_version="$(read_env_file_value "${python_runtime_info_path}" "system_python_version" || true)"
  recorded_venv_python="$(read_env_file_value "${python_runtime_info_path}" "venv_python" || true)"
  recorded_venv_python_version="$(read_env_file_value "${python_runtime_info_path}" "venv_python_version" || true)"
  recorded_supported_python_floor="$(read_env_file_value "${python_runtime_info_path}" "supported_python_floor" || true)"

  if [ -z "${recorded_system_python}" ] || [ -z "${recorded_system_python_version}" ] || \
    [ -z "${recorded_venv_python}" ] || [ -z "${recorded_venv_python_version}" ] || \
    [ -z "${recorded_supported_python_floor}" ]; then
    fail "Python runtime metadata file is incomplete at ${python_runtime_info_path}"
  fi

  actual_supported_python_floor="$(read_supported_python_floor_from_pyproject "${rootfs_pyproject}" || true)"
  if [ -z "${actual_supported_python_floor}" ]; then
    fail "Could not determine supported Python floor from ${rootfs_pyproject}"
  fi

  actual_venv_python_version="$(
    run_qemu_chroot /opt/VibeSensor/apps/server/.venv/bin/python -c '
import sys
print(f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}")
'
  )"

  if [ "${recorded_venv_python}" != "/opt/VibeSensor/apps/server/.venv/bin/python" ]; then
    fail "recorded venv Python path ${recorded_venv_python} does not match /opt/VibeSensor/apps/server/.venv/bin/python"
  fi

  if [ "${recorded_venv_python_version}" != "${actual_venv_python_version}" ]; then
    fail "recorded image Python version ${recorded_venv_python_version} does not match actual venv version ${actual_venv_python_version}"
  fi

  if [ "${recorded_supported_python_floor}" != "${actual_supported_python_floor}" ]; then
    fail "recorded Python floor ${recorded_supported_python_floor} does not match pyproject floor ${actual_supported_python_floor}"
  fi

  if ! python_version_meets_floor "${actual_venv_python_version}" "${actual_supported_python_floor}"; then
    fail "image runtime Python ${actual_venv_python_version} does not satisfy supported floor >=${actual_supported_python_floor}"
  fi
}

assert_app_imports_from_its_wheel() {
  # The installed app must find its UI and build record where the release smoke expects them.
  if ! run_qemu_chroot /opt/VibeSensor/apps/server/.venv/bin/python -c '
from vibesensor.updates.releases.release_validation import validate_packaged_static_assets
print(validate_packaged_static_assets())
'; then
    fail "the installed app does not find its packaged UI assets and build record"
  fi

  if ! run_qemu_chroot /opt/VibeSensor/apps/server/.venv/bin/python - <<'PY'
import importlib
mods = [
    "numpy",
    "pyfftw",
    "yaml",
    "reportlab",
    "fastapi",
    "granian",
    "vibesensor",
    "vibesensor.dsp.vibration_strength",
    "vibesensor.updates.firmware.firmware_cache",
]
for mod in mods:
    importlib.import_module(mod)
print("IMPORT_VALIDATION_OK")
PY
  then
    fail "Python import smoke test failed in ARM chroot"
  fi

  if ! run_qemu_chroot /opt/VibeSensor/apps/server/.venv/bin/python - <<'PY'
import pathlib
import vibesensor
module_path = pathlib.Path(vibesensor.__file__).resolve()
if "/site-packages/" not in str(module_path):
    raise SystemExit(f"vibesensor imported from unexpected path: {module_path}")
print("WHEEL_INSTALL_PATH_OK")
PY
  then
    fail "vibesensor is not imported from site-packages wheel install"
  fi

  if run_qemu_chroot /bin/bash -lc '
ls /opt/VibeSensor/apps/server/.venv/lib/python*/site-packages/__editable__.vibesensor-*.pth >/dev/null 2>&1
'; then
    fail "editable install marker found; expected wheel-first runtime"
  fi
}

assert_server_starts() {
  if ! run_qemu_chroot /bin/bash -lc '
set -e
pkill -f "vibesensor-server" >/dev/null 2>&1 || true
cp /etc/vibesensor/config.yaml /tmp/vibesensor-smoke-config.yaml
/opt/VibeSensor/apps/server/.venv/bin/python - <<'PY'
from pathlib import Path

import yaml

path = Path("/tmp/vibesensor-smoke-config.yaml")
config = yaml.safe_load(path.read_text())
server = config.setdefault("server", {})
udp = config.setdefault("udp", {})
server["port"] = 18080
udp["data_host"] = "0.0.0.0"
udp["data_port"] = 19000
udp["control_host"] = "0.0.0.0"
udp["control_port"] = 19001
path.write_text(yaml.safe_dump(config, sort_keys=False))
PY
show_smoke_log() {
  if [ -s /tmp/vibesensor-smoke.log ]; then
    tail -n 200 /tmp/vibesensor-smoke.log
  else
    echo "(server wrote no output)"
  fi
}
# Wait for the bind instead of running for a fixed time, and report how long
# it took. timeout runs the server in its own process group: it stops the
# server and its worker when we are done, and if the server never binds it
# sends SIGABRT, so faulthandler writes every thread stack to the log first.
set +e
started=$SECONDS
PYTHONFAULTHANDLER=1 timeout -s ABRT -k 15s 120s /opt/VibeSensor/apps/server/.venv/bin/vibesensor-server --config /tmp/vibesensor-smoke-config.yaml >/tmp/vibesensor-smoke.log 2>&1 &
pid=$!
deadline=$((started + 150))
outcome=timeout
while [ "$SECONDS" -lt "$deadline" ]; do
  if grep -q "Listening at:" /tmp/vibesensor-smoke.log; then
    outcome=listening
    break
  fi
  if ! kill -0 "$pid" 2>/dev/null; then
    outcome=exited
    break
  fi
  sleep 1
done
elapsed=$((SECONDS - started))
kill -TERM "$pid" 2>/dev/null
wait "$pid"
code=$?
set -e
case "$outcome" in
  listening)
    echo "Server bound its port after ~${elapsed}s"
    ;;
  exited)
    if [ "$code" -eq 124 ]; then
      echo "Server startup smoke: server did not bind its port within 120s (stacks at SIGABRT below)"
    else
      echo "Server startup smoke: server exited with code=${code} before binding its port"
    fi
    show_smoke_log
    exit 1
    ;;
  *)
    echo "Server startup smoke: server did not bind its port within ${elapsed}s"
    show_smoke_log
    exit 1
    ;;
esac
echo "SERVER_STARTUP_SMOKE_OK"
'; then
    fail "vibesensor-server startup smoke failed in ARM chroot"
  fi
}

assert_hotspot_script() {
  if grep -n "apt-get" "${ROOT_MNT}${ROOT_HELPER_DIR}/hotspot_nmcli.sh" >/dev/null 2>&1; then
    fail "hotspot script still contains apt-get"
  fi

  if ! grep -n "/var/log/wifi" "${ROOT_MNT}${ROOT_HELPER_DIR}/hotspot_nmcli.sh" >/dev/null 2>&1; then
    fail "hotspot script does not reference /var/log/wifi"
  fi

  require -f "${ROOT_MNT}/etc/NetworkManager/conf.d/99-vibesensor-dnsmasq.conf"

  # Captive portal: the hotspot script writes the AP-only dnsmasq entry that
  # the root-side hotspot helper exports for the OS connectivity-probe hosts.
  if ! grep -n "dnsmasq-shared.d/vibesensor-captive-portal.conf" \
    "${ROOT_MNT}${ROOT_HELPER_DIR}/hotspot_nmcli.sh" >/dev/null 2>&1; then
    fail "hotspot script does not write the captive-portal dnsmasq entry"
  fi
  if ! run_qemu_chroot /usr/bin/python3 -I "${ROOT_HELPER_DIR}/vibesensor_hotspot.py" config /etc/vibesensor/config.yaml \
    | grep -E "^CAPTIVE_DNS_ADDRESS=/connectivitycheck\.gstatic\.com/.*/captive\.apple\.com/.*/10\.4\.0\.1$" \
    >/dev/null; then
    fail "the root-side hotspot helper does not export the captive-portal probe hosts"
  fi
}

assert_first_user() {
  local shadow_line="" shadow_hash=""

  if [ -f "${ROOT_MNT}/etc/xdg/autostart/piwiz.desktop" ]; then
    fail "first-boot user wizard still present (${ROOT_MNT}/etc/xdg/autostart/piwiz.desktop)"
  fi

  if ! grep -E "^${VS_FIRST_USER_NAME}:" "${ROOT_MNT}/etc/passwd" >/dev/null 2>&1; then
    fail "expected user '${VS_FIRST_USER_NAME}' missing from /etc/passwd"
  fi

  shadow_line="$(sudo grep -E "^${VS_FIRST_USER_NAME}:" "${ROOT_MNT}/etc/shadow" || true)"
  shadow_hash="$(printf '%s\n' "${shadow_line}" | cut -d: -f2)"
  if [ -z "${shadow_hash}" ] || [ "${shadow_hash}" = "*" ] || [ "${shadow_hash}" = "!" ]; then
    fail "first user '${VS_FIRST_USER_NAME}' has no usable password hash"
  fi

  require_cmd perl
  if ! perl -e '
my ($plain, $shadow_hash) = @ARGV;
exit(crypt($plain, $shadow_hash) eq $shadow_hash ? 0 : 1);
' "${VS_FIRST_USER_PASS}" "${shadow_hash}"
  then
    fail "first user password hash does not match VS_FIRST_USER_PASS"
  fi
}

assert_ssh_ready() {
  if ! run_qemu_chroot /bin/bash -lc '
set -e
rm -f /etc/ssh/ssh_host_*_key*
mkdir -p /run/sshd
chmod 0755 /run/sshd
if ! ls /etc/ssh/ssh_host_*_key >/dev/null 2>&1; then
  /usr/bin/ssh-keygen -A
fi
/usr/sbin/sshd -t
echo "SSHD_FIRST_BOOT_READINESS_OK"
'; then
    fail "sshd first-boot readiness test failed"
  fi

  if [ ! -f "${ROOT_MNT}/etc/ssh/sshd_config.d/99-vibesensor-password-auth.conf" ]; then
    fail "missing SSH password-auth drop-in"
  fi

  if ! grep -Eq '^PasswordAuthentication[[:space:]]+yes$' "${ROOT_MNT}/etc/ssh/sshd_config.d/99-vibesensor-password-auth.conf"; then
    fail "SSH password auth drop-in does not enable PasswordAuthentication"
  fi

  if [ ! -L "${ROOT_MNT}/etc/systemd/system/multi-user.target.wants/ssh.service" ]; then
    fail "ssh.service is not enabled in multi-user.target"
  fi

  if [ -L "${ROOT_MNT}/etc/systemd/system/ssh.service" ] && \
    [ "$(readlink "${ROOT_MNT}/etc/systemd/system/ssh.service")" = "/dev/null" ]; then
    fail "ssh.service is masked"
  fi

  # The supported contract is ssh.service enablement plus the drop-in below.
  # Trixie no longer guarantees a standalone regenerate_ssh_host_keys symlink.
  if [ ! -f "${ROOT_MNT}/etc/systemd/system/ssh.service.d/10-vibesensor-hostkeys.conf" ]; then
    fail "missing ssh host-key bootstrap drop-in"
  fi

  if ! grep -Fq 'ssh-keygen -A' "${ROOT_MNT}/etc/systemd/system/ssh.service.d/10-vibesensor-hostkeys.conf"; then
    fail "ssh host-key bootstrap drop-in does not generate host keys"
  fi
}

# Sets INSPECT_IMG to the .img of an artifact (.img, .img.xz or .zip).
unpack_image() {
  local artifact="$1" inspect_dir="${OUT_DIR}/inspect"

  mkdir -p "${inspect_dir}"

  case "${artifact}" in
    *.img)
      INSPECT_IMG="${artifact}"
      ;;
    *.img.xz)
      require_cmd xz
      INSPECT_IMG="${artifact%.xz}"
      xz -dkf "${artifact}"
      ;;
    *.zip)
      require_cmd unzip
      unzip -o "${artifact}" -d "${inspect_dir}" >/dev/null
      INSPECT_IMG="$(find "${inspect_dir}" -maxdepth 1 -type f -name "*.img" | sort -r | head -n 1 || true)"
      if [ -z "${INSPECT_IMG}" ]; then
        echo "ZIP artifact did not contain an .img file: ${artifact}"
        exit 1
      fi
      ;;
    *)
      echo "Unsupported artifact format: ${artifact}"
      exit 1
      ;;
  esac

  if [ ! -f "${INSPECT_IMG}" ]; then
    echo "Inspection image does not exist: ${INSPECT_IMG}"
    exit 1
  fi
}

cleanup_mounts() {
  set +e
  if mountpoint -q "${ROOT_MNT}"; then
    sudo umount "${ROOT_MNT}"
  fi
  if mountpoint -q "${BOOT_MNT}"; then
    sudo umount "${BOOT_MNT}"
  fi
  if [ -n "${LOOP_DEV}" ]; then
    sudo losetup -d "${LOOP_DEV}"
  fi
}
validate_image_artifact() {
  # Globals, because the EXIT trap reads them after this function has gone.
  BOOT_MNT="${OUT_DIR}/mount/boot"
  ROOT_MNT="${OUT_DIR}/mount/root"
  INSPECT_IMG=""
  LOOP_DEV=""

  unpack_image "$1"
  mkdir -p "${BOOT_MNT}" "${ROOT_MNT}"
  trap cleanup_mounts EXIT
  LOOP_DEV="$(sudo losetup -Pf --show "${INSPECT_IMG}")"
  sudo mount "${LOOP_DEV}p1" "${BOOT_MNT}"
  sudo mount "${LOOP_DEV}p2" "${ROOT_MNT}"

  require -d "${ROOT_MNT}/opt/VibeSensor"
  assert_system_packages
  assert_system_files
  assert_privileged_helper_contract "${ROOT_MNT}"
  assert_root_executes_only_root_owned_code "${ROOT_MNT}"
  assert_root_side_stamp_matches_app "${ROOT_MNT}"
  assert_fast_boot_contract "${ROOT_MNT}"
  assert_headless_boot_config "${BOOT_MNT}"
  assert_hardware_watchdog "${ROOT_MNT}" "${BOOT_MNT}"
  assert_wheel_static_data_contract "${ROOT_MNT}"
  assert_packaged_ui_build_record "${ROOT_MNT}"
  assert_venv_slot_layout
  assert_baseline_firmware "${ROOT_MNT}"
  assert_hotspot_script
  assert_first_user
  assert_python_runtime
  assert_app_imports_from_its_wheel
  assert_server_starts
  assert_ssh_ready

  echo "=== Validated image: Python runtime, systemd units, root helpers ==="
  cat "${ROOT_MNT}/opt/VibeSensor/apps/server/.venv/.vibesensor-python-runtime.env"
  find "${ROOT_MNT}/etc/systemd/system" -maxdepth 1 -iname '*vibesensor*' -print
  ls -l "${ROOT_MNT}${ROOT_HELPER_DIR}"

  cleanup_mounts
  trap - EXIT
}
