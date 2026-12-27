#!/usr/bin/env bash
# run.sh <database> [version to compare with] [number of plays] [path ...]. See README.md.
set -euo pipefail
[ $# -ge 1 ] && [ -f "$1" ] || { sed -n '2s/^# *//p' "$0" >&2; exit 2; }
source=$(cd "$(dirname "$1")" && pwd)/$(basename "$1")
base=${2:-origin/main} plays=${3:-100000}
paths=("${@:4}")

root=$(cd "$(dirname "$0")/../.." && pwd)
tools=$root/tools/bench work=$root/build/bench
emby_port=18096
cd "$root"
uv sync --quiet --locked --extra dev
bin=$root/.venv/bin

for port in $emby_port 18201 18202 18203 18204; do
    ! lsof -tiTCP:$port -sTCP:LISTEN >/dev/null || { echo "port $port is in use" >&2; exit 1; }
done
rm -rf "$work"; mkdir -p "$work/old"
git archive "$base" | tar x -C "$work/old"
"$bin/python" "$tools/make_db.py" "$source" "$work" "$plays"

pids=()
# -9, because a server in a deadlock does not react to anything else
trap 'kill -9 "${pids[@]}" 2>/dev/null || true' EXIT
serve() { # <source directory> <database> <port>
    local run=$work/$3
    mkdir -p "$run"; cp "$work/$2.db" "$run/empulse.db"
    # Its own directory, so that neither the .env nor the databases of the checkout are used
    (cd "$run" && exec env EMBY_URL=http://127.0.0.1:$emby_port EMBY_API_KEY=fake \
        DB_PATH="$run/empulse.db" AUTH_PASSWORD=bench SECRET_KEY=benchbenchbench \
        DISABLE_UPDATE_CHECK=1 API_RATE_LIMIT_PER_MINUTE=100000000 PYTHONPATH="$1" \
        "$bin/uvicorn" empulse.app:create_app --factory --port "$3" --log-level warning) >"$run/log" 2>&1 &
    pids+=($!)
}
"$bin/uvicorn" --app-dir "$tools" fake_emby:app --port $emby_port --log-level warning >"$work/emby.log" 2>&1 &
pids+=($!)
serve "$work/old" small 18201; serve "$root" small 18202
serve "$work/old" big 18203;   serve "$root" big 18204
for port in 18201 18202 18203 18204; do
    curl --silent --fail --output /dev/null --retry 30 --retry-delay 1 --retry-all-errors \
        "http://127.0.0.1:$port/login" || { tail "$work/$port/log" >&2; exit 1; }
done

status=0
echo "== same answers as $base?"
"$bin/python" "$tools/compare.py" 18201 18202 "$work" || status=1
echo "== load, $base, then this checkout"
# Only now, because each server records the streams with its own times
curl --silent --output /dev/null "http://127.0.0.1:$emby_port/_streams?n=3"
for port in 18203 18204; do "$bin/python" "$tools/load.py" $port 5 "$work/$port/empulse.db" ${paths[@]+"${paths[@]}"} || status=1; done
exit $status
