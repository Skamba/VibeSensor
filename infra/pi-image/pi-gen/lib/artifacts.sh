# pi-gen exports one image_<date>-<IMG_NAME><IMG_SUFFIX>.zip holding the .img;
# the date makes the newest one sort last.
newest_image_artifact() {
  find "$1" -maxdepth 1 -type f -name "image_*${IMG_SUFFIX}*.zip" | sort | tail -n 1
}

# Removes the images of earlier builds, with their metadata, from OUT_DIR.
prune_old_artifacts() {
  local keep_file="$1"
  local keep_version_info="$2"

  find "${OUT_DIR}" -maxdepth 1 -type f \
    \( -name "*${IMG_SUFFIX}*.zip" -o -name "*${IMG_SUFFIX}*.version.txt" \) \
    ! -path "${keep_file}" ! -path "${keep_version_info}" -delete
}

write_version_info() {
  local version_info_file="$1"
  local final_artifact="$2"
  local build_git_sha=""

  build_git_sha="$(git -C "${REPO_ROOT}" rev-parse --short=12 HEAD)"
  {
    echo "vibesensor_image_version=$(date -u +%Y%m%dT%H%M%SZ)-g${build_git_sha}"
    echo "git_sha=${build_git_sha}"
    echo "git_branch=$(git -C "${REPO_ROOT}" rev-parse --abbrev-ref HEAD)"
    echo "source_artifact=$(basename "${final_artifact}")"
  } >"${version_info_file}"
}
