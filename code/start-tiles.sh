#!/bin/sh
# The tile server. It is never published directly: Caddy or an Ingress sits in front.
cd "$(dirname "$0")"
mkdir -p "$(dirname "${TERRACOTTA_DB_PATH:-/data/db/terracotta.sqlite}")"
python3 -c 'from maps import terracotta_client; terracotta_client.ensure_schema()' || exit 1
exec gunicorn --bind 0.0.0.0:5000 --workers "${TILE_WORKERS:-4}" tileserver:app
