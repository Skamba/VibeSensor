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
  local venv_site_packages_glob="${root_mnt}/opt/VibeSensor/apps/server/.venv/lib/python*/site-packages/vibesensor/data"
  local venv_data_dir=""
  local first_vehicle_shard=""
  local candidate=""

  for candidate in ${venv_site_packages_glob}; do
    if [ -d "${candidate}" ]; then
      venv_data_dir="${candidate}"
      break
    fi
  done
  if [ -z "${venv_data_dir}" ]; then
    echo "Validation failed: missing site-packages/vibesensor/data directory under ${root_mnt}/opt/VibeSensor/apps/server/.venv"
    exit 1
  fi

  if [ ! -f "${venv_data_dir}/report_i18n.json" ]; then
    echo "Validation failed: missing ${venv_data_dir}/report_i18n.json"
    exit 1
  fi

  if [ ! -d "${venv_data_dir}/vehicle_configurations" ]; then
    echo "Validation failed: missing ${venv_data_dir}/vehicle_configurations"
    exit 1
  fi

  first_vehicle_shard="$(
    find "${venv_data_dir}/vehicle_configurations" -type f -name "*.json" -print -quit
  )"
  if [ -z "${first_vehicle_shard}" ]; then
    echo "Validation failed: no vehicle configuration shards found under ${venv_data_dir}/vehicle_configurations"
    exit 1
  fi

  if [ -d "${root_mnt}/opt/VibeSensor/apps/server/vibesensor" ]; then
    echo "Validation failed: source tree still present at ${root_mnt}/opt/VibeSensor/apps/server/vibesensor"
    exit 1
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
    if [ ! -x "${scripts_dir}/${script}" ]; then
      echo "Validation failed: missing executable ${scripts_dir}/${script}"
      exit 1
    fi
  done
  for unit in "${socket_unit}" "${helper_unit}" "${server_unit}"; do
    if [ ! -f "${unit}" ]; then
      echo "Validation failed: missing ${unit}"
      exit 1
    fi
  done
  if [ ! -L "${unit_dir}/sockets.target.wants/vibesensor-privileged.socket" ]; then
    echo "Validation failed: vibesensor-privileged.socket is not enabled in sockets.target"
    exit 1
  fi
  if [ "$(unit_value "${server_unit}" NoNewPrivileges)" != "true" ]; then
    echo "Validation failed: vibesensor.service must keep NoNewPrivileges=true"
    exit 1
  fi
  if [ "$(unit_value "${socket_unit}" ListenStream)" != "/run/vibesensor-privileged.sock" ] || \
    [ "$(unit_value "${socket_unit}" Accept)" != "yes" ] || \
    [ "$(unit_value "${socket_unit}" SocketMode)" != "0600" ]; then
    echo "Validation failed: vibesensor-privileged.socket must listen on /run/vibesensor-privileged.sock with Accept=yes and SocketMode=0600"
    exit 1
  fi
  if [ "$(unit_value "${socket_unit}" SocketUser)" != "$(unit_value "${server_unit}" User)" ]; then
    echo "Validation failed: vibesensor-privileged.socket SocketUser does not match the vibesensor.service User"
    exit 1
  fi
  if [ "$(unit_value "${helper_unit}" ExecStart)" != "/usr/bin/python3 -I ${ROOT_HELPER_DIR}/vibesensor_privileged_helper.py" ] || \
    [ "$(unit_value "${helper_unit}" StandardInput)" != "socket" ]; then
    echo "Validation failed: vibesensor-privileged@.service must run the installed helper script on the socket"
    exit 1
  fi
  if [ -e "${root_mnt}/etc/sudoers.d/vibesensor-update" ]; then
    echo "Validation failed: stale ${root_mnt}/etc/sudoers.d/vibesensor-update (sudo cannot work under NoNewPrivileges)"
    exit 1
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
      echo "Validation failed: ${what} runs ${path} from the service user's venv"
      exit 1
      ;;
    /*) ;;
    *)
      echo "Validation failed: ${what} runs relative path ${path}"
      exit 1
      ;;
  esac
  current="${path}"
  while true; do
    if [ ! -e "${root_mnt}${current}" ] && [ ! -L "${root_mnt}${current}" ]; then
      echo "Validation failed: ${what} runs missing ${current}"
      exit 1
    fi
    local component="${current}"
    while [ -n "${component}" ]; do
      mode="$(stat -c '%u %a' "${root_mnt}${component}")"
      if [ "${mode%% *}" != "${owner}" ] || \
        { [ ! -L "${root_mnt}${component}" ] && [ $((8#${mode##* } & 8#022)) -ne 0 ]; }; then
        echo "Validation failed: ${what} runs ${path}, but ${component} is writable by a non-root user (owner uid ${mode%% *}, mode ${mode##* })"
        exit 1
      fi
      component="${component%/*}"
    done
    if [ ! -L "${root_mnt}${current}" ]; then
      return 0
    fi
    hops=$((hops + 1))
    if [ "${hops}" -gt 8 ]; then
      echo "Validation failed: ${what} runs ${path} through too many symlinks"
      exit 1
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
            echo "Validation failed: ${name} runs Python as root without -I (isolated mode)"
            exit 1
          fi
          assert_root_owned_path "${root_mnt}" "${words[2]:-}" "${name}"
          ;;
        sh | bash)
          if [ "${words[1]:-}" != "-c" ]; then
            assert_root_owned_path "${root_mnt}" "${words[1]:-}" "${name}"
          elif [[ "${line}" == *"/opt/VibeSensor/"* ]]; then
            echo "Validation failed: ${name} runs an inline root shell command that uses the install tree"
            exit 1
          fi
          ;;
      esac
    done < <(grep -E '^Exec[A-Za-z]*=' "${unit}")
  done

  if [ ! -d "${release_helpers}" ]; then
    echo "Validation failed: missing ${release_helpers}"
    exit 1
  fi
  for helper in "${release_helpers}"/*; do
    if ! cmp -s "${helper}" "${root_mnt}${ROOT_HELPER_DIR}/${helper##*/}"; then
      echo "Validation failed: ${ROOT_HELPER_DIR}/${helper##*/} is not an installed copy of root-helpers/${helper##*/}"
      exit 1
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
  local candidate="" module="" expected="" actual=""

  for candidate in "${root_mnt}"/opt/VibeSensor/apps/server/.venv/lib/python*/site-packages/vibesensor/common/root_side.py; do
    if [ -f "${candidate}" ]; then
      module="${candidate}"
      break
    fi
  done
  if [ -z "${module}" ]; then
    echo "Validation failed: missing site-packages/vibesensor/common/root_side.py under ${root_mnt}/opt/VibeSensor/apps/server/.venv"
    exit 1
  fi
  expected="$(sed -n 's/^ROOT_SIDE_DIGEST: Final = "\([0-9a-f]\{64\}\)"$/\1/p' "${module}")"
  if [ ! -f "${stamp}" ]; then
    echo "Validation failed: missing ${ROOT_HELPER_DIR}/root-side.sha256 (install_systemd_units.sh did not finish)"
    exit 1
  fi
  actual="$(sha256sum <"${stamp}" | cut -c1-64)"
  if [ -z "${expected}" ] || [ "${actual}" != "${expected}" ]; then
    echo "Validation failed: installed root side digest ${actual} does not match the app's ROOT_SIDE_DIGEST ${expected:-(not found)}"
    exit 1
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
    echo "Validation failed: vibesensor.service must not wait for network-online.target"
    exit 1
  fi
  if [ -e "${root_mnt}/etc/cloud/cloud-init.disabled" ]; then
    echo "Validation failed: /etc/cloud/cloud-init.disabled is baked in; cloud-init must provision the first boot"
    exit 1
  fi
  if [ "$(unit_value "${unit_dir}/${off_unit}" ExecStart 2>/dev/null)" != "/usr/bin/touch /etc/cloud/cloud-init.disabled" ]; then
    echo "Validation failed: ${off_unit} must touch /etc/cloud/cloud-init.disabled"
    exit 1
  fi
  if [ ! -L "${unit_dir}/cloud-init.target.wants/${off_unit}" ]; then
    echo "Validation failed: ${off_unit} is not enabled in cloud-init.target"
    exit 1
  fi
}

