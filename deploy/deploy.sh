#!/bin/sh
set -eu

# Finn runs this on fe-pro, as himself, after the branch has been merged to
# main and pushed -- that's the Verify finish-up's job, not this script's:
#   /srv/stacks/switchyard/repo/deploy/deploy.sh
# No ssh: it runs where the stack is. No backup is pulled anywhere: backups
# stay on fe-pro's OS drive (/var/backups/switchyard, Finn 2026-11-30).

REPO="/srv/stacks/switchyard/repo"
COMPOSE="$REPO/deploy/docker-compose.yml"
HEALTH_URL="http://127.0.0.1:45650/health"
HEALTH_CODE="200"

echo "deploy.sh: pulling latest"
git -C "$REPO" pull --ff-only

echo "deploy.sh: rebuilding and restarting the container"
docker compose -f "$COMPOSE" up -d --build

echo "deploy.sh: waiting for the health check"
# `up -d` returns as soon as the container is *created*, not when the server
# is listening, so this retries for up to 30s. The health target must do no
# work and make no outbound request -- a health check that spent an API call
# or triggered a recompute every time would be worse than none.
healthy=0
i=1
while [ "$i" -le 30 ]; do
    code="$(curl -s -o /dev/null -w '%{http_code}' "$HEALTH_URL" 2>/dev/null || true)"
    if [ "$code" = "$HEALTH_CODE" ]; then
        healthy=1
        break
    fi
    sleep 1
    i=$((i + 1))
done

if [ "$healthy" != "1" ]; then
    echo "deploy.sh: health check failed -- $HEALTH_URL did not return $HEALTH_CODE within 30s" >&2
    exit 1
fi

echo "deploy.sh: healthy"
