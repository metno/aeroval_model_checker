#!/usr/bin/env bash
# Run this on the LAPTOP: pulls only the project code from the VM with rsync.
# Usage: ./sync_from_vm.sh [-n] [vm_host] [remote_dir] [local_dir]
#   vm_host defaults to $VM_KI_IP, defined in ~/.config/ki_utvikling_ip.dat (same as for ssh)
#   -n  dry run: only list what would be transferred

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

declare -r VM_CONFIG_FILE="${HOME}/.config/ki_utvikling_ip.dat"
declare -r DEFAULT_REMOTE_DIR="/tmp/copilot/model_checker/aeroval_model_checker/"
declare -r DEFAULT_LOCAL_DIR="./aeroval_model_checker/"

# Everything that is not project code: environments, caches, logs, reports, git data
declare -ra EXCLUDES=(
  ".venv/"
  "venv/"
  "__pycache__/"
  "*.pyc"
  "*.egg-info/"
  ".pytest_cache/"
  ".mypy_cache/"
  ".ruff_cache/"
  ".complexipy_cache/"
  "logs/"
  "reports/"
  "tmp/"
  "*.tmp"
  "*.log"
  "*.log.*"
  ".git/"
)

##############################################
# Main

main() {
  local dry_run=()
  if [[ "${1:-}" == "-n" ]]; then
    dry_run=(--dry-run)
    shift
  fi

  if [[ $# -gt 3 ]]; then
    err "Usage: $0 [-n] [vm_host] [remote_dir] [local_dir]"
    exit 1
  fi

  local vm_host="${1:-}"
  if [[ -z "${vm_host}" ]]; then
    [[ -f "${VM_CONFIG_FILE}" ]] || { err "No vm_host given and ${VM_CONFIG_FILE} not found"; exit 1; }
    # shellcheck source=/dev/null
    source "${VM_CONFIG_FILE}"
    vm_host="${VM_KI_IP:-}"
    [[ -n "${vm_host}" ]] || { err "VM_KI_IP not set by ${VM_CONFIG_FILE}"; exit 1; }
  fi
  local remote_dir="${2:-${DEFAULT_REMOTE_DIR}}"
  local local_dir="${3:-${DEFAULT_LOCAL_DIR}}"
  # trailing slash: copy the directory contents, not the directory itself
  remote_dir="${remote_dir%/}/"
  local_dir="${local_dir%/}/"

  command -v rsync >/dev/null || { err "rsync not found"; exit 1; }
  [[ ${#dry_run[@]} -gt 0 ]] || mkdir -p "${local_dir}"

  local exclude_args=()
  local pattern
  for pattern in "${EXCLUDES[@]}"; do
    exclude_args+=(--exclude "${pattern}")
  done

  echo "Syncing ${vm_host}:${remote_dir} -> ${local_dir} ${dry_run[*]:-}"
  # no --delete: never removes anything on the laptop
  rsync --archive --compress --human-readable --itemize-changes --update \
    "${dry_run[@]}" "${exclude_args[@]}" \
    "${vm_host}:${remote_dir}" "${local_dir}"
  echo "Done"
}

main "$@"
