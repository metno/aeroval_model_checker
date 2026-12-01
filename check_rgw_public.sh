#!/usr/bin/env bash
# Checks whether a Ceph RGW bucket is public: anonymous listing and anonymous reading of one object.
# Usage: ./check_rgw_public.sh https://host/tenant:bucket[/prefix]
# Exit code: 0 if anonymous listing and reading both work, 1 otherwise (2 on usage error).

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

declare -r CURL_TIMEOUT_SECONDS=30

##############################################
# Main

main() {
  if [[ $# -ne 1 || "${1}" != http* ]]; then
    err "Usage: $0 https://host/tenant:bucket[/prefix]"
    exit 2
  fi
  command -v curl >/dev/null || { err "curl not found"; exit 2; }

  local url="${1%/}"
  local list_body list_status read_status key

  list_body="$(mktemp)"
  # shellcheck disable=SC2064
  trap "rm -f '${list_body}'; trap - SIGINT SIGTERM ERR EXIT" SIGINT SIGTERM ERR EXIT

  list_status="$(curl -s --max-time "${CURL_TIMEOUT_SECONDS}" -o "${list_body}" -w '%{http_code}' "${url}?max-keys=1")"
  echo "list (anonymous): HTTP ${list_status}"
  if [[ "${list_status}" != "200" ]]; then
    echo "Result: NOT public (anonymous listing denied)"
    exit 1
  fi

  key="$(grep -o '<Key>[^<]*</Key>' "${list_body}" | head -n 1 | sed 's/<[^>]*>//g' || true)"
  if [[ -z "${key}" ]]; then
    echo "Result: listing works but the bucket/prefix has no objects, so reading could not be tested"
    exit 1
  fi

  read_status="$(curl -s --max-time "${CURL_TIMEOUT_SECONDS}" -o /dev/null -w '%{http_code}' "${url}/${key}")"
  echo "read (anonymous): HTTP ${read_status} for ${key}"
  if [[ "${read_status}" == "200" ]]; then
    echo "Result: PUBLIC (listing and reading both work)"
    exit 0
  fi
  echo "Result: NOT fully public: listing works, reading is denied (missing s3:GetObject permission?)"
  exit 1
}

main "$@"
