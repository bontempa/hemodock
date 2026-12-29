#!/bin/sh
set -eu
umask 077

if [ "$#" -ne 0 ]; then exec /app/hemodock "$@"; fi

token=${HEMODOCK_TOKEN_FILE:-/state/token}
if [ "$token" = /state/token ] && [ ! -e "$token" ] && [ ! -L "$token" ]; then
    /app/hemodock new-token "$token"
fi

# Do not use the upstream default Docker socket, even if one is present.
exec /app/hemodock --state /state --socket "${HEMODOCK_SOCKET:-/state/disabled-engine.sock}" \
    serve --bind 0.0.0.0 --port 9121 --token-file "$token"
