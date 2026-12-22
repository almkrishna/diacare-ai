"""Behaviour added after the first round of testing: signing out everywhere, the notice when a report
has no date, the HTTPS-only header, and the administrator's own account page."""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from unittest import mock

from diacare import config

from .helpers import ADMIN, PASSWORD, PATIENT, AppCase, forms, rows, sample_pdf, text, user_id


def pdf_with_text(*lines: str) -> bytes:
    from fpdf import FPDF
    from fpdf.enums import XPos, YPos

    pdf = FPDF(format="A4")
    pdf.add_page()
    pdf.set_font("Helvetica", "", 11)
    for line in lines:
        pdf.cell(0, 8, line, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    return bytes(pdf.output())


class SignOut(AppCase):
    def test_signing_out_ends_every_session_of_the_account(self):
        first, _, email = self.new_patient()
        second = self.browser(email, password=PASSWORD)
        self.assertStatus(second.get("/dashboard"), 200)
        first.logout()
        # A second browser stands in for a copy of the cookie: it must stop working too.
        self.assertGoesToLogin(second.get("/dashboard"), "a session that outlived the sign-out")
        self.assertGoesToLogin(first.get("/dashboard"))

    def test_signing_in_again_still_works(self):
        b, _, email = self.new_patient()
        b.logout()
        again = self.browser(email, password=PASSWORD)
        self.assertStatus(again.get("/dashboard"), 200)


class ReportWithoutDate(AppCase):
    def test_a_report_with_no_date_says_that_today_was_filled_in(self):
        b, _, _ = self.new_patient()
        page = text(b.upload(pdf_with_text("CITY LAB (synthetic)", "HbA1c 6.1 %", "Fasting Blood Sugar 112 mg/dL"), follow=True))
        self.assertIn("No sample date was found", page)

    def test_a_dated_report_carries_no_such_notice(self):
        b, _, _ = self.new_patient()
        page = text(b.upload(sample_pdf(), follow=True))
        self.assertNotIn("No sample date was found", page)


class UploadWithoutExtension(AppCase):
    """Phone file pickers sometimes pass a name such as 'document' with no extension."""

    def test_a_nameless_pdf_is_recognised_by_its_content(self):
        b, _, _ = self.new_patient()
        page = text(b.upload(sample_pdf(), filename="document", follow=True))
        self.assertIn("Check the values", page)
        self.assertIn("10 values found", page)

    def test_a_nameless_file_that_is_not_a_report_is_refused(self):
        b, pid, _ = self.new_patient()
        page = text(b.upload(b"just some text", filename="document", follow=True))
        self.assertIn("Only PDF, JPG and PNG", page)
        self.assertEqual(rows(self.app, "SELECT id FROM reports WHERE patient_id = ?", pid), [])

    def test_a_wrong_extension_is_still_refused_whatever_the_content(self):
        b, pid, _ = self.new_patient()
        page = text(b.upload(sample_pdf(), filename="report.exe", follow=True))
        self.assertIn("Only PDF, JPG and PNG", page)
        self.assertEqual(rows(self.app, "SELECT id FROM reports WHERE patient_id = ?", pid), [])


class HttpsHeader(AppCase):
    def test_hsts_is_sent_only_when_the_site_is_declared_https(self):
        b = self.browser()
        self.assertNotIn("Strict-Transport-Security", b.get("/login").headers)
        self.app.config["SESSION_COOKIE_SECURE"] = True
        try:
            self.assertIn("max-age", b.get("/login").headers.get("Strict-Transport-Security", ""))
        finally:
            self.app.config["SESSION_COOKIE_SECURE"] = False


class AndroidApp(AppCase):
    """What the Android app relies on: the address check, its own link, and the download of the app file."""
    APP_AGENT = {"User-Agent": "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 DiaCareApp/1.0.0"}

    def test_ping_says_this_is_diacare_and_nothing_else(self):
        response = self.browser().get("/api/ping")
        self.assertStatus(response, 200)
        self.assertEqual(response.get_json(), {"app": config.APP_NAME, "version": config.APP_VERSION})
        self.assertIn('"DiaCare AI"', text(response))            # the exact text the app looks for

    def test_change_computer_link_is_shown_only_inside_the_app(self):
        visitor = self.browser()
        self.assertNotIn("diacare://server", text(visitor.get("/login")))
        self.assertIn("diacare://server", text(visitor.get("/login", headers=self.APP_AGENT)))
        patient = self.browser(PATIENT)
        self.assertNotIn("diacare://server", text(patient.get("/dashboard")))
        self.assertIn("diacare://server", text(patient.get("/dashboard", headers=self.APP_AGENT)))

    def test_the_app_file_can_be_downloaded_when_it_has_been_built(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        built = folder / "DiaCare_AI.apk"
        built.write_bytes(b"PK\x03\x04 not a real package")
        visitor = self.browser()
        with mock.patch.object(config, "APK_PATH", built):
            response = visitor.get("/app/DiaCare_AI.apk")
            self.assertStatus(response, 200)
            self.assertEqual(response.mimetype, "application/vnd.android.package-archive")
            self.assertIn("attachment", response.headers["Content-Disposition"])
            self.assertTrue(response.get_data().startswith(b"PK"))
            self.assertIn("Download DiaCare_AI.apk", text(visitor.get("/about")))
            self.assertIn("Get the Android app", text(visitor.get("/login")))
            # inside the app there is nothing to download again
            self.assertNotIn("Download DiaCare_AI.apk", text(visitor.get("/about", headers=self.APP_AGENT)))
        with mock.patch.object(config, "APK_PATH", folder / "missing.apk"):
            self.assertStatus(visitor.get("/app/DiaCare_AI.apk"), 404)
            about = text(visitor.get("/about"))
            self.assertNotIn("Download DiaCare_AI.apk", about)
            self.assertIn("build_apk.bat", about)
            self.assertNotIn("Get the Android app", text(visitor.get("/login")))


class QrCodeForPhones(AppCase):
    """The QR code appears only when DiaCare was started for phones, and only where it helps."""
    PHONE = {"User-Agent": "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/131.0 Mobile Safari/537.36"}

    def setUp(self):
        super().setUp()
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        built = folder / "DiaCare_AI.apk"
        built.write_bytes(b"PK\x03\x04 not a real package")
        for patch in (mock.patch.object(config, "APK_PATH", built),
                      mock.patch("diacare.network.lan_address", return_value="192.168.1.44")):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(self.app.config.pop, "LAN_PORT", None)

    def test_no_qr_code_when_started_for_this_computer_only(self):
        visitor = self.browser()
        self.assertNotIn('class="qr"', text(visitor.get("/login")))
        about = text(visitor.get("/about"))
        self.assertNotIn('class="qr"', about)
        self.assertIn("start_pc_and_phone.bat", about)

    def test_qr_code_points_at_the_app_on_this_computers_network_address(self):
        from diacare.services import qr
        self.app.config["LAN_PORT"] = 8000
        visitor = self.browser()
        expected = qr.svg("http://192.168.1.44:8000/app/DiaCare_AI.apk")
        for path in ("/login", "/about"):
            page = text(visitor.get(path))
            self.assertIn(expected, page, path)
            self.assertIn("http://192.168.1.44:8000", page, path)
        self.assertIn("Get the app on your phone", text(visitor.get("/login")))

    def test_the_port_in_the_code_follows_the_running_copy(self):
        from diacare.services import qr
        self.app.config["LAN_PORT"] = 8003
        self.assertIn(qr.svg("http://192.168.1.44:8003/app/DiaCare_AI.apk"), text(self.browser().get("/login")))

    def test_a_phone_and_the_app_itself_are_not_shown_a_code(self):
        self.app.config["LAN_PORT"] = 8000
        visitor = self.browser()
        self.assertNotIn('class="qr"', text(visitor.get("/login", headers=self.PHONE)))
        self.assertIn("Get the Android app", text(visitor.get("/login", headers=self.PHONE)))
        in_app = {"User-Agent": self.PHONE["User-Agent"] + " DiaCareApp/1.0.0"}
        self.assertNotIn('class="qr"', text(visitor.get("/login", headers=in_app)))
        self.assertNotIn('class="qr"', text(visitor.get("/about", headers=in_app)))

    def test_no_code_without_a_network_address_or_without_the_app_file(self):
        self.app.config["LAN_PORT"] = 8000
        visitor = self.browser()
        with mock.patch("diacare.network.lan_address", return_value=None):
            self.assertNotIn('class="qr"', text(visitor.get("/login")))
        with mock.patch.object(config, "APK_PATH", Path(tempfile.gettempdir()) / "no-such-app.apk"):
            self.assertNotIn('class="qr"', text(visitor.get("/login")))


class AdminOwnAccount(AppCase):
    def test_own_page_offers_a_password_change_instead_of_a_reset(self):
        admin = self.browser(ADMIN)
        own = admin.page(f"/admin/users/{user_id(self.app, ADMIN)}")
        self.assertFalse([f for f in forms(own) if "reset-password" in f["action"]])
        self.assertIn("Change my password", own)
        other = admin.page(f"/admin/users/{user_id(self.app, PATIENT)}")
        self.assertTrue([f for f in forms(other) if "reset-password" in f["action"]])
