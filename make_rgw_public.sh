#!/usr/bin/env bash
# Makes a Ceph RGW bucket publicly readable (anonymous list + read) with an s3cmd bucket policy.
# Needs s3cmd configured with the bucket OWNER's keys (e.g. ~/.s3cfg for rgw.met.no); no keys are stored here.
# Usage: ./make_rgw_public.sh [-n] TENANT BUCKET [s3cmd_config_file]
#   -n  dry run: only print the policy, change nothing
# Example: ./make_rgw_public.sh 6f4fcddae54549dbbe12044fa1dfda7c my-aeroval.emep
# Afterwards it runs ./check_rgw_public.sh on the bucket to verify the result.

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

declare -r RGW_HOST="${RGW_HOST:-rgw.met.no}"
declare -r SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

##############################################
# Main

main() {
  local dry_run=false
  if [[ "${1:-}" == "-n" ]]; then
    dry_run=true
    shift
  fi
  if [[ $# -lt 2 || $# -gt 3 ]]; then
    err "Usage: $0 [-n] TENANT BUCKET [s3cmd_config_file]"
    exit 2
  fi

  local tenant="$1"
  local bucket="$2"
  local s3cmd_args=()
  if [[ -n "${3:-}" ]]; then
    [[ -f "$3" ]] || { err "s3cmd config file not found: $3"; exit 2; }
    s3cmd_args=(--config "$3")
  fi

  local arn="arn:aws:s3::${tenant}:${bucket}"
  local policy_file
  policy_file="$(mktemp)"
  trap 'rm -f "${policy_file}"; trap - SIGINT SIGTERM ERR EXIT' SIGINT SIGTERM ERR EXIT

  cat >| "${policy_file}" <<EOF
{
  "Version": "2012-10-17",
  "Statement": [{
    "Sid": "PublicRead",
    "Effect": "Allow",
    "Principal": "*",
    "Action": ["s3:GetObject", "s3:ListBucket"],
    "Resource": ["${arn}", "${arn}/*"]
  }]
}
EOF

  echo "Policy for s3://${bucket} (tenant ${tenant}):"
  cat "${policy_file}"
  if [[ "${dry_run}" == true ]]; then
    echo "Dry run: nothing changed"
    exit 0
  fi

  command -v s3cmd >/dev/null || { err "s3cmd not found (pip install s3cmd)"; exit 2; }
  s3cmd "${s3cmd_args[@]}" setpolicy "${policy_file}" "s3://${bucket}"
  echo "Policy applied. Verifying anonymous access:"
  "${SCRIPT_DIR}/check_rgw_public.sh" "https://${RGW_HOST}/${tenant}:${bucket}"
}

main "$@"
