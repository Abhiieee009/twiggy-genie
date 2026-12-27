#!/bin/sh
set -eu
unset DATABASE_URL POSTGRES_URL VERCEL
export PORT=8197 DB=$(mktemp)
export TWIGGY_TEST_DB="$DB"
uvicorn app:api --port "$PORT" >/tmp/twiggy-test-$$.log 2>&1 &
pid=$!
trap 'kill "$pid" || true; rm -f "$DB"' EXIT
for i in $(seq 1 50);do curl -sf "http://127.0.0.1:$PORT/health" >/dev/null && break; sleep .2;done
"$@" || { tail -35 /tmp/twiggy-test-$$.log; exit 1; }
