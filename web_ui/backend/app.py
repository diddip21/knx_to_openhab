import hashlib
import json
import logging
import os
import shlex
import subprocess
import sys
import tarfile
import time
import traceback
import uuid
from pathlib import Path
from threading import Lock
from typing import Any, Callable
from urllib.parse import urlsplit, urlunsplit

from knxoh_paths import get_paths

try:
    from flask import (
        Flask,
        Response,
        g,
        jsonify,
        make_response,
        redirect,
        render_template,
        request,
        stream_with_context,
        url_for,
    )
    from itsdangerous import BadData, URLSafeTimedSerializer
    from werkzeug.middleware.proxy_fix import ProxyFix
    from werkzeug.utils import secure_filename

    FLASK_AVAILABLE = True
except Exception:
    # allow module import when Flask is not installed (for static analysis/tests)
    Flask: Any = None  # type: ignore[no-redef]
    request: Any = None  # type: ignore[no-redef]
    g: Any = None  # type: ignore[no-redef]
    make_response: Any = None  # type: ignore[no-redef]
    redirect: Any = None  # type: ignore[no-redef]
    url_for: Any = None  # type: ignore[no-redef]
    jsonify: Callable[..., Any] = (  # type: ignore[no-redef]
        lambda *args, **kwargs: args[0] if args else None
    )
    render_template: Callable[..., str] = (  # type: ignore[no-redef]
        lambda n, *args, **kwargs: f"Template {n} not available"
    )
    stream_with_context: Callable[[Any], Any] = lambda g: g  # type: ignore[no-redef]
    Response: Any = object  # type: ignore[no-redef]
    secure_filename: Callable[[str], str] = lambda n: n  # type: ignore[no-redef]
    FLASK_AVAILABLE = False

from .auth import verify_password
from .editor_services import ACTIONS as EDITOR_ACTIONS
from .editor_services import (
    EDITOR_SERVICE,
    editor_journal,
    editor_service_status,
    run_editor_action,
)
from .jobs import JobManager
from .service_manager import (
    MANAGED_SERVICES,
    SERVICE_ACTIONS,
    SERVICE_PERMISSION_ERROR,
    change_service,
    get_service_journal,
    get_service_status,
    restart_service,
)
from .service_updates import PACKAGES, ServiceUpdates, package_version
from .session_store import SESSION_MAX_AGE, SessionStore
from .storage import get_session_secret, load_config, load_generator_config, save_generator_config
from .updater import Updater
from .upload_security import (
    MAX_UPLOAD_SIZE_BYTES,
    get_zip_validation_options,
    validate_upload_from_path,
)


def _setup_recovery_script(project_root: str, module_file: str | Path) -> Path | None:
    stable_root = Path(project_root).resolve()
    try:
        module_root = Path(module_file).resolve(strict=True).parents[2]
    except (OSError, RuntimeError, IndexError):
        return None

    current_link = stable_root / "current"
    if current_link.is_symlink():
        releases_root = stable_root / "releases"
        if releases_root.is_symlink() or not releases_root.is_dir():
            return None
        try:
            releases_root = releases_root.resolve(strict=True)
            active_root = current_link.resolve(strict=True)
            active_root.relative_to(releases_root)
        except (OSError, RuntimeError, ValueError):
            return None
        if active_root == releases_root or not active_root.is_dir() or module_root != active_root:
            return None
    elif current_link.exists():
        return None
    elif module_root == stable_root:
        active_root = stable_root
    else:
        return None

    installer_dir = active_root / "installer"
    active_setup = installer_dir / "setup.sh"
    if installer_dir.is_symlink() or not installer_dir.is_dir():
        return None
    if active_setup.is_symlink() or not active_setup.is_file():
        return None
    try:
        active_setup.resolve(strict=True).relative_to(active_root)
    except (OSError, RuntimeError, ValueError):
        return None
    return active_setup


logger = logging.getLogger(__name__)

cfg = load_config()


def _preview_general_config(project_root):
    try:
        return load_generator_config(project_root).get("general", {})
    except Exception:
        return {}


def _preview_homekit_enabled(knx_module, project, project_root):
    """Resolve the effective preview HomeKit state from freshly saved settings."""
    general_config = _preview_general_config(project_root)
    resolver = getattr(knx_module, "resolve_homekit_mode", None)
    if resolver is not None:
        return resolver(project, general_config)
    return knx_module.is_homekit_enabled(project)


def _refresh_cached_preview_homekit(preview, project_root):
    """Overlay current settings without changing or decrypting the cached project."""
    metadata = preview.get("metadata")
    if not isinstance(metadata, dict):
        return preview
    # Caches from before the override feature stored the original ETS flag in
    # homekit_enabled. New caches keep that provenance explicitly.
    ets_enabled = metadata.get("homekit_ets_enabled", metadata.get("homekit_enabled"))
    if not isinstance(ets_enabled, bool):
        return preview
    from knxproject_to_openhab import resolve_homekit_from_ets

    effective = resolve_homekit_from_ets(ets_enabled, _preview_general_config(project_root))
    return {**preview, "metadata": {**metadata, "homekit_enabled": effective}}


def _parse_origin(value: str, *, allow_url_path: bool = False):
    """Return a normalized HTTP(S) origin, rejecting malformed URLs."""
    if not isinstance(value, str) or not value or value != value.strip():
        return None
    if any(character in value for character in "\r\n\t ,"):
        return None
    try:
        parsed = urlsplit(value)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        return None
    scheme = parsed.scheme.lower()
    if (
        scheme not in ("http", "https")
        or not parsed.netloc
        or not hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.netloc.endswith(":")
    ):
        return None
    if not allow_url_path and (parsed.path or parsed.query or parsed.fragment):
        return None
    if any(character in hostname for character in "/\\%"):
        return None
    effective_port = port if port is not None else (443 if scheme == "https" else 80)
    return scheme, hostname.lower(), effective_port


def _password_error_message(error):
    msg = str(error).lower()
    password_markers = [
        "bad password",
        "wrong password",
        "password required",
        "password-protected",
        "password protected",
        "encrypted",
        "decrypt",
        "decryption",
    ]
    if any(marker in msg for marker in password_markers):
        return (
            "This KNX project appears to be password-protected or the password is incorrect. "
            "Please enter the correct password in the upload form and try again."
        )
    return None


