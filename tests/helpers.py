"""Shared plumbing for the web tests: a throw-away app per test class, a small browser and DB access.

Every test app lives in its own temporary folder (never ``instance/``). A seeded demo database is built
once per test run and copied for each class that wants one, because seeding takes a second or two.
"""
from __future__ import annotations

import atexit
import contextlib
import io
import logging
import re
import shutil
import sqlite3
import tempfile
import traceback
import unittest
from datetime import date, timedelta
from html.parser import HTMLParser
from pathlib import Path
from unittest import mock

from flask import got_request_exception

from diacare import config, create_app, security
from diacare.demo import sample_report_pdf, seed_demo
from diacare.services import extraction, fhir

# The real password hash (scrypt, or PBKDF2 with 600 000 rounds) costs about 0.1 s per call, and the
# suite signs in several hundred times. Tests use a cheap hash; REAL_HASH_METHOD is asserted separately.
REAL_HASH_METHOD = security._HASH_METHOD
security._HASH_METHOD = "pbkdf2:sha256:1000"

PASSWORD = "Str0ng-pass1"
DEMO = config.DEMO_PASSWORD
PATIENT, DOCTOR, ADMIN = "patient@diacare.demo", "doctor@diacare.demo", "admin@diacare.demo"
RAVI, NEHA = "ravi@diacare.demo", "neha@diacare.demo"
CSRF_RE = re.compile(r'name="_csrf" value="([^"]+)"')
XSS = "<script>alert(1)</script>"
TODAY = date.today().isoformat()

_template_dir: str | None = None
_counter = 0


def days_back(n: int) -> str:
    return (date.today() - timedelta(days=n)).isoformat()


def _cleanup_template() -> None:
    if _template_dir:
        shutil.rmtree(_template_dir, ignore_errors=True)


def _seeded_template() -> str:
    global _template_dir
    if _template_dir is None:
        _template_dir = tempfile.mkdtemp(prefix="diacare_seed_")
        app = create_app(data_dir=_template_dir, testing=True)
        with app.app_context():
            assert seed_demo(app.config["UPLOAD_DIR"]) is True
        con = sqlite3.connect(str(Path(_template_dir) / "diacare.db"))
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        con.close()
        atexit.register(_cleanup_template)
    return _template_dir


def make_app(seed: bool = True):
    """Returns (app, data_folder). Delete the folder when done."""
    folder = tempfile.mkdtemp(prefix="diacare_test_")
    if seed:
        shutil.rmtree(folder)
        shutil.copytree(_seeded_template(), folder)
    app = create_app(data_dir=folder, testing=True)
    # Answer with the real error page instead of raising, so a test can assert "not a 500";
    # the traceback is kept in app.crashes for the failure message.
    app.config["PROPAGATE_EXCEPTIONS"] = False
    app.logger.setLevel(logging.CRITICAL)       # the crash is reported by the failing assertion instead
    app.crashes = []

    def remember(sender, exception, **extra):
        app.crashes.append("".join(traceback.format_exception(type(exception), exception, exception.__traceback__)))

    app._remember_crash = remember          # the signal keeps only a weak reference
    got_request_exception.connect(remember, app)
    return app, folder


# ------------------------------------------------------------------ database
def rows(app, sql: str, *params) -> list[sqlite3.Row]:
    con = sqlite3.connect(app.config["DATABASE"], timeout=15)
    con.row_factory = sqlite3.Row
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()


def one(app, sql: str, *params):
    found = rows(app, sql, *params)
    return found[0] if found else None


def val(app, sql: str, *params):
    row = one(app, sql, *params)
    return row[0] if row else None


def execute(app, sql: str, *params) -> int:
    con = sqlite3.connect(app.config["DATABASE"], timeout=15)
    try:
        con.execute("PRAGMA foreign_keys = ON")
        cur = con.execute(sql, params)
        con.commit()
        return cur.lastrowid
    finally:
        con.close()


def user_id(app, email: str) -> int:
    return val(app, "SELECT id FROM users WHERE email = ?", email)


