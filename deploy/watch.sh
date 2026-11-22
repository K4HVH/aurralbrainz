#!/bin/sh
set -eu
STATUS_URL=${STATUS_URL:-https://data.aurral.org/_meta/status.json}
MAX_AGE_HOURS=${MAX_AGE_HOURS:-30}
finished=$(curl -fsS -m 30 -A aurral-data-watch "$STATUS_URL" | jq -r 'select(.status == "ok") | .finishedAt' 2>/dev/null || true)
age=$(( ($(date +%s) - ${finished:-0}) / 3600 ))
[ -n "$finished" ] && [ "$age" -le "$MAX_AGE_HOURS" ] && exit 0
if [ -n "$finished" ]; then
  message="The last good run finished ${age}h ago. Check the aurral-data-daily timer on the build host."
else
  message="$STATUS_URL shows no good run. Check the aurral-data-daily service on the build host."
fi
curl -fsS -m 15 "${GOTIFY_URL%/}/message" -H "X-Gotify-Key: $GOTIFY_TOKEN" \
  -F "title=AurralBrainz is stale" -F "message=$message" -F "priority=8" > /dev/null
