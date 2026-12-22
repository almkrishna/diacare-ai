"""DiaCare AI web app: diabetes screening, report analysis and lifestyle recommendations.

An academic decision-support prototype. It does not diagnose.
"""
from __future__ import annotations

import os
from datetime import date, timedelta
from pathlib import Path

from flask import Flask, g, render_template, request
from markupsafe import Markup

from . import config, network, security
from .db import close_db, init_db, scalar
from .utils import fmt_date, fmt_datetime, fmt_num, now_str

NAV = {
    "patient": [
        ("patient.dashboard", "Dashboard", "home"),
        ("patient.reports", "Reports and labs", "file"),
        ("patient.screening", "Screening", "pulse"),
        ("patient.lifestyle", "Lifestyle log", "heart"),
        ("patient.my_plan", "My plan", "checklist"),
        ("patient.progress", "Progress", "chart"),
        ("patient.glucose", "Glucose sensor", "droplet"),
        ("patient.care_team", "Care team", "users"),
        ("patient.connect", "Connect data", "link"),
        ("patient.profile", "Profile", "user"),
    ],
    "doctor": [("doctor.patients", "My patients", "users")],
    "admin": [
        ("admin.overview", "Overview", "home"),
        ("admin.users", "Users", "users"),
        ("admin.assignments", "Care assignments", "link"),
        ("admin.audit_log", "Audit log", "clipboard"),
    ],
}
COMMON_NAV = [("main.model", "Model and evidence", "cube"), ("main.about", "About", "info"), ("auth.account", "Account", "lock")]
# Pages that are not in the menu themselves highlight the menu entry they belong to.
NAV_PARENT = {
    "patient.report_review": "patient.reports",
    "patient.screening_ml": "patient.screening",
    "patient.screening_detail": "patient.screening",
    "doctor.patient": "doctor.patients",
    "admin.user": "admin.users",
}
# Which badge colour a clinical band or risk level gets. The badge text always names the band as well.
BAND_KIND = {
    "normal": "ok", "lower": "ok", "healthy": "ok",
    "prediabetes": "warn", "borderline": "warn", "elevated": "warn",
    "diabetes_range": "bad", "high": "bad", "low": "bad",
    "insufficient": "neutral",
}


def create_app(data_dir: str | os.PathLike | None = None, testing: bool = False) -> Flask:
    app = Flask(__name__)
    data = Path(data_dir) if data_dir else config.default_data_dir()
    (data / "uploads").mkdir(parents=True, exist_ok=True)
    app.config.update(
        SECRET_KEY=config.load_secret_key(data),
        DATA_DIR=str(data),
        DATABASE=str(data / "diacare.db"),
        UPLOAD_DIR=str(data / "uploads"),
        MAX_CONTENT_LENGTH=config.MAX_UPLOAD_BYTES + 1024 * 1024,
        SESSION_COOKIE_NAME="diacare_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("DIACARE_HTTPS") == "1",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=config.SESSION_HOURS),
        TESTING=testing,
    )
    init_db(app.config["DATABASE"])

    app.teardown_appcontext(close_db)
    app.before_request(security.load_user)
    app.before_request(security.check_ids)
    app.before_request(security.check_csrf)
    app.before_request(security.enforce_password_change)
    app.after_request(security.set_security_headers)

    from .views import admin, auth, doctor, main, patient
    for module in (main, auth, patient, doctor, admin):
        app.register_blueprint(module.bp)

    from .services import labs, qr
    groups: dict[str, list] = {}
    for code, test in labs.TESTS.items():
        groups.setdefault(test["group"], []).append((code, test["name"]))

    app.jinja_env.filters.update(num=fmt_num, date=fmt_date, datetime=fmt_datetime)
    app.jinja_env.trim_blocks = True
    app.jinja_env.lstrip_blocks = True
    # Globals (not context variables) so that macros imported from _macros.html can use them too.
    app.jinja_env.globals.update(
        app_name=config.APP_NAME,
        app_version=config.APP_VERSION,
        csrf_token=security.csrf_token,
        band_kind=BAND_KIND,
        test_groups=groups,
        test_units={code: list(test["units"]) for code, test in labs.TESTS.items()},
        qr_svg=lambda text: Markup(qr.svg(text)),       # a QR code as an inline SVG picture
    )

    @app.context_processor
    def inject():
        user = g.get("user")
        return {
            "current_user": user,
            "nav_items": NAV.get(user["role"], []) if user else [],
            "common_nav": COMMON_NAV,
            "active_nav": NAV_PARENT.get(request.endpoint, request.endpoint),
            "today_iso": date.today().isoformat(),
            "now": now_str(),
            # True inside the Android app, which then gets a "Change computer" link.
            "in_app": config.APP_USER_AGENT_MARK in (request.headers.get("User-Agent") or ""),
            "apk_available": config.APK_PATH.is_file(),
            # Set only when DiaCare was started for phones (start_pc_and_phone.bat): the address they can open.
            "phone_url": network.phone_url(),
            # A phone does not need a QR code that points at itself.
            "on_phone": any(mark in (request.headers.get("User-Agent") or "") for mark in ("Android", "Mobi", "iPhone")),
        }

    def error_page(code: int, title: str, message: str):
        return render_template("error.html", code=code, title=title, message=message), code

    @app.errorhandler(400)
    def bad_request(err):
        return error_page(400, "That request could not be accepted",
                          getattr(err, "description", None) or "Go back and try again.")

    @app.errorhandler(403)
    def forbidden(err):
        return error_page(403, "You do not have access to this page",
                          "It belongs to another account or another role.")

    @app.errorhandler(404)
    def not_found(err):
        return error_page(404, "Page not found", "The address may be mistyped, or the item was deleted.")

    @app.errorhandler(413)
    def too_large(err):
        limit = config.MAX_UPLOAD_BYTES // (1024 * 1024)
        return error_page(413, "That file is too large", f"Reports can be up to {limit} MB. Try a smaller scan or photo.")

    @app.errorhandler(500)
    def server_error(err):
        return error_page(500, "Something went wrong on our side",
                          "Nothing was saved from the last step. Try again; if it keeps happening, tell the administrator.")

    return app


def demo_hint_visible() -> bool:
    """Show the demo sign-in details only to someone sitting at the computer that runs the server."""
    if request.remote_addr not in ("127.0.0.1", "::1"):
        return False
    return bool(scalar("SELECT COUNT(*) FROM users WHERE is_demo = 1"))
