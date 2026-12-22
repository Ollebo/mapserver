import os
import shutil

import pytest

import paths
import scanner
import store


@pytest.fixture
def maps(env):
    return env / "maps"


def row(path):
    return store.file_by("path", path)


def test_new_files_are_found_recursively_and_case_insensitively(maps):
    (maps / "farm" / "2026").mkdir(parents=True)
    for name in ("a.tif", "B.TIFF", "farm/2026/north.Tif", "notes.txt", ".hidden.tif", "x.tif.part"):
        (maps / name).write_bytes(b"data")
    scanner.scan(now=100)
    assert [r["path"] for r in store.files()] == ["B.TIFF", "a.tif", "farm/2026/north.Tif"]
    # Seen once: not stable yet, so nothing is built.
    assert store.claim_job() is None
    scanner.scan(now=200)
    assert store.claim_job()["path"] == "B.TIFF"


def test_half_copied_file_waits_until_it_stops_changing(maps):
    target = maps / "big.tif"
    target.write_bytes(b"first half")
    scanner.scan(now=100)
    with target.open("ab") as handle:
        handle.write(b" second half")
    scanner.scan(now=200)
    assert store.claim_job() is None
    scanner.scan(now=300)
    assert store.claim_job()["path"] == "big.tif"


def test_two_quick_scans_are_not_enough(maps):
    (maps / "a.tif").write_bytes(b"data")
    scanner.scan(min_age=8, now=100)
    scanner.scan(min_age=8, now=101)
    assert store.claim_job() is None
    scanner.scan(min_age=8, now=110)
    assert store.claim_job()


def built(path):
    """Pretend the worker finished this file."""
    scanner.scan(now=100)
    scanner.scan(now=200)
    job = store.claim_job()
    store.update_file(path, status="ready", processed=job["fingerprint"],
                      outputs={"rgb__r": "/x"}, variants=[])


def test_changed_file_is_built_again(maps):
    (maps / "a.tif").write_bytes(b"one")
    built("a.tif")
    scanner.scan(now=300)
    assert row("a.tif")["status"] == "ready"
    (maps / "a.tif").write_bytes(b"two, longer")
    scanner.scan(now=400)
    assert row("a.tif")["status"] == "pending"
    scanner.scan(now=500)
    assert store.claim_job()["path"] == "a.tif"


def test_change_during_a_build_is_not_lost(maps):
    (maps / "a.tif").write_bytes(b"one")
    scanner.scan(now=100)
    scanner.scan(now=200)
    job = store.claim_job()
    (maps / "a.tif").write_bytes(b"two, longer")
    scanner.scan(now=300)
    assert row("a.tif")["status"] == "processing"
    assert row("a.tif")["fingerprint"] != job["fingerprint"]


def test_removed_file_is_cleaned_up_and_keeps_its_settings(maps, env):
    (maps / "a.tif").write_bytes(b"one")
    built("a.tif")
    cog_dir = env / "cogs" / "local" / "a" / "v1"
    cog_dir.mkdir(parents=True)
    store.update_file("a.tif", cog_dir=str(cog_dir))
    store.save_meta("a", "North field", "#farm", "public")

    os.unlink(maps / "a.tif")
    scanner.scan(now=300)
    assert row("a.tif"), "one missed pass is not a removal"
    scanner.scan(now=400)
    assert row("a.tif") is None
    assert not cog_dir.exists()
    assert [(i["map_id"], i["op"]) for i in store.queue()] == [("a", "delete")]

    (maps / "a.tif").write_bytes(b"one")
    scanner.scan(now=500)
    assert store.meta("a")["name"] == "North field"


def test_missing_maps_folder_deletes_nothing(maps):
    (maps / "a.tif").write_bytes(b"one")
    built("a.tif")
    shutil.rmtree(maps)
    for now in (300, 400, 500):
        scanner.scan(now=now)
    assert row("a.tif")


def test_map_ids(maps):
    assert paths.map_id_for("Donald-odm_orthophoto.tif") == "Donald-odm_orthophoto"
    nested = paths.map_id_for("farm/north.tif")
    assert nested == paths.map_id_for("farm/north.tif")
    assert nested.startswith("farm-north-") and nested != paths.map_id_for("farm-north.tif")
    assert paths.SAFE_ID.match(paths.map_id_for("Åker 1.tif"))
    (maps / "a.tif").write_bytes(b"1")
    (maps / "a.tiff").write_bytes(b"2")
    scanner.scan(now=1)
    assert len({r["map_id"] for r in store.files()}) == 2


@pytest.mark.parametrize("bad", ["../x.tif", "/etc/passwd", "a/../../x.tif", "", ".", "a\x00.tif"])
def test_safe_path_rejects(maps, bad):
    with pytest.raises(ValueError):
        paths.safe_path(str(maps), bad)


def test_safe_path_rejects_symlink_out(maps, env):
    os.symlink(env / "db", maps / "out")
    with pytest.raises(ValueError):
        paths.safe_path(str(maps), "out/x.tif")