# The server reports the packaged UI assets as verified only when the wheel's
# static/.vibesensor-ui-build.json names their hashes (app_artifacts.sh writes
# it with tools/build_ui_static.py, as the release build does).
assert_packaged_ui_build_record() {
  local root_mnt="$1"
  local candidate="" static_dir=""

  for candidate in "${root_mnt}"/opt/VibeSensor/apps/server/.venv/lib/python*/site-packages/vibesensor/static; do
    if [ -d "${candidate}" ]; then
      static_dir="${candidate}"
      break
    fi
  done
  if [ -z "${static_dir}" ]; then
    echo "Validation failed: missing site-packages/vibesensor/static under ${root_mnt}/opt/VibeSensor/apps/server/.venv"
    exit 1
  fi
  if ! "${VS_PYTHON_BIN:-python3}" "${REPO_ROOT}/tools/build_ui_static.py" --verify "${static_dir}"; then
    echo "Validation failed: packaged UI assets in ${static_dir} do not match their build record"
    exit 1
  fi
}

# VibeSensor is headless (no HDMI, no camera): the minimum GPU split and no KMS
# display driver leave the most RAM to Linux on a 512 MB Pi 3 A+. gpu_mem=16
# boots the cut-down GPU firmware, so it must be on the boot partition.
assert_headless_boot_config() {
  local boot_mnt="$1"
  local config_txt="${boot_mnt}/config.txt"
  local gpu_mem=""
  local firmware=""

  if [ ! -f "${config_txt}" ]; then
    echo "Validation failed: missing ${config_txt}"
    exit 1
  fi
  # The last gpu_mem that applies to every board ([all] or no filter) wins.
  gpu_mem="$(awk '
    /^\[/ {section = $0; next}
    /^gpu_mem=/ && (section == "" || section == "[all]") {value = substr($0, 9)}
    END {print value}
  ' "${config_txt}")"
  if [ "${gpu_mem%%[[:space:]]*}" != "16" ]; then
    echo "Validation failed: config.txt must set gpu_mem=16 for all boards (headless), got '${gpu_mem}'"
    exit 1
  fi
  if grep -Eq '^(dtoverlay=vc4-(f)?kms-v3d|max_framebuffers=)' "${config_txt}"; then
    echo "Validation failed: config.txt still enables the KMS display driver (dtoverlay=vc4-kms-v3d / max_framebuffers)"
    exit 1
  fi
  if grep -Eq '^camera_auto_detect=1' "${config_txt}"; then
    echo "Validation failed: config.txt still auto-detects cameras (camera_auto_detect=1)"
    exit 1
  fi
  for firmware in start_cd.elf fixup_cd.dat; do
    if [ ! -f "${boot_mnt}/${firmware}" ]; then
      echo "Validation failed: gpu_mem=16 needs ${firmware} on the boot partition"
      exit 1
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
  echo "Validation failed: ${problem}; first-boot flashing would require the online updater. Rebuild online, or set ALLOW_MISSING_BASELINE_FIRMWARE=1 for an offline build."
  exit 1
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
    echo "Validation failed: ${dropin} must set [Manager] RuntimeWatchdogSec to 1..15 s, got '${runtime}'"
    exit 1
  fi
  # The last dtparam=watchdog that applies to every board ([all] or no filter) wins.
  if [ -f "${config_txt}" ]; then
    watchdog="$(awk '
      /^\[/ {section = $0; next}
      /^dtparam=watchdog=/ && (section == "" || section == "[all]") {value = substr($0, 18)}
      END {print value}
    ' "${config_txt}")"
  fi
  if [ "${watchdog%%[[:space:]]*}" != "on" ]; then
    echo "Validation failed: config.txt must set dtparam=watchdog=on for all boards, got '${watchdog}'"
    exit 1
  fi
}

validate_image_artifact() {
  local FINAL_ARTIFACT="$1"
  local INSPECT_DIR="${OUT_DIR}/inspect"
  local INSPECT_IMG="${FINAL_ARTIFACT}"
  local MOUNT_DIR="${OUT_DIR}/mount"
  local BOOT_MNT="${MOUNT_DIR}/boot"
  local ROOT_MNT="${MOUNT_DIR}/root"
  local LOOP_DEV=""
  local RFKILL_PATH=""
  local BLUETOOTHCTL_PATH=""
  local SDPTOOL_PATH=""
  local IW_PATH=""
  local DNSMASQ_PATH=""
  local GPSD_PATH=""
  local OPENBLAS_LIB=""
  local ROOTFS_PYPROJECT=""
  local PYTHON_RUNTIME_INFO_PATH=""
  local RECORDED_SYSTEM_PYTHON=""
  local RECORDED_SYSTEM_PYTHON_VERSION=""
  local RECORDED_VENV_PYTHON=""
  local RECORDED_VENV_PYTHON_VERSION=""
  local RECORDED_SUPPORTED_PYTHON_FLOOR=""
  local ACTUAL_SUPPORTED_PYTHON_FLOOR=""
  local ACTUAL_VENV_PYTHON_VERSION=""
  local SHADOW_LINE=""
  local SHADOW_HASH=""
  local VENV_ROOT=""
  local ACTIVE_SLOT=""

  VALIDATED_IMAGE_PYTHON_VERSION=""
  VALIDATED_IMAGE_PYTHON_FLOOR=""

  mkdir -p "${INSPECT_DIR}"

  case "${FINAL_ARTIFACT}" in
    *.img)
      ;;
    *.img.xz)
      require_cmd xz
      INSPECT_IMG="${FINAL_ARTIFACT%.xz}"
      xz -dkf "${FINAL_ARTIFACT}"
      ;;
    *.zip)
      require_cmd unzip
      unzip -o "${FINAL_ARTIFACT}" -d "${INSPECT_DIR}" >/dev/null
      INSPECT_IMG="$(find "${INSPECT_DIR}" -maxdepth 1 -type f -name "*.img" | sort -r | head -n 1 || true)"
      if [ -z "${INSPECT_IMG}" ]; then
        echo "ZIP artifact did not contain an .img file: ${FINAL_ARTIFACT}"
        exit 1
      fi
      ;;
    *)
      echo "Unsupported artifact format: ${FINAL_ARTIFACT}"
      exit 1
      ;;
  esac

  if [ ! -f "${INSPECT_IMG}" ]; then
    echo "Inspection image does not exist: ${INSPECT_IMG}"
    exit 1
  fi

  mkdir -p "${BOOT_MNT}" "${ROOT_MNT}"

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
  trap cleanup_mounts EXIT

  LOOP_DEV="$(sudo losetup -Pf --show "${INSPECT_IMG}")"
  sudo mount "${LOOP_DEV}p1" "${BOOT_MNT}"
  sudo mount "${LOOP_DEV}p2" "${ROOT_MNT}"

  if [ ! -d "${ROOT_MNT}/opt/VibeSensor" ]; then
    echo "Validation failed: missing ${ROOT_MNT}/opt/VibeSensor"
    exit 1
  fi

  if [ ! -x "${ROOT_MNT}/usr/bin/nmcli" ]; then
    echo "Validation failed: missing executable ${ROOT_MNT}/usr/bin/nmcli"
    exit 1
  fi

  assert_rootfs_binary() {
    local name="$1"
    local path=""
    for candidate in "/usr/bin/${name}" "/usr/sbin/${name}" "/bin/${name}" "/sbin/${name}"; do
      if [ -x "${ROOT_MNT}${candidate}" ]; then
        path="${candidate}"
        break
      fi
    done
    if [ -z "${path}" ]; then
      echo "Validation failed: missing executable '${name}' in rootfs PATH locations"
      exit 1
    fi
    printf '%s\n' "${path}"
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
      echo "Validation failed: package '${pkg}' is not installed in image rootfs"
      exit 1
    fi
  }

  RFKILL_PATH="$(assert_rootfs_binary rfkill)"
  BLUETOOTHCTL_PATH="$(assert_rootfs_binary bluetoothctl)"
  SDPTOOL_PATH="$(assert_rootfs_binary sdptool)"
  IW_PATH="$(assert_rootfs_binary iw)"
  DNSMASQ_PATH="$(assert_rootfs_binary dnsmasq)"
  GPSD_PATH="$(assert_rootfs_binary gpsd)"
  USBMUXD_PATH="$(assert_rootfs_binary usbmuxd)"

  if [ ! -f "${ROOT_MNT}/etc/systemd/system/vibesensor-hotspot.service" ]; then
    echo "Validation failed: missing ${ROOT_MNT}/etc/systemd/system/vibesensor-hotspot.service"
    exit 1
  fi

  if [ ! -f "${ROOT_MNT}/usr/lib/systemd/system/bluetooth.service" ] && \
    [ ! -f "${ROOT_MNT}/lib/systemd/system/bluetooth.service" ]; then
    echo "Validation failed: missing bluetooth.service systemd unit in the image rootfs"
    exit 1
  fi

  assert_privileged_helper_contract "${ROOT_MNT}"
  assert_root_executes_only_root_owned_code "${ROOT_MNT}"
  assert_root_side_stamp_matches_app "${ROOT_MNT}"
  assert_fast_boot_contract "${ROOT_MNT}"
  assert_headless_boot_config "${BOOT_MNT}"
  assert_hardware_watchdog "${ROOT_MNT}" "${BOOT_MNT}"

  if ! grep -Fq 'rfkill unblock wifi || rfkill unblock all || true' \
    "${ROOT_MNT}/etc/systemd/system/vibesensor-hotspot.service"; then
    echo "Validation failed: hotspot service is missing the rfkill Wi-Fi preflight"
    exit 1
  fi

  if [ ! -f "${ROOT_MNT}/etc/systemd/system/vibesensor-hotspot-self-heal.service" ]; then
    echo "Validation failed: missing ${ROOT_MNT}/etc/systemd/system/vibesensor-hotspot-self-heal.service"
    exit 1
  fi

  # The journal must survive power cuts (apps/server/systemd/vibesensor-journald.conf).
  if [ "$(unit_value "${ROOT_MNT}/etc/systemd/journald.conf.d/90-vibesensor.conf" Storage 2>/dev/null)" != "persistent" ]; then
    echo "Validation failed: ${ROOT_MNT}/etc/systemd/journald.conf.d/90-vibesensor.conf must set Storage=persistent"
    exit 1
  fi

  if [ ! -f "${ROOT_MNT}/usr/lib/systemd/system/usbmuxd.service" ]; then
    echo "Validation failed: missing ${ROOT_MNT}/usr/lib/systemd/system/usbmuxd.service"
    exit 1
  fi

  if [ ! -f "${ROOT_MNT}/usr/lib/udev/rules.d/39-usbmuxd.rules" ]; then
    echo "Validation failed: missing ${ROOT_MNT}/usr/lib/udev/rules.d/39-usbmuxd.rules"
    exit 1
  fi

  if ! grep -q 'gpsdctl@%k.service' "${ROOT_MNT}/etc/udev/rules.d/61-vibesensor-gps.rules" 2>/dev/null; then
    echo "Validation failed: missing USB GPS hot-add rule ${ROOT_MNT}/etc/udev/rules.d/61-vibesensor-gps.rules"
    exit 1
  fi

  if [ "$(unit_value "${ROOT_MNT}/etc/systemd/system/vibesensor-hotspot-self-heal.service" ExecStart)" != \
    "/usr/bin/python3 -I ${ROOT_HELPER_DIR}/vibesensor_hotspot.py watchdog" ]; then
    echo "Validation failed: hotspot watchdog service must run ${ROOT_HELPER_DIR}/vibesensor_hotspot.py watchdog"
    exit 1
  fi

  if [ ! -d "${ROOT_MNT}/etc/vibesensor" ]; then
    echo "Validation failed: missing ${ROOT_MNT}/etc/vibesensor"
    exit 1
  fi

  assert_wheel_static_data_contract "${ROOT_MNT}"
  assert_packaged_ui_build_record "${ROOT_MNT}"

  ROOTFS_PYPROJECT="${ROOT_MNT}/opt/VibeSensor/apps/server/pyproject.toml"
  if [ ! -f "${ROOTFS_PYPROJECT}" ]; then
    echo "Validation failed: missing ${ROOTFS_PYPROJECT}"
    exit 1
  fi

  if [ ! -d "${ROOT_MNT}/var/log/wifi" ] && [ ! -f "${ROOT_MNT}/etc/tmpfiles.d/vibesensor-wifi.conf" ]; then
    echo "Validation failed: missing /var/log/wifi and /etc/tmpfiles.d/vibesensor-wifi.conf"
    exit 1
  fi

  if [ ! -f "${ROOT_MNT}/opt/VibeSensor/apps/server/.venv/bin/python3" ] && \
    [ ! -f "${ROOT_MNT}/opt/VibeSensor/apps/server/.venv/bin/python" ]; then
    echo "Validation failed: Python venv not built at ${ROOT_MNT}/opt/VibeSensor/apps/server/.venv/bin"
    exit 1
  fi

  # A/B venv slots: systemd paths route through .venv/bin -> current/bin -> slots/<version>/bin.
  VENV_ROOT="${ROOT_MNT}/opt/VibeSensor/apps/server/.venv"
  ACTIVE_SLOT="$(readlink "${VENV_ROOT}/current" || true)"
  if [ "$(readlink "${VENV_ROOT}/bin" || true)" != "current/bin" ] || [ "${ACTIVE_SLOT#slots/}" = "${ACTIVE_SLOT}" ]; then
    echo "Validation failed: ${VENV_ROOT} is not in the A/B slot layout (current -> slots/<version>, bin -> current/bin)"
    exit 1
  fi
  if [ ! -x "${VENV_ROOT}/${ACTIVE_SLOT}/bin/vibesensor-server.app" ] || \
    ! head -n 1 "${VENV_ROOT}/${ACTIVE_SLOT}/bin/vibesensor-server" | grep -q -- ' -IS$'; then
    echo "Validation failed: ${VENV_ROOT}/${ACTIVE_SLOT} is missing the boot-check launcher"
    exit 1
  fi

  assert_baseline_firmware "${ROOT_MNT}"

  assert_rootfs_package gpsd
  assert_rootfs_package bluez
  assert_rootfs_package pi-bluetooth
  assert_rootfs_package openssh-server
  assert_rootfs_package libopenblas0-pthread
  assert_rootfs_package libgfortran5
  assert_rootfs_package usbmuxd
  assert_rootfs_package python3-yaml
  assert_rootfs_package libimobiledevice-1.0-6

  if ! grep -R -n "ipheth" "${ROOT_MNT}/lib/modules"/*/modules.alias* "${ROOT_MNT}/lib/modules"/*/modules.builtin* >/dev/null 2>&1; then
    echo "Validation failed: kernel metadata does not advertise ipheth support"
    exit 1
  fi

  OPENBLAS_LIB="$(find "${ROOT_MNT}/usr/lib" -type f -name 'libopenblas*.so*' | head -n 1 || true)"
  if [ -z "${OPENBLAS_LIB}" ]; then
    echo "Validation failed: OpenBLAS runtime library not found in rootfs"
    exit 1
  fi

  run_qemu_chroot() {
    sudo cp /usr/bin/qemu-arm-static "${ROOT_MNT}/usr/bin/"
    sudo chroot "${ROOT_MNT}" /usr/bin/qemu-arm-static "$@"
  }

  PYTHON_RUNTIME_INFO_PATH="${ROOT_MNT}/opt/VibeSensor/apps/server/.venv/.vibesensor-python-runtime.env"
  if [ ! -f "${PYTHON_RUNTIME_INFO_PATH}" ]; then
    echo "Validation failed: missing ${PYTHON_RUNTIME_INFO_PATH}"
    exit 1
  fi

  RECORDED_SYSTEM_PYTHON="$(read_env_file_value "${PYTHON_RUNTIME_INFO_PATH}" "system_python" || true)"
  RECORDED_SYSTEM_PYTHON_VERSION="$(read_env_file_value "${PYTHON_RUNTIME_INFO_PATH}" "system_python_version" || true)"
  RECORDED_VENV_PYTHON="$(read_env_file_value "${PYTHON_RUNTIME_INFO_PATH}" "venv_python" || true)"
  RECORDED_VENV_PYTHON_VERSION="$(read_env_file_value "${PYTHON_RUNTIME_INFO_PATH}" "venv_python_version" || true)"
  RECORDED_SUPPORTED_PYTHON_FLOOR="$(read_env_file_value "${PYTHON_RUNTIME_INFO_PATH}" "supported_python_floor" || true)"

  if [ -z "${RECORDED_SYSTEM_PYTHON}" ] || [ -z "${RECORDED_SYSTEM_PYTHON_VERSION}" ] || \
    [ -z "${RECORDED_VENV_PYTHON}" ] || [ -z "${RECORDED_VENV_PYTHON_VERSION}" ] || \
    [ -z "${RECORDED_SUPPORTED_PYTHON_FLOOR}" ]; then
    echo "Validation failed: Python runtime metadata file is incomplete at ${PYTHON_RUNTIME_INFO_PATH}"
    exit 1
  fi

  ACTUAL_SUPPORTED_PYTHON_FLOOR="$(read_supported_python_floor_from_pyproject "${ROOTFS_PYPROJECT}" || true)"
  if [ -z "${ACTUAL_SUPPORTED_PYTHON_FLOOR}" ]; then
    echo "Validation failed: Could not determine supported Python floor from ${ROOTFS_PYPROJECT}"
    exit 1
  fi

  ACTUAL_VENV_PYTHON_VERSION="$(
    run_qemu_chroot /opt/VibeSensor/apps/server/.venv/bin/python -c '
