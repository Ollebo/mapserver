import importlib
import io
import re

import pytest

import store


@pytest.fixture
def client(env):
    import start
    app = importlib.reload(start).create_app()
    return app.test_client()


def token(client, url="/admin/login"):
    return re.search(rb'name="csrf" value="([^"]+)"', client.get(url).data).group(1).decode()


def login(client):
    client.post("/admin/login", data={"csrf": token(client), "password": "correct horse"})
    return token(client, "/admin/")


@pytest.mark.parametrize("method,url", [
    ("get", "/admin/"), ("get", "/admin/settings"), ("get", "/admin/maps/x"),
    ("post", "/admin/upload"), ("post", "/admin/rescan"), ("post", "/admin/settings"),
    ("post", "/admin/maps/x/reprocess"),
])
def test_admin_needs_login(client, method, url):
    data = {"csrf": token(client)} if method == "post" else None
    response = getattr(client, method)(url, data=data)
    assert response.status_code == 302 and "/admin/login" in response.headers["Location"]


def test_login(client):
    bad = client.post("/admin/login", data={"csrf": token(client), "password": "nope"})
    assert bad.status_code == 401
    login(client)
    assert client.get("/admin/").status_code == 200


def test_login_is_rate_limited(client):
    csrf = token(client)
    codes = [client.post("/admin/login", data={"csrf": csrf, "password": "x"}).status_code
             for _ in range(12)]
    assert codes[-1] == 429


def test_no_password_turns_admin_off(client, monkeypatch):
    monkeypatch.delenv("ADMIN_PASSWORD")
    assert client.get("/admin/").status_code == 503
    assert client.get("/admin/login").status_code == 503


def test_posts_need_the_csrf_token(client):
    assert client.post("/admin/login", data={"password": "correct horse"}).status_code == 400
    login(client)
    assert client.post("/admin/rescan").status_code == 400
    assert client.post("/admin/rescan", data={"csrf": "forged"}).status_code == 400


def upload(client, csrf, name, content=b"data"):
    data = {"csrf": csrf}
    if name is not None:
        data["file"] = (io.BytesIO(content), name)
    return client.post("/admin/upload", data=data, content_type="multipart/form-data")


@pytest.mark.parametrize("name,content", [
    (None, b""), ("", b"x"), ("empty.tif", b""), ("script.sh", b"x"), ("noext", b"x"),
])
def test_bad_uploads_get_400(client, env, name, content):
    assert upload(client, login(client), name, content).status_code == 400
    assert list((env / "maps").iterdir()) == []


def test_upload_stays_inside_the_maps_folder_and_keeps_its_name(client, env):
    csrf = login(client)
    assert upload(client, csrf, "../../evil.tif").status_code == 302
    assert upload(client, csrf, "Field.TIFF").status_code == 302
    assert sorted(p.name for p in (env / "maps").iterdir()) == ["Field.TIFF", "evil.tif"]
    assert not (env / "evil.tif").exists()


def test_unknown_map_is_404(client):
    login(client)
    assert client.get("/admin/maps/..%2F..%2Fetc").status_code == 404
    assert client.get("/admin/maps/nope").status_code == 404


def test_edit_access_queues_a_sync(client):
    csrf = login(client)
    store.add_file("a.tif", "a", "1:1:x", "a")
    store.update_file("a.tif", outputs={"rgb__r": "/x"}, variants=[], space_id="local")
    bad = client.post("/admin/maps/a", data={"csrf": csrf, "name": "n", "access": "everyone"})
    assert bad.status_code == 400
    client.post("/admin/maps/a", data={"csrf": csrf, "name": "North", "tags": "#f", "access": "public"})
    assert store.meta("a") == {"map_id": "a", "name": "North", "tags": "#f", "access": "public"}
    assert store.queue()[0]["op"] == "put"


def test_key_is_write_only(client):
    csrf = login(client)
    secret = "abcdefghijklmnopqrstuvwxyz123456"
    form = {"csrf": csrf, "ollebo_key": secret, "ollebo_server_id": "srv-1"}
    assert client.post("/admin/settings", data=form).status_code == 302
    page = client.get("/admin/settings").data.decode()
    assert secret not in page and "3456" in page
    client.post("/admin/settings", data={"csrf": csrf, "ollebo_key": ""})
    assert store.get("setting:ollebo_key") == secret
    client.post("/admin/settings", data={"csrf": csrf, "clear_key": "1"})
    assert store.get("setting:ollebo_key") == ""


def test_settings_rejects_nonsense(client):
    csrf = login(client)
    response = client.post("/admin/settings", data={"csrf": csrf, "public_hostname": "a b/c"})
    assert response.status_code == 400


def test_healthz_reports_tiles(client, monkeypatch):
    import start
    monkeypatch.setattr(start, "tiles_healthy", lambda: False)
    assert client.get("/healthz").status_code == 503
    monkeypatch.setattr(start, "tiles_healthy", lambda: True)
    assert client.get("/healthz").json == {"web": "ok", "tiles": "ok"}
