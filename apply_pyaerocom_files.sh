#!/usr/bin/env bash
# Copies the patched pyaerocom files (bucket support for ReadGridded/ReadMscwCtm) from
# ./pyaerocom_patched_files into a pyaerocom clone, checks for conflict markers and runs the EMEP reader tests.
# Usage: ./apply_pyaerocom_files.sh [-n] PYAEROCOM_CLONE [python_executable]
#   -n  dry run: only show which files differ, change nothing
# Originals are backed up to ${TMPDIR:-/tmp}/YYYY_MM_DD_HH_MM_SS_pyaerocom_backup before overwriting.
# Only safe if nobody else changed these files on your branch: check the dry run output first.
# Exit code: 0 on success, 1 if markers or tests fail, 2 on usage error.

##############################################
set -o errexit
set -o pipefail
set -o noclobber
set -o nounset
shopt -s nullglob

err() {
  echo "[$(date +'%Y-%m-%dT%H:%M:%S%z')]: $*" >&2
}

trap cleanup SIGINT SIGTERM ERR EXIT

cleanup() {
  trap - SIGINT SIGTERM ERR EXIT
}

##############################################
# Constants

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
declare -r SCRIPT_DIR
declare -r SOURCE_DIR="${SCRIPT_DIR}/pyaerocom_patched_files"
declare -ra FILES=(
  "pyaerocom/colocation/colocator.py"
  "pyaerocom/io/mscw_ctm/reader.py"
  "tests/io/mscw_ctm/test_reader.py"
)
declare -r TEST_FILE="tests/io/mscw_ctm/test_reader.py"

##############################################
# Main

main() {
  local dry_run=false
  if [[ "${1:-}" == "-n" ]]; then
    dry_run=true
    shift
  fi
  if [[ $# -lt 1 || $# -gt 2 ]]; then
    err "Usage: $0 [-n] PYAEROCOM_CLONE [python_executable]"
    exit 2
  fi

  local clone="${1%/}"
  local python_exe="${2:-python}"
  [[ -d "${SOURCE_DIR}" ]] || { err "Source folder not found: ${SOURCE_DIR}"; exit 2; }
  [[ -f "${clone}/${FILES[1]}" ]] || { err "${clone} does not look like a pyaerocom clone (no ${FILES[1]})"; exit 2; }

  local file
  echo "Files that differ between the patched version and ${clone}:"
  for file in "${FILES[@]}"; do
    if cmp -s "${SOURCE_DIR}/${file}" "${clone}/${file}"; then
      echo "  same:      ${file}"
    else
      echo "  different: ${file}"
    fi
  done
  if [[ "${dry_run}" == true ]]; then
    echo "Dry run: nothing changed"
    exit 0
  fi

  local backup_dir
  backup_dir="${TMPDIR:-/tmp}/$(date -u +'%Y_%m_%d_%H_%M_%S')_pyaerocom_backup"
  for file in "${FILES[@]}"; do
    mkdir -p "${backup_dir}/$(dirname "${file}")"
    cp "${clone}/${file}" "${backup_dir}/${file}"
    cp "${SOURCE_DIR}/${file}" "${clone}/${file}"
  done
  echo "Copied ${#FILES[@]} files into ${clone} (originals backed up in ${backup_dir})"

  if grep -rn '^<<<<<<<\|^>>>>>>>' "${clone}/pyaerocom" "${clone}/tests"; then
    err "Conflict markers found in the clone (listed above)"
    exit 1
  fi
  echo "No conflict markers found"

  echo "Running the EMEP reader tests"
  (cd "${clone}" && "${python_exe}" -m pytest "${TEST_FILE}" -q -o addopts="")
  echo "Done. Review with: git -C ${clone} diff --stat"
}

main "$@"
