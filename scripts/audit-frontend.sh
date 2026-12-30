#!/usr/bin/env bash
# Release check only. Never install, rewrite the lockfile or run lifecycle scripts.
set -euo pipefail
cd "$(dirname "$0")/../frontend"
[[ -s package-lock.json ]] || { echo "Missing frontend lockfile" >&2; exit 2; }
report=$(mktemp)
trap 'rm -f -- "$report"' EXIT
rc=0
npm audit --package-lock-only --include=dev --ignore-scripts --audit-level=high --json \
  --fetch-retries=1 --fetch-retry-mintimeout=1000 --fetch-timeout=20000 >"$report" || rc=$?
python3 - "$report" "$rc" <<'PY'
import json, sys
try:
    with open(sys.argv[1]) as f:
        report = json.load(f)
    counts = report["metadata"]["vulnerabilities"]
    levels = ("info", "low", "moderate", "high", "critical")
    if report.get("error") or not all(type(counts[k]) is int and counts[k] >= 0 for k in levels):
        raise ValueError()
    print("npm audit:", " ".join(f"{k}={counts[k]}" for k in levels))
    for name, item in sorted(report["vulnerabilities"].items()):
        print(item["severity"], name, item.get("range", ""))
    if counts["critical"] + counts["high"]:
        sys.exit(1)
    if int(sys.argv[2]):
        raise ValueError()
except (ValueError, KeyError, TypeError, AttributeError, OSError):
    print("npm audit incomplete - check registry access and lockfile", file=sys.stderr)
    sys.exit(2)
PY