TABLES = ["users", "patient_profiles", "reports", "lab_values", "screenings", "food_logs", "activity_logs",
          "sleep_logs", "weight_logs", "recommendations", "daily_tasks", "cgm_readings", "care_assignments",
          "comments", "audit_log"]
PATIENT_TABLES = ["reports", "lab_values", "screenings", "food_logs", "activity_logs", "sleep_logs", "weight_logs",
                  "recommendations", "daily_tasks", "cgm_readings", "care_assignments", "comments"]


def snapshot(app, tables=TABLES) -> dict:
    """Everything in the database, for 'nothing changed' assertions."""
    return {t: [tuple(r) for r in rows(app, f"SELECT * FROM {t} ORDER BY 1")] for t in tables}


def patient_rows(app, pid: int) -> dict:
    data = {t: [tuple(r) for r in rows(app, f"SELECT * FROM {t} WHERE patient_id = ? ORDER BY id", pid)]
            for t in PATIENT_TABLES}
    data["profile"] = [tuple(r) for r in rows(app, "SELECT * FROM patient_profiles WHERE user_id = ?", pid)]
    return data


def upload_files(app, pid: int) -> list[str]:
    folder = Path(app.config["UPLOAD_DIR"]) / str(pid)
    return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []


# ------------------------------------------------------------------ HTML forms
class _FormParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.forms: list[dict] = []
        self.form = None
        self.select = None
        self.textarea = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self.form = {"action": a.get("action") or "", "method": (a.get("method") or "get").lower(),
                         "enctype": a.get("enctype") or "", "fields": {}, "names": set(), "buttons": {}, "files": set()}
            self.forms.append(self.form)
        elif self.form is None:
            return
        elif tag == "input" and a.get("name"):
            name, kind = a["name"], (a.get("type") or "text").lower()
            self.form["names"].add(name)
            if kind == "file":
                self.form["files"].add(name)
            elif kind in ("checkbox", "radio"):
                if "checked" in a:
                    self.form["fields"][name] = a.get("value", "on")
            elif kind != "submit":
                self.form["fields"][name] = a.get("value") or ""
        elif tag == "button" and a.get("name"):
            self.form["names"].add(a["name"])
            self.form["buttons"].setdefault(a["name"], []).append(a.get("value") or "")
        elif tag == "select" and a.get("name"):
            self.select = {"name": a["name"], "first": None, "chosen": None}
            self.form["names"].add(a["name"])
        elif tag == "option" and self.select is not None:
            value = a.get("value") or ""
            if self.select["first"] is None:
                self.select["first"] = value
            if "selected" in a:
                self.select["chosen"] = value
        elif tag == "textarea" and a.get("name"):
            self.textarea = [a["name"], ""]
            self.form["names"].add(a["name"])

    def handle_data(self, data):
        if self.textarea is not None:
            self.textarea[1] += data

    def handle_endtag(self, tag):
        if tag == "select" and self.select is not None and self.form is not None:
            chosen = self.select["chosen"] if self.select["chosen"] is not None else self.select["first"]
            self.form["fields"][self.select["name"]] = chosen or ""
            self.select = None
        elif tag == "textarea" and self.textarea is not None and self.form is not None:
            self.form["fields"][self.textarea[0]] = self.textarea[1].lstrip("\n")
            self.textarea = None
        elif tag == "form":
            self.form = None


def forms(html: str) -> list[dict]:
    parser = _FormParser()
    parser.feed(html)
    return parser.forms


def text(response) -> str:
    return response.get_data(as_text=True)


@contextlib.contextmanager
def quiet(logger_name: str):
    """Silence a library's warnings for a moment (fpdf2 lists every character its font cannot draw)."""
    logger = logging.getLogger(logger_name)
    previous = logger.level
    logger.setLevel(logging.ERROR)
    try:
        yield
    finally:
        logger.setLevel(previous)


