import importlib
import os
import re

import mercantile
import pytest
from maps import terracotta_client
from maps.detect import detect_input_type

import processor
import scanner
import store
import tiles
from conftest import write_tiff


def build_all(start=1000):
    scanner.scan(now=start)
    scanner.scan(now=start + 100)
    while True:
        row = store.claim_job()
        if not row:
            return
        processor.process(row)


def keys(space, map_id):
    driver = terracotta_client._driver()
    with driver.connect():
        found = driver.get_datasets(where={"space": space, "map": map_id})
    return sorted(key[2] for key in found)


@pytest.mark.parametrize("kind,expected", [
    ("rgb", ["grayscale", "rgb__b", "rgb__g", "rgb__r"]),
    ("dem", ["color-relief__b", "color-relief__g", "color-relief__r", "hillshade", "slope"]),
])
def test_detect_build_and_register(env, kind, expected):
    write_tiff(env / "maps" / "sample.tif", kind)
    assert detect_input_type(str(env / "maps" / "sample.tif"))[0] == kind

    build_all()

    row = store.file_by("map_id", "sample")
    assert row["status"] == "ready", row["error"]
    assert row["error"] is None
    assert keys("local", "sample") == expected
    assert row["map_data"]["inputType"] == kind
    west, north = row["map_data"]["theBoundingBoxAsWGS84"][0]
    assert 17 < west < 20 and 58 < north < 61


def test_tile_urls_render(env):
    """Every URL we publish must return a PNG from terracotta."""
    write_tiff(env / "maps" / "photo.tif", "rgb")
    write_tiff(env / "maps" / "height.tif", "dem")
    build_all()

    from terracotta import update_settings
    update_settings(DRIVER_PATH=str(env / "db" / "terracotta.sqlite"))
    client = importlib.import_module("tileserver").app.test_client()

    for row in store.files():
        (west, north), (east, south) = row["map_data"]["theBoundingBoxAsWGS84"]
        tile = mercantile.tile((west + east) / 2, (north + south) / 2, 15)
        for variant in tiles.variant_urls(row, "/tiles"):
            url = variant["tilesURL"][len("/tiles"):].format(z=tile.z, x=tile.x, y=tile.y)
            response = client.get(url)
            assert response.status_code == 200, (url, response.data[:300])
            assert response.data[:4] == b"\x89PNG"


def test_cors_allows_dashboards_and_own_host_only(env, monkeypatch):
    monkeypatch.setenv("PUBLIC_HOSTNAME", "abcde.ms.example.org")
    import tileserver
    patterns = tileserver.allowed_origins()

    def allowed(origin):
        return any(re.match(p, origin) for p in patterns)

    assert allowed("https://dash.ollebo.com")
    assert allowed("https://dash.northamlin.com")
    assert allowed("https://abcde.ms.example.org")
    assert not allowed("http://dash.ollebo.com")
    assert not allowed("https://evilollebo.com")
    assert not allowed("https://dash.ollebo.com.evil.net")


def test_broken_file_fails_and_is_not_retried(env):
    (env / "maps" / "broken.tif").write_bytes(b"not a tiff at all")
    build_all()
    row = store.file_by("map_id", "broken")
    assert row["status"] == "failed" and row["error"]
    scanner.scan(now=3000)
    assert store.claim_job() is None


def test_reprocess_uses_a_new_folder_and_removes_the_old(env):
    write_tiff(env / "maps" / "sample.tif")
    build_all()
    first = store.file_by("map_id", "sample")["cog_dir"]

    write_tiff(env / "maps" / "sample.tif", seed=2)
    build_all(start=4000)
    second = store.file_by("map_id", "sample")["cog_dir"]
    assert first != second
    assert not os.path.exists(first) and os.path.isdir(second)


def test_space_change_moves_registrations(env):
    write_tiff(env / "maps" / "sample.tif")
    build_all()
    store.put("ollebo:space_id", "space-1")
    store.put("setting:ollebo_key", "k")
    store.put("setting:ollebo_server_id", "s")
    tiles.rekey()
    assert keys("local", "sample") == []
    assert len(keys("space-1", "sample")) == 4
    assert store.file_by("map_id", "sample")["space_id"] == "space-1"
