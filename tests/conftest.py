import importlib
import os

import numpy as np
import pytest
import rasterio
from rasterio.enums import ColorInterp
from rasterio.transform import from_origin


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Fresh folders, databases and settings for one test."""
    for name in ("maps", "cogs", "db"):
        (tmp_path / name).mkdir()
    for name in ("OLLEBO_API", "OLLEBO_SERVER_ID", "OLLEBO_KEY", "PUBLIC_HOSTNAME",
                 "TERRACOTTA_PUBLIC_URL", "OLLEBO_SPACE_ID", "API", "HTTP_PORT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SOURCE_DIR", str(tmp_path / "maps"))
    monkeypatch.setenv("COG_DIR", str(tmp_path / "cogs"))
    monkeypatch.setenv("MAPSERVER_DB", str(tmp_path / "db" / "mapserver.sqlite"))
    monkeypatch.setenv("TERRACOTTA_DB_PATH", str(tmp_path / "db" / "terracotta.sqlite"))
    monkeypatch.setenv("TC_DRIVER_PATH", str(tmp_path / "db" / "terracotta.sqlite"))
    monkeypatch.setenv("ADMIN_PASSWORD", "correct horse")

    import config
    importlib.reload(config)
    import store
    store.init()
    return tmp_path


def write_tiff(path, kind="rgb", seed=1):
    """A small georeferenced GeoTIFF near Stockholm, in SWEREF 99 TM."""
    size = 256
    rng = np.random.default_rng(seed)
    count, dtype = (3, "uint8") if kind == "rgb" else (1, "float32")
    os.makedirs(os.path.dirname(str(path)), exist_ok=True)
    with rasterio.open(
        str(path), "w", driver="GTiff", width=size, height=size, count=count, dtype=dtype,
        crs="EPSG:3006", transform=from_origin(674000, 6580000, 1, 1),
    ) as dst:
        if kind == "rgb":
            dst.colorinterp = [ColorInterp.red, ColorInterp.green, ColorInterp.blue]
            dst.write(rng.integers(0, 255, (3, size, size), dtype="uint8"))
        else:
            dst.write(rng.random((size, size), dtype="float32") * 50, 1)