# ------------------------------------------------------------------ browser
class Browser:
    """A test client that keeps cookies and adds the CSRF token like a browser submitting the page's form."""

    def __init__(self, app):
        self.app = app
        self.client = app.test_client()

    def token(self) -> str:
        with self.client.session_transaction() as sess:
            token = sess.get("_csrf")
        if not token:
            match = CSRF_RE.search(text(self.client.get("/login")))
            assert match, "the sign-in page has no CSRF field"
            token = match.group(1)
        return token

    @staticmethod
    def _done(response):
        """Read the body now and release the file behind it (uploads and static files are sent from disk)."""
        response.get_data()
        response.close()
        return response

    def get(self, path: str, **kwargs):
        return self._done(self.client.get(path, **kwargs))

    def post(self, path: str, data: dict | None = None, *, csrf: bool = True, follow: bool = False, **kwargs):
        data = dict(data or {})
        if csrf:
            data.setdefault("_csrf", self.token())
        return self._done(self.client.post(path, data=data, follow_redirects=follow, **kwargs))

    def page(self, path: str) -> str:
        response = self.get(path)
        assert response.status_code == 200, f"GET {path} -> {response.status_code}"
        return text(response)

    def submit(self, page: str, action: str | None = None, data: dict | None = None, *, having: str | None = None,
               follow: bool = False, **kwargs):
        """GET ``page``, find the POST form (by action substring, or by a field it must contain), fill it in
        and send it. Fails if a field we want to set is not in the form: that would be a template/view mismatch."""
        html = self.page(page)
        data = dict(data or {})
        candidates = [f for f in forms(html) if f["method"] == "post"
                      and (action is None or action in f["action"]) and (having is None or having in f["names"])]
        assert candidates, f"no matching POST form on {page} (action {action!r}, field {having!r})"
        form = candidates[0]
        missing = [name for name in data if name not in form["names"]]
        assert not missing, f"form on {page} has no field(s) {missing}; it has {sorted(form['names'])}"
        for name, value in data.items():
            if name in form["buttons"]:
                assert value in form["buttons"][name], f"no button {name}={value!r} on {page}"
        assert "_csrf" in form["fields"], f"form on {page} has no CSRF field"
        payload = {**form["fields"], **data}
        if form["files"]:
            assert "multipart" in form["enctype"], f"upload form on {page} is not multipart"
            kwargs.setdefault("content_type", "multipart/form-data")
        target = (form["action"] or page).split("#")[0]
        return self._done(self.client.post(target, data=payload, follow_redirects=follow, **kwargs))

    # ---- shortcuts
    def login(self, email: str, password: str = DEMO, follow: bool = False):
        return self.post("/login", {"email": email, "password": password}, follow=follow)

    def logout(self):
        return self.post("/logout")

    def register(self, name: str = "Test Person", email: str | None = None, password: str = PASSWORD, **changes):
        data = {"full_name": name, "email": email or unique_email(), "password": password, "confirm": password,
                "consent": "1"}
        data.update(changes)
        data = {k: v for k, v in data.items() if v is not None}
        return self.post("/register", data)

    def upload(self, content: bytes, filename: str = "report.pdf", follow: bool = False):
        return self.post("/reports/upload", {"file": (io.BytesIO(content), filename)},
                         content_type="multipart/form-data", follow=follow)

    def upload_large(self, content: bytes, filename: str = "report.pdf"):
        """Like upload(), with the request body built here: for big files the test client would park the body
        in a temporary file that it never closes."""
        boundary = "----diacare-test-boundary"
        body = (f'--{boundary}\r\nContent-Disposition: form-data; name="_csrf"\r\n\r\n{self.token()}\r\n'
                f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
                f'Content-Type: application/octet-stream\r\n\r\n').encode() + content + f"\r\n--{boundary}--\r\n".encode()
        return self._done(self.client.post("/reports/upload", data=body,
                                           content_type=f"multipart/form-data; boundary={boundary}"))

    def signed_in(self) -> bool:
        with self.client.session_transaction() as sess:
            return "uid" in sess


