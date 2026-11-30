#!/bin/sh
# Start a throwaway Perses on 127.0.0.1, run tests/test_perses_live.py against
# it, remove it again. Never point PERSES_URL at a Perses you use.
#   tests/perses-live.sh
set -eu
IMAGE="${PERSES_IMAGE:-persesdev/perses@sha256:549ed5cc23c95da5255d60b949c43547151a25c75408289ab676ea5dcfd0c1a0}"  # v0.55.0-rc.0
cd "$(dirname "$0")/.."
name="atmotube-perses-test-$$"
docker run -d --rm --name "$name" -p 127.0.0.1::8080 "$IMAGE" >/dev/null
trap 'docker rm -f "$name" >/dev/null 2>&1 || true' EXIT INT TERM
port=$(docker port "$name" 8080/tcp | head -n1 | sed 's/.*://')
url="http://127.0.0.1:$port"
i=0
until curl -fsS "$url/api/v1/health" >/dev/null 2>&1; do
  i=$((i + 1)); [ "$i" -lt 60 ] || { echo "Perses did not come up"; docker logs "$name" | tail -20; exit 1; }
  sleep 1
done
PERSES_URL="$url" python3 -m unittest -v tests.test_perses_live
