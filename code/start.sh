#!/bin/bash
# Web UI and background worker. If either stops, the container stops and is restarted.
export LC_ALL=C.UTF-8
export LANG=C.UTF-8
cd "$(dirname "$0")"

python3 -c 'import store; store.init()' || exit 1

python3 -u worker.py &
# Uploads can take many minutes, so there is no request timeout.
gunicorn --bind 0.0.0.0:8080 --workers 1 --threads 8 --timeout 0 start:app &

trap 'kill $(jobs -p) 2>/dev/null' TERM INT
wait -n
status=$?
kill $(jobs -p) 2>/dev/null
exit $status
