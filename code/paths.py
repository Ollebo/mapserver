"""Keep every path that comes from a user or a file name inside the maps folder."""
import hashlib
import os
import re


EXTENSIONS = (".tif", ".tiff")
SAFE_ID = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,199}$")


def is_map_file(name):
    return not name.startswith(".") and name.lower().endswith(EXTENSIONS)


def safe_path(root, relative):
    """Absolute path of `relative` under `root`; ValueError if it would leave it."""
    if not relative or "\x00" in relative or os.path.isabs(relative):
        raise ValueError("invalid path")
    if ".." in relative.replace("\\", "/").split("/"):
        raise ValueError("invalid path")
    root = os.path.realpath(root)
    full = os.path.realpath(os.path.join(root, relative))
    if os.path.commonpath([root, full]) != root or full == root:
        raise ValueError("path is outside the maps folder")
    return full


def map_id_for(relative, taken=lambda map_id: False):
    """A stable id from the relative path. It goes into tile URLs and Ollebo's API.

    A top-level file with a plain name keeps that name (and so the id earlier
    releases gave it). Anything else gets a short hash of the path, so that two
    paths that clean up to the same text stay apart.
    """
    stem = os.path.splitext(relative)[0]
    if SAFE_ID.match(stem) and not taken(stem):
        return stem
    slug = re.sub(r"[^A-Za-z0-9_.-]+", "-", stem).strip("-.")[:180] or "map"
    digest = hashlib.sha1(relative.encode("utf-8", "surrogateescape")).hexdigest()[:8]
    return "{0}-{1}".format(slug, digest)
