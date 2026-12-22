"""Clients for the two Ollebo APIs a mapserver can connect to.

SyncClient is dw's /api/mapserver-sync (server id + key). LegacyClient is the
older /api/selfhosted (map key only), kept so existing installs stay connected.
"""
from urllib.parse import quote

import requests

import config


TIMEOUT = 15


class ApiError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status

    @property
    def unreachable(self):
        """Worth stopping a whole pass for: nothing else would get through."""
        return self.status is None or self.status in (401, 403, 429) or self.status >= 500


class _Client:
    def __init__(self, base, authorization):
        self.base = base.rstrip("/")
        self.headers = {"Authorization": authorization}

    def request(self, method, path, body=None):
        try:
            resp = requests.request(
                method, self.base + path, headers=self.headers, json=body,
                timeout=TIMEOUT, allow_redirects=False,
            )
        except requests.RequestException as e:
            raise ApiError("Can't reach Ollebo: {0}".format(e.__class__.__name__))
        if resp.status_code == 401:
            raise ApiError("Key not accepted", 401)
        if not 200 <= resp.status_code < 300:
            raise ApiError(
                "{0} {1}: HTTP {2} {3}".format(method, path, resp.status_code, resp.text[:200]),
                resp.status_code,
            )
        try:
            return resp.json() if resp.content else {}
        except ValueError:
            raise ApiError("Unexpected response from Ollebo", resp.status_code)


class SyncClient(_Client):
    def __init__(self, base, server_id, key):
        super().__init__(base, "Mapserver {0}:{1}".format(server_id, key))

    def hello(self):
        body = self.request("POST", "/hello", {})
        if not isinstance(body, dict) or not body.get("spaceId"):
            raise ApiError("Unexpected response from Ollebo")
        return {
            "space_id": str(body["spaceId"]),
            "hostname": body.get("hostname") or "",
            "allowed_origins": body.get("allowedOrigins") or [],
        }

    def heartbeat(self, version, map_count, disk_usage):
        self.request("POST", "/heartbeat", {
            "version": version, "mapCount": map_count, "diskUsage": disk_usage,
        })

    def put_map(self, map_id, payload):
        self.request("PUT", "/maps/" + quote(map_id, safe=""), payload)

    def delete_map(self, map_id):
        try:
            self.request("DELETE", "/maps/" + quote(map_id, safe=""))
        except ApiError as e:
            if e.status != 404:
                raise

    def list_refs(self):
        """externalRefs Ollebo holds for this server."""
        body = self.request("GET", "/maps")
        items = body.get("maps", []) if isinstance(body, dict) else body
        refs = set()
        for item in items or []:
            if isinstance(item, str):
                refs.add(item)
            elif isinstance(item, dict) and item.get("externalRef"):
                refs.add(item["externalRef"])
        return refs


class LegacyClient(_Client):
    def __init__(self, base, key):
        super().__init__(base + "/selfhosted", "Bearer " + key)

    def hello(self):
        body = self.request("GET", "/self")
        try:
            hostname = body["mapserver"].get("hostname") or ""
        except (KeyError, TypeError, AttributeError):
            raise ApiError("Unexpected response from Ollebo")
        # This API takes the tile address from the server.
        self.request("PATCH", "/self", {"url": config.tile_base_url()})
        return {"space_id": "", "hostname": hostname, "allowed_origins": []}

    def heartbeat(self, version, map_count, disk_usage):
        self.request("GET", "/self")

    def put_map(self, map_id, payload):
        self.request("PUT", "/maps/" + quote(map_id, safe=""), {
            k: payload[k] for k in ("name", "tags", "tilesURL", "variants", "mapData")
        })

    def delete_map(self, map_id):
        print("ollebo: {0} removed here; delete it on ollebo.com too".format(map_id))

    def list_refs(self):
        return set()


def client():
    """The client for the current settings, or None when not connected to Ollebo."""
    if not config.key():
        return None
    if config.legacy_mode():
        return LegacyClient(config.api_url(), config.key())
    return SyncClient(config.api_url(), config.server_id(), config.key())
