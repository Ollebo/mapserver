"""The web app: /admin (login required) and /healthz."""
import hmac
import os
import re
import secrets
import time
from collections import defaultdict
from functools import wraps

import requests
from flask import (Blueprint, Flask, abort, flash, redirect, render_template,
                   request, session, url_for)
from flask.sessions import SecureCookieSessionInterface
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.utils import secure_filename

import config
import paths
import store
import tiles


LOGIN_WINDOW = 300
LOGIN_ATTEMPTS = 10
HOSTNAME = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")

admin = Blueprint("admin", __name__, url_prefix="/admin",
                  static_folder="public", static_url_path="/static")


def admin_password():
    return os.environ.get("ADMIN_PASSWORD", "")


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("admin"):
            return redirect(url_for("admin.login"))
        return view(*args, **kwargs)
    return wrapped


@admin.before_request
def guard():
    if request.endpoint == "admin.static":
        return None
    if not admin_password():
        return render_template("disabled.html"), 503
    if request.method == "POST":
        sent = request.form.get("csrf", "")
        if not sent or not hmac.compare_digest(sent, session.get("csrf", "")):
            abort(400, "Missing or wrong CSRF token. Reload the page and try again.")
    return None


_failures = defaultdict(list)


@admin.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        now = time.time()
        recent = [t for t in _failures[request.remote_addr] if now - t < LOGIN_WINDOW]
        _failures[request.remote_addr] = recent
        if len(recent) >= LOGIN_ATTEMPTS:
            return render_template("login.html", error="Too many attempts. Wait a few minutes."), 429
        if hmac.compare_digest(request.form.get("password", "").encode(), admin_password().encode()):
            session.clear()
            session["admin"] = True
            session.permanent = True
            return redirect(url_for("admin.home"))
        recent.append(now)
        return render_template("login.html", error="Wrong password"), 401
    return render_template("login.html")


@admin.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("admin.login"))


@admin.route("/")
@login_required
def home():
    rows = [dict(row, meta=store.meta(row["map_id"])) for row in store.files()]
    return render_template("home.html", maps=rows)


@admin.route("/rescan", methods=["POST"])
@login_required
def rescan():
    store.put("request:scan", "1")
    store.put("request:reconnect", "1")
    flash("Scanning. New files are built once they stop changing.")
    return redirect(url_for("admin.home"))


def _bad_upload(message):
    return render_template("error.html", message=message), 400


@admin.route("/upload", methods=["POST"])
@login_required
def upload():
    file = request.files.get("file")
    if file is None or not file.filename:
        return _bad_upload("Choose a file to upload.")
    name = secure_filename(file.filename)
    if not paths.is_map_file(name):
        return _bad_upload("Only .tif and .tiff files can be uploaded.")
    try:
        target = paths.safe_path(config.SOURCE_DIR, name)
    except ValueError:
        return _bad_upload("That file name isn't allowed.")

    # Written beside the target and renamed, so the scanner never sees half a file.
    partial = os.path.join(os.path.dirname(target), ".{0}.{1}.part".format(name, secrets.token_hex(4)))
    try:
        file.save(partial)
        if os.path.getsize(partial) == 0:
            return _bad_upload("The file is empty.")
        os.replace(partial, target)
    finally:
        if os.path.exists(partial):
            os.unlink(partial)
    store.put("request:scan", "1")
    flash("{0} uploaded. It is built after the next scan.".format(name))
    return redirect(url_for("admin.home"))


def _map_or_404(map_id):
    row = store.file_by("map_id", map_id)
    if row is None:
        abort(404)
    return row


@admin.route("/maps/<map_id>", methods=["GET", "POST"])
@login_required
def map_page(map_id):
    row = _map_or_404(map_id)
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        tags = request.form.get("tags", "").strip()
        access = request.form.get("access", "")
        if not name or len(name) > 250 or len(tags) > 250 or access not in ("public", "private"):
            return render_template("error.html", message="Give a name (and tags) of at most "
                                   "250 characters, and choose public or private."), 400
        store.save_meta(row["map_id"], name, tags, access)
        if row["outputs"]:
            store.enqueue(row["map_id"], "put")
        flash("Saved.")
        return redirect(url_for("admin.map_page", map_id=row["map_id"]))

    # Without a public address, load tiles from whatever origin this page is on.
    base = config.tile_base_url()
    if base == config.local_tile_base_url():
        base = "/tiles"
    variants = tiles.variant_urls(row, base) if row["outputs"] else []
    bbox = (row["map_data"] or {}).get("theBoundingBoxAsWGS84")
    return render_template("map.html", map=row, meta=store.meta(row["map_id"]),
                           variants=variants, bbox=bbox)