import sys
print(f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}")
'
  )"

  if [ "${RECORDED_VENV_PYTHON}" != "/opt/VibeSensor/apps/server/.venv/bin/python" ]; then
    echo "Validation failed: recorded venv Python path ${RECORDED_VENV_PYTHON} does not match /opt/VibeSensor/apps/server/.venv/bin/python"
    exit 1
  fi

  if [ "${RECORDED_VENV_PYTHON_VERSION}" != "${ACTUAL_VENV_PYTHON_VERSION}" ]; then
    echo "Validation failed: recorded image Python version ${RECORDED_VENV_PYTHON_VERSION} does not match actual venv version ${ACTUAL_VENV_PYTHON_VERSION}"
    exit 1
  fi

  if [ "${RECORDED_SUPPORTED_PYTHON_FLOOR}" != "${ACTUAL_SUPPORTED_PYTHON_FLOOR}" ]; then
    echo "Validation failed: recorded Python floor ${RECORDED_SUPPORTED_PYTHON_FLOOR} does not match pyproject floor ${ACTUAL_SUPPORTED_PYTHON_FLOOR}"
    exit 1
  fi

  if ! python_version_meets_floor "${ACTUAL_VENV_PYTHON_VERSION}" "${ACTUAL_SUPPORTED_PYTHON_FLOOR}"; then
    echo "Validation failed: image runtime Python ${ACTUAL_VENV_PYTHON_VERSION} does not satisfy supported floor >=${ACTUAL_SUPPORTED_PYTHON_FLOOR}"
    exit 1
  fi

  VALIDATED_IMAGE_PYTHON_VERSION="${ACTUAL_VENV_PYTHON_VERSION}"
  VALIDATED_IMAGE_PYTHON_FLOOR="${ACTUAL_SUPPORTED_PYTHON_FLOOR}"

  if ! run_qemu_chroot /opt/VibeSensor/apps/server/.venv/bin/python -c '
