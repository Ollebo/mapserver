# OlleBo Mapserver Helm chart

Deploys the OlleBo mapserver (Flask uploader + terracotta tile server) onto a Kubernetes cluster as a single Pod with two containers, backed by three PVCs.

For what the mapserver does, how it connects to ollebo.com and the authentication you must add yourself, see the [top-level README](../../../README.md). This file is a chart reference.

## Quick install

Copy [values-example.yaml](values-example.yaml), fill it in, then:

```sh
helm install mapserver oci://ghcr.io/ollebo/charts/mapserver -f my-values.yaml
```

## Topology

- **One Pod, two containers**: `map-server` (web UI under gunicorn plus the scanner and sync worker, port 8080) and `terracotta` (port 5000, `terracotta.workers` processes).
- **One initContainer**: `terracotta-init` creates the tile store.
- **Three PVCs**: `-maps`, `-cogs`, `-db`, sized via `persistence.{name}.size` / `.storageClassName`.
- **One Service** (ClusterIP) with ports `flask` and `terracotta`.
- **Ingress** (optional): `/tiles/...` to terracotta with the prefix stripped (nginx rewrite or Traefik middleware, see `ingress.controller`), `/healthz`, and with `ingress.exposeUi=true` the web UI at `/admin`. TLS comes from your cluster, for example cert-manager.

`replicas: 1` with `strategy: Recreate` is intentional: `ReadWriteOnce` volumes and SQLite allow one writer.

## Pre-install checklist

1. **Use the published image (default) or build your own.** The chart runs the image version it was released with (`appVersion`). For the newest build of `main`, set `--set image.tag=latest`. To pin a specific build, set `--set image.tag=sha-<short>`. To use your own registry, run `docker build -f Dockerfile_build -t YOUR_REGISTRY/mapserver:TAG .` from the repo root, push it, then `--set image.repository=YOUR_REGISTRY/mapserver --set image.tag=TAG`.
2. **Pick a StorageClass.** If your cluster's default doesn't fit, set `persistence.{maps,cogs,db}.storageClassName` per PVC.
3. **DNS + TLS for the Ingress.** Point your chosen host at the Ingress controller's external IP, and create a TLS Secret (or rely on `cert-manager`). Pass `ingress.tlsSecret` and any controller-specific `ingress.annotations`.
4. **Set `adminPassword`** if you want the web UI.

## Configuration

See `values.yaml` for all defaults and inline comments.

## Uninstall

```sh
helm uninstall mapserver
```

PVCs are not deleted automatically. Run `kubectl delete pvc -l app.kubernetes.io/instance=mapserver` to reclaim storage once you're sure you don't need the data.
