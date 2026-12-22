"""CSRF, access control between roles and between patients, response headers, cookies, stored XSS,
oversized input, served uploads, and a sweep for server errors on bad input."""
from __future__ import annotations

import os
import re
import shutil
import tempfile
from html.parser import HTMLParser

from flask import url_for

from diacare import create_app

from unittest import mock
from urllib.parse import quote

from diacare.services import fhir

from .helpers import (ADMIN, DEMO, DOCTOR, PATIENT, RAVI, TODAY, XSS, AppCase, Browser, execute, forms, one,
                      patient_rows, rows, sample_pdf, snapshot, text, upload_files, user_id, val)

# main.ping and main.app_download serve the Android app: an address check that reveals only the app's
# name and version, and the app file itself. Neither shows any stored data.
PUBLIC = {"main.index", "main.about", "auth.login", "auth.register", "auth.forgot_password", "static",
          "main.ping", "main.app_download"}
ROLE_OF_BLUEPRINT = {"patient": PATIENT, "doctor": DOCTOR, "admin": ADMIN}
PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfe\xa7\x9a\x9d\x81\x00\x00\x00\x00IEND\xaeB`\x82")
JPG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
# Everything a form in this app could carry, so a request that slips past a check would really change something.
PAYLOAD = {
    "password": DEMO, "current_password": DEMO, "new_password": "Changed-pass7", "confirm": "Changed-pass7",
    "email": "csrf@example.org", "full_name": "Changed By Csrf", "role": "admin", "consent": "1",
    "body": "written by a forged request", "title": "forged", "note": "forged", "action": "reject",
    "pattern": "diabetes", "doctor_id": "2", "patient_id": "3", "fhir_id": "abc", "label": "forged",
    "test": "fpg", "value": "300", "unit": "mg/dL", "date": TODAY, "rows": "1", "test_0": "fpg", "value_0": "300",
    "unit_0": "mg/dL", "date_0": TODAY, "logged_on": TODAY, "meal": "lunch", "description": "forged", "activity": "Walking",
    "minutes": "30", "intensity": "light", "hours": "7", "weight_kg": "99", "sex": "male", "height_cm": "150",
    "glucose": "200", "bmi": "40", "age": "50", "back": "dashboard",
}


class Routes:
    """The app's routes with real ids filled in, taken from the demo patient Asha."""

    def __init__(self, app, patient_email: str = PATIENT):
        self.app = app
        pid = user_id(app, patient_email)
        pick = lambda table, extra="": val(app, f"SELECT MIN(id) FROM {table} WHERE patient_id = ? {extra}", pid)
        self.args = {
            "report_id": pick("reports"), "value_id": pick("lab_values"), "screening_id": pick("screenings"),
            "entry_id": pick("food_logs"), "kind": "food", "task_id": pick("daily_tasks"),
            "assignment_id": pick("care_assignments"), "patient_id": pid, "user_id": pid,
            "rec_id": pick("recommendations", "AND status = 'active'"), "action": "delete", "filename": "css/app.css",
        }
        missing = [k for k, v in self.args.items() if v is None]
        assert not missing, f"demo data has nothing for {missing}"

    def url(self, rule, **changes) -> str:
        values = {name: changes.get(name, self.args[name]) for name in rule.arguments}
        with self.app.test_request_context():
            return url_for(rule.endpoint, **values)

    def rules(self, method: str):
        return sorted((r for r in self.app.url_map.iter_rules() if method in r.methods), key=lambda r: r.rule)

    def variants(self, rule) -> list[str]:
        """One URL per rule, or one per action/kind for the two routes that take a word in the address."""
        if rule.endpoint == "admin.user_action":
            return [self.url(rule, action=a) for a in ("toggle", "unlock", "reset-password", "delete")]
        if rule.endpoint in ("patient.lifestyle_add", "patient.lifestyle_delete"):
            ids = {"food": "food_logs", "activity": "activity_logs", "sleep": "sleep_logs", "weight": "weight_logs"}
            return [self.url(rule, kind=k, entry_id=val(self.app, f"SELECT MIN(id) FROM {t} WHERE patient_id = ?",
                                                        self.args["patient_id"])) for k, t in ids.items()]
        return [self.url(rule)]


def role_for(endpoint: str) -> str | None:
    blueprint = endpoint.split(".")[0]
    if blueprint in ROLE_OF_BLUEPRINT:
        return ROLE_OF_BLUEPRINT[blueprint]
    return None if endpoint in ("auth.login", "auth.register") else PATIENT


class CsrfTests(AppCase):
    def test_every_post_route_refuses_a_request_without_the_token(self):
        routes = Routes(self.app)
        browsers = {email: self.browser(email) for email in (PATIENT, DOCTOR, ADMIN)}
        anonymous = Browser(self.app)
        anonymous.token()                           # a visitor who has loaded the sign-in page
        browsers[None] = anonymous
        before = snapshot(self.app)
        files_before = upload_files(self.app, routes.args["patient_id"])
        checked = 0
        for rule in routes.rules("POST"):
            b = browsers[role_for(rule.endpoint)]
            for url in routes.variants(rule):
                for label, extra in (("no token", {}), ("wrong token", {"_csrf": "x" * 43}), ("empty token", {"_csrf": ""}),
                                     ("another session's token", {"_csrf": anonymous.token() if b is not anonymous else browsers[PATIENT].token()})):
                    response = b.post(url, {**PAYLOAD, **extra}, csrf=False)
                    self.assertStatus(response, 400, f"POST {url} with {label}")
                    self.assertIn("This form has expired or was not sent from DiaCare", text(response))
                    checked += 1
        self.assertGreaterEqual(checked, 4 * 30, "fewer POST routes than expected were exercised")
        self.assertEqual(snapshot(self.app), before, "a request without a valid CSRF token changed the database")
        self.assertEqual(upload_files(self.app, routes.args["patient_id"]), files_before)
        for email in (PATIENT, DOCTOR, ADMIN):
            self.assertTrue(browsers[email].signed_in())

    def test_token_in_the_header_is_accepted(self):
        b, uid, _ = self.new_patient()
        response = b.client.post("/care-team/note", data={"body": "sent with a header"}, headers={"X-CSRF-Token": b.token()})
        self.assertStatus(response, 302)
        self.assertEqual(val(self.app, "SELECT body FROM comments WHERE patient_id = ?", uid), "sent with a header")

    def test_token_is_not_accepted_from_the_query_string_or_a_cookie(self):
        b, uid, _ = self.new_patient()
        token = b.token()
        self.assertStatus(b.client.post(f"/care-team/note?_csrf={token}", data={"body": "query"}), 400)
        b.client.set_cookie("_csrf", token)
        self.assertStatus(b.client.post("/care-team/note", data={"body": "cookie"}), 400)
        self.assertIsNone(one(self.app, "SELECT 1 FROM comments WHERE patient_id = ?", uid))

    def test_state_changing_routes_do_not_answer_get(self):
        routes = Routes(self.app)
        b = {email: self.browser(email) for email in (PATIENT, DOCTOR, ADMIN)}
        before = snapshot(self.app)
        for rule in routes.rules("POST"):
            if "GET" in rule.methods:
                continue
            for url in routes.variants(rule):
                response = b[role_for(rule.endpoint) or PATIENT].get(url)
                self.assertStatus(response, 405, f"GET {url}")
        self.assertEqual(snapshot(self.app), before)


class AccessControlTests(AppCase):
    def test_anonymous_visitors_are_sent_to_sign_in(self):
        routes = Routes(self.app)
        before = snapshot(self.app)
        checked = 0
        for rule in routes.rules("GET"):
            if rule.endpoint in PUBLIC:
                continue
            for url in routes.variants(rule):
                self.assertGoesToLogin(Browser(self.app).get(url), f"anonymous GET {url}")
                checked += 1
        self.assertGreaterEqual(checked, 25)
        for rule in routes.rules("POST"):
            if rule.endpoint in ("auth.login", "auth.register"):
                continue
            for url in routes.variants(rule):
                b = Browser(self.app)
                self.assertGoesToLogin(b.post(url, PAYLOAD), f"anonymous POST {url}")
        self.assertEqual(snapshot(self.app), before)

    def test_public_pages_open_without_signing_in(self):
        b = Browser(self.app)
        for path in ("/login", "/register", "/forgot-password", "/about", "/static/css/app.css", "/static/js/app.js"):
            self.assertStatus(b.get(path), 200, path)
        self.assertGoesToLogin(b.get("/"))
        self.assertStatus(b.get("/nope"), 404)

    def test_each_role_is_refused_the_other_roles_pages(self):
        routes = Routes(self.app)
        browsers = {email: self.browser(email) for email in (PATIENT, DOCTOR, ADMIN)}
        before = snapshot(self.app)
        files_before = upload_files(self.app, routes.args["patient_id"])
        checked = 0
        for email, own in ((PATIENT, "patient"), (DOCTOR, "doctor"), (ADMIN, "admin")):
            b = browsers[email]
            for method in ("GET", "POST"):
                for rule in routes.rules(method):
                    blueprint = rule.endpoint.split(".")[0]
                    if blueprint not in ROLE_OF_BLUEPRINT or blueprint == own:
                        continue
                    for url in routes.variants(rule):
                        response = b.get(url) if method == "GET" else b.post(url, PAYLOAD)
                        self.assertStatus(response, 403, f"{own} {method} {url}")
                        checked += 1
        self.assertGreaterEqual(checked, 100)
        self.assertEqual(snapshot(self.app), before, "a refused request changed the database")
        self.assertEqual(upload_files(self.app, routes.args["patient_id"]), files_before)

    def test_admin_cannot_read_health_records_anywhere(self):
        admin = self.browser(ADMIN)
        pid = user_id(self.app, PATIENT)
        for path in ("/dashboard", "/reports", "/reports/1", "/reports/1/file", "/screening", "/summary.pdf",
                     f"/doctor/patients/{pid}", f"/doctor/patients/{pid}/summary.pdf", f"/doctor/patients/{pid}/reports/1/file"):
            self.assertStatus(admin.get(path), 403, path)
        page = admin.page(f"/admin/users/{pid}")
        for private in ("HbA1c", "6.1", "prediabetes", "lab_report_synthetic"):
            self.assertNotIn(private, page, f"the admin's user page shows health data ({private})")

    def test_doctor_sees_only_assigned_patients(self):
        doctor = self.browser(DOCTOR)
        patient, pid, _ = self.new_patient("Unassigned Person")
        self.assertStatus(patient.upload(sample_pdf(4)), 302)
        report_id = val(self.app, "SELECT id FROM reports WHERE patient_id = ?", pid)
        self.assertStatus(patient.get("/plan"), 200)
        rec_id = val(self.app, "SELECT id FROM recommendations WHERE patient_id = ? AND status = 'active'", pid)
        self.assertIsNotNone(rec_id)
        asha = user_id(self.app, PATIENT)

        def locked_out(note: str):
            before = patient_rows(self.app, pid)
            audit_before = val(self.app, "SELECT COUNT(*) FROM audit_log WHERE action LIKE 'doctor.%' OR action LIKE 'recommendation.%'")
            for path in (f"/doctor/patients/{pid}", f"/doctor/patients/{pid}/summary.pdf",
                         f"/doctor/patients/{pid}/reports/{report_id}/file",
                         f"/doctor/patients/{asha}/reports/{report_id}/file"):
                self.assertStatus(doctor.get(path), 404, f"{note}: GET {path}")
            for path, data in ((f"/doctor/patients/{pid}/note", {"body": "I should not be able to write this"}),
                               (f"/doctor/patients/{pid}/recommendations/{rec_id}", {"action": "approve"}),
                               (f"/doctor/patients/{pid}/recommendations/{rec_id}", {"action": "reject", "note": "no"}),
                               (f"/doctor/patients/{asha}/recommendations/{rec_id}", {"action": "approve"})):
                self.assertStatus(doctor.post(path, data), 404, f"{note}: POST {path}")
            self.assertNotIn("Unassigned Person", doctor.page("/doctor"))
            self.assertNotIn("Unassigned Person", doctor.page("/doctor?q=Unassigned"))
            self.assertEqual(patient_rows(self.app, pid), before, f"{note}: the doctor changed the patient's data")
            self.assertEqual(val(self.app, "SELECT COUNT(*) FROM audit_log WHERE action LIKE 'doctor.%' OR action LIKE 'recommendation.%'"),
                             audit_before)

        locked_out("never assigned")

        # The patient gives access on the care-team page...
        response = patient.submit("/care-team", "/care-team/add", data={"doctor_id": str(user_id(self.app, DOCTOR))}, follow=True)
        self.assertIn("can now see your records", text(response))
        self.assertStatus(doctor.get(f"/doctor/patients/{pid}"), 200)
        self.assertStatus(doctor.get(f"/doctor/patients/{pid}/reports/{report_id}/file"), 200)
        self.assertIn("Unassigned Person", doctor.page("/doctor"))
        # ...but that is no key to other patients' records
        other, other_id, _ = self.new_patient("Third Person")
        self.assertStatus(other.upload(sample_pdf(6)), 302)
        other_report = val(self.app, "SELECT id FROM reports WHERE patient_id = ?", other_id)
        self.assertStatus(doctor.get(f"/doctor/patients/{pid}/reports/{other_report}/file"), 404)
        self.assertStatus(doctor.get(f"/doctor/patients/{other_id}"), 404)

        # ...and withdraws it again: access ends with the very next request.
        response = patient.submit("/care-team", "/remove", follow=True)
        self.assertIn("can no longer see your records", text(response))
        self.assertIsNone(one(self.app, "SELECT 1 FROM care_assignments WHERE patient_id = ?", pid))
        locked_out("after the patient withdrew access")

    def test_doctor_cannot_open_staff_accounts_as_patients(self):
        doctor = self.browser(DOCTOR)
        for email in (DOCTOR, ADMIN):
            uid = user_id(self.app, email)
            self.assertStatus(doctor.get(f"/doctor/patients/{uid}"), 404)
            # even with an (impossible) assignment row pointing at a staff account
            execute(self.app, "INSERT OR IGNORE INTO care_assignments (patient_id, doctor_id) VALUES (?, ?)",
                    uid, user_id(self.app, DOCTOR))
            self.assertStatus(doctor.get(f"/doctor/patients/{uid}"), 404)
            self.assertStatus(doctor.get(f"/doctor/patients/{uid}/summary.pdf"), 404)
            execute(self.app, "DELETE FROM care_assignments WHERE patient_id = ?", uid)

    def test_patient_cannot_touch_another_patients_records(self):
        victim = Routes(self.app, PATIENT)
        vid = victim.args["patient_id"]
        ids = {t: val(self.app, f"SELECT MIN(id) FROM {t} WHERE patient_id = ?", vid)
               for t in ("food_logs", "activity_logs", "sleep_logs", "weight_logs")}
        fhir_report = execute(self.app, "INSERT INTO reports (patient_id, kind, original_name, status) VALUES (?, 'fhir', 'x', 'needs_review')", vid)
        before = patient_rows(self.app, vid)
        files_before = upload_files(self.app, vid)
        self.assertTrue(files_before)

        attacker, aid, _ = self.new_patient("Attacker")
        report, value, screening = victim.args["report_id"], victim.args["value_id"], victim.args["screening_id"]
        task, assignment = victim.args["task_id"], victim.args["assignment_id"]
        review = {"rows": "1", "test_0": "fpg", "value_0": "300", "unit_0": "mg/dL", "date_0": TODAY}

        for path in (f"/reports/{report}", f"/reports/{report}/file", f"/screening/{screening}", f"/reports/{fhir_report}"):
            self.assertStatus(attacker.get(path), 404, f"GET {path}")
        for path, data in ((f"/reports/{report}", review), (f"/reports/{fhir_report}", review),
                           (f"/reports/{report}/delete", {}), (f"/plan/tasks/{task}/toggle", {})):
            self.assertStatus(attacker.post(path, data), 404, f"POST {path}")
        for path in (f"/labs/{value}/delete", f"/care-team/{assignment}/remove",
                     *(f"/lifestyle/{kind}/{ids[table]}/delete" for kind, table in
                       (("food", "food_logs"), ("activity", "activity_logs"), ("sleep", "sleep_logs"), ("weight", "weight_logs")))):
            response = attacker.post(path, follow=True)
            self.assertStatus(response, 200, f"POST {path}")
            self.assertNotIn("has been deleted", text(response), path)
            self.assertNotIn("can no longer see", text(response), path)

        self.assertEqual(patient_rows(self.app, vid), before, "another patient changed the victim's data")
        self.assertEqual(upload_files(self.app, vid), files_before)
        # ...and nothing of the victim's leaks into the attacker's own pages
        for path in ("/dashboard", "/reports", "/screening", "/lifestyle", "/plan", "/care-team", "/glucose", "/progress"):
            page = attacker.page(path)
            self.assertNotIn("Asha", page, path)
            self.assertNotIn("lab_report_synthetic", page, path)
        self.assertEqual(patient_rows(self.app, aid)["lab_values"], [])

    def test_patient_cannot_add_a_non_doctor_to_the_care_team(self):
        b, uid, _ = self.new_patient()
        inactive = execute(self.app, "INSERT INTO users (email, password_hash, full_name, role, is_active) "
                                     "VALUES ('gone-doc@example.org', 'x', 'Gone Doctor', 'doctor', 0)")
        for candidate in (user_id(self.app, ADMIN), user_id(self.app, RAVI), uid, inactive, "", "abc", "0", "-1", "9" * 30, "2.0"):
            response = b.post("/care-team/add", {"doctor_id": str(candidate)}, follow=True)
            self.assertNoCrash(response, f"doctor_id={candidate!r}")
            self.assertIn("Choose a doctor from the list.", text(response))
        self.assertIsNone(one(self.app, "SELECT 1 FROM care_assignments WHERE patient_id = ?", uid))
        self.assertNotIn("Gone Doctor", b.page("/care-team"))


def check_headers(case, response, note: str):
    """The headers every page must carry."""
    h = response.headers
    csp = h.get("Content-Security-Policy", "")
    case.assertTrue(csp, f"{note}: no Content-Security-Policy")
    case.assertNotIn("unsafe-inline", csp, note)
    case.assertNotIn("unsafe-eval", csp, note)
    for directive in ("default-src 'self'", "script-src 'self'", "style-src 'self'", "object-src 'none'",
                      "base-uri 'self'", "form-action 'self'", "frame-ancestors 'none'"):
        case.assertIn(directive, csp, note)
    case.assertNotIn("*", csp, note)
    case.assertEqual(h.get("X-Content-Type-Options"), "nosniff", note)
    case.assertEqual(h.get("X-Frame-Options"), "DENY", note)
    case.assertEqual(h.get("Cache-Control"), "no-store", note)
    case.assertEqual(h.get("Referrer-Policy"), "same-origin", note)


class HeaderTests(AppCase):
    def test_headers_on_error_pages_and_redirects(self):
        b = self.browser(PATIENT)
        for response, status in ((b.get("/nope"), 404), (b.get("/admin"), 403), (b.post("/glucose/clear", csrf=False), 400),
                                 (b.get("/reports/999999"), 404), (b.get("/logout"), 405), (b.post("/glucose/clear"), 302)):
            self.assertStatus(response, status)
            check_headers(self, response, f"status {status}")

    def test_health_documents_are_not_cached(self):
        b = self.browser(PATIENT)
        for path in ("/summary.pdf", "/reports/1/file"):
            response = b.get(path)
            self.assertStatus(response, 200, path)
            self.assertEqual(response.headers.get("Cache-Control"), "no-store", path)
            self.assertEqual(response.headers.get("X-Content-Type-Options"), "nosniff", path)

    def test_static_files_may_be_cached_but_are_not_sniffed(self):
        response = Browser(self.app).get("/static/css/app.css")
        self.assertStatus(response, 200)
        self.assertNotEqual(response.headers.get("Cache-Control"), "no-store")
        self.assertEqual(response.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertStatus(Browser(self.app).get("/static/../config.py"), 404)
        self.assertStatus(Browser(self.app).get("/static/%2e%2e/config.py"), 404)
        self.assertStatus(Browser(self.app).get("/static/..%5cconfig.py"), 404)

    def test_session_cookie_flags(self):
        b = Browser(self.app)
        response = b.login(PATIENT)
        cookies = [c for c in response.headers.getlist("Set-Cookie") if c.startswith("diacare_session=")]
        self.assertEqual(len(cookies), 1)
        cookie = cookies[0]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)
        self.assertIn("Path=/", cookie)
        self.assertNotIn("Secure", cookie, "over plain HTTP the cookie must not be Secure or it would never come back")
        self.assertNotIn(DEMO, cookie)
        self.assertRegex(cookie, r"Expires=|Max-Age=")

    def test_cookie_is_secure_when_https_is_declared(self):
        folder = tempfile.mkdtemp(prefix="diacare_https_")
        previous = os.environ.get("DIACARE_HTTPS")
        os.environ["DIACARE_HTTPS"] = "1"
        try:
            app = create_app(data_dir=folder, testing=True)
            response = app.test_client().get("/login")
            self.assertIn("Secure", response.headers.get("Set-Cookie", ""))
        finally:
            if previous is None:
                os.environ.pop("DIACARE_HTTPS", None)
            else:
                os.environ["DIACARE_HTTPS"] = previous
            shutil.rmtree(folder, ignore_errors=True)

    def test_secret_key_is_random_per_installation(self):
        folders = [tempfile.mkdtemp(prefix="diacare_key_") for _ in range(2)]
        previous = os.environ.pop("DIACARE_SECRET_KEY", None)
        try:
            keys = [create_app(data_dir=f, testing=True).config["SECRET_KEY"] for f in folders]
            again = create_app(data_dir=folders[0], testing=True).config["SECRET_KEY"]
        finally:
            if previous is not None:
                os.environ["DIACARE_SECRET_KEY"] = previous
            for f in folders:
                shutil.rmtree(f, ignore_errors=True)
        self.assertNotEqual(keys[0], keys[1])
        self.assertEqual(keys[0], again, "the key must survive a restart or everyone is signed out")
        self.assertGreaterEqual(len(keys[0]), 32)


class EveryPageTests(AppCase):
    """Every page, fetched once as every role, then looked at from three angles."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        routes = Routes(cls.app)
        cls.pages = []
        for email in (None, PATIENT, DOCTOR, ADMIN):
            b = Browser(cls.app)
            if email:
                assert b.login(email).status_code == 302
            for rule in routes.rules("GET"):
                if rule.endpoint != "static":
                    url = routes.url(rule)
                    cls.pages.append((f"{email or 'anonymous'} GET {url}", b.get(url)))
        cls.crawl_crashes = list(cls.app.crashes)

    def html_pages(self):
        found = [(where, response) for where, response in self.pages if response.mimetype == "text/html"]
        self.assertGreater(len(found), 80)
        return found

    def test_no_page_is_a_server_error(self):
        self.assertEqual([where for where, response in self.pages if response.status_code >= 500], [],
                         "\n".join(self.crawl_crashes[-3:]))
        self.assertEqual(self.crawl_crashes, [])
        self.assertGreaterEqual(sum(1 for _, response in self.pages if response.status_code == 200), 35)

    def test_security_headers(self):
        for where, response in self.html_pages():
            check_headers(self, response, f"{where} ({response.status_code})")

    def test_every_post_form_carries_the_csrf_token(self):
        seen = 0
        for where, response in self.html_pages():
            if response.status_code != 200:
                continue
            for form in forms(text(response)):
                if form["method"] == "post":
                    seen += 1
                    self.assertTrue(form["fields"].get("_csrf"), f"a POST form on {where} has no CSRF token")
        self.assertGreater(seen, 40)

    def test_pages_have_nothing_the_content_policy_would_block(self):
        """The policy forbids inline scripts, inline styles and event-handler attributes, so a page that
        contains one is broken in the browser even though the server sends it happily."""
        patterns = {"inline <script>": re.compile(r"<script(?![^>]*\bsrc=)[^>]*>", re.I),
                    "<style> block": re.compile(r"<style\b", re.I),
                    "style attribute": re.compile(r"<[^>]*\sstyle\s*=", re.I),
                    "event-handler attribute": re.compile(r"<[^>]*\son[a-z]+\s*=", re.I),
                    "javascript: link": re.compile(r"(?:href|src|action)\s*=\s*[\"']?\s*javascript:", re.I),
                    "resource from another site": re.compile(r"<(?:script|link|img|iframe)[^>]*(?:src|href)\s*=\s*[\"']?(?:https?:)?//", re.I)}
        problems = []
        for where, response in self.html_pages():
            page = text(response)
            for name, pattern in patterns.items():
                found = pattern.search(page)
                if found:
                    problems.append(f"{where}: {name}: {found.group(0)[:120]}")
        self.assertEqual(problems, [])


class _Danger(HTMLParser):
    """Finds markup that would only be there if user text had been written into the page unescaped."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.found: list[str] = []
        self.in_script = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "script":
            self.in_script = True
            if not (a.get("src") or "").startswith("/static/"):
                self.found.append(f"<script> {attrs}")
        if tag in ("img", "svg", "iframe", "object", "embed") and (a.get("src") == "x" or "onerror" in a or "onload" in a):
            self.found.append(f"<{tag}> {attrs}")
        for name, value in attrs:
            if name.startswith("on") or name == "xssattr":
                self.found.append(f"<{tag} {name}={value!r}>")
            if value and "javascript:" in value.lower() and name in ("href", "src", "action", "formaction"):
                self.found.append(f"<{tag} {name}={value!r}>")

    def handle_endtag(self, tag):
        if tag == "script":
            self.in_script = False

    def handle_data(self, data):
        if self.in_script and data.strip():
            self.found.append(f"script body: {data[:80]}")


def injected(page: str) -> list[str]:
    parser = _Danger()
    parser.feed(page)
    return parser.found


PAYLOADS = [XSS, '"><img src=x onerror=alert(1)>', "' xssattr='1", "</textarea><script>alert(2)</script>",
            "{{ 7*7 }}${7*7}<%= 7*7 %>", "</title></head><svg onload=alert(3)>"]
STORED = PAYLOADS[:3] + PAYLOADS[4:5]       # the full click-through is slow, so it runs for the distinct cases only


class StoredXssTests(AppCase):
    SEED = True

    def assertClean(self, page: str, where: str, payload: str | None = None, shown: bool = False):
        self.assertEqual(injected(page), [], f"{where}: user text became markup")
        for raw in ([payload] if payload else PAYLOADS):
            if "<" in raw:
                self.assertNotIn(raw, page, f"{where}: the raw payload is in the page")
        self.assertNotIn("49${", page, f"{where}: a template expression in user text was evaluated")
        if shown and payload == XSS:
            self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page, f"{where}: the text is not shown at all")

    def test_user_text_is_escaped_everywhere_it_is_shown(self):
        doctor_id, admin = user_id(self.app, DOCTOR), self.browser(ADMIN)
        doctor = self.browser(DOCTOR)
        for payload in STORED:
            with self.subTest(payload=payload):
                patient, pid, email = self.new_patient(payload)
                self.assertEqual(val(self.app, "SELECT full_name FROM users WHERE id = ?", pid), payload)
                self.assign(doctor_id, pid)
                # every free-text field a patient can fill in
                self.assertStatus(patient.post("/profile", {
                    "full_name": payload, "phone": payload[:30], "foods_to_avoid": payload, "preferred_activity": payload,
                    "sex": "female", "height_cm": "160", "weight_kg": "85", "date_of_birth": "1980-01-01"}), 302)
                self.assertStatus(patient.post("/care-team/note", {"body": payload}), 302)
                self.assertStatus(patient.post("/lifestyle/food/add", {"logged_on": TODAY, "meal": "lunch", "description": payload}), 302)
                # (a browser sends a double quote in a file name as %22, so it is left out here)
                response = patient.upload(sample_pdf(3, name=payload), filename=payload.replace('"', "") + ".pdf")
                self.assertStatus(response, 302)
                report_id = val(self.app, "SELECT id FROM reports WHERE patient_id = ?", pid)
                self.assertIsNotNone(report_id, text(patient.get("/reports"))[:300])
                stored_name = val(self.app, "SELECT original_name FROM reports WHERE id = ?", report_id)
                self.assertNotRegex(stored_name, r'[<>"/\\]')
                execute(self.app, "UPDATE reports SET original_name = ?, extraction_note = ?, extraction_method = ? WHERE id = ?",
                        payload, payload, payload, report_id)                   # as if the name filter had missed it
                self.assertStatus(patient.submit(f"/reports/{report_id}", having="rows"), 302)
                self.assertStatus(patient.post("/screening/model", {"glucose": "150", "bmi": "31", "age": "45"}), 302)
                # what the doctor writes for the patient
                rec_id = val(self.app, "SELECT id FROM recommendations WHERE patient_id = ? AND status = 'active' ORDER BY priority", pid)
                self.assertStatus(doctor.post(f"/doctor/patients/{pid}/recommendations/{rec_id}",
                                              {"action": "edit", "title": payload, "body": payload, "note": payload}), 302)
                self.assertStatus(doctor.post(f"/doctor/patients/{pid}/note", {"body": payload}), 302)
                execute(self.app, "UPDATE comments SET author_name = ? WHERE patient_id = ?", payload, pid)

                screening = val(self.app, "SELECT MAX(id) FROM screenings WHERE patient_id = ?", pid)
                for path in ("/dashboard", "/profile", "/reports", f"/reports/{report_id}", "/screening", f"/screening/{screening}",
                             "/screening/model", "/lifestyle", "/plan", "/progress", "/glucose", "/care-team", "/connect",
                             "/account", "/model", "/about"):
                    response = patient.get(path)
                    self.assertStatus(response, 200, path)
                    self.assertClean(text(response), f"patient {path}", payload,
                                     shown=path in ("/dashboard", "/profile", "/reports", "/lifestyle", "/plan", "/care-team"))
                for path in ("/doctor", f"/doctor/patients/{pid}"):
                    self.assertClean(doctor.page(path), f"doctor {path}", payload, shown=True)
                for path in ("/admin", "/admin/users", f"/admin/users/{pid}", "/admin/assignments", "/admin/audit"):
                    self.assertClean(admin.page(path), f"admin {path}", payload,
                                     shown=path in ("/admin/users", f"/admin/users/{pid}", "/admin/assignments"))
                # the name also travels in the Content-Disposition header of the stored file
                response = patient.get(f"/reports/{report_id}/file")
                self.assertStatus(response, 200)
                self.assertNotIn("\n", response.headers["Content-Disposition"])
                self.assertEqual(response.mimetype, "application/pdf")
                if payload == XSS:
                    self.assertTrue(patient.get("/summary.pdf").data.startswith(b"%PDF"))
                    self.assertTrue(doctor.get(f"/doctor/patients/{pid}/summary.pdf").data.startswith(b"%PDF"))

    def test_reflected_input_is_escaped(self):
        browsers = {email: self.browser(email) for email in (PATIENT, DOCTOR, ADMIN)}
        for payload in PAYLOADS:
            for email, targets in ((PATIENT, [("/connect", "name"), ("/lifestyle", "tab"), ("/progress", "period"), ("/glucose", "days")]),
                                   (DOCTOR, [("/doctor", "q")]),
                                   (ADMIN, [("/admin/users", "q"), ("/admin/users", "role"), ("/admin/audit", "who"),
                                            ("/admin/audit", "action"), ("/admin/audit", "page")])):
                for path, parameter in targets:
                    # what a FHIR server sends back is somebody else's text too
                    people = [{"id": "abc-1", "name": payload, "birth_date": payload, "gender": payload}]
                    with mock.patch.object(fhir, "search_patients", return_value=people):
                        response = browsers[email].client.get(path, query_string={parameter: payload})
                    self.assertStatus(response, 200, f"{path}?{parameter}={payload}")
                    self.assertClean(text(response), f"{path}?{parameter}={payload}", payload,
                                     shown=(path, parameter) in (("/connect", "name"), ("/doctor", "q"), ("/admin/users", "q"), ("/admin/audit", "who")))
            with mock.patch.object(fhir, "search_patients", side_effect=fhir.FhirError(payload)):
                self.assertClean(text(browsers[PATIENT].client.get("/connect", query_string={"name": "smith"})), "FHIR error", payload, shown=True)
            b = Browser(self.app)
            self.assertClean(text(b.post("/login", {"email": payload, "password": payload})), "login", payload, shown=True)
            self.assertClean(text(b.register(payload, payload, password=payload, confirm="x")), "register", payload, shown=True)
            self.assertClean(text(b.get("/" + quote(payload, safe=""))), "404 page", payload)

    def test_admin_created_names_and_search(self):
        admin = self.browser(ADMIN)
        for payload in PAYLOADS:
            response = admin.post("/admin/users", {"full_name": payload, "email": "x" + str(abs(hash(payload))) + "@example.org",
                                                   "role": "doctor"}, follow=True)
            self.assertStatus(response, 200)
            self.assertIn("Account created for", text(response))
            self.assertClean(text(response), "admin users after create", payload)
        for path in ("/admin/users", "/admin/assignments", "/admin/audit"):
            self.assertClean(admin.page(path), path)
        patient = self.browser(PATIENT)
        self.assertClean(patient.page("/care-team"), "care team (doctor names)")


class OversizedInputTests(AppCase):
    def test_long_text_is_refused_not_stored_and_never_a_server_error(self):
        b, uid, _ = self.new_patient()
        big = "A" * 100_000
        before = patient_rows(self.app, uid)
        cases = [
            ("/care-team/note", {"body": "B" * 2001}, "Write a message of up to 2000 characters."),
            ("/care-team/note", {"body": big}, "Write a message of up to 2000 characters."),
            ("/lifestyle/food/add", {"logged_on": TODAY, "meal": "lunch", "description": "D" * 201}, "What you ate must be at most 200 characters."),
            ("/lifestyle/food/add", {"logged_on": TODAY, "meal": big, "description": "ok"}, "Meal has an unknown value."),
            ("/lifestyle/activity/add", {"logged_on": TODAY, "activity": big, "minutes": "30", "intensity": "light"}, "Activity has an unknown value."),
            ("/lifestyle/sleep/add", {"logged_on": big, "hours": "7"}, "Date must be a valid date."),
            ("/lifestyle/weight/add", {"logged_on": TODAY, "weight_kg": "9" * 400}, "Weight must be"),
            ("/labs/add", {"test": "fpg", "value": "9" * 400, "unit": "mg/dL", "date": TODAY}, "outside the possible range"),
            ("/labs/add", {"test": big, "value": "100", "unit": "mg/dL", "date": TODAY}, "Choose the test."),
            ("/labs/add", {"test": "fpg", "value": "100", "unit": big, "date": TODAY}, "Fasting glucose is given in"),
            ("/labs/add", {"test": "fpg", "value": "100", "unit": "mg/dL", "date": big}, "Enter the date the sample was taken"),
        ]
        for path, data, message in cases:
            response = b.post(path, data, follow=True)
            self.assertNoCrash(response, f"POST {path}")
            self.assertStatus(response, 200, path)
            self.assertIn(message, text(response), path)
        response = b.post("/profile", {"full_name": "N" * 81, "phone": "1" * 31, "foods_to_avoid": "F" * 201,
                                       "preferred_activity": "P" * 61, "height_cm": "1" * 400, "weight_kg": "1e999",
                                       "date_of_birth": big, "sex": big, "pregnancies": "2.5", "activity_goal_min": "nan",
                                       "sleep_goal_hours": "inf", "target_weight_kg": "-inf"})
        self.assertStatus(response, 200)
        page = text(response)
        for message in ("Your name must be at most 80 characters.", "Phone must be at most 30 characters.",
                        "Foods to avoid must be at most 200 characters.", "Preferred activity must be at most 60 characters.",
                        "Height must be a number.", "Weight must be a number.", "Date of birth must be a valid date.",
                        "Sex has an unknown value.", "Number of pregnancies must be a whole number.",
                        "Weekly activity goal must be a number.", "Sleep goal must be a number.", "Target weight must be a number."):
            self.assertIn(message, page)
        self.assertEqual(patient_rows(self.app, uid), before, "refused input was stored anyway")
        self.assertEqual(val(self.app, "SELECT full_name FROM users WHERE id = ?", uid), "Test Person")

    def test_long_values_elsewhere(self):
        big = "Z" * 50_000
        admin, doctor = self.browser(ADMIN), self.browser(DOCTOR)
        pid = user_id(self.app, PATIENT)
        users_before = val(self.app, "SELECT COUNT(*) FROM users")
        response = admin.post("/admin/users", {"full_name": big, "email": big + "@example.org", "role": big, "password": big})
        self.assertStatus(response, 200)
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM users"), users_before)
        for b, path in ((admin, f"/admin/users?q={big}"), (admin, f"/admin/audit?who={big}&action={big}"), (doctor, f"/doctor?q={big}"),
                        (self.browser(PATIENT), f"/connect?name={'%00' * 50}")):
            self.assertNoCrash(b.get(path), path[:40])
        notes = val(self.app, "SELECT COUNT(*) FROM comments WHERE patient_id = ?", pid)
        response = doctor.post(f"/doctor/patients/{pid}/note", {"body": big}, follow=True)
        self.assertIn("Write a note of up to 2000 characters.", text(response))
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM comments WHERE patient_id = ?", pid), notes)
        # A doctor's edit is cut to the column limits rather than refused.
        rec = one(self.app, "SELECT * FROM recommendations WHERE patient_id = ? AND status = 'active' ORDER BY id", pid)
        response = doctor.post(f"/doctor/patients/{pid}/recommendations/{rec['id']}",
                               {"action": "edit", "title": big, "body": big, "note": big})
        self.assertStatus(response, 302)
        after = one(self.app, "SELECT * FROM recommendations WHERE id = ?", rec["id"])
        self.assertEqual((len(after["title"]), len(after["body"]), len(after["doctor_note"])), (160, 2000, 1000))
        self.assertStatus(self.browser(PATIENT).get("/plan"), 200)
        self.assertTrue(self.browser(PATIENT).get("/summary.pdf").data.startswith(b"%PDF"))
        # audit detail is capped
        self.assertLessEqual(val(self.app, "SELECT MAX(LENGTH(detail)) FROM audit_log"), 500)

    def test_login_and_registration_with_huge_fields(self):
        b = Browser(self.app)
        big = "q" * 200_000
        self.assertStatus(b.post("/login", {"email": big, "password": big}), 200)
        response = b.register(big, big + "@example.org", password=big, confirm=big)
        self.assertStatus(response, 200)
        self.assertFalse(b.signed_in())


class UploadedFileServingTests(AppCase):
    def test_file_comes_back_with_the_stored_type_and_cannot_be_sniffed(self):
        b, uid, _ = self.new_patient()
        doctor = self.browser(DOCTOR)
        self.assign(user_id(self.app, DOCTOR), uid)
        pdf = sample_pdf(2)
        # A PDF that is also HTML: it must still be served as a PDF, never as a page.
        polyglot = b"%PDF-1.4\n<html><script>alert(1)</script></html>\n%%EOF"
        for content, name, mime in ((pdf, "bloods.pdf", "application/pdf"), (PNG, "scan.PNG", "image/png"),
                                    (JPG, "photo.jpeg", "image/jpeg"), (JPG + b"x", "photo2.JPG", "image/jpeg"),
                                    (polyglot, "tricky.pdf", "application/pdf")):
            response = b.upload(content, name)
            self.assertStatus(response, 302, name)
            report_id = int(response.headers["Location"].rsplit("/", 1)[1])
            report = one(self.app, "SELECT * FROM reports WHERE id = ?", report_id)
            self.assertEqual(report["mime"], mime)
            self.assertRegex(report["stored_name"], r"^[0-9a-f]{32}\.(pdf|png|jpg)$", "the stored name must not come from the user")
            for who, path in ((b, f"/reports/{report_id}/file"), (doctor, f"/doctor/patients/{uid}/reports/{report_id}/file")):
                served = who.get(path)
                self.assertStatus(served, 200, path)
                self.assertEqual(served.data, content)
                self.assertEqual(served.mimetype, mime)
                self.assertEqual(served.headers.get("X-Content-Type-Options"), "nosniff")
                self.assertEqual(served.headers.get("Cache-Control"), "no-store")
                self.assertEqual(served.headers.get("X-Frame-Options"), "DENY")
                self.assertIn(name, served.headers.get("Content-Disposition", ""))
                self.assertNotIn("text/html", served.headers.get("Content-Type"))
            self.assertStatus(b.get(f"/reports/{report_id}"), 200)
        self.assertIsNotNone(one(self.app, "SELECT 1 FROM audit_log WHERE action = 'doctor.view_report'"))

    def test_file_name_cannot_point_outside_the_upload_folder(self):
        b, uid, _ = self.new_patient()
        for name in ("../../evil.pdf", "..\\..\\evil.pdf", "C:\\Windows\\evil.pdf", "/etc/evil.pdf", "con.pdf", "a\x00b.pdf",
                     "x" * 300 + ".pdf", "report.pdf.pdf", ".pdf", "naïve résumé.pdf", "दस्तावेज़.pdf"):
            response = b.upload(sample_pdf(2, name=f"P{abs(hash(name))}"), name)
            self.assertNoCrash(response, repr(name))
            self.assertStatus(response, 302, repr(name))
        folder_files = upload_files(self.app, uid)
        stored = [r["stored_name"] for r in rows(self.app, "SELECT stored_name FROM reports WHERE patient_id = ?", uid)]
        self.assertEqual(sorted(stored), folder_files, "files were written somewhere else, or under a user-chosen name")
        for r in rows(self.app, "SELECT * FROM reports WHERE patient_id = ?", uid):
            self.assertNotRegex(r["original_name"], r'[\\/:*?"<>|\x00-\x1f]')
            self.assertLessEqual(len(r["original_name"]), 120)
            self.assertStatus(b.get(f"/reports/{r['id']}/file"), 200)
        self.assertStatus(b.get("/reports"), 200)

    def test_missing_file_on_disk_is_not_found(self):
        b, uid, _ = self.new_patient()
        response = b.upload(sample_pdf(2))
        report_id = int(response.headers["Location"].rsplit("/", 1)[1])
        stored = val(self.app, "SELECT stored_name FROM reports WHERE id = ?", report_id)
        os.remove(os.path.join(self.app.config["UPLOAD_DIR"], str(uid), stored))
        self.assertStatus(b.get(f"/reports/{report_id}/file"), 404)
        self.assertStatus(b.get(f"/reports/{report_id}"), 200)
        self.assertStatus(b.post(f"/reports/{report_id}/delete"), 302)


class NoServerErrorTests(AppCase):
    """Bad input must end in a message, 'not found' or 'bad request': never in a 500."""
    QUERIES = ["days=abc&page=-5&tab=zzz&period=x&q=%25_%27%22&name=%00%00&role=zzz&action=%25&who=%5C",
               "days=&page=&tab=&period=&q=&name=&role=&action=&who=",
               "days=99999999999999999999&page=99999999999999999999&q=" + "%F0%9F%98%80" * 20,
               "page=0&days=7.5&q=%ff%fe&name=%ff%fe&who=%c0%af", "page=1e5&days[]=1", "page=%00&page=3"]
    SLOW = ("patient.summary_pdf", "doctor.summary_pdf")     # a PDF takes a second or two and ignores the query string

    def test_get_routes_with_bad_query_strings_and_ids(self):
        routes = Routes(self.app)
        failures = []
        for email in (None, PATIENT, DOCTOR, ADMIN):
            b = self.browser(email) if email else Browser(self.app)
            for rule in routes.rules("GET"):
                if rule.endpoint == "static":
                    continue
                urls = [routes.url(rule) + "?" + query for query in self.QUERIES[:1 if rule.endpoint in self.SLOW else None]]
                for name in rule.arguments:
                    if name in ("kind", "action", "filename"):
                        continue
                    for bad in (0, 999_999, 2 ** 63 - 1, 2 ** 63, 10 ** 40):
                        urls.append(routes.url(rule, **{name: bad}))
                for url in urls:
                    self.app.crashes.clear()
                    response = b.get(url)
                    if response.status_code >= 500 or self.app.crashes:
                        failures.append(f"{email or 'anonymous'} GET {url[:150]} -> {response.status_code}\n{self.crash_report()}")
        self.assertEqual(failures, [], "\n".join(failures[:5]))

    def test_post_routes_with_missing_and_garbage_fields(self):
        routes = Routes(self.app)
        garbage = {name: "x" for name in PAYLOAD}
        numbers = {name: "99999999999999999999999999" for name in PAYLOAD}
        negative = {name: "-1" for name in PAYLOAD}
        odd = {name: "\x00\U0001F600'\"<>%_\\" for name in PAYLOAD}
        review_rows = {"rows": "3", "test_0": "hba1c", "value_0": "nan", "test_1": "fpg", "value_1": "1e999", "unit_1": "%",
                       "test_2": "sbp", "value_2": "12,5,5", "date_2": "2024-02-30"}
        general = [{}, garbage, numbers, negative, odd]
        special = {"patient.report_review": [review_rows, {"rows": "abc"}, {"rows": "-3"}, {"rows": "1e3"}, {"rows": "9" * 20}],
                   "doctor.review": [{"action": "edit"}, {"action": "approve"}, {"action": "reject"},
                                     {"action": "edit", "title": "\x00", "body": "\x00"}]}
        # gentle routes first, so that the destructive ones (delete, remove, clear) still find their rows

        def rank(rule):
            if rule.endpoint == "admin.remove_demo":
                return 3
            if rule.endpoint == "admin.user_action":
                return 2
            return 1 if any(word in rule.rule for word in ("delete", "remove", "clear")) else 0

        ordered = sorted(routes.rules("POST"), key=lambda r: (rank(r), r.rule))
        browsers = {email: self.browser(email) for email in (PATIENT, DOCTOR, ADMIN)}
        failures = []
        for rule in ordered:
            email = role_for(rule.endpoint)
            urls = routes.variants(rule)
            for name in rule.arguments:
                if name not in ("kind", "action", "filename"):
                    urls += [routes.url(rule, **{name: bad}) for bad in (0, 999_999, 2 ** 63, 10 ** 40)]
            if rule.endpoint in ("patient.lifestyle_add", "patient.lifestyle_delete"):
                urls.append(routes.url(rule, kind="nonsense"))
            if rule.endpoint == "admin.user_action":
                urls.append(routes.url(rule, action="nonsense"))
            for url in urls:
                for body in general + special.get(rule.endpoint, []):
                    b = browsers[email] if email else Browser(self.app)
                    if email and not b.signed_in():         # an earlier request signed this user out...
                        b = browsers[email] = Browser(self.app)
                        if b.login(email).status_code != 302:   # ...or deactivated or deleted them
                            continue
                    self.app.crashes.clear()
                    response = b.post(url, body)
                    if response.status_code >= 500 or self.app.crashes:
                        failures.append(f"{email or 'anonymous'} POST {url[:120]} {str(body)[:80]} -> {response.status_code}\n{self.crash_report()}")
        self.assertEqual(failures, [], "\n".join(failures[:5]))

    def test_upload_without_a_proper_multipart_body(self):
        b, _, _ = self.new_patient()
        for kwargs in ({"data": {"file": "just text"}}, {"data": {}}, {"data": {"file": ""}}):
            response = b.post("/reports/upload", kwargs["data"], follow=True)
            self.assertNoCrash(response)
            self.assertIn("Choose a PDF, JPG or PNG file first.", text(response))
        response = b.client.post("/reports/upload", data=b"\x00\x01garbage", content_type="multipart/form-data; boundary=xyz")
        self.assertNoCrash(response)
        self.assertStatus(response, 400)

    def test_method_not_allowed_and_unknown_paths(self):
        b, _, _ = self.new_patient()
        # PUT, DELETE and PATCH carry no CSRF token here, so "bad request" is as good an answer as "not allowed".
        for method, path, status in (("put", "/dashboard", (400, 405)), ("delete", "/reports/1", (400, 405)),
                                     ("patch", "/profile", (400, 405)), ("get", "/reports/abc", 404), ("get", "/reports/-1", 404), ("get", "/reports/1.5", 404),
                                     ("get", "/lifestyle/food/add", 405), ("get", "/doctor/patients/", 404),
                                     ("get", "/.env", 404), ("get", "/instance/diacare.db", 404), ("get", "/diacare.db", 404),
                                     ("get", "/static/", 404), ("get", "/uploads/3/x.pdf", 404)):
            response = getattr(b.client, method)(path)
            self.assertNoCrash(response, f"{method} {path}")
            self.assertStatus(response, status, f"{method.upper()} {path}")