import vibesensor.updates.firmware.firmware_cache
print("FIRMWARE_CACHE_MODULE_OK")
'; then
    echo "Validation failed: firmware_cache module not importable in target rootfs"
    exit 1
  fi

  # The installed app must find its UI and build record where the release smoke expects them.
  if ! run_qemu_chroot /opt/VibeSensor/apps/server/.venv/bin/python -c '
from vibesensor.updates.releases.release_validation import validate_packaged_static_assets
print(validate_packaged_static_assets())
'; then
    echo "Validation failed: the installed app does not find its packaged UI assets and build record"
    exit 1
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
]
for mod in mods:
    importlib.import_module(mod)
print("IMPORT_VALIDATION_OK")
PY
  then
    echo "Validation failed: Python import smoke test failed in ARM chroot"
    exit 1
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
    echo "Validation failed: vibesensor is not imported from site-packages wheel install"
    exit 1
  fi

  if run_qemu_chroot /bin/bash -lc '
ls /opt/VibeSensor/apps/server/.venv/lib/python*/site-packages/__editable__.vibesensor-*.pth >/dev/null 2>&1
'; then
    echo "Validation failed: editable install marker found; expected wheel-first runtime"
    exit 1
  fi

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
    echo "Validation failed: vibesensor-server startup smoke failed in ARM chroot"
    exit 1
  fi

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
    echo "Validation failed: sshd first-boot readiness test failed"
    exit 1
  fi

  if grep -n "apt-get" "${ROOT_MNT}${ROOT_HELPER_DIR}/hotspot_nmcli.sh" >/dev/null 2>&1; then
    echo "Validation failed: hotspot script still contains apt-get"
    exit 1
  fi

  if ! grep -n "/var/log/wifi" "${ROOT_MNT}${ROOT_HELPER_DIR}/hotspot_nmcli.sh" >/dev/null 2>&1; then
    echo "Validation failed: hotspot script does not reference /var/log/wifi"
    exit 1
  fi

  if [ ! -f "${ROOT_MNT}/etc/NetworkManager/conf.d/99-vibesensor-dnsmasq.conf" ]; then
    echo "Validation failed: missing ${ROOT_MNT}/etc/NetworkManager/conf.d/99-vibesensor-dnsmasq.conf"
    exit 1
  fi

  # Captive portal: the hotspot script writes the AP-only dnsmasq entry that
  # the root-side hotspot helper exports for the OS connectivity-probe hosts.
  if ! grep -n "dnsmasq-shared.d/vibesensor-captive-portal.conf" \
    "${ROOT_MNT}${ROOT_HELPER_DIR}/hotspot_nmcli.sh" >/dev/null 2>&1; then
    echo "Validation failed: hotspot script does not write the captive-portal dnsmasq entry"
    exit 1
  fi
  if ! run_qemu_chroot /usr/bin/python3 -I "${ROOT_HELPER_DIR}/vibesensor_hotspot.py" config /etc/vibesensor/config.yaml \
    | grep -E "^CAPTIVE_DNS_ADDRESS=/connectivitycheck\.gstatic\.com/.*/captive\.apple\.com/.*/10\.4\.0\.1$" \
    >/dev/null; then
    echo "Validation failed: the root-side hotspot helper does not export the captive-portal probe hosts"
    exit 1
  fi

  if [ -f "${ROOT_MNT}/etc/xdg/autostart/piwiz.desktop" ]; then
    echo "Validation failed: first-boot user wizard still present (${ROOT_MNT}/etc/xdg/autostart/piwiz.desktop)"
    exit 1
  fi

  if ! grep -E "^${VS_FIRST_USER_NAME}:" "${ROOT_MNT}/etc/passwd" >/dev/null 2>&1; then
    echo "Validation failed: expected user '${VS_FIRST_USER_NAME}' missing from /etc/passwd"
    exit 1
  fi

  if [ ! -f "${ROOT_MNT}/etc/ssh/sshd_config.d/99-vibesensor-password-auth.conf" ]; then
    echo "Validation failed: missing SSH password-auth drop-in"
    exit 1
  fi

  if ! grep -Eq '^PasswordAuthentication[[:space:]]+yes$' "${ROOT_MNT}/etc/ssh/sshd_config.d/99-vibesensor-password-auth.conf"; then
    echo "Validation failed: SSH password auth drop-in does not enable PasswordAuthentication"
    exit 1
  fi

  if [ ! -L "${ROOT_MNT}/etc/systemd/system/multi-user.target.wants/ssh.service" ]; then
    echo "Validation failed: ssh.service is not enabled in multi-user.target"
    exit 1
  fi

  if [ -L "${ROOT_MNT}/etc/systemd/system/ssh.service" ] && \
    [ "$(readlink "${ROOT_MNT}/etc/systemd/system/ssh.service")" = "/dev/null" ]; then
    echo "Validation failed: ssh.service is masked"
    exit 1
  fi

  # The supported contract is ssh.service enablement plus the drop-in below.
  # Trixie no longer guarantees a standalone regenerate_ssh_host_keys symlink.
  if [ ! -f "${ROOT_MNT}/etc/systemd/system/ssh.service.d/10-vibesensor-hostkeys.conf" ]; then
    echo "Validation failed: missing ssh host-key bootstrap drop-in"
    exit 1
  fi

  if ! grep -Fq 'ssh-keygen -A' "${ROOT_MNT}/etc/systemd/system/ssh.service.d/10-vibesensor-hostkeys.conf"; then
    echo "Validation failed: ssh host-key bootstrap drop-in does not generate host keys"
    exit 1
  fi

  SHADOW_LINE="$(sudo grep -E "^${VS_FIRST_USER_NAME}:" "${ROOT_MNT}/etc/shadow" || true)"
  SHADOW_HASH="$(printf '%s\n' "${SHADOW_LINE}" | cut -d: -f2)"
  if [ -z "${SHADOW_HASH}" ] || [ "${SHADOW_HASH}" = "*" ] || [ "${SHADOW_HASH}" = "!" ]; then
    echo "Validation failed: first user '${VS_FIRST_USER_NAME}' has no usable password hash"
    exit 1
  fi

  require_cmd perl
  if ! perl -e '
