#!/usr/bin/env bash
# Builds the stack, drops an RGB GeoTIFF and a DEM into the maps folder and
# fetches their tiles through Caddy. Uses its own project name, ports, folder and
# image tag, and removes what it started.
set -euo pipefail

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
work="$(mktemp -d)"
project="mapserver-e2e-$$"
export MAPSERVER_IMAGE="mapserver-e2e:$$"
export HTTP_PORT="${E2E_HTTP_PORT:-18480}" HTTPS_PORT="${E2E_HTTPS_PORT:-18443}"
export ADMIN_PASSWORD="e2e-password" SCAN_INTERVAL=5
export PUBLIC_HOSTNAME="" OLLEBO_SERVER_ID="" OLLEBO_KEY="" TERRACOTTA_PUBLIC_URL=""

cp -r "$repo"/{code,Dockerfile_build,Caddyfile,docker-compose.yaml,.dockerignore} "$work/"
mkdir -p "$work"/{maps,cogs,db}
cd "$work"
compose() { docker compose -p "$project" --project-directory "$work" -f "$work/docker-compose.yaml" "$@"; }

cleanup() {
  status=$?
  if [[ $status -ne 0 ]]; then compose logs --tail 80 || true; fi
  # Files the containers wrote are owned by root.
  compose run --rm --no-deps --entrypoint sh map-server -c 'rm -rf /data/maps/* /data/cogs/* /data/db/*' >/dev/null 2>&1 || true
  compose down -v --remove-orphans >/dev/null 2>&1 || true
  docker image rm "$MAPSERVER_IMAGE" >/dev/null 2>&1 || true
  rm -rf "$work"
  exit $status
}
trap cleanup EXIT

compose build map-server
compose up -d

base="http://localhost:$HTTP_PORT"
for _ in $(seq 60); do curl -fsS "$base/healthz" >/dev/null 2>&1 && break; sleep 2; done
curl -fsS "$base/healthz"; echo

compose exec -T map-server python3 - <<'PY'
import os
import numpy as np, rasterio
from rasterio.enums import ColorInterp
from rasterio.transform import from_origin
rng = np.random.default_rng(1)
for name, count, dtype in (("photo", 3, "uint8"), ("terrain/height", 1, "float32")):
    path = "/data/maps/%s.tif" % name
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with rasterio.open(path, "w", driver="GTiff", width=1024, height=1024, count=count,
                       dtype=dtype, crs="EPSG:3006",
                       transform=from_origin(674000, 6580000, 1, 1)) as dst:
        if count == 3:
            dst.colorinterp = [ColorInterp.red, ColorInterp.green, ColorInterp.blue]
            dst.write(rng.integers(0, 255, (3, 1024, 1024), dtype="uint8"))
        else:
            dst.write(rng.random((1024, 1024), dtype="float32") * 50, 1)
PY

check() {
  compose exec -T map-server python3 - <<'PY'
import sys, mercantile, store, tiles
rows = store.files()
if len(rows) != 2 or any(r["status"] != "ready" for r in rows):
    print([(r["path"], r["status"], r["error"]) for r in rows], file=sys.stderr)
    sys.exit(1)
for r in rows:
    (w, n), (e, s) = r["map_data"]["theBoundingBoxAsWGS84"]
    t = mercantile.tile((w + e) / 2, (n + s) / 2, 15)
    for v in tiles.variant_urls(r, "/tiles"):
        print(v["tilesURL"].format(z=t.z, x=t.x, y=t.y))
PY
}
urls=""
for _ in $(seq 60); do urls="$(check 2>/dev/null)" && break; urls=""; sleep 3; done
[[ -n "$urls" ]] || { check; exit 1; }

while read -r url; do
  out="$(curl -gsS -o /dev/null -w '%{http_code} %{content_type}' "$base$url")"
  echo "$out $url"
  [[ "$out" == "200 image/png" ]]
done <<<"$urls"

# Terracotta's listing endpoints and the admin without a login stay closed.
[[ "$(curl -s -o /dev/null -w '%{http_code}' "$base/tiles/datasets")" == 404 ]]
[[ "$(curl -s -o /dev/null -w '%{http_code}' "$base/admin/settings")" == 302 ]]
first="$(head -n1 <<<"$urls")"
curl -gsS -D - -o /dev/null -H 'Origin: https://dash.ollebo.com' "$base$first" \
  | grep -i '^access-control-allow-origin: https://dash.ollebo.com'
if curl -gsS -D - -o /dev/null -H 'Origin: https://evil.example' "$base$first" \
  | grep -i '^access-control-allow-origin'; then echo "CORS too open"; exit 1; fi

# Removing a source file removes its map.
compose exec -T map-server rm /data/maps/photo.tif
left=""
for _ in $(seq 30); do
  left="$(compose exec -T map-server python3 -c 'import store; print(len(store.files()))')"
  [[ "$left" == 1 ]] && break
  sleep 2
done
[[ "$left" == 1 ]]
echo "e2e OK"
