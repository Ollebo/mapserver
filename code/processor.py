"""Build one map: detect, make COGs with map-maker's builders, register them."""
import os
import uuid

import rasterio
from rasterio.warp import transform_bounds

from maps.detect import detect_input_type

import config
import paths
import store
import tiles


def geotiff_data(tiff_file, input_type):
    with rasterio.open(tiff_file) as src:
        if src.crs is None:
            raise ValueError("The GeoTIFF has no coordinate system, so it can't be placed on a map")
        src_epsg = src.crs.to_epsg()
        height, width, count = src.height, src.width, src.count
        left, bottom, right, top = src.bounds
        west, south, east, north = transform_bounds(src.crs, "EPSG:4326", left, bottom, right, top)

    bbox_wgs84 = [[west, north], [east, south]]
    return {
        "originalCrsCode": src_epsg,
        "theCurrentCrsCode": 4326,
        "theShapeOfTheTiff": [height, width, count],
        "theBoundingBoxInTheAsCrsCRS": [[left, top], [right, bottom]],
        "theBoundingBoxAsWGS84": bbox_wgs84,
        "theBoundingBoxInTheAsCrsConvertedCoordinates": bbox_wgs84,
        "location": {"type": "Point", "coordinates": [west, north]},
        "area": {"type": "LineString", "coordinates": [[west, north], [east, south]]},
        "inputType": input_type,
    }


def build(row):
    """Returns (values to store, error text or None). Raises if nothing was built.

    COGs go into a new folder each time: the previous version keeps serving
    until this one is registered, and terracotta's cache can't return old tiles.
    """
    source = paths.safe_path(config.SOURCE_DIR, row["path"])
    space_id = config.space_id()
    input_type, bands = detect_input_type(source)
    map_data = geotiff_data(source, input_type)

    out_dir = os.path.join(config.COG_DIR, space_id, row["map_id"], uuid.uuid4().hex[:8])
    os.makedirs(out_dir)
    outputs, variants, failures = {}, [], []
    try:
        for spec in tiles.variant_order(input_type):
            try:
                # One variant can produce several datasets (RGB is one per channel).
                outputs.update(spec.build(source, out_dir, spec.name, bands))
                variants.append({
                    "variant": spec.name,
                    "colormap": spec.colormap,
                    "singleband": spec.singleband,
                })
            except Exception as e:
                detail = getattr(e, "stderr", None) or str(e)
                print("{0}: variant {1} failed: {2}".format(row["path"], spec.name, detail))
                failures.append("{0}: {1}".format(spec.name, str(detail).strip()[-300:]))
        if not variants:
            raise RuntimeError("; ".join(failures) or "no views were built")
        tiles.register(space_id, row["map_id"], outputs)
    except Exception:
        tiles.remove_dir(out_dir)
        raise

    values = {
        "space_id": space_id,
        "cog_dir": out_dir,
        "outputs": outputs,
        "variants": variants,
        "map_data": map_data,
    }
    return values, "; ".join(failures) or None


def _remove_flat_cogs(map_dir):
    """Releases before 0.2 wrote COGs straight into the map's folder."""
    for entry in os.scandir(map_dir):
        if entry.is_file() and entry.name.endswith(".tif"):
            os.unlink(entry.path)


def process(row):
    """Run one claimed job and record the outcome."""
    job = row["fingerprint"]
    print("processing {0}".format(row["path"]))
    try:
        values, error = build(row)
        status = "ready"
    except Exception as e:
        print("processing {0} failed: {1}".format(row["path"], e))
        values, error, status = {}, str(e)[:1000], "failed"

    current = store.file_by("path", row["path"])
    if current["fingerprint"] != job:
        status = "pending"  # changed while it was being built
    store.update_file(row["path"], status=status, error=error, processed=job, **values)
    if values:
        if row["cog_dir"] and row["cog_dir"] != values["cog_dir"]:
            tiles.remove_dir(row["cog_dir"])
        if row["space_id"] and row["space_id"] != values["space_id"]:
            tiles.unregister(row["space_id"], row["map_id"])
        _remove_flat_cogs(os.path.dirname(values["cog_dir"]))
        tiles.rekey()  # Ollebo may have told us our space during the build
        store.enqueue(row["map_id"], "put")
