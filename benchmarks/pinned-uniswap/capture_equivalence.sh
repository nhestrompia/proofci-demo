#!/usr/bin/env bash
# Read-only witness capture for the verifier's split behaviour-phase result.
# The check writes equivalence/result.json inside its ephemeral container; this
# poll copies that JSON out after Node writes it and before the container exits.
set -u

image=${1:?usage: capture_equivalence.sh IMAGE OUT LOG}
out=${2:?usage: capture_equivalence.sh IMAGE OUT LOG}
log=${3:?usage: capture_equivalence.sh IMAGE OUT LOG}
tmp="${out}.tmp"
deadline=$((SECONDS + 900))
rm -f "$tmp" "$out"
: > "$log"

valid_result() {
  python3 - "$1" <<'PY'
import json
import sys
try:
    with open(sys.argv[1], encoding="utf-8") as handle:
        data = json.load(handle)
except Exception:
    sys.exit(1)
phases = data.get("phases") or {}
ok = (isinstance(data.get("equivalence"), dict)
      and isinstance(data.get("broad"), dict)
      and isinstance(phases.get("required"), (int, float))
      and isinstance(phases.get("broad"), (int, float)))
sys.exit(0 if ok else 1)
PY
}

while [ "$SECONDS" -lt "$deadline" ]; do
  ids=$(docker ps --filter "ancestor=$image" --format '{{.ID}}' 2>/dev/null || true)
  for id in $ids; do
    if docker exec "$id" sh -c '
      for f in /tmp/proofci-*/equivalence/result.json; do
        if [ -f "$f" ]; then
          cat "$f"
          exit 0
        fi
      done
      exit 1
    ' > "$tmp" 2>/dev/null && valid_result "$tmp"; then
      mv "$tmp" "$out"
      printf 'captured equivalence/result.json from container %s at %s\n' "$id" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" >> "$log"
      exit 0
    fi
  done
  sleep 1
done

printf 'equivalence/result.json was not captured before the witness timeout\n' >> "$log"
exit 0
