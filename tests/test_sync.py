"""The connector against a small stand-in for dw's sync API."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import scanner
import store
import sync


class FakeDw:
    def __init__(self):
        self.calls = []
        self.maps = {}
        self.fail = None
        self.hostname = "abcde.ms.ollebo.com"

    def handle(self, method, path, auth, body):
        self.calls.append((method, path, body))
        if self.fail:
            return self.fail, {}
        if path.startswith("/api/selfhosted"):
            if auth != "Bearer secret":
                return 401, {}
            return 200, {"mapserver": {"name": "old", "hostname": self.hostname}}
        if auth != "Mapserver srv-1:secret":
            return 401, {}
        path = path.replace("/api/mapserver-sync", "")
        if path == "/hello":
            return 200, {"spaceId": "space-9", "hostname": self.hostname, "allowedOrigins": []}
        if path == "/heartbeat":
            return 200, {}
        if path == "/maps":
            return 200, {"maps": [{"externalRef": ref} for ref in self.maps]}
        ref = path.rsplit("/", 1)[1]
        if method == "PUT":
            self.maps[ref] = body
            return 200, {}
        return (200, {}) if self.maps.pop(ref, None) is not None else (404, {})

    def of(self, method):
        return [(p, b) for m, p, b in self.calls if m == method]


@pytest.fixture
def dw(env, monkeypatch):
    fake = FakeDw()

    class Handler(BaseHTTPRequestHandler):
        def _serve(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length)) if length else None
            status, answer = fake.handle(self.command, self.path,
                                         self.headers.get("Authorization"), body)
            data = json.dumps(answer).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _serve

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:{0}".format(server.server_port)
    monkeypatch.setenv("OLLEBO_API", base + "/api/mapserver-sync")
    monkeypatch.setenv("API", base + "/api")
    monkeypatch.setenv("OLLEBO_SERVER_ID", "srv-1")
    monkeypatch.setenv("OLLEBO_KEY", "secret")
    monkeypatch.setattr("tiles.register", lambda *a: None)
    monkeypatch.setattr("tiles.unregister", lambda *a: None)
    yield fake
    server.shutdown()


def add_ready_map(env, name="field"):
    (env / "maps" / (name + ".tif")).write_bytes(b"data")
    scanner.scan(now=100)
    store.update_file(
        name + ".tif", status="ready", space_id="space-9", outputs={"rgb__r": "/x"},
        variants=[{"variant": "rgb", "colormap": None, "singleband": False}],
        map_data={"theBoundingBoxAsWGS84": [[18, 59], [19, 58]], "inputType": "rgb",
                  "location": {"type": "Point", "coordinates": [18, 59]},
                  "area": {"type": "LineString", "coordinates": [[18, 59], [19, 58]]}},
    )


def test_hello_heartbeat_reconcile_and_put(env, dw):
    add_ready_map(env)
    dw.maps["gone"] = {}
    sync.Sync().tick()

    assert [c[:2] for c in dw.calls][:3] == [
        ("POST", "/api/mapserver-sync/hello"),
        ("POST", "/api/mapserver-sync/heartbeat"),
        ("GET", "/api/mapserver-sync/maps"),
    ]
    beat = dw.of("POST")[1][1]
    assert beat["mapCount"] == 1 and beat["diskUsage"] >= 4 and beat["version"]
    assert list(dw.maps) == ["field"]
    sent = dw.maps["field"]
    assert set(sent) == {"name", "tags", "access", "tilesURL", "variants", "mapData"}
    assert sent["access"] == "private"
    assert sent["tilesURL"].startswith("https://abcde.ms.ollebo.com/tiles/rgb/space-9/field/")
    assert sent["mapData"]["inputType"] == "rgb"
    assert store.get("ollebo:space_id") == "space-9"
    assert store.get("ollebo:status") == "online"
    assert store.get("ollebo:last_sync")
    assert store.queue() == []


def test_delete_is_sent_and_already_gone_is_fine(env, dw):
    syncer = sync.Sync()
    add_ready_map(env)
    syncer.tick()
    store.enqueue("field", "delete")
    store.enqueue("never-there", "delete")
    syncer.tick()
    assert dw.maps == {} and store.queue() == []


def test_retries_after_an_outage(env, dw):
    add_ready_map(env)
    syncer = sync.Sync()
    dw.fail = 503
    syncer.tick()
    assert store.get("ollebo:status") == "offline"
    assert "503" in store.get("ollebo:error")
    calls = len(dw.calls)
    syncer.tick()
    assert len(dw.calls) == calls, "backs off"

    dw.fail = None
    syncer.hello_at = 0
    syncer.tick()
    assert "field" in dw.maps and store.get("ollebo:status") == "online"


def test_queued_change_waits_with_growing_delay(env, dw):
    add_ready_map(env)
    syncer = sync.Sync()
    syncer.tick()
    dw.fail = 500
    store.enqueue("field", "put")
    syncer.tick()
    item = store.queue()[0]
    assert item["attempts"] == 1 and item["next_attempt"] > 0
    assert sync.backoff(0) < sync.backoff(3) <= sync.backoff(30) == sync.MAX_BACKOFF


def test_an_api_without_the_endpoint_is_not_hammered(env, dw):
    dw.fail = 404
    syncer = sync.Sync()
    syncer.tick()
    syncer.tick()
    assert len(dw.calls) == 1
    assert store.get("ollebo:status") == "offline"


def test_wrong_key(env, dw, monkeypatch):
    monkeypatch.setenv("OLLEBO_KEY", "wrong")
    sync.Sync().tick()
    assert store.get("ollebo:error") == "Key not accepted"


def test_tile_url_off_the_given_host_is_not_sent(env, dw, monkeypatch):
    monkeypatch.setenv("PUBLIC_HOSTNAME", "other.example.com")
    add_ready_map(env)
    sync.Sync().tick()
    assert dw.maps == {}
    assert "abcde.ms.ollebo.com" in store.get("ollebo:error")
    assert len(store.queue()) == 1


def test_no_local_files_never_wipes_ollebo(env, dw):
    dw.maps["keep"] = {}
    sync.Sync().tick()
    assert "keep" in dw.maps


def test_reconcile_waits_for_the_first_scan(env, dw):
    sync.Sync().tick(scanned=False)
    assert dw.of("GET") == []


def test_key_only_keeps_using_the_old_api(env, dw, monkeypatch):
    monkeypatch.delenv("OLLEBO_SERVER_ID")
    monkeypatch.setenv("TERRACOTTA_PUBLIC_URL", "https://tiles.example.com")
    add_ready_map(env)
    store.update_file("field.tif", space_id="local")
    sync.Sync().tick()
    put = dw.of("PUT")[0]
    assert put[0] == "/api/selfhosted/maps/field"
    assert set(put[1]) == {"name", "tags", "tilesURL", "variants", "mapData"}
    assert dw.of("PATCH")[0][1] == {"url": "https://tiles.example.com"}
    assert put[1]["tilesURL"].startswith("https://tiles.example.com/rgb/local/field/")
