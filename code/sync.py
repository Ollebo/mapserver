"""Keep Ollebo in step with the local maps: hello, heartbeat, queue, reconcile.

Nothing here may stop the server working locally.
"""
import os
import time

import config
import ollebo
import store
import tiles


HEARTBEAT_SECONDS = 60
MAX_BACKOFF = 3600


def backoff(attempts):
    return min(MAX_BACKOFF, 5 * 2 ** min(attempts, 12))


def payload(row):
    meta = store.meta(row["map_id"])
    variants = tiles.variant_urls(row)
    data = row["map_data"]
    return {
        "name": meta["name"],
        "tags": meta["tags"],
        "access": meta["access"],
        "tilesURL": variants[0]["tilesURL"],
        "variants": variants,
        "mapData": {
            k: data[k] for k in data
            if k in ("theBoundingBoxAsWGS84", "location", "area", "inputType",
                     "theShapeOfTheTiff", "originalCrsCode")
        },
    }


def _tree_size(root):
    total = 0
    for folder, _, names in os.walk(root):
        for name in names:
            try:
                total += os.lstat(os.path.join(folder, name)).st_size
            except OSError:
                pass
    return total


def disk_usage():
    """Bytes used by the source maps and the COGs built from them."""
    return _tree_size(config.SOURCE_DIR) + _tree_size(config.COG_DIR)


class Sync:
    def __init__(self):
        self.signature = None
        self.connected = False
        self.need_reconcile = True
        self.hello_at = 0
        self.hello_attempts = 0
        self.heartbeat_at = 0

    def _failed(self, error):
        store.put("ollebo:status", "offline")
        store.put("ollebo:error", str(error))
        # Start over from hello, later. Errors about one map are handled in flush.
        self.connected = False
        self.hello_attempts += 1
        self.hello_at = time.time() + backoff(self.hello_attempts)

    def tick(self, scanned=True):
        """One step. `scanned` says the maps folder has been read since start."""
        client = ollebo.client()
        requested = store.pop("request:reconnect")
        if client is None:
            store.put("ollebo:status", "unconfigured")
            self.signature = None
            return
        signature = (client.base, client.headers["Authorization"])
        if signature != self.signature or requested:
            if self.signature and signature != self.signature:
                # A different server or key: what we learnt no longer applies.
                store.put("ollebo:space_id", "")
                store.put("ollebo:hostname", "")
            self.signature = signature
            self.connected = False
            self.need_reconcile = True
            self.hello_at = self.hello_attempts = 0

        now = time.time()
        try:
            if not self.connected:
                if now < self.hello_at:
                    return
                self._hello(client)
            if now >= self.heartbeat_at:
                self.heartbeat_at = now + HEARTBEAT_SECONDS
                ready = sum(1 for row in store.files() if row["outputs"])
                client.heartbeat(config.VERSION, ready, disk_usage())
                store.put("ollebo:status", "online")
                if not store.queue():
                    store.put("ollebo:error", "")
            if self.need_reconcile and scanned:
                self.reconcile(client)
                self.need_reconcile = False
            self.flush(client)
            self.hello_attempts = 0
        except ollebo.ApiError as e:
            print("ollebo: {0}".format(e))
            self._failed(e)

    def _hello(self, client):
        answer = client.hello()
        store.put("ollebo:space_id", answer["space_id"])
        store.put("ollebo:hostname", answer["hostname"])
        store.put("ollebo:allowed_origins", " ".join(answer["allowed_origins"]))
        tiles.rekey()
        store.retry_now()
        self.connected = True
        self.heartbeat_at = 0
        store.put("ollebo:status", "online")
        store.put("ollebo:error", "")

    def reconcile(self, client):
        """Send every local map again and drop the ones Ollebo has that we don't."""
        remote = client.list_refs()
        rows = store.files()
        for row in rows:
            if row["outputs"]:
                store.enqueue(row["map_id"], "put")
        local = {row["map_id"] for row in rows}
        # With no local files at all, a wrong or unmounted folder is likelier
        # than a wish to delete everything; real removals are queued one by one.
        if local:
            for map_id in remote - local:
                store.enqueue(map_id, "delete")

    def flush(self, client):
        for item in store.queue(due_before=time.time()):
            try:
                if item["op"] == "delete":
                    client.delete_map(item["map_id"])
                else:
                    row = store.file_by("map_id", item["map_id"])
                    if row and row["outputs"]:
                        self._check_address()
                        client.put_map(item["map_id"], payload(row))
                store.done(item)
                store.put("ollebo:last_sync", str(int(time.time())))
            except ollebo.ApiError as e:
                store.retry_later(item, str(e), backoff(item["attempts"]))
                if e.unreachable:
                    raise
                print("ollebo: {0}".format(e))
                store.put("ollebo:error", str(e))

    def _check_address(self):
        """The sync API only takes tile URLs on the address Ollebo gave this server."""
        if config.legacy_mode():
            return
        expected = "https://{0}/".format(store.get("ollebo:hostname"))
        if not (config.tile_base_url() + "/").startswith(expected):
            raise ollebo.ApiError(
                "Tile URLs must start with {0}. Set PUBLIC_HOSTNAME to that host and leave "
                "the public tile URL empty.".format(expected), 400,
            )