@admin.route("/maps/<map_id>/reprocess", methods=["POST"])
@login_required
def reprocess(map_id):
    row = _map_or_404(map_id)
    if row["status"] != "processing":
        store.update_file(row["path"], status="pending", stable=1, error=None)
        flash("Building again.")
    return redirect(url_for("admin.map_page", map_id=row["map_id"]))


@admin.route("/settings", methods=["GET", "POST"])
@login_required
def settings():
    errors = []
    if request.method == "POST":
        values = {name: request.form.get(name, "").strip() for name in
                  ("ollebo_api", "ollebo_server_id", "public_hostname", "terracotta_public_url")}
        if values["ollebo_api"] and not re.match(r"^https?://[^\s]+$", values["ollebo_api"]):
            errors.append("The API address must start with http:// or https://.")
        if values["terracotta_public_url"] and not re.match(r"^https?://[^\s]+$", values["terracotta_public_url"]):
            errors.append("The tile URL must start with http:// or https://.")
        if values["public_hostname"] and not HOSTNAME.match(values["public_hostname"]):
            errors.append("The hostname must be a plain name such as abcde.ms.ollebo.com.")
        if values["ollebo_server_id"] and not re.match(r"^[A-Za-z0-9-]{1,64}$", values["ollebo_server_id"]):
            errors.append("The server id has characters that don't belong in one.")
        key = request.form.get("ollebo_key", "").strip()
        if key and not re.match(r"^[\x21-\x7e]{1,255}$", key):
            errors.append("The key has characters that don't belong in one.")
        if not errors:
            for name, value in values.items():
                config.save(name, value)
            # Write-only: an empty field keeps the saved key.
            if request.form.get("clear_key"):
                config.save("ollebo_key", "")
            elif key:
                config.save("ollebo_key", key)
            store.put("request:reconnect", "1")
            flash("Saved.")
            return redirect(url_for("admin.settings"))

    key = config.key()
    last_sync = store.get("ollebo:last_sync")
    return render_template(
        "settings.html",
        errors=errors,
        saved={name: store.get("setting:" + name) or "" for name in config.SETTINGS if name != "ollebo_key"},
        in_use={"api": config.api_url(), "server_id": config.server_id(),
                "hostname": config.public_hostname(), "tiles": config.tile_base_url()},
        masked_key=("••••••••" + (key[-4:] if len(key) >= 12 else "")) if key else "",
        legacy=config.legacy_mode(),
        status=store.get("ollebo:status", "unconfigured"),
        last_error=store.get("ollebo:error", ""),
        last_sync=time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(int(last_sync))) if last_sync else "never",
        pending=len(store.queue()),
    ), (400 if errors else 200)


def tiles_healthy():
    url = os.environ.get("TERRACOTTA_INTERNAL_URL", "http://127.0.0.1:5000")
    try:
        return requests.get(url + "/keys", timeout=3).status_code == 200
    except requests.RequestException:
        return False


class Sessions(SecureCookieSessionInterface):
    def get_cookie_secure(self, app):
        return request.is_secure


def create_app():
    store.init()
    app = Flask(__name__, static_folder=None)
    secret = store.get("web:secret")
    if not secret:
        secret = secrets.token_hex(32)
        store.put("web:secret", secret)
    # A new admin password signs everyone out.
    app.secret_key = hmac.new(secret.encode(), admin_password().encode(), "sha256").hexdigest()
    app.session_interface = Sessions()
    app.config.update(
        SESSION_COOKIE_NAME="mapserver_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=12 * 3600,
        MAX_CONTENT_LENGTH=config.int_env("MAX_UPLOAD_MB", 20480) * 1024 * 1024,
    )
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    app.jinja_env.globals["csrf_token"] = csrf_token
    app.register_blueprint(admin)

    @app.route("/")
    def root():
        return redirect(url_for("admin.home"))

    @app.route("/healthz")
    def healthz():
        ok = tiles_healthy()
        return {"web": "ok", "tiles": "ok" if ok else "unreachable"}, (200 if ok else 503)

    return app


app = create_app()
