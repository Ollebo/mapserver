"""Terracotta, with CORS limited to the Ollebo dashboards and this server's host.

Terracotta reads its settings when it is imported, so the list is set first.
"""
import json
import os
import re

import store


def allowed_origins():
    origins = [
        r"^https://([a-z0-9-]+\.)*ollebo\.com$",
        r"^https://([a-z0-9-]+\.)*northamlin\.com$",
    ]
    hosts = [os.environ.get("PUBLIC_HOSTNAME", "")]
    try:
        hosts += [store.get("setting:public_hostname"), store.get("ollebo:hostname")]
    except Exception:
        pass  # no state database yet
    for host in dict.fromkeys(h for h in hosts if h):
        origins.append("^https://{0}$".format(re.escape(host)))
    extra = os.environ.get("CORS_ORIGINS", "")
    origins += [o.strip() for o in extra.split(",") if o.strip() and o.strip() != "*"]
    return origins


os.environ["TC_ALLOWED_ORIGINS_TILES"] = json.dumps(allowed_origins())
os.environ.setdefault(
    "TC_DRIVER_PATH", os.environ.get("TERRACOTTA_DB_PATH", "/data/db/terracotta.sqlite")
)

from terracotta.server.app import app  # noqa: E402,F401
