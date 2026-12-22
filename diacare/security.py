"""Sign-in state, CSRF protection, role checks, password rules, security headers and the audit log."""
from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta
from functools import wraps

from flask import abort, current_app, flash, g, has_request_context, redirect, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from . import config
from .db import ex, q1
from .utils import MAX_ID, now_str

COMMON_PASSWORDS = {
    "password", "password1", "password123", "12345678", "123456789", "1234567890", "qwerty123",
    "qwertyuiop", "iloveyou1", "admin123", "admin1234", "welcome1", "welcome123", "abc12345", "letmein1",
}

# scrypt needs OpenSSL support in Python's hashlib; fall back to PBKDF2 where it is missing.
_HASH_METHOD = "scrypt" if hasattr(hashlib, "scrypt") else "pbkdf2:sha256:600000"
_DUMMY_HASH = generate_password_hash("not-a-real-password", method=_HASH_METHOD)

CSP = ("default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; object-src 'none'; "
       "base-uri 'self'; form-action 'self'; frame-ancestors 'none'")


# ---------------------------------------------------------------- passwords
def hash_password(password: str) -> str:
    return generate_password_hash(password, method=_HASH_METHOD)


def verify_password(stored_hash: str | None, password: str) -> bool:
    """Constant-effort check: an unknown account costs the same time as a wrong password."""
    return check_password_hash(stored_hash or _DUMMY_HASH, password) and stored_hash is not None


def password_problems(password: str, email: str = "") -> list[str]:
    problems = []
    if len(password) < config.PASSWORD_MIN_LENGTH:
        problems.append(f"Use at least {config.PASSWORD_MIN_LENGTH} characters.")
    if len(password) > 200:
        problems.append("Use at most 200 characters.")
    if not any(c.isalpha() for c in password) or not any(c.isdigit() for c in password):
        problems.append("Include at least one letter and one number.")
    if password.lower() in COMMON_PASSWORDS:
        problems.append("That password is too common.")
    if email and password.lower() == email.lower():
        problems.append("The password must not be your e-mail address.")
    return problems


def temporary_password() -> str:
    """A random one-time password. The fixed letters and the final digit make sure it always meets
    the app's own rule (a letter and a number), whatever the random part happens to contain."""
    return "Dc-" + secrets.token_urlsafe(9) + str(secrets.randbelow(10))


# ---------------------------------------------------------------- sessions
def _account_key(user) -> str:
    """Ties a session to one account, not just to a user id.

    The session cookie is signed by the server but lives in the browser, so it outlives the account it
    was issued for. Without this, the cookie of a deleted account would sign its holder in as whoever
    is later given the same id (after a delete, or after the database file is replaced).
    """
    material = f"{user['id']}|{user['created_at']}|{user['password_hash']}".encode("utf-8")
    return hmac.new(str(current_app.secret_key).encode("utf-8"), material, hashlib.sha256).hexdigest()[:32]


def sign_in(user) -> None:
    csrf = session.get("_csrf")
    session.clear()
    session.permanent = True
    session["uid"] = user["id"]
    session["sv"] = user["session_version"]
    session["ak"] = _account_key(user)
    session["_csrf"] = csrf or secrets.token_urlsafe(32)


def sign_out() -> None:
    session.clear()


def load_user() -> None:
    """before_request: attach the signed-in user to ``g.user`` (or None)."""
    g.user = None
    uid = session.get("uid")
    if uid is None:
        return
    user = q1("SELECT * FROM users WHERE id = ?", uid) if isinstance(uid, int) and 0 < uid <= MAX_ID else None
    if (user and user["is_active"] and user["session_version"] == session.get("sv")
            and hmac.compare_digest(str(session.get("ak") or ""), _account_key(user))):
        g.user = user
    else:
        session.clear()


def check_ids() -> None:
    """before_request: a number in the address that is too large to be a row id is simply 'not found'.

    Flask's ``<int:...>`` accepts any number of digits, but SQLite raises an error for integers above
    2**63 - 1, which would otherwise surface as a server error.
    """
    for value in (request.view_args or {}).values():
        if isinstance(value, int) and not isinstance(value, bool) and value > MAX_ID:
            abort(404)


def enforce_password_change():
    """before_request: a user with a temporary password can only change it or sign out."""
    if g.get("user") and g.user["must_change_password"]:
        if request.endpoint not in ("auth.account", "auth.logout", "static"):
            flash("Please choose a new password before continuing.", "warning")
            return redirect(url_for("auth.account"))
    return None


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.get("user") is None:
            if request.method == "GET":
                session["next"] = request.full_path if request.query_string else request.path
            return redirect(url_for("auth.login"))
        return view(*args, **kwargs)
    return wrapped


def role_required(*roles):
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if g.user["role"] not in roles:
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorator


def home_endpoint(role: str) -> str:
    return {"patient": "patient.dashboard", "doctor": "doctor.patients", "admin": "admin.overview"}[role]


# ---------------------------------------------------------------- lockout
def is_locked(user) -> bool:
    return bool(user["locked_until"]) and user["locked_until"] > now_str()


def register_failed_login(user) -> bool:
    """Count a wrong password. Returns True if this attempt locked the account.

    The count is raised inside the database, not from the row read at the start of the request:
    several wrong guesses sent at the same moment would otherwise all be counted as "the first".
    """
    ex("UPDATE users SET failed_logins = failed_logins + 1 WHERE id = ?", user["id"])
    current = q1("SELECT failed_logins FROM users WHERE id = ?", user["id"])
    if current and current["failed_logins"] >= config.LOCKOUT_THRESHOLD:
        until = (datetime.now() + timedelta(minutes=config.LOCKOUT_MINUTES)).strftime("%Y-%m-%d %H:%M:%S")
        ex("UPDATE users SET failed_logins = 0, locked_until = ? WHERE id = ?", until, user["id"])
        return True
    return False


def register_successful_login(user) -> None:
    ex("UPDATE users SET failed_logins = 0, locked_until = NULL, last_login_at = ? WHERE id = ?",
       now_str(), user["id"])


# ---------------------------------------------------------------- CSRF
def csrf_token() -> str:
    token = session.get("_csrf")
    if not token:
        token = session["_csrf"] = secrets.token_urlsafe(32)
    return token


def check_csrf() -> None:
    """before_request: every state-changing request must carry the session's token."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    sent = request.form.get("_csrf") or request.headers.get("X-CSRF-Token") or ""
    expected = session.get("_csrf") or ""
    if not expected or not hmac.compare_digest(sent, expected):
        abort(400, description="This form has expired or was not sent from DiaCare. Go back, reload the page and try again.")


# ---------------------------------------------------------------- headers
def set_security_headers(response):
    if not g.get("skip_csp"):
        response.headers.setdefault("Content-Security-Policy", CSP)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    if current_app.config.get("SESSION_COOKIE_SECURE"):
        # Only when the site is declared to be behind HTTPS (DIACARE_HTTPS=1).
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    if request.endpoint != "static":
        # Health data must not be kept in browser or proxy caches.
        response.headers["Cache-Control"] = "no-store"
    return response


# ---------------------------------------------------------------- audit log
def audit(action: str, target: str | None = None, detail: str | None = None, actor=None) -> None:
    actor = actor if actor is not None else g.get("user")
    ex("INSERT INTO audit_log (ts, actor_id, actor_label, action, target, detail, ip) VALUES (?, ?, ?, ?, ?, ?, ?)",
       now_str(),
       actor["id"] if actor else None,
       f"{actor['email']} ({actor['role']})" if actor else None,
       action, target, (detail or "")[:500] or None,
       request.remote_addr if has_request_context() else None)