if FLASK_AVAILABLE:
    app = Flask(
        __name__,
        template_folder=os.path.join(os.path.dirname(__file__), "..", "templates"),
        static_folder=os.path.join(os.path.dirname(__file__), "..", "static"),
        static_url_path="/static",
    )
    trusted_proxy_hops = int(cfg.get("trusted_proxy_hops", 0))
    if trusted_proxy_hops < 0 or trusted_proxy_hops > 5:
        raise ValueError("trusted_proxy_hops must be between 0 and 5")
    if trusted_proxy_hops:
        app.wsgi_app = ProxyFix(  # type: ignore[method-assign]
            app.wsgi_app,
            x_for=trusted_proxy_hops,
            x_proto=trusted_proxy_hops,
            x_host=trusted_proxy_hops,
        )
    app.config["UPLOAD_FOLDER"] = cfg.get("jobs_dir", "./var/lib/knx_to_openhab")
    app.config["MAX_CONTENT_LENGTH"] = cfg.get("max_upload_size_bytes", MAX_UPLOAD_SIZE_BYTES)

    @app.errorhandler(413)
    def request_too_large(_error):
        limit = app.config.get("MAX_CONTENT_LENGTH", MAX_UPLOAD_SIZE_BYTES)
        return jsonify({"error": f"Upload exceeds the maximum allowed size ({limit} bytes)"}), 413

    # Fix openhab_path to be absolute if it's relative and based on project root

    project_root = str(get_paths().install_dir)
    if "openhab_path" in cfg:
        openhab_path = cfg["openhab_path"]
        # If openhab_path is relative (doesn't start with / on Unix or a drive letter on Windows),
        # make it relative to project root
        if not os.path.isabs(openhab_path):
            cfg["openhab_path"] = os.path.join(project_root, openhab_path)

    job_mgr = JobManager(cfg)
    # Use project root directory as base path for updater
    updater = Updater(base_path=str(get_paths(project_root).install_dir))
    service_updates = ServiceUpdates()
    evcc_operation_lock = Lock()

    # Durable session and CSRF handling -------------------------------------------
    import hmac
    import secrets

    _session_store: SessionStore | None = None
    _basic_auth_successes: dict[tuple[str, str], float] = {}
    _basic_auth_successes_lock = Lock()
    _basic_auth_cache_secret = secrets.token_bytes(32)
    session_max_age = max(
        300, min(int(cfg.get("session_max_age_seconds", SESSION_MAX_AGE)), 604800)
    )

    def _sessions() -> SessionStore:
        global _session_store
        if _session_store is None:
            _session_store = SessionStore(cfg["sessions_file"], get_session_secret(project_root))
        return _session_store

    def _credential_version() -> str:
        auth_config = cfg.get("auth", {})
        password_hash = auth_config.get("password_hash")
        if password_hash:
            credential = [str(auth_config.get("user", "")), "hash", str(password_hash)]
        else:
            credential = [
                str(auth_config.get("user", "")),
                "legacy",
                str(auth_config.get("legacy_password", "")),
            ]
        payload = json.dumps(
            [bool(auth_config.get("enabled")), *credential],
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        return hmac.new(
            get_session_secret(project_root), b"credential-version:" + payload, hashlib.sha256
        ).hexdigest()

    def _login_csrf_serializer() -> URLSafeTimedSerializer:
        return URLSafeTimedSerializer(get_session_secret(project_root), salt="knx-login-csrf")

    def _login_csrf_origin_allowed() -> bool:
        allowed_origins = cfg.get("login_csrf_allowed_origins", [])
        if not isinstance(allowed_origins, list):
            return False
        normalized_allowed_origins = {
            origin for value in allowed_origins if (origin := _parse_origin(value)) is not None
        }

        origin_header = request.headers.get("Origin")
        if origin_header is not None:
            request_origin = _parse_origin(origin_header)
        else:
            referer = request.headers.get("Referer")
            request_origin = _parse_origin(referer, allow_url_path=True) if referer else None
        return request_origin is not None and request_origin in normalized_allowed_origins

    def _basic_auth_origin_allowed() -> bool:
        allowed_origins = cfg.get("auth", {}).get("allowed_origins", [])
        normalized_allowed_origins = {
            origin for value in allowed_origins if (origin := _parse_origin(value)) is not None
        }
        origin_header = request.headers.get("Origin")
        if origin_header is not None:
            request_origin = _parse_origin(origin_header)
        else:
            referer = request.headers.get("Referer")
            request_origin = _parse_origin(referer, allow_url_path=True) if referer else None
        current_origin = _parse_origin(f"{request.scheme}://{request.host}")
        if request_origin is None or current_origin is None:
            return False
        return request_origin == current_origin or (
            request_origin[0] == "https" and request_origin in normalized_allowed_origins
        )

    def _basic_auth_challenge(status: int = 401):
        response = make_response("Authentication required", status)
        response.headers["WWW-Authenticate"] = 'Basic realm="KNX to OpenHAB", charset="UTF-8"'
        response.headers["Cache-Control"] = "no-store"
        return response

    def _render_login(error: str | None = None, status: int = 200):
        token = _login_csrf_serializer().dumps(secrets.token_urlsafe(32))
        response = make_response(
            render_template(
                "login.html",
                csrf_token=token,
                error=error,
                next_url=request.args.get("next", "/"),
            ),
            status,
        )
        response.headers["Cache-Control"] = "no-store"
        response.set_cookie(
            "knx_login_csrf",
            token,
            max_age=600,
            httponly=False,
            secure=request.is_secure,
            samesite="Lax",
            path="/",
        )
        return response

    def _valid_login_csrf() -> bool:
        cookie_present = "knx_login_csrf" in request.cookies
        cookie_token = request.cookies.get("knx_login_csrf", "")
        form_token = request.form.get("csrf_token", "")
        if not form_token:
            return False
        try:
            _login_csrf_serializer().loads(form_token, max_age=600)
        except BadData:
            return False
        if cookie_present:
            return bool(cookie_token) and hmac.compare_digest(cookie_token, form_token)
        return _login_csrf_origin_allowed()

    def _safe_redirect_target(value: str | None) -> str:
        if not value or not value.startswith("/") or "\\" in value:
            return "/"
        try:
            parsed = urlsplit(value)
        except ValueError:
            return "/"
        if parsed.scheme or parsed.netloc or parsed.path.startswith("//"):
            return "/"
        return urlunsplit(("", "", parsed.path, parsed.query, parsed.fragment))

    def _verify_login(username: str, password: str) -> bool:
        acfg = cfg.get("auth", {})
        password_hash = acfg.get("password_hash")
        legacy_password = acfg.get("legacy_password")
        user_matches = hmac.compare_digest(
            str(acfg.get("user", "")).encode("utf-8"), username.encode("utf-8")
        )
        if password_hash:
            password_matches = verify_password(password_hash, password)
        elif isinstance(legacy_password, str):
            password_matches = hmac.compare_digest(
                legacy_password.encode("utf-8"), password.encode("utf-8")
            )
        else:
            password_matches = False
        return user_matches and password_matches

    def _verify_basic_login(username: str, password: str) -> bool:
        credential_version = _credential_version()
        candidate = hmac.new(
            _basic_auth_cache_secret,
            (username + "\0" + password).encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        cache_key = (credential_version, candidate)
        now = time.monotonic()
        with _basic_auth_successes_lock:
            expires_at = _basic_auth_successes.get(cache_key)
            if expires_at is not None and expires_at > now:
                return True
            _basic_auth_successes.pop(cache_key, None)

        if not _verify_login(username, password):
            return False

        with _basic_auth_successes_lock:
            if len(_basic_auth_successes) >= 128:
                _basic_auth_successes.pop(next(iter(_basic_auth_successes)))
            _basic_auth_successes[cache_key] = now + 30
        return True

    @app.before_request
    def require_auth():
        acfg = cfg.get("auth", {})
        if not acfg.get("enabled"):
            return None
        path = request.path or ""
        if path.startswith("/static"):
            return None
        if path in ("/api/status", "/login"):
            return None
        if not acfg.get("password_hash") and not acfg.get("legacy_password"):
            message = (
                "Web UI credentials are not configured. Run installer/setup.sh as an administrator."
            )
            if path.startswith("/api/"):
                return message, 503
            if acfg.get("mode", "basic") == "basic":
                response = make_response(message, 503)
                response.headers["Cache-Control"] = "no-store"
                return response
            return _render_login(message, 503)

        if acfg.get("mode", "basic") == "basic":
            identity = request.remote_addr or "unknown"
            session_store = _sessions()
            if not session_store.is_login_allowed(identity):
                return _basic_auth_challenge(429)
            authorization = request.authorization
            if authorization is None or authorization.type.lower() != "basic":
                return _basic_auth_challenge()
            if not _verify_basic_login(authorization.username or "", authorization.password or ""):
                session_store.record_login_failure(identity)
                return _basic_auth_challenge()
            g.authenticated_user = authorization.username
            if (
                request.method not in ("GET", "HEAD", "OPTIONS")
                and not _basic_auth_origin_allowed()
            ):
                return jsonify({"error": "valid request origin required"}), 403
            return None

        session_token = request.cookies.get("knx_session", "")
        session = (
            _sessions().get(session_token, credential_version=_credential_version())
            if session_token
            else None
        )
        if session is None:
            if path.startswith("/api/"):
                return jsonify({"error": "authentication required"}), 401
            return redirect(url_for("login", next=request.full_path))

        g.authenticated_user = session.username
        g.session_token = session_token
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            csrf_cookie = request.cookies.get("knx_csrf", "")
            csrf_header = request.headers.get("X-CSRF-Token", "")
            if not csrf_header:
                csrf_header = request.form.get("csrf_token", "")
            if (
                not csrf_cookie
                or not csrf_header
                or not hmac.compare_digest(csrf_cookie, csrf_header)
                or not _sessions().verify_csrf(session_token, csrf_header)
            ):
                return jsonify({"error": "valid CSRF token required"}), 403
        return None

    @app.route("/login", methods=["GET", "POST"])
    def login():
        acfg = cfg.get("auth", {})
        if not acfg.get("enabled"):
            response = redirect("/")
            response.headers["Cache-Control"] = "no-store"
            return response
        if acfg.get("mode", "basic") == "basic":
            response = redirect("/")
            response.headers["Cache-Control"] = "no-store"
            return response
        if not acfg.get("password_hash") and not acfg.get("legacy_password"):
            return _render_login(
                "Web UI credentials are not configured. Run installer/setup.sh as an administrator.",
                503,
            )
        if request.method == "GET":
            session_token = request.cookies.get("knx_session", "")
            if session_token and _sessions().get(
                session_token, credential_version=_credential_version()
            ):
                response = redirect("/")
                response.headers["Cache-Control"] = "no-store"
                return response
            return _render_login()

        if not _valid_login_csrf():
            return _render_login("The sign-in request expired. Please try again.", 400)

        identity = request.remote_addr or "unknown"
        session_store = _sessions()
        if not session_store.is_login_allowed(identity):
            return _render_login("Too many attempts. Please try again later.", 429)
        username = request.form.get("username", "")
        password = request.form.get("password", "")
        if not _verify_login(username, password):
            session_store.record_login_failure(identity)
            return _render_login("Username or password is incorrect.", 401)

        session_store.clear_login_failures(identity)
        token, csrf_token = session_store.create(
            username,
            max_age=session_max_age,
            credential_version=_credential_version(),
        )
        response = make_response(redirect(_safe_redirect_target(request.args.get("next"))))
        response.headers["Cache-Control"] = "no-store"
        response.set_cookie(
            "knx_session",
            token,
            max_age=session_max_age,
            httponly=True,
            secure=request.is_secure,
            samesite="Lax",
            path="/",
        )
        response.set_cookie(
            "knx_csrf",
            csrf_token,
            max_age=session_max_age,
            httponly=False,
            secure=request.is_secure,
            samesite="Lax",
            path="/",
        )
        response.delete_cookie("knx_login_csrf", path="/", samesite="Lax")
        return response

    @app.route("/api/logout", methods=["POST"])
    def logout():
        if cfg.get("auth", {}).get("mode", "basic") == "basic":
            return jsonify({"ok": True})
        session_token = request.cookies.get("knx_session", "")
        if session_token:
            _sessions().revoke(session_token)
        response = jsonify({"ok": True})
        response.delete_cookie(
            "knx_session", path="/", httponly=True, secure=request.is_secure, samesite="Lax"
        )
        response.delete_cookie(
            "knx_csrf", path="/", httponly=False, secure=request.is_secure, samesite="Lax"
        )
        return response

    @app.route("/")
    def index():
        return render_template(
            "index.html",
            csrf_token=request.cookies.get("knx_csrf", ""),
            auth_enabled=cfg.get("auth", {}).get("enabled", False),
            auth_mode=cfg.get("auth", {}).get("mode", "basic"),
            knx_editor_enabled=cfg.get("knx_editor_enabled") is True,
        )

    def editor_session_enabled():
        auth = cfg.get("auth", {})
        return (
            cfg.get("knx_editor_enabled") is True
            and auth.get("enabled") is True
            and auth.get("mode") == "session"
        )

    @app.get("/api/editor/session")
    def editor_session():
        if not editor_session_enabled():
            return "", 404, {"Cache-Control": "no-store"}
        # require_auth has already checked expiry, revocation and credential version.
        if not g.get("session_token"):
            return "", 401, {"Cache-Control": "no-store"}
        return "", 204, {"Cache-Control": "no-store"}

    @app.get("/knx-editor-panel")
    def editor_panel():
        if cfg.get("knx_editor_enabled") is not True:
            return "", 404
        return (
            render_template("editor.html", editor_session_enabled=editor_session_enabled()),
            200,
            {"Cache-Control": "no-store", "X-Frame-Options": "DENY"},
        )

    @app.get("/knx-editor/status")
    def editor_proxy_status():
        # Only the optional, separately installed proxy can report a ready editor.
        if not editor_session_enabled():
            return "", 404
        return jsonify({"state": "proxy_missing"}), 503, {"Cache-Control": "no-store"}

    @app.route("/api/upload", methods=["POST"])
    def upload():
        if "file" not in request.files:
            return jsonify({"error": "no file part"}), 400
        f = request.files["file"]
        if f.filename == "":
            return jsonify({"error": "no selected file"}), 400

        fn = secure_filename(f.filename)
        password = request.form.get("password") or None
        upload_id = uuid.uuid4().hex
        temp_path = os.path.join(app.config["UPLOAD_FOLDER"], f".upload-{upload_id}-{fn}")
        saved_path = os.path.join(app.config["UPLOAD_FOLDER"], f"{upload_id}-{fn}")
        stage = "create_upload_directory"
        try:
            os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
            stage = "save_upload"
            # Werkzeug's FileStorage streams to disk; do not materialize the
            # full upload (or a second copy for ZIP inspection) in process RAM.
            f.save(temp_path)
            stage = "validate_upload"
            result = validate_upload_from_path(
                temp_path,
                max_size=app.config["MAX_CONTENT_LENGTH"],
                **get_zip_validation_options(cfg.get("security", {})),
                password=password,
            )
            if not result.valid:
                logger.warning("Upload rejected: %s (file: %s)", result.error_message, fn)
                return jsonify({"error": result.error_message}), 400

            stage = "publish_upload"
            os.replace(temp_path, saved_path)
            stage = "create_job"
            job = job_mgr.create_job(saved_path, original_name=fn, password=password)
            saved_path = ""
            return jsonify(job), 201
        except OSError as e:
            # Keep request data, exception values and traceback locals out of diagnostics.
            logger.error(
                "Upload %s failed at %s (%s, errno=%s)\n%s",
                upload_id,
                stage,
                type(e).__name__,
                e.errno,
                "".join(traceback.format_tb(e.__traceback__)),
            )
            return jsonify({"error": "Failed to save uploaded file"}), 500
        except Exception as e:
            logger.error(
                "Upload %s failed at %s (%s)\n%s",
                upload_id,
                stage,
                type(e).__name__,
                "".join(traceback.format_tb(e.__traceback__)),
            )
            return jsonify({"error": "Failed to create processing job"}), 500
        finally:
            for path in (temp_path, saved_path):
                if path and os.path.exists(path):
                    try:
                        os.remove(path)
                    except OSError as e:
                        logger.warning("Failed to remove temporary upload %s: %s", path, e)

    @app.route("/api/jobs", methods=["GET"])
    def jobs():
        return jsonify(job_mgr.list_jobs())

    @app.route("/api/job/<job_id>", methods=["GET"])
    def job_detail(job_id):
        j = job_mgr.get_job(job_id)
        if not j:
            return jsonify({"error": "not found"}), 404
        return jsonify(j)

    @app.route("/api/job/<job_id>/diff", methods=["GET"])
    def job_diff(job_id):
        job = job_mgr.get_job(job_id)
        if not job:
            return jsonify({"error": "not found"}), 404
        stats = job.get("stats", {}) or {}
        if not stats:
            return jsonify({"error": "no stats available"}), 400
        diffs = {
            rel_path: job_mgr.get_file_diff(job_id, rel_path) or [] for rel_path in stats.keys()
        }
        return jsonify(diffs)

    @app.route("/api/job/<job_id>", methods=["PATCH"])
    def update_job(job_id):
        data = request.get_json() or {}
        try:
            ok = job_mgr.update_job(job_id, data)
            if ok:
                return jsonify({"ok": True})
            else:
                return jsonify({"error": "not found"}), 404
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route("/api/job/<job_id>/rerun", methods=["POST"])
    def rerun_job(job_id):
        """Create a new job based on an existing job's input.

        Note: Passwords are not stored for security reasons.
        For password-protected projects, the user must re-upload with the password.
        """
        job = job_mgr.get_job(job_id)
        if not job:
            return jsonify({"error": "job not found"}), 404

        input_path = job.get("input")
        if not input_path or not os.path.exists(input_path):
            return jsonify({"error": "original input file not found"}), 404

        try:
            # SECURITY: Password is not stored - user must re-enter if needed
            new_job = job_mgr.create_job(input_path, original_name=job.get("name"), password=None)
            return jsonify(new_job), 201
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route("/api/job/<job_id>/file/diff", methods=["GET"])
    def job_file_diff(job_id):
        path = request.args.get("path")
        if not path:
            return jsonify({"error": "path required"}), 400

        # path is like "items/knx.items" (relative to openhab root)
        # normalize path
        path = path.replace("\\", "/")
        if path.startswith("openhab/"):
            path = path[8:]

        diff = job_mgr.get_file_diff(job_id, path)
        if diff is None:
            return jsonify({"error": "diff not available"}), 404
        return jsonify(diff)

    @app.route("/api/job/<job_id>/events")
    def job_events(job_id):
        # Wait briefly for the queue to be available (handles race condition)
        timeout = 5  # seconds
        import time

        start_time = time.time()

        while time.time() - start_time < timeout:
            q = job_mgr.get_queue(job_id)
            if q is not None:
                break
            time.sleep(0.1)  # Brief pause before checking again
        else:
            # After timeout, check one final time
            q = job_mgr.get_queue(job_id)
            if q is None:
                return jsonify({"error": "job not found or not ready"}), 404

        def event_stream():
            while True:
                msg = q.get()
                if msg is None:
                    yield "event: done\ndata: {}\n\n".format(json.dumps({"status": "done"}))
                    break
                yield "data: {}\n\n".format(json.dumps(msg))

        return Response(stream_with_context(event_stream()), mimetype="text/event-stream")

    @app.route("/api/job/<job_id>/rollback", methods=["POST"])
    def rollback(job_id):
        data = request.get_json() or {}
        backup = data.get("backup")
        if package_update_running("openhab.service"):
            return jsonify({"error": "A package update is running."}), 409
        try:
            ok, out = job_mgr.rollback(job_id, backup)
            return jsonify({"ok": ok, "output": out})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route("/api/job/<job_id>", methods=["DELETE"])
    def delete_job(job_id):
        if package_update_running("openhab.service"):
            return jsonify({"error": "A package update is running."}), 409
        try:
            ok = job_mgr.delete_job(job_id)
            return jsonify({"ok": ok})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    def service_operation_lock(service_name):
        # Model deployment also stops and starts the registered openHAB unit.
        return job_mgr.operation_lock if service_name == "openhab.service" else evcc_operation_lock

    def package_update_running(service_name):
        task = service_updates.status()
        return task["state"] == "running" and PACKAGES.get(task["action"]) == service_name

    def has_personal_password():
        acfg = cfg.get("auth", {})
        password_hash = acfg.get("password_hash")
        return (
            acfg.get("enabled")
            and isinstance(password_hash, str)
            and not verify_password(password_hash, "logihome")
        )

    @app.route("/api/service/restart", methods=["POST"])
    def service_restart():
        data = request.get_json(silent=True)
        svc = data.get("service") if isinstance(data, dict) else None
        if not isinstance(svc, str) or not svc:
            return jsonify({"error": "service missing"}), 400
        if svc in MANAGED_SERVICES:
            lock = service_operation_lock(svc)
            if not lock.acquire(blocking=False):
                return jsonify({"ok": False, "output": "A service action is already running."}), 409
            try:
                if package_update_running(svc):
                    return jsonify({"ok": False, "output": "A package update is running."}), 409
                ok, out = restart_service(svc)
            finally:
                lock.release()
            return jsonify({"ok": ok, "output": out})
        ok, out = restart_service(svc)
        return jsonify({"ok": ok, "output": out})

    @app.route("/api/service/<service_name>/actions/<action>", methods=["POST"])
    def service_action(service_name, action):
        if service_name == EDITOR_SERVICE:
            if action not in EDITOR_ACTIONS:
                return jsonify({"error": "Unsupported service or action."}), 404
            if not has_personal_password():
                return jsonify({"error": "Set a personal Web UI password to manage services."}), 403
            status = editor_service_status()
            if status["status"] == "installing" or (action == "install" and status["installed"]):
                return jsonify({"error": "The editor is installed or being installed."}), 409
            if not status["manage_available"]:
                return jsonify({"error": SERVICE_PERMISSION_ERROR}), 403
            if not (status["install_available"] if action == "install" else status["installed"]):
                return jsonify({"error": "Editor services are unavailable."}), 409
            ok, error = run_editor_action(action)
            if not ok:
                return jsonify({"error": error}), 403 if error == SERVICE_PERMISSION_ERROR else 502
            return jsonify({"ok": True}), 202 if action == "install" else 200
        if service_name not in MANAGED_SERVICES or action not in SERVICE_ACTIONS:
            return jsonify({"error": "Unsupported service or action."}), 404
        if not has_personal_password():
            return jsonify({"error": "Set a personal Web UI password to manage services."}), 403
        lock = service_operation_lock(service_name)
        if not lock.acquire(blocking=False):
            return jsonify({"error": "A service action is already running."}), 409
        try:
            if package_update_running(service_name):
                return jsonify({"error": "A package update is running."}), 409
            if get_service_status(service_name)["status"] == "not-found":
                return jsonify({"error": "Service is not installed."}), 404
            ok, output = change_service(service_name, action)
            if ok:
                return jsonify({"ok": True})
            return jsonify({"error": output}), 403 if output == SERVICE_PERMISSION_ERROR else 502
        finally:
            lock.release()

    @app.route("/api/service/<service_name>/journal", methods=["GET"])
    def service_journal(service_name):
        if not has_personal_password():
            data, code = {"error": "Set a personal Web UI password to manage services."}, 403
        elif service_name == EDITOR_SERVICE:
            data, code = editor_journal()
        else:
            data, code = get_service_journal(service_name)
        response = jsonify(data)
        response.headers["Cache-Control"] = "no-store"
        return response, code

    @app.route("/api/service/<service_name>/status", methods=["GET"])
    def service_status(service_name):
        if service_name == EDITOR_SERVICE:
            status = editor_service_status()
            status["can_manage"] = bool(has_personal_password())
            status["panel_enabled"] = editor_session_enabled()
            return jsonify(status), 200, {"Cache-Control": "no-store"}
        status = get_service_status(service_name)
        return jsonify(status)

    @app.route("/api/service/<package>/version", methods=["GET"])
    def service_version(package):
        if package not in PACKAGES:
            return jsonify({"error": "Unsupported service"}), 404
        return jsonify(package_version(package))

    @app.route("/api/service/updates/status", methods=["GET"])
    def service_update_status():
        return jsonify(service_updates.status())

    @app.route("/api/service/updates/<action>", methods=["POST"])
    def service_update_start(action):
        if action not in (*PACKAGES, "refresh"):
            return jsonify({"error": "Unsupported action"}), 404
        # Package installation grants system privileges; require a non-default password hash.
        if not has_personal_password():
            return (
                jsonify({"error": "Set a personal Web UI password before using package updates."}),
                403,
            )
        if request.headers.get("X-Requested-With") != "XMLHttpRequest":
            return jsonify({"error": "Missing request header"}), 403
        data = request.get_json(silent=True)
        version = data.get("version") if isinstance(data, dict) else None
        lock = service_operation_lock(PACKAGES[action]) if action in PACKAGES else None
        ok, message = service_updates.start(action, version, operation_lock=lock)
        return jsonify({"ok": ok, "message": message}), 202 if ok else 409

    @app.route("/api/status")
    def status():
        s = job_mgr.status()
        s["auto_place_unknown"] = cfg.get("general", {}).get("auto_place_unknown", False)
        s["status"] = "ok"
        return jsonify(s)

    @app.route("/api/debug/stats", methods=["GET"])
    def debug_stats():
        """Debug endpoint to check stats generation for the latest job."""
        import json
        import os

        # Get the latest completed job
        all_jobs = job_mgr._jobs
        completed_jobs = [job for job in all_jobs.values() if job.get("status") == "completed"]
        if not completed_jobs:
            return jsonify({"error": "No completed jobs found"})

        latest_job = max(completed_jobs, key=lambda j: j.get("created", 0))
        job_id = latest_job["id"]

        # Check configured paths
        project_root = str(get_paths().install_dir)
        main_config_path = get_paths(project_root).generator_config_file

        if main_config_path.exists():
            with open(main_config_path, "r", encoding="utf-8") as f:
                main_config = json.load(f)
        else:
            # Fallback to defaults
            main_config = {
                "items_path": "openhab/items/knx.items",
                "things_path": "openhab/things/knx.things",
                "sitemaps_path": "openhab/sitemaps/knx.sitemap",
                "influx_path": "openhab/persistence/influxdb.persist",
                "fenster_path": "openhab/rules/fenster.rules",
            }

        # Check actual file locations
        openhab_path = job_mgr.cfg.get("openhab_path", "openhab")
        expected_paths = [
            main_config.get("items_path", "openhab/items/knx.items"),
            main_config.get("things_path", "openhab/things/knx.things"),
            main_config.get("sitemaps_path", "openhab/sitemaps/knx.sitemap"),
            main_config.get("influx_path", "openhab/persistence/influxdb.persist"),
            main_config.get("fenster_path", "openhab/rules/fenster.rules"),
        ]

        # Build full paths
        actual_paths = []
        for config_path in expected_paths:
            if os.path.isabs(config_path):
                full_path = config_path
            else:
                full_path = os.path.join(openhab_path, config_path)
                if not os.path.exists(full_path):
                    full_path = config_path  # Try as-is
            actual_paths.append(
                {
                    "config_path": config_path,
                    "full_path": full_path,
                    "exists": os.path.exists(full_path),
                    "size": (os.path.getsize(full_path) if os.path.exists(full_path) else 0),
                }
            )

        # Also scan the entire openhab directory for generated files
        generated_files = []
        if os.path.exists(openhab_path):
            for root, dirs, files in os.walk(openhab_path):
                for file in files:
                    if file.endswith(
                        (
                            ".items",
                            ".things",
                            ".sitemap",
                            ".rules",
                            ".persist",
                            ".script",
                            ".transform",
                        )
                    ):
                        full_path = os.path.join(root, file)
                        rel_path = os.path.relpath(full_path, openhab_path)
                        generated_files.append(
                            {
                                "path": rel_path,
                                "full_path": full_path,
                                "size": os.path.getsize(full_path),
                            }
                        )

        return jsonify(
            {
                "job_id": job_id,
                "openhab_path": openhab_path,
                "configured_paths": actual_paths,
                "generated_files": generated_files,
                "job_stats": latest_job.get("stats", {}),
            }
        )

    @app.route("/api/debug/config", methods=["GET"])
    def debug_config():
        """Debug endpoint to check the current configuration."""
        # Get the main config (from the main config.json)
        project_root = str(get_paths().install_dir)
        main_config_path = get_paths(project_root).generator_config_file

        main_config = {}
        if main_config_path.exists():
            with open(main_config_path, "r", encoding="utf-8") as f:
                main_config = json.load(f)

        # Return both main config and backend config
        return jsonify(
            {
                "backend_config": {
                    "openhab_path": job_mgr.cfg.get("openhab_path", "openhab"),
                    "jobs_dir": job_mgr.cfg.get("jobs_dir", "./var/lib/knx_to_openhab"),
                    "backups_dir": job_mgr.cfg.get("backups_dir", "./var/backups/knx_to_openhab"),
                    "retention": job_mgr.cfg.get("retention", {}),
                },
                "main_config_paths": {
                    "items_path": main_config.get("items_path", "openhab/items/knx.items"),
                    "things_path": main_config.get("things_path", "openhab/things/knx.things"),
                    "sitemaps_path": main_config.get(
                        "sitemaps_path", "openhab/sitemaps/knx.sitemap"
                    ),
                    "influx_path": main_config.get(
                        "influx_path", "openhab/persistence/influxdb.persist"
                    ),
                    "fenster_path": main_config.get("fenster_path", "openhab/rules/fenster.rules"),
                },
                "project_root": project_root,
                "main_config_exists": main_config_path.exists(),
            }
        )

    @app.route("/api/version", methods=["GET"])
    def get_version():
        """Get current version information."""
        try:
            version_info = updater.get_current_version()
            return jsonify(version_info)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route("/api/version/check", methods=["GET"])
    def check_version():
        """Check for available updates from GitHub."""
        try:
            update_info = updater.check_for_updates()
            return jsonify(update_info)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route("/api/version/update", methods=["POST"])
    def trigger_update():
        """Trigger the self-update process."""
        acfg = cfg.get("auth", {})
        if acfg.get("enabled") and not acfg.get("password_hash"):
            setup_script = _setup_recovery_script(project_root, __file__)
            if setup_script is None:
                recovery_instruction = (
                    "No safe setup script is available for this installation.\n"
                    "Restore or reinstall a verified release before retrying."
                )
            else:
                recovery_instruction = (
                    "Run the following command from an interactive SSH terminal:\n"
                    f"sudo bash {shlex.quote(str(setup_script))}\n"
                    "(for example, ssh -t). Setup will ask for a Web UI password; then retry the update."
                )
            return (
                jsonify(
                    {
                        "error": (
                            "A migrated Web UI password hash is required before updating.\n"
                            f"{recovery_instruction}"
                        )
                    }
                ),
                409,
            )
        try:
            # Check if running on Windows (dev) or Linux (prod)
            if sys.platform == "win32":
                return jsonify(
                    {
                        "status": "simulated",
                        "message": "Update simulation: Script would run on Linux.",
                    }
                )

            success, message = updater.trigger_update()
            if success:
                return jsonify({"status": "updating", "message": message})
            else:
                return jsonify({"error": message}), 500
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route("/api/version/log", methods=["GET"])
    def get_update_log():
        """Get the log of the last update attempt."""
        return jsonify({"log": updater.get_update_log()})

    @app.route("/api/file/preview", methods=["GET"])
    def file_preview():
        """Preview a generated OpenHAB configuration file."""
        file_path = request.args.get("path", "")
        backup_name = request.args.get("backup", None)  # Optional: fetch from backup
        job_id = request.args.get("job_id", None)  # Optional: fetch from job staging

        if not file_path:
            return jsonify({"error": "path parameter required"}), 400

        # Security: Allow files within openhab directory OR jobs directory
        openhab_base = os.path.normpath(os.path.abspath(cfg.get("openhab_path", "openhab")))
        jobs_base = os.path.normpath(os.path.abspath(cfg.get("jobs_dir", "jobs")))
        requested_path = os.path.normpath(os.path.abspath(file_path))

        # Check if requested path is safe (within allowed directories)
        # Use os.path.commonpath to prevent prefix-based bypasses
        def _is_path_under(path: str, base: str) -> bool:
            """Check if path is safely under base directory."""
            try:
                return os.path.commonpath([path, base]) == base
            except ValueError:
                return False

        is_safe = _is_path_under(requested_path, openhab_base) or _is_path_under(
            requested_path, jobs_base
        )

        # Enhanced security: If job_id is provided, whitelist paths from job stats
        if not is_safe and job_id:
            job = job_mgr.get_job(job_id)
            if job and "stats" in job:
                for stat in job["stats"].values():
                    # Check both staged and real paths
                    staged = stat.get("staged_path")
                    real = stat.get("real_path")
                    if staged and os.path.normpath(os.path.abspath(staged)) == requested_path:
                        is_safe = True
                        break
                    if real and os.path.normpath(os.path.abspath(real)) == requested_path:
                        is_safe = True
                        break

        if not is_safe:
            return (
                jsonify({"error": "access denied: path outside allowed directories"}),
                403,
            )

        # If job_id specified, check staged files
        if job_id:
            job = job_mgr.get_job(job_id)
            if job:
                rel_path = os.path.relpath(requested_path, openhab_base).replace("\\", "/")
                staged_path = None

                # 1. Try to get from stats (new jobs)
                if "stats" in job and rel_path in job["stats"]:
                    staged_path = job["stats"][rel_path].get("staged_path")

                # 2. Fallback: construct from staging_dir (supports older jobs on remote)
                if (not staged_path or not os.path.exists(staged_path)) and "staging_dir" in job:
                    staged_path = os.path.join(job["staging_dir"], "openhab", rel_path)

                if staged_path and os.path.isfile(staged_path):
                    try:
                        with open(staged_path, "r", encoding="utf-8", errors="replace") as f:
                            content = f.read()

                        if len(content) > 1024 * 1024:
                            content = (
                                content[: 1024 * 1024]
                                + "\n\n... [Content truncated, file too large]"
                            )

                        return jsonify(
                            {
                                "path": file_path,
                                "content": content,
                                "size": os.path.getsize(staged_path),
                                "from_staged": True,
                                "job_id": job_id,
                            }
                        )
                    except Exception as e:
                        return (
                            jsonify({"error": f"failed to read staged file: {str(e)}"}),
                            500,
                        )
            # If job not found or file not in staged, fall back to current/backup logic

        # If backup specified, extract file from backup
        if backup_name:
            # Use the configured backup directory from config, with a sensible default
            project_root = str(get_paths().install_dir)
            backups_dir_config = cfg.get("backups_dir", "var/backups/knx_to_openhab")
            if not os.path.isabs(backups_dir_config):
                backups_dir = os.path.join(project_root, backups_dir_config)
            else:
                backups_dir = backups_dir_config
            backup_path = os.path.join(backups_dir, backup_name)

            if not os.path.isfile(backup_path):
                return jsonify({"error": "backup not found"}), 404

            try:
                # Get relative path within openhab directory
                rel_path = os.path.relpath(requested_path, openhab_base)
                # Normalize to forward slashes for tarfile
                rel_path = rel_path.replace("\\", "/")

                # Extract file from backup
                with tarfile.open(backup_path, "r:gz") as tar:
                    # Backup contains directory named 'openhab', so prepend it
                    member_path = f"openhab/{rel_path}"
                    try:
                        # Validate member path to prevent path traversal
                        normalized_member = os.path.normpath(member_path)
                        if ".." in normalized_member.split(os.sep) or os.path.isabs(member_path):
                            return jsonify({"error": "invalid path in backup"}), 400

                        member = tar.getmember(member_path)
                        f = tar.extractfile(member)
                        if f:
                            content = f.read().decode("utf-8", errors="replace")
                            # Limit content size
                            if len(content) > 1024 * 1024:
                                content = (
                                    content[: 1024 * 1024]
                                    + "\n\n... [Content truncated, file too large]"
                                )
                            return jsonify(
                                {
                                    "path": file_path,
                                    "content": content,
                                    "size": member.size,
                                    "from_backup": True,
                                }
                            )
                        else:
                            return jsonify({"error": "file not found in backup"}), 404
                    except KeyError:
                        return jsonify({"error": "file not found in backup"}), 404
            except Exception as e:
                return (
                    jsonify({"error": f"failed to read file from backup: {str(e)}"}),
                    500,
                )

        # Otherwise, read current file
        if not os.path.isfile(requested_path):
            return jsonify({"error": "file not found"}), 404

        # Read file content
        try:
            with open(requested_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()

            # Limit content size to prevent memory issues (max 1MB)
            if len(content) > 1024 * 1024:
                content = content[: 1024 * 1024] + "\n\n... [Content truncated, file too large]"

            return jsonify(
                {
                    "path": file_path,
                    "content": content,
                    "size": os.path.getsize(requested_path),
                    "from_backup": False,
                }
            )
        except Exception as e:
            return jsonify({"error": f"failed to read file: {str(e)}"}), 500

    @app.route("/api/homekit/bridges", methods=["GET", "POST"])
    def homekit_bridges():
        from homekit_config import bridge_count

        from .homekit_bridges import HomekitBridgeError, configured_client

        try:
            if request.method == "GET":
                return jsonify(configured_client().status())
            if package_update_running("openhab.service"):
                return jsonify({"error": "A package update is running."}), 409
            payload = request.get_json(silent=True)
            if not isinstance(payload, dict) or "count" not in payload:
                return jsonify({"error": "count is required", "code": "invalid_count"}), 400
            count = bridge_count({"homekit_bridge_count": payload["count"]})
            with job_mgr.operation_lock:
                return jsonify(configured_client().ensure_count(count))
        except HomekitBridgeError as error:
            return jsonify({"error": str(error), "code": error.code}), error.status
        except ValueError:
            return (
                jsonify({"error": "count must be a positive integer", "code": "invalid_count"}),
                400,
            )

    @app.route("/api/config", methods=["GET"])
    def get_config():
        """Get the current configuration."""
        try:
            # Load the main config.json file which contains knxproject_to_openhab settings
            main_config = load_generator_config(project_root)
            return jsonify(main_config)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route("/api/gateway/state", methods=["GET"])
    def get_gateway_state():
        """Return generator-file state; OpenHAB runtime status is never queried."""
        try:
            state = dict(job_mgr.get_gateway_state())
            source = job_mgr.get_last_deployed_gateway_source()
            state["active_path"] = state.get("configured_path") or state.get("managed_path")
            state["detected_gateway_ip"] = (
                source.get("detected_gateway_ip") if source is not None else None
            )
            state["reset_available"] = source is not None
            state["runtime_status"] = "not_checked"
            return jsonify(state)
        except ValueError as error:
            return jsonify({"error": str(error)}), 409
        except Exception as error:
            logger.exception("Failed to read KNX gateway state")
            return jsonify({"error": str(error)}), 500

    @app.route("/api/gateway/ip", methods=["POST"])
    def apply_gateway_ip():
        """Apply a validated gateway IP to the managed file and generator config."""
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify({"error": "Request body must be a JSON object"}), 400
        ip_address = payload.get("ip_address")
        if not isinstance(ip_address, str) or not ip_address.strip():
            return jsonify({"error": "A non-empty IP address is required"}), 400

        if package_update_running("openhab.service"):
            return jsonify({"error": "A package update is running."}), 409
        try:
            result = dict(job_mgr.apply_gateway_ip(ip_address))
            result["runtime_status"] = "not_checked"
            return jsonify(result)
        except ValueError as error:
            status = 400 if "IP address" in str(error) else 409
            return jsonify({"error": str(error)}), status
        except Exception as error:
            logger.exception("Failed to apply KNX gateway IP")
            return jsonify({"error": str(error)}), 500

    @app.route("/api/gateway/ip/reset", methods=["POST"])
    def reset_gateway_ip():
        """Restore the last successfully deployed ETS gateway configuration."""
        if package_update_running("openhab.service"):
            return jsonify({"error": "A package update is running."}), 409
        try:
            result = dict(job_mgr.restore_gateway_ip())
            result["runtime_status"] = "not_checked"
            return jsonify(result)
        except ValueError as error:
            return jsonify({"error": str(error)}), 409
        except Exception as error:
            logger.exception("Failed to restore KNX gateway IP")
            return jsonify({"error": str(error)}), 500

    @app.route("/api/gateway/ip/undo", methods=["POST"])
    def undo_gateway_ip():
        """Undo the latest live gateway update without restoring other outputs."""
        if package_update_running("openhab.service"):
            return jsonify({"error": "A package update is running."}), 409
        try:
            result = dict(job_mgr.undo_gateway_ip())
            result["runtime_status"] = "not_checked"
            return jsonify(result)
        except ValueError as error:
            return jsonify({"error": str(error)}), 409
        except Exception as error:
            logger.exception("Failed to undo KNX gateway IP change")
            return jsonify({"error": str(error)}), 500

    @app.route("/api/config", methods=["POST"])
    def set_config():
        """Update the configuration."""
        if package_update_running("openhab.service"):
            return jsonify({"error": "A package update is running."}), 409
        try:
            new_config = request.get_json()
            if not new_config:
                return jsonify({"error": "No config data provided"}), 400

            # Validate that it's a dict
            if not isinstance(new_config, dict):
                return jsonify({"error": "Config must be a JSON object"}), 400

            from homekit_config import bridge_count

            general = new_config.get("general", {})
            if not isinstance(general, dict):
                return jsonify({"error": "general must be a JSON object"}), 400
            try:
                bridge_count(general)
            except ValueError as error:
                return jsonify({"error": str(error)}), 400

            with job_mgr.operation_lock, job_mgr.gateway_state_lock:
                # Keep provisioning serialized with live gateway edits and deployments.
                previous_config = load_generator_config(project_root)
                previous_devices = previous_config.get("devices", {})
                previous_gateway = (
                    previous_devices.get("gateway", {})
                    if isinstance(previous_devices, dict)
                    else {}
                )
                previous_override = (
                    previous_gateway.get("ip_address", "")
                    if isinstance(previous_gateway, dict)
                    else ""
                ) or ""
                new_devices = new_config.get("devices", {})
                new_gateway = (
                    new_devices.get("gateway", {}) if isinstance(new_devices, dict) else {}
                )
                new_override = (
                    new_gateway.get("ip_address", "") if isinstance(new_gateway, dict) else ""
                ) or ""
                gateway_override_changed = previous_override != new_override
                previous_yaml_path = previous_config.get("yaml_path", "openhab/yaml/knx.yaml")
                new_yaml_path = new_config.get("yaml_path", "openhab/yaml/knx.yaml")
                provision_yaml = (
                    new_yaml_path != previous_yaml_path
                    and get_paths(project_root).secrets_file is not None
                )
                save_generator_config(new_config, project_root)
                if gateway_override_changed:
                    job_mgr.clear_gateway_undo_snapshot()

                if provision_yaml:
                    try:
                        result = subprocess.run(
                            [
                                "sudo",
                                "-n",
                                "/usr/local/sbin/knxohui-service-update",
                                "provision-yaml",
                            ],
                            capture_output=True,
                            text=True,
                            timeout=30,
                            check=False,
                        )
                        if result.returncode != 0:
                            detail = result.stderr.strip() or result.stdout.strip()
                            raise RuntimeError(detail or "root provisioning action failed")
                    except Exception as error:
                        rollback_config = dict(new_config)
                        if "yaml_path" in previous_config:
                            rollback_config["yaml_path"] = previous_config["yaml_path"]
                        else:
                            rollback_config.pop("yaml_path", None)
                        try:
                            save_generator_config(rollback_config, project_root)
                        except Exception:
                            logger.exception(
                                "Could not restore YAML path after provisioning failed"
                            )
                        return jsonify({"error": f"Unable to provision YAML output: {error}"}), 500

            return jsonify({"message": "Configuration updated successfully"})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route("/api/config/schema", methods=["GET"])
    def get_config_schema():
        """Get the configuration schema."""
        try:
            schema_path = os.path.join(os.path.dirname(__file__), "config_schema.json")
            with open(schema_path, "r", encoding="utf-8") as f:
                schema = json.load(f)
            return jsonify(schema)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route("/api/project/preview", methods=["POST"])
    def project_preview():
        """Preview a KNX project structure without processing it."""
        if "file" not in request.files:
            return jsonify({"error": "no file part"}), 400
        f = request.files["file"]
        if f.filename == "":
            return jsonify({"error": "no selected file"}), 400

        fn = secure_filename(f.filename)
        password = request.form.get("password") or None
        temp_path = os.path.join(app.config["UPLOAD_FOLDER"], f"temp_{uuid.uuid4().hex}_{fn}")
        try:
            # Save to Werkzeug's spooled stream target, then inspect the file
            # on disk so large projects are not copied into process RAM.
            f.save(temp_path)
            result = validate_upload_from_path(
                temp_path,
                max_size=app.config["MAX_CONTENT_LENGTH"],
                **get_zip_validation_options(cfg.get("security", {})),
                password=password,
            )
            if not result.valid:
                return jsonify({"error": result.error_message}), 400

            import importlib

            knxmod = importlib.import_module("knxproject_to_openhab")

            # Load project (json dump or parse knxproj)
            if temp_path.lower().endswith(".json"):
                with open(temp_path, "r", encoding="utf8") as file:
                    project = json.load(file)
            else:
                # Parse knxproj archive using XKNXProj
                project = knxmod.parse_knx_project(temp_path, password)

            # Get building structure
            building = knxmod.create_building(project)
            addresses = knxmod.get_addresses(project)
            house = knxmod.put_addresses_in_building(building, addresses, project)

            # Extract metadata
            project_name = house[0].get("name_long") if house else None
            gateway_ip = knxmod.get_gateway_ip(project)
            homekit_enabled = _preview_homekit_enabled(knxmod, project, project_root)
            alexa_enabled = knxmod.is_alexa_enabled(project)

            # Detect unknown items (addresses without proper room/floor assignments or with default names)
            unknown_items = []
            for addr in addresses:
                floor_name = addr.get("Floor", "").strip()
                room_name = addr.get("Room", "").strip()

                # Check if floor or room is unknown/empty
                if (
                    (not floor_name or floor_name.upper() in ["UNKNOWN", "UNBEKANNT"])
                    or (not room_name or room_name.upper() in ["UNKNOWN", "UNBEKANNT"])
                    or (not floor_name and not room_name)
                ):  # Items without both floor and room
                    unknown_items.append(
                        {
                            "name": addr.get("Group name", "Unknown Address"),
                            "address": addr.get("Address", "N/A"),
                            "floor": floor_name or "None",
                            "room": room_name or "None",
                        }
                    )

            # Build preview structure
            preview_data = {
                "metadata": {
                    "project_name": project_name,
                    "gateway_ip": gateway_ip,
                    "homekit_enabled": homekit_enabled,
                    "alexa_enabled": alexa_enabled,
                    "total_addresses": len(addresses),
                    "unknown_items": unknown_items,
                },
                "buildings": [],
            }

            if house:
                for building_data in house:
                    building_info = {
                        "name": building_data.get(
                            "Description",
                            building_data.get("Group name", "Unknown Building"),
                        ),
                        "description": building_data.get("name_long", ""),
                        "floors": [],
                    }

                    for floor_data in building_data.get("floors", []):
                        floor_info = {
                            "name": floor_data.get(
                                "Description",
                                floor_data.get("Group name", "Unknown Floor"),
                            ),
                            "description": floor_data.get("name_long", ""),
                            "rooms": [],
                        }

                        for room_data in floor_data.get("rooms", []):
                            # Format addresses to ensure they have the required fields
                            raw_addresses = room_data.get("Addresses", [])
                            formatted_addresses = []
                            for addr in raw_addresses:
                                formatted_addr = {
                                    "Group name": addr.get(
                                        "Group name",
                                        addr.get("name", "Unknown Address"),
                                    ),
                                    "Address": addr.get("Address", addr.get("address", "N/A")),
                                }
                                formatted_addresses.append(formatted_addr)

                            room_info = {
                                "name": room_data.get(
                                    "Description",
                                    room_data.get("Group name", "Unknown Room"),
                                ),
                                "description": room_data.get("name_long", ""),
                                "address_count": len(formatted_addresses),
                                "device_count": len(room_data.get("devices", [])),
                                "addresses": formatted_addresses,
                            }
                            floor_info["rooms"].append(room_info)

                        building_info["floors"].append(floor_info)

                    preview_data["buildings"].append(building_info)

            return jsonify(preview_data)

        except Exception as e:
            friendly_msg = _password_error_message(e)
            if friendly_msg:
                return jsonify({"error": friendly_msg}), 400
            return jsonify({"error": str(e)}), 400 if isinstance(e, ValueError) else 500
        finally:
            # Clean up temp file safely
            try:
                if os.path.exists(temp_path):
                    os.remove(temp_path)
            except OSError as e:
                logger.warning("Failed to remove temp file %s: %s", temp_path, e)

    @app.route("/api/job/<job_id>/deploy", methods=["POST"])
    def job_deploy(job_id):
        if package_update_running("openhab.service"):
            return jsonify({"error": "A package update is running."}), 409
        try:
            success, msg = job_mgr.deploy(job_id)
            return jsonify({"success": success, "message": msg})
        except ValueError as e:
            if "not found" in str(e).lower():
                return jsonify({"error": str(e)}), 404
            return jsonify({"error": str(e)}), 400
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route("/api/job/<job_id>/preview", methods=["GET"])
    def job_preview(job_id):
        """Generate structure preview for a past job."""
        job = job_mgr.get_job(job_id)
        if not job:
            return jsonify({"error": "job not found"}), 404

        # A completed password-protected project cannot be parsed again after
        # its passphrase has been cleared. Prefer the safe, cached projection.
        cached_preview = job_mgr.get_job_preview(job_id)
        if isinstance(cached_preview, dict):
            return jsonify(_refresh_cached_preview_homekit(cached_preview, project_root))

        input_path = job.get("input")
        if not input_path or not os.path.exists(input_path):
            return jsonify({"error": "job input file not found"}), 404

        try:
            # SECURITY: Get password from in-memory store (not from job JSON)
            passwords = getattr(job_mgr, "_passwords", {})
            password = passwords.get(job_id)

            # Load project (json dump or parse knxproj)
            if input_path.lower().endswith(".json"):
                with open(input_path, "r", encoding="utf8") as file:
                    project = json.load(file)
            else:
                # Parse knxproj archive using XKNXProj
                from xknxproject.xknxproj import XKNXProj

                knxproj = XKNXProj(path=input_path, password=password, language="de-DE")
                project = knxproj.parse()

            # Extract project metadata
            import importlib

            knxmod = importlib.import_module("knxproject_to_openhab")

            # Get building structure
            building = knxmod.create_building(project)
            addresses = knxmod.get_addresses(project)
            house = knxmod.put_addresses_in_building(building, addresses, project)

            # Extract metadata
            project_name = house[0].get("name_long") if house else None
            gateway_ip = knxmod.get_gateway_ip(project)
            homekit_enabled = _preview_homekit_enabled(knxmod, project, project_root)
            alexa_enabled = knxmod.is_alexa_enabled(project)

            # Detect unknown items (addresses without proper room/floor assignments or with default names)
            unknown_items = []
            for addr in addresses:
                floor_name = addr.get("Floor", "").strip()
                room_name = addr.get("Room", "").strip()

                # Check if floor or room is unknown/empty
                if (
                    (not floor_name or floor_name.upper() in ["UNKNOWN", "UNBEKANNT"])
                    or (not room_name or room_name.upper() in ["UNKNOWN", "UNBEKANNT"])
                    or (not floor_name and not room_name)
                ):  # Items without both floor and room
                    unknown_items.append(
                        {
                            "name": addr.get("Group name", "Unknown Address"),
                            "address": addr.get("Address", "N/A"),
                            "floor": floor_name or "None",
                            "room": room_name or "None",
                        }
                    )

            # Build preview structure
            preview_data = {
                "metadata": {
                    "project_name": project_name,
                    "gateway_ip": gateway_ip,
                    "homekit_enabled": homekit_enabled,
                    "alexa_enabled": alexa_enabled,
                    "total_addresses": len(addresses),
                    "unknown_items": unknown_items,
                },
                "buildings": [],
            }

            if house:
                for building_data in house:
                    building_info = {
                        "name": building_data.get(
                            "Description",
                            building_data.get("Group name", "Unknown Building"),
                        ),
                        "description": building_data.get("name_long", ""),
                        "floors": [],
                    }

                    for floor_data in building_data.get("floors", []):
                        floor_info = {
                            "name": floor_data.get(
                                "Description",
                                floor_data.get("Group name", "Unknown Floor"),
                            ),
                            "description": floor_data.get("name_long", ""),
                            "rooms": [],
                        }

                        for room_data in floor_data.get("rooms", []):
                            # Format addresses to ensure they have the required fields
                            raw_addresses = room_data.get("Addresses", [])
                            formatted_addresses = []
                            for addr in raw_addresses:
                                formatted_addr = {
                                    "Group name": addr.get(
                                        "Group name",
                                        addr.get("name", "Unknown Address"),
                                    ),
                                    "Address": addr.get("Address", addr.get("address", "N/A")),
                                }
                                formatted_addresses.append(formatted_addr)

                            room_info = {
                                "name": room_data.get(
                                    "Description",
                                    room_data.get("Group name", "Unknown Room"),
                                ),
                                "description": room_data.get("name_long", ""),
                                "address_count": len(formatted_addresses),
                                "device_count": len(room_data.get("devices", [])),
                                "addresses": formatted_addresses,
                            }
                            floor_info["rooms"].append(room_info)

                        building_info["floors"].append(floor_info)

                    preview_data["buildings"].append(building_info)

            return jsonify(preview_data)

        except Exception as e:
            friendly_msg = _password_error_message(e)
            if friendly_msg:
                return jsonify({"error": friendly_msg}), 400
            return jsonify({"error": str(e)}), 500

    @app.route("/api/openhab/cloud-info", methods=["GET"])
    def openhab_cloud_info():
        """Read openHAB Cloud UUID and Secret from the local filesystem."""
        candidate_paths = [
            ("/var/lib/openhab/uuid", "/var/lib/openhab/openhabcloud/secret"),
            ("/var/lib/openhab2/uuid", "/var/lib/openhab2/openhabcloud/secret"),
        ]
        openhab_userdata = cfg.get("openhab_userdata", None)
        if openhab_userdata:
            candidate_paths.insert(
                0,
                (
                    os.path.join(openhab_userdata, "uuid"),
                    os.path.join(openhab_userdata, "openhabcloud", "secret"),
                ),
            )

        uuid_val = secret_val = uuid_path_found = secret_path_found = None

        for uuid_p, secret_p in candidate_paths:
            if os.path.isfile(uuid_p) and not uuid_val:
                try:
                    with open(uuid_p, "r", encoding="utf-8") as f:
                        uuid_val = f.read().strip()
                    uuid_path_found = uuid_p
                except Exception:
                    pass
            if os.path.isfile(secret_p) and not secret_val:
                try:
                    with open(secret_p, "r", encoding="utf-8") as f:
                        secret_val = f.read().strip()
                    secret_path_found = secret_p
                except Exception:
                    pass

        return jsonify(
            {
                "uuid": uuid_val,
                "secret": secret_val,
                "uuid_path": uuid_path_found,
                "secret_path": secret_path_found,
            }
        )

    if __name__ == "__main__":
        host = cfg.get("bind_host", "0.0.0.0")
        port = cfg.get("port", 8080)
        app.run(host=host, port=port)
else:
    # Provide a minimal message when Flask is not available
    if __name__ == "__main__":
        print("Flask is not installed. Please install requirements to run the server.")
