# OlleBo Mapserver

Host your own drone and satellite maps, and show them in [ollebo.com](https://www.ollebo.com) without uploading the imagery.

You run the mapserver on your own machine or Kubernetes cluster. It turns GeoTIFF files into map tiles and serves them from your own servers. It tells ollebo.com which maps exist and where their tiles are, so they show up in your Space next to everything else. The map images stay on your servers. Viewers' browsers load the tiles straight from your server.

> **Your tiles have no login.** The web UI is behind an admin password, but anyone who has a tile URL can load the tiles. See [Access control](#access-control).

## What it does

- **Turns GeoTIFFs into maps.** Upload a `.tif` in the web UI, or drop it in the maps folder (subfolders too). The folder is watched: changed files are built again, and removed files take their maps with them. The mapserver detects what kind of image it is and builds the right views:

  | Source | Views it builds |
  |---|---|
  | RGB photo (orthophoto) | `rgb`, `grayscale` |
  | Multispectral | `rgb`, `grayscale`, `ndvi` |
  | Elevation model (DEM) | `hillshade`, `color-relief`, `slope` |

- **Serves map tiles.** Each view is served as standard XYZ tiles (`/{z}/{x}/{y}.png`). Tiles are rendered on request from Cloud-Optimized GeoTIFFs (COGs), so nothing is pre-generated.
- **Connects to your ollebo.com Space** with a server id and key. Every finished map is listed there, private or public as you choose.
- **Has a local viewer.** The web UI at `/admin` shows each map with a view picker, its status, and lets you set name, tags and access.

## How it works

```
                  ┌──────────────── your infrastructure ─────────────────────┐
 .tif files ────► │ maps folder ─► worker: detect, build COGs ─► /data/cogs  │
                  │                                                          │
                  │ Caddy or Ingress: https://<your host>/                   │
                  │   /tiles/...  ─► Terracotta (tiles)       ◄─ browsers    │
                  │   /admin      ─► web UI (password)                       │
                  │   /healthz    ─► health check                            │
                  └───────────────┬──────────────────────────────────────────┘
                                  │ name, bounds, tile URLs (never imagery)
                                  ▼
                       ollebo.com ── lists the map ──► dash.ollebo.com
```

1. **Scan.** Every `SCAN_INTERVAL` seconds the maps folder is read. A file is built once it has stopped changing, so half-copied files are left alone.
2. **Build.** It detects whether the file is RGB, multispectral or an elevation model and writes Cloud-Optimized GeoTIFFs, using the same code as OlleBo's hosted service.
3. **Serve.** Terracotta renders tiles from them on request.
4. **Register.** ollebo.com gets the map's name, tags, access, bounds and tile URLs. Changes and removals follow. If ollebo.com can't be reached, they are queued and retried.

## Access control

- **Web UI.** `/admin` needs `ADMIN_PASSWORD`. Without one the UI is turned off.
- **Tiles.** They have **no login**. Anyone who can reach the server and knows a tile URL can load it. "Private" on a map means ollebo.com only lists it to members of your Space; it doesn't protect the tiles. To protect them, use network rules (IP allowlist, VPN, firewall). A login page in front of the tiles stops them from showing on ollebo.com.
- Terracotta's own port is never published, and its listing endpoints aren't routed.

## Need help hosting it?

If you'd rather not run it yourself, our partner **[Ankra](https://ankra.io)** can host and run the mapserver for you, in **Sweden** or the **US**. Contact them through [ankra.io](https://ankra.io).

---

## Quick start: Docker

```sh
git clone https://github.com/ollebo/mapserver.git
cd mapserver
bash install/docker-install.sh
```

The script asks for your server id, key, public hostname and an admin password, writes `.env` and starts the stack. Open `http://localhost/admin`, or `https://<your host>/admin`, and upload a `.tif` or copy files into `maps/`.

**Going public.** Set `PUBLIC_HOSTNAME` in `.env` to the address ollebo.com shows for your mapserver. Point its DNS at your external IP and **open ports 80 and 443** to this machine. Caddy then gets and renews a Let's Encrypt certificate by itself. Without a hostname the server speaks plain HTTP and is only good for trying out.

- **Change settings:** edit `.env`, then run `docker compose up -d`.
- **Stop:** `docker compose down`.
- **Your files:** they stay in `maps/`, `cogs/` and `db/`.

### Upgrading from 0.1

- The ports `8888` and `5001` are gone. Everything is on 80 and 443 (`HTTP_PORT`, `HTTPS_PORT`). If you had your own proxy in front of port 5001, point it at this server's port 80 instead; the old `/rgb` and `/singleband` paths still work.
- Set `ADMIN_PASSWORD`, or the web UI stays off.
- Maps are built once more on first start. Their ids stay the same.
- `docker-compose.override.yaml` is now `docker-compose.dev.yaml` and is no longer loaded by itself.
- A setup with only a map key keeps working. Add the server id to get access settings, removals and status on ollebo.com.

## Install: Kubernetes (Helm)

Copy [values-example.yaml](install/helm/mapserver/values-example.yaml), fill it in, then:

```sh
helm install mapserver oci://ghcr.io/ollebo/charts/mapserver \
  --namespace mapserver --create-namespace -f my-values.yaml
```

The chart runs one pod (web UI with worker, and the tile server), three volumes, and an Ingress for nginx or Traefik with TLS from your cluster, for example cert-manager. See the [chart README](install/helm/mapserver/README.md).

## Connecting to ollebo.com

1. Sign in at [ollebo.com](https://www.ollebo.com), open the Space where the maps should appear and create a mapserver (Pro or Full plan). You get a **server id**, a **key** and an **address**.
2. Set `OLLEBO_SERVER_ID`, `OLLEBO_KEY` and `PUBLIC_HOSTNAME` (the address), at install or on the Settings page. ollebo.com only accepts tile URLs on that address.
3. The Settings page shows **Connected**, the last sync and the last error.

The key controls this server's maps on ollebo.com. Keep it secret; if it leaks, regenerate it there.

## Configuration

| Variable | Helm value | Default | What it does |
|---|---|---|---|
| `ADMIN_PASSWORD` | `adminPassword` | _(empty: UI off)_ | Password for `/admin`. |
| `PUBLIC_HOSTNAME` | `publicHostname` | _(empty)_ | Public name. Gives the certificate and the tile URLs `https://<host>/tiles`. |
| `OLLEBO_SERVER_ID` | `ollebo.serverId` | _(empty)_ | From ollebo.com. |
| `OLLEBO_KEY` | `ollebo.key` | _(empty)_ | From ollebo.com. |
| `OLLEBO_API` | `ollebo.syncApiUrl` | `https://www.ollebo.com/api/mapserver-sync` | Sync API. |
| `SCAN_INTERVAL` | `scanner.intervalSeconds` | `60` | Seconds between scans of the maps folder. |
| `WORKER_CONCURRENCY` | `scanner.concurrency` | `1` | Maps built at the same time. |
| `MAX_UPLOAD_MB` | | `20480` | Largest upload through the web UI. |
| `TERRACOTTA_PUBLIC_URL` | `terracotta.publicUrl` | _(from hostname)_ | Only if tiles are elsewhere. |
| `CORS_ORIGINS` | `terracotta.allowedOrigins` | | Extra sites allowed to load tiles, comma separated. `*.ollebo.com`, `*.northamlin.com` and your host are always allowed. |
| `HTTP_PORT`, `HTTPS_PORT` | | `80`, `443` | Published ports (Docker). |
| `API`, `OLLEBO_SPACE_ID` | `ollebo.apiUrl`, `ollebo.spaceId` | | Only for key-only setups from 0.1. |

Server id, key, hostname, API address and tile URL can also be set on the Settings page; a value saved there wins.

## Storage

| Folder | Mounted at | Contains |
|---|---|---|
| `maps/` | `/data/maps` | Your source GeoTIFFs. |
| `cogs/` | `/data/cogs` | Generated views, as `<space>/<map>/<variant>.tif`. |
| `db/` | `/data/db` | Terracotta's tile store, and the mapserver's file list, settings and sync queue. |

Back up `maps/` and `db/`. `cogs/` can be rebuilt with **Build again** on each map.

## Development

```
code/
  start.py         Web app: /admin and /healthz
  worker.py        Background process: runs scanner, processor and sync
  scanner.py       Watches the maps folder
  processor.py     Builds one map
  sync.py          Hello, heartbeat, queue and reconcile with ollebo.com
  ollebo.py        HTTP clients for ollebo.com
  tiles.py         Terracotta registration and tile URLs
  tileserver.py    Terracotta app with the CORS allowlist
  store.py         SQLite state
  config.py        Settings
tests/             pytest, and e2e.sh (docker compose end to end)
install/           docker-install.sh and the Helm chart
```

The image-processing code (`cog.py`, `variants.py`, `detect.py`, `terracotta_client.py`) is not in this repo. `Dockerfile_build` copies it from the `ghcr.io/ollebo/map-maker` image at the commit in `MAPMAKER_SHA`. To bump it, put the commit of a newer map-maker build on `main` there, check that `rasterio` and `terracotta` in `code/requirements.txt` still match map-maker's, and run the tests.

```sh
docker build -f Dockerfile_build --target test -t mapserver:test . && docker run --rm mapserver:test
bash tests/e2e.sh
docker compose -f docker-compose.yaml -f docker-compose.dev.yaml up --build   # live code
```

## Releases

CI (`.github/workflows/docker-publish.yml`) runs the tests, builds the image and lints the chart on every pull request and push to `main`:

| Published to | Tag | When |
|---|---|---|
| `ghcr.io/ollebo/mapserver` | `latest`, `sha-<short>` | Every push to `main` |
| `ghcr.io/ollebo/mapserver` | `X.Y.Z` | Git tags `vX.Y.Z` |
| `oci://ghcr.io/ollebo/charts/mapserver` | `X.Y.Z` | Git tags `vX.Y.Z`, published after the image |

## Known limitations

- **Tiles have no login.** See [Access control](#access-control).
- **Maps deleted on ollebo.com come back** at the next restart or Rescan. Remove the source file to remove a map.
- **Single replica.** SQLite and `ReadWriteOnce` volumes mean one pod at a time.
