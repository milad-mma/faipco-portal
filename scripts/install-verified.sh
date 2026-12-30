#!/usr/bin/env bash
# Run from a trusted copy of the release. The digest must come from the approved handoff.
set -euo pipefail
expected=${1:-}
[[ "$expected" =~ ^[0-9a-f]{64}$ ]] || { echo "Expected approved SHA-256 as first argument" >&2; exit 2; }
shift
work=$(mktemp -d /tmp/faipco-bootstrap.XXXXXXXX)
trap 'rm -f -- "$work/install.sh"; rmdir -- "$work"' EXIT
if [[ "${1:-}" == --stdin ]]; then
  shift
  cat > "$work/install.sh"
else
  cat -- "$(dirname "$0")/../install.sh" > "$work/install.sh"
fi
actual=$(sha256sum "$work/install.sh" | cut -d' ' -f1)
[[ "$actual" == "$expected" ]] || { echo "Installer SHA-256 mismatch. Stopped before execution." >&2; exit 1; }
/bin/bash -n "$work/install.sh"
echo "Verified bootstrap_sha256=$actual"
if [[ "${1:-}" == --check-only ]]; then exit 0; fi
FAIPCO_APPROVED_INSTALLER_SHA256="$expected" /bin/bash "$work/install.sh" "$@"