def unique_email(prefix: str = "user") -> str:
    global _counter
    _counter += 1
    return f"{prefix}{_counter}@example.org"


def sample_pdf(days_ago: int = 8, name: str = "Test Person") -> bytes:
    return sample_report_pdf(date.today() - timedelta(days=days_ago), name)


class AppCase(unittest.TestCase):
    """One app (and one database) per test class. Tests that change shared demo data use their own users."""
    SEED = True
    app = None

    @classmethod
    def setUpClass(cls):
        # Web tests never leave the machine and never start PowerShell: the FHIR client's network call fails
        # like an unreachable server, and no OCR engine is "installed". (OCR and FHIR have their own tests.)
        cls._patches = [
            mock.patch.object(fhir, "_get", side_effect=fhir.FhirError("The FHIR server could not be reached.")),
            mock.patch.object(extraction, "ocr_image", return_value=(None, None)),
            mock.patch.object(extraction, "windows_ocr_language", return_value=None),
            mock.patch.object(extraction, "tesseract_path", return_value=None),
        ]
        for patch in cls._patches:
            patch.start()
        cls.app, cls._folder = make_app(seed=cls.SEED)

    @classmethod
    def tearDownClass(cls):
        for patch in cls._patches:
            patch.stop()
        shutil.rmtree(cls._folder, ignore_errors=True)

    def setUp(self):
        self.app.crashes.clear()

    # ---- people
    def browser(self, email: str | None = None, password: str = DEMO) -> Browser:
        b = Browser(self.app)
        if email:
            response = b.login(email, password)
            self.assertEqual(response.status_code, 302, f"could not sign in as {email}")
        return b

    def new_patient(self, name: str = "Test Person", password: str = PASSWORD):
        """Register a fresh patient through the form. Returns (browser, user id, e-mail)."""
        b = Browser(self.app)
        email = unique_email("patient")
        response = b.register(name, email, password)
        self.assertEqual(response.status_code, 302, text(response)[:2000])
        return b, user_id(self.app, email), email

    def new_user(self, role: str, name: str | None = None, password: str = PASSWORD):
        """Insert a user directly (no forced password change). Returns (browser, user id, e-mail)."""
        email = unique_email(role)
        uid = execute(self.app, "INSERT INTO users (email, password_hash, full_name, role) VALUES (?, ?, ?, ?)",
                      email, security.hash_password(password), name or f"Test {role.title()}", role)
        if role == "patient":
            execute(self.app, "INSERT INTO patient_profiles (user_id) VALUES (?)", uid)
        return self.browser(email, password), uid, email

    def assign(self, doctor_id: int, patient_id: int) -> int:
        return execute(self.app, "INSERT INTO care_assignments (patient_id, doctor_id) VALUES (?, ?)", patient_id, doctor_id)

    # ---- assertions
    def crash_report(self) -> str:
        return "\n".join(self.app.crashes[-3:])

    def assertStatus(self, response, expected, note: str = ""):
        expected = expected if isinstance(expected, (tuple, list, set)) else (expected,)
        if response.status_code not in expected:
            self.fail(f"{note} expected {expected}, got {response.status_code} "
                      f"(Location: {response.headers.get('Location')})\n{self.crash_report()}")

    def assertNoCrash(self, response, note: str = ""):
        if response.status_code >= 500 or self.app.crashes:
            self.fail(f"{note} -> {response.status_code}\n{self.crash_report()}")

    def assertRedirects(self, response, path: str, note: str = ""):
        self.assertStatus(response, 302, note)
        location = response.headers["Location"]
        self.assertTrue(location.split("#")[0].split("?")[0].endswith(path) or location.split("#")[0].endswith(path),
                        f"{note} redirected to {location}, expected {path}")

    def assertGoesToLogin(self, response, note: str = ""):
        self.assertStatus(response, 302, note)
        self.assertTrue(response.headers["Location"].endswith("/login"), f"{note} -> {response.headers['Location']}")