my ($plain, $shadow_hash) = @ARGV;
exit(crypt($plain, $shadow_hash) eq $shadow_hash ? 0 : 1);
' "${VS_FIRST_USER_PASS}" "${SHADOW_HASH}"
  then
    echo "Validation failed: first user password hash does not match VS_FIRST_USER_PASS"
    exit 1
  fi

  echo "=== Validation: /opt/VibeSensor exists ==="
  ls -la "${ROOT_MNT}/opt/VibeSensor" | head -n 20

  echo "=== Validation: nmcli + rfkill + bluetoothctl + sdptool + iw + dnsmasq + gpsd + usbmuxd binaries ==="
  ls -l "${ROOT_MNT}/usr/bin/nmcli" "${ROOT_MNT}${RFKILL_PATH}" "${ROOT_MNT}${BLUETOOTHCTL_PATH}" "${ROOT_MNT}${SDPTOOL_PATH}" "${ROOT_MNT}${IW_PATH}" "${ROOT_MNT}${DNSMASQ_PATH}" "${ROOT_MNT}${GPSD_PATH}" "${ROOT_MNT}${USBMUXD_PATH}"

  echo "=== Validation: usbmuxd service + udev rule ==="
  ls -l "${ROOT_MNT}/usr/lib/systemd/system/usbmuxd.service" "${ROOT_MNT}/usr/lib/udev/rules.d/39-usbmuxd.rules"

  echo "=== Validation: privileged helper (updater + Bluetooth OBD) ==="
  ls -l "${ROOT_MNT}${ROOT_HELPER_DIR}" \
    "${ROOT_MNT}/etc/systemd/system/vibesensor-privileged.socket"
  grep -n '^ListenStream=\|^SocketUser=\|^SocketMode=' "${ROOT_MNT}/etc/systemd/system/vibesensor-privileged.socket"

  echo "=== Validation: vibesensor systemd units ==="
  find "${ROOT_MNT}/etc/systemd/system" -maxdepth 1 -iname '*vibesensor*' -print || true

  echo "=== Validation: first user preconfigured, wizard disabled ==="
  grep -n "^${VS_FIRST_USER_NAME}:" "${ROOT_MNT}/etc/passwd"
  if [ -f "${ROOT_MNT}/etc/xdg/autostart/piwiz.desktop" ]; then
    echo "ERROR: piwiz.desktop present"
    exit 1
  else
    echo "OK: piwiz.desktop absent"
  fi

  echo "=== Validation: /etc/vibesensor ==="
  ls -la "${ROOT_MNT}/etc/vibesensor"

  echo "=== Validation: SSH auth configuration ==="
  cat "${ROOT_MNT}/etc/ssh/sshd_config.d/99-vibesensor-password-auth.conf"

  echo "=== Validation: /var/log/wifi or tmpfiles ==="
  if [ -d "${ROOT_MNT}/var/log/wifi" ]; then
    ls -ld "${ROOT_MNT}/var/log/wifi"
  fi
  if [ -f "${ROOT_MNT}/etc/tmpfiles.d/vibesensor-wifi.conf" ]; then
    cat "${ROOT_MNT}/etc/tmpfiles.d/vibesensor-wifi.conf"
  fi

  echo "=== Validation: NetworkManager conf.d drop-in ==="
  cat "${ROOT_MNT}/etc/NetworkManager/conf.d/99-vibesensor-dnsmasq.conf"

  echo "=== Validation: Python venv ==="
  ls -la "${ROOT_MNT}/opt/VibeSensor/apps/server/.venv/bin/python"* || true

  echo "=== Validation: embedded Python runtime ==="
  cat "${PYTHON_RUNTIME_INFO_PATH}"
  echo "validated_venv_python_version=${VALIDATED_IMAGE_PYTHON_VERSION}"
  echo "validated_supported_python_floor=>=${VALIDATED_IMAGE_PYTHON_FLOOR}"

  echo "=== Validation: OpenBLAS runtime ==="
  echo "${OPENBLAS_LIB}"

  echo "=== Validation: hotspot script has no apt-get ==="
  if grep -n "apt-get" "${ROOT_MNT}${ROOT_HELPER_DIR}/hotspot_nmcli.sh"; then
    echo "ERROR: found apt-get in hotspot script"
    exit 1
  else
    echo "OK: no apt-get found"
  fi

  echo "=== Validation: headless boot config ==="
  grep -En '^#?(gpu_mem|camera_auto_detect|dtoverlay=vc4|max_framebuffers)' "${BOOT_MNT}/config.txt" || true

  echo "=== Validation: hotspot script references /var/log/wifi ==="
  grep -n "/var/log/wifi" "${ROOT_MNT}${ROOT_HELPER_DIR}/hotspot_nmcli.sh"

  cleanup_mounts
  trap - EXIT
}
