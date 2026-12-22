"""Settings: a value saved on the Settings page wins over the environment."""
import os

import store


SOURCE_DIR = os.environ.get("SOURCE_DIR", "/data/maps")
COG_DIR = os.environ.get("COG_DIR", "/data/cogs")
VERSION = os.environ.get("MAPSERVER_VERSION", "dev")

DEFAULT_SYNC_API = "https://www.ollebo.com/api/mapserver-sync"
DEFAULT_LEGACY_API = "https://www.ollebo.com/api"
# The default of earlier releases, when terracotta had its own published port.
OLD_LOCAL_TILE_URL = "http://localhost:5001"

# setting name -> environment variable
SETTINGS = {
    "ollebo_api": "OLLEBO_API",
    "ollebo_server_id": "OLLEBO_SERVER_ID",
    "ollebo_key": "OLLEBO_KEY",
    "public_hostname": "PUBLIC_HOSTNAME",
    "terracotta_public_url": "TERRACOTTA_PUBLIC_URL",
}


def int_env(name, default, minimum=1):
    try:
        return max(minimum, int(os.environ.get(name, default)))
    except ValueError:
        return default


def get(name):
    return (store.get("setting:" + name) or os.environ.get(SETTINGS[name], "")).strip()


def save(name, value):
    store.put("setting:" + name, value)


def server_id():
    return get("ollebo_server_id")


def key():
    return get("ollebo_key")


def legacy_mode():
    """A map key without a server id is a connection made before the sync API."""
    return bool(key()) and not server_id()


def api_url():
    if legacy_mode():
        return (os.environ.get("API") or DEFAULT_LEGACY_API).rstrip("/")
    return (get("ollebo_api") or DEFAULT_SYNC_API).rstrip("/")


def public_hostname():
    """The configured hostname, else the one Ollebo gave this server.

    Key-only installs keep their own address: theirs may not use Ollebo's name.
    """
    if legacy_mode():
        return get("public_hostname")
    return get("public_hostname") or store.get("ollebo:hostname") or ""


def space_id():
    """Folder of this server's maps in terracotta. Ollebo decides it once connected."""
    if not legacy_mode():
        known = store.get("ollebo:space_id")
        if known:
            return known
    return os.environ.get("OLLEBO_SPACE_ID") or "local"


def tile_base_url():
    override = get("terracotta_public_url").rstrip("/")
    if override and override != OLD_LOCAL_TILE_URL:
        return override
    host = public_hostname()
    if host:
        return "https://{0}/tiles".format(host)
    return local_tile_base_url()


def local_tile_base_url():
    port = os.environ.get("HTTP_PORT", "80")
    return "http://localhost{0}/tiles".format("" if port == "80" else ":" + port)
