"""Poll the maps folder and keep the files table in step with it.

Polling, not inotify: inotify misses changes on network mounts.
"""
import hashlib
import os
import time

import config
import paths
import store
import tiles


CHUNK = 64 * 1024


def fingerprint(full_path):
    stat = os.stat(full_path)
    digest = hashlib.sha1()
    with open(full_path, "rb") as handle:
        digest.update(handle.read(CHUNK))
        if stat.st_size > CHUNK:
            handle.seek(max(CHUNK, stat.st_size - CHUNK))
            digest.update(handle.read(CHUNK))
    return "{0}:{1}:{2}".format(stat.st_size, stat.st_mtime_ns, digest.hexdigest())


def _walk(root):
    """Return (relative paths, complete). Incomplete means: don't delete anything."""
    errors = []
    found = []
    if not os.path.isdir(root):
        return found, False
    for folder, folders, names in os.walk(root, onerror=errors.append):
        folders[:] = [f for f in folders if not f.startswith(".")]
        for name in names:
            if paths.is_map_file(name):
                found.append(os.path.relpath(os.path.join(folder, name), root))
    return sorted(found), not errors


def scan(min_age=0, now=None):
    """One pass. A file is stable once it looked the same in an earlier pass at
    least `min_age` seconds ago, so half-copied files are left alone."""
    now = time.time() if now is None else now
    found, complete = _walk(config.SOURCE_DIR)
    known = {row["path"]: row for row in store.files()}

    for path in found:
        try:
            current = fingerprint(os.path.join(config.SOURCE_DIR, path))
        except OSError as e:
            print("scan: can't read {0}: {1}".format(path, e))
            continue
        row = known.get(path)
        if row is None:
            map_id = paths.map_id_for(path, lambda i: store.file_by("map_id", i) is not None)
            store.add_file(path, map_id, current, os.path.splitext(os.path.basename(path))[0])
            store.update_file(path, seen_at=now)
            continue

        values = {"missing": 0}
        if current != row["fingerprint"]:
            values.update(fingerprint=current, seen_at=now, stable=0)
            if row["status"] != "processing":
                values.update(status="pending", error=None)
        elif not row["stable"] and now - row["seen_at"] >= min_age:
            values["stable"] = 1
            if row["status"] == "pending" and row["processed"] == current and row["outputs"]:
                values["status"] = "ready"
        store.update_file(path, **values)

    if not complete:
        return
    for path, row in known.items():
        if path in found or row["status"] == "processing":
            continue
        # Two passes, so that a file being replaced isn't taken for removed.
        if row["missing"] < 1:
            store.update_file(path, missing=row["missing"] + 1, stable=0)
        else:
            remove(row)


def remove(row):
    print("removed: {0}".format(row["path"]))
    if row["space_id"]:
        tiles.unregister(row["space_id"], row["map_id"])
    tiles.remove_dir(row["cog_dir"])
    store.delete_file(row["path"])
    store.enqueue(row["map_id"], "delete")
