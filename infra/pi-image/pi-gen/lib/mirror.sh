# Fast HTTP mirrors first: the HTTPS archive endpoint has intermittently broken
# TLS connections while GitHub-hosted runners fetched large package sets from it.
RASPBIAN_MIRROR_FALLBACKS=(
  "http://raspbian.raspberrypi.com/raspbian/"
  "http://mirror.init7.net/raspbian/raspbian/"
  "http://mirrors.ustc.edu.cn/raspbian/raspbian/"
  "http://ftp.halifax.rwth-aachen.de/raspbian/raspbian/"
  "http://mirror.ox.ac.uk/sites/archive.raspbian.org/archive/raspbian/"
  "https://archive.raspbian.org/raspbian/"
)

# Prints RASPBIAN_MIRROR when it is set, else the first fallback, that answers.
select_raspbian_mirror() {
  local -a candidates=("${RASPBIAN_MIRROR_FALLBACKS[@]}")
  local candidate=""

  if [ -n "${RASPBIAN_MIRROR}" ]; then
    candidates=("${RASPBIAN_MIRROR%/}/")
  fi
  for candidate in "${candidates[@]}"; do
    if curl -fsI --max-time 10 "${candidate}dists/trixie/Release" >/dev/null 2>&1; then
      printf '%s\n' "${candidate}"
      return 0
    fi
  done
  echo "No reachable Raspbian mirror among: ${candidates[*]}" >&2
  exit 1
}
