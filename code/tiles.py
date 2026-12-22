"""Terracotta registration and tile URLs for the maps this server has built."""
import shutil
import threading

from maps import terracotta_client
from maps.variants import VARIANTS

import config
import store


# Terracotta drivers are shared between the worker's threads.
LOCK = threading.RLock()


def register(space_id, map_id, outputs):
    with LOCK:
        terracotta_client.ensure_schema()
        terracotta_client.replace_map(space_id, map_id)
        for variant_key, cog_path in outputs.items():
            terracotta_client.register(space_id, map_id, variant_key, cog_path)


def unregister(space_id, map_id):
    with LOCK:
        terracotta_client.ensure_schema()
        terracotta_client.replace_map(space_id, map_id)


def remove_dir(path):
    if path:
        shutil.rmtree(path, ignore_errors=True)


def tile_url(base, space_id, map_id, variant):
    """The URL form map-maker publishes; explicit ranges match the 8-bit COGs."""
    name = variant["variant"]
    if variant["singleband"]:
        params = []
        if variant.get("colormap"):
            params.append("colormap=" + variant["colormap"])
        params.append("stretch_range=[0,255]")
        return "{0}/singleband/{1}/{2}/{3}/{{z}}/{{x}}/{{y}}.png?{4}".format(
            base, space_id, map_id, name, "&".join(params)
        )
    # RGB composite: three single-band datasets named <name>__r/_g/_b.
    return (
        "{0}/rgb/{1}/{2}/{{z}}/{{x}}/{{y}}.png"
        "?r={3}__r&g={3}__g&b={3}__b"
        "&r_range=[0,255]&g_range=[0,255]&b_range=[0,255]"
    ).format(base, space_id, map_id, name)


def variant_urls(row, base=None):
    base = base or config.tile_base_url()
    return [
        dict(v, tilesURL=tile_url(base, row["space_id"], row["map_id"], v), status="ok")
        for v in row["variants"] or []
    ]


def variant_order(input_type):
    return VARIANTS[input_type]


def rekey():
    """Move registrations to the space Ollebo says this server belongs to."""
    with LOCK:
        space_id = config.space_id()
        for row in store.files():
            if row["outputs"] and row["space_id"] != space_id:
                register(space_id, row["map_id"], row["outputs"])
                unregister(row["space_id"], row["map_id"])
                store.update_file(row["path"], space_id=space_id)
