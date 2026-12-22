"""Registration, sign-in, lockout, deactivation, password change and reset, the post-login redirect,
and account deletion."""
from __future__ import annotations

import re
from pathlib import Path

from werkzeug.security import check_password_hash, generate_password_hash

from diacare import config

from .helpers import (ADMIN, DEMO, DOCTOR, PASSWORD, PATIENT, PATIENT_TABLES, REAL_HASH_METHOD, AppCase, Browser,
                      execute, one, patient_rows, rows, sample_pdf, text, unique_email, upload_files, user_id, val)

GENERIC = "The e-mail address or password is not correct."
LOCKED = "This account is locked after too many wrong passwords."


class RegistrationTests(AppCase):
    SEED = False

    def rejected(self, expect: str, **changes):
        b = Browser(self.app)
        email = changes.pop("email", None) or unique_email("reg")
        before = val(self.app, "SELECT COUNT(*) FROM users")
        response = b.register("New Person", email, **changes)
        self.assertStatus(response, 200, f"registration with {changes}")
        self.assertIn(expect, text(response))
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM users"), before, "a rejected registration created a user")
        self.assertFalse(b.signed_in())

    def test_short_password(self):
        self.rejected(f"Use at least {config.PASSWORD_MIN_LENGTH} characters.", password="Ab1")

    def test_password_needs_letter_and_number(self):
        self.rejected("Include at least one letter and one number.", password="abcdefghijk")
        self.rejected("Include at least one letter and one number.", password="1234567890123")

    def test_common_password(self):
        self.rejected("That password is too common.", password="password123")
        self.rejected("That password is too common.", password="PassWord123")

    def test_password_equal_to_email(self):
        self.rejected("must not be your e-mail address", email="same1234@example.org", password="same1234@example.org")

    def test_very_long_password(self):
        self.rejected("Use at most 200 characters.", password="a1" * 150)

    def test_password_mismatch(self):
        self.rejected("The two passwords are not the same.", confirm=PASSWORD + "x")

    def test_missing_consent(self):
        self.rejected("Please confirm that you understand", consent=None)

    def test_bad_email(self):
        for bad in ("not-an-email", "a@b", "two@@example.org", "spa ce@example.org", "@example.org", "x@.org"):
            self.rejected("Enter an e-mail address like", email=bad)

    def test_missing_name_and_long_name(self):
        self.rejected("Your name is required.", full_name="   ")
        self.rejected("Your name must be at most 80 characters.", full_name="N" * 81)

    def test_long_email(self):
        self.rejected("E-mail address must be at most 190 characters.", email="a" * 60 + "@" + "b" * 140 + ".org")

    def test_duplicate_email_any_case(self):
        b = Browser(self.app)
        self.assertStatus(b.register("First", "Dup@Example.org"), 302)
        self.rejected("An account with this e-mail address already exists.", email="dup@example.org")
        self.rejected("An account with this e-mail address already exists.", email="DUP@EXAMPLE.ORG")
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM users WHERE email = 'dup@example.org'"), 1)

    def test_success_through_the_real_form(self):
        b = Browser(self.app)
        email = unique_email("form")
        response = b.submit("/register", data={"full_name": "Form User", "email": email.upper(), "password": PASSWORD,
                                               "confirm": PASSWORD, "consent": "1"})
        self.assertRedirects(response, "/profile")
        user = one(self.app, "SELECT * FROM users WHERE email = ?", email)
        self.assertIsNotNone(user, "the e-mail address was not stored in lower case")
        self.assertEqual((user["role"], user["is_active"], user["must_change_password"], user["is_demo"]),
                         ("patient", 1, 0, 0))
        self.assertNotIn(PASSWORD, user["password_hash"])
        self.assertTrue(check_password_hash(user["password_hash"], PASSWORD))
        self.assertIsNotNone(one(self.app, "SELECT 1 FROM patient_profiles WHERE user_id = ?", user["id"]))
        self.assertIsNotNone(one(self.app, "SELECT 1 FROM audit_log WHERE action = 'account.register' AND actor_id = ?",
                                 user["id"]))
        self.assertTrue(b.signed_in())
        page = b.page("/profile")
        self.assertIn("Your account is ready", page)
        self.assertIn("Form User", page)

    def test_cannot_register_another_role(self):
        b = Browser(self.app)
        email = unique_email("role")
        self.assertStatus(b.register("Sneaky", email, role="admin", is_demo="1", must_change_password="1"), 302)
        user = one(self.app, "SELECT * FROM users WHERE email = ?", email)
        self.assertEqual((user["role"], user["is_demo"]), ("patient", 0))
        self.assertStatus(b.get("/admin"), 403)

    def test_error_page_keeps_what_was_typed_but_not_the_password(self):
        b = Browser(self.app)
        response = b.register("Keep Me", "keep@example.org", password="Secret-pass9", confirm="different")
        page = text(response)
        self.assertIn('value="Keep Me"', page)
        self.assertIn('value="keep@example.org"', page)
        self.assertNotIn("Secret-pass9", page)

    def test_signed_in_user_is_sent_home(self):
        b, _, _ = self.new_patient()
        self.assertRedirects(b.get("/register"), "/dashboard")
        self.assertRedirects(b.get("/login"), "/dashboard")


class LoginTests(AppCase):
    def test_real_password_hash_is_strong(self):
        self.assertIn(REAL_HASH_METHOD, ("scrypt", "pbkdf2:sha256:600000"))
        stored = generate_password_hash("Some-pass1", method=REAL_HASH_METHOD)
        self.assertTrue(stored.startswith(("scrypt:", "pbkdf2:sha256:600000")))
        self.assertTrue(check_password_hash(stored, "Some-pass1"))
        self.assertFalse(check_password_hash(stored, "Some-pass2"))

    def test_login_form_and_each_role_lands_on_its_home(self):
        for email, home in ((PATIENT, "/dashboard"), (DOCTOR, "/doctor"), (ADMIN, "/admin")):
            b = Browser(self.app)
            response = b.submit("/login", data={"email": email, "password": DEMO})
            self.assertRedirects(response, home, email)
            self.assertStatus(b.get(home), 200)
            self.assertRedirects(b.get("/"), home)
            self.assertIsNotNone(val(self.app, "SELECT last_login_at FROM users WHERE email = ?", email))
        self.assertIsNotNone(one(self.app, "SELECT 1 FROM audit_log WHERE action = 'login.success'"))

    def test_email_is_not_case_sensitive(self):
        b = Browser(self.app)
        self.assertRedirects(b.login("  Patient@DiaCare.Demo  "), "/dashboard")

    def test_wrong_password_and_unknown_account_look_the_same(self):
        _, _, email = self.new_user("patient")
        known = Browser(self.app).login(email, "Wrong-pass1")
        unknown = Browser(self.app).login("nobody@example.org", "Wrong-pass1")
        self.assertStatus(known, 200)
        self.assertStatus(unknown, 200)
        strip = lambda page, address: re.sub(r'name="_csrf" value="[^"]+"', "", page).replace(address, "EMAIL")
        self.assertIn(GENERIC, text(known))
        self.assertEqual(strip(text(known), email), strip(text(unknown), "nobody@example.org"))
        self.assertEqual(dict(known.headers).keys(), dict(unknown.headers).keys())

    def test_empty_and_odd_input(self):
        b = Browser(self.app)
        for data in ({}, {"email": ""}, {"email": PATIENT}, {"password": DEMO}, {"email": "x" * 5000, "password": "y" * 5000},
                     {"email": "' OR 1=1 --", "password": "' OR '1'='1"}, {"email": "%", "password": "%"}):
            response = b.post("/login", data)
            self.assertStatus(response, 200, f"login with {list(data)}")
            self.assertIn(GENERIC, text(response))
            self.assertFalse(b.signed_in())
        execute(self.app, "UPDATE users SET failed_logins = 0, locked_until = NULL")

    def test_logout(self):
        b = self.browser(PATIENT)
        self.assertStatus(b.get("/dashboard"), 200)
        self.assertStatus(b.get("/logout"), 405)
        self.assertTrue(b.signed_in(), "GET /logout must not sign anyone out")
        response = b.submit("/dashboard", "/logout")
        self.assertRedirects(response, "/login")
        self.assertFalse(b.signed_in())
        self.assertGoesToLogin(b.get("/dashboard"))
        self.assertIn("You have signed out.", b.page("/login"))

    def test_lockout_and_admin_unlock(self):
        _, uid, email = self.new_user("patient")
        b = Browser(self.app)
        for attempt in range(config.LOCKOUT_THRESHOLD):
            response = b.login(email, "Wrong-pass1")
            self.assertIn(GENERIC, text(response), f"attempt {attempt + 1}")
        self.assertIsNotNone(val(self.app, "SELECT locked_until FROM users WHERE id = ?", uid))
        self.assertIsNotNone(one(self.app, "SELECT 1 FROM audit_log WHERE action = 'login.locked' AND actor_id = ?", uid))

        response = b.login(email, PASSWORD)
        self.assertStatus(response, 200, "the right password must be refused while the account is locked")
        self.assertIn(LOCKED, text(response))
        self.assertFalse(b.signed_in())

        admin = self.browser(ADMIN)
        self.assertIn("Locked until", admin.page(f"/admin/users/{uid}"))
        response = admin.submit(f"/admin/users/{uid}", f"/admin/users/{uid}/unlock", follow=True)
        self.assertIn("The account has been unlocked.", text(response))
        self.assertIsNone(val(self.app, "SELECT locked_until FROM users WHERE id = ?", uid))
        self.assertRedirects(b.login(email, PASSWORD), "/dashboard")

    def test_wrong_passwords_sent_at_the_same_moment_are_all_counted(self):
        """Requests that arrive together all read the account before any of them has counted its failure.
        Counting from that stale copy would let a burst of guesses pass as a single one."""
        from diacare import security
        from diacare.db import q1
        _, uid, email = self.new_user("patient")
        with self.app.test_request_context("/login", method="POST"):
            stale = q1("SELECT * FROM users WHERE id = ?", uid)
        results = []
        for _ in range(config.LOCKOUT_THRESHOLD):
            with self.app.test_request_context("/login", method="POST"):
                results.append(security.register_failed_login(stale))
        self.assertEqual(results, [False] * (config.LOCKOUT_THRESHOLD - 1) + [True])
        self.assertIsNotNone(val(self.app, "SELECT locked_until FROM users WHERE id = ?", uid))
        self.assertIn(LOCKED, text(Browser(self.app).login(email, PASSWORD)))

    def test_lock_expires_by_itself(self):
        _, uid, email = self.new_user("patient")
        b = Browser(self.app)
        for _ in range(config.LOCKOUT_THRESHOLD):
            b.login(email, "Wrong-pass1")
        self.assertIn(LOCKED, text(b.login(email, PASSWORD)))
        execute(self.app, "UPDATE users SET locked_until = '2000-01-01 00:00:00' WHERE id = ?", uid)
        self.assertRedirects(b.login(email, PASSWORD), "/dashboard")
        user = one(self.app, "SELECT * FROM users WHERE id = ?", uid)
        self.assertEqual((user["failed_logins"], user["locked_until"]), (0, None))

    def test_success_resets_the_wrong_password_count(self):
        _, uid, email = self.new_user("patient")
        for _ in range(2):
            b = Browser(self.app)
            for _ in range(config.LOCKOUT_THRESHOLD - 1):
                b.login(email, "Wrong-pass1")
            self.assertEqual(val(self.app, "SELECT failed_logins FROM users WHERE id = ?", uid), config.LOCKOUT_THRESHOLD - 1)
            self.assertRedirects(b.login(email, PASSWORD), "/dashboard")
            self.assertEqual(val(self.app, "SELECT failed_logins FROM users WHERE id = ?", uid), 0)

    def test_deactivated_account(self):
        session, uid, email = self.new_user("patient")
        self.assertStatus(session.get("/dashboard"), 200)
        admin = self.browser(ADMIN)
        response = admin.submit(f"/admin/users/{uid}", f"/admin/users/{uid}/toggle", follow=True)
        self.assertIn("deactivated and signed out", text(response))

        self.assertGoesToLogin(session.get("/dashboard"), "an open session of a deactivated user")
        self.assertFalse(session.signed_in())
        fresh = Browser(self.app)
        response = fresh.login(email, PASSWORD)
        self.assertStatus(response, 200)
        self.assertIn(GENERIC, text(response))
        self.assertFalse(fresh.signed_in())
        self.assertEqual(val(self.app, "SELECT failed_logins FROM users WHERE id = ?", uid), 0)

        response = admin.submit(f"/admin/users/{uid}", f"/admin/users/{uid}/toggle", follow=True)
        self.assertIn("The account has been activated.", text(response))
        self.assertGoesToLogin(session.get("/dashboard"), "the old session must stay dead after reactivation")
        self.assertRedirects(fresh.login(email, PASSWORD), "/dashboard")

    def test_password_change_validation(self):
        b, uid, email = self.new_user("patient")
        before = val(self.app, "SELECT password_hash FROM users WHERE id = ?", uid)
        cases = [
            ({"current_password": "Wrong-pass1", "new_password": "Another-pass2", "confirm": "Another-pass2"}, "That is not your current password."),
            ({"current_password": PASSWORD, "new_password": "short1", "confirm": "short1"}, "Use at least"),
            ({"current_password": PASSWORD, "new_password": PASSWORD, "confirm": PASSWORD}, "different from the current one"),
            ({"current_password": PASSWORD, "new_password": "Another-pass2", "confirm": "Another-pass3"}, "The two passwords are not the same."),
            ({"current_password": PASSWORD, "new_password": email, "confirm": email}, "must not be your e-mail address"),
            ({}, "That is not your current password."),
        ]
        for data, message in cases:
            response = b.post("/account", data)
            self.assertStatus(response, 200, str(data))
            self.assertIn(message, text(response))
        self.assertEqual(val(self.app, "SELECT password_hash FROM users WHERE id = ?", uid), before)

    def test_password_change_signs_out_other_sessions(self):
        first, uid, email = self.new_user("patient")
        second = self.browser(email, PASSWORD)
        self.assertStatus(second.get("/dashboard"), 200)
        response = first.submit("/account", having="new_password", follow=True,
                                data={"current_password": PASSWORD, "new_password": "Another-pass2", "confirm": "Another-pass2"})
        self.assertIn("Your password has been changed.", text(response))
        self.assertStatus(first.get("/dashboard"), 200, "the browser that changed the password stays signed in")
        self.assertGoesToLogin(second.get("/dashboard"), "the other browser")
        self.assertEqual(val(self.app, "SELECT session_version FROM users WHERE id = ?", uid), 2)
        self.assertIn(GENERIC, text(Browser(self.app).login(email, PASSWORD)))
        self.assertRedirects(Browser(self.app).login(email, "Another-pass2"), "/dashboard")

    def test_admin_reset_forces_a_password_change(self):
        session, uid, email = self.new_user("patient", name="Reset Me")
        admin = self.browser(ADMIN)
        response = admin.submit(f"/admin/users/{uid}", f"/admin/users/{uid}/reset-password", follow=True)
        match = re.search(r"Temporary password for Reset Me: (Dc-[\w-]+)", text(response))
        self.assertIsNotNone(match, "the temporary password was not shown")
        temporary = match.group(1)
        self.assertNotIn(temporary, admin.page(f"/admin/users/{uid}"), "the temporary password must be shown only once")
        self.assertIsNone(one(self.app, "SELECT 1 FROM audit_log WHERE detail LIKE ? OR target LIKE ?",
                              f"%{temporary}%", f"%{temporary}%"), "the temporary password was written to the audit log")

        self.assertGoesToLogin(session.get("/dashboard"), "sessions from before the reset")
        self.assertIn(GENERIC, text(Browser(self.app).login(email, PASSWORD)))
        b = Browser(self.app)
        self.assertRedirects(b.login(email, temporary), "/dashboard")
        for path in ("/dashboard", "/profile", "/reports", "/plan", "/summary.pdf", "/model", "/about"):
            self.assertRedirects(b.get(path), "/account", path)
        self.assertIn("Please choose a new password", b.page("/account"))
        # Nothing else works until the password is changed, including POSTs.
        self.assertRedirects(b.post("/care-team/note", {"body": "should not be saved"}), "/account")
        self.assertRedirects(b.post("/account/delete", {"password": temporary}), "/account")
        self.assertIsNone(one(self.app, "SELECT 1 FROM comments WHERE patient_id = ?", uid))
        self.assertIsNotNone(one(self.app, "SELECT 1 FROM users WHERE id = ?", uid))

        response = b.post("/account", {"current_password": temporary, "new_password": "Brand-new-pass3", "confirm": "Brand-new-pass3"})
        self.assertRedirects(response, "/account")
        self.assertEqual(val(self.app, "SELECT must_change_password FROM users WHERE id = ?", uid), 0)
        self.assertStatus(b.get("/dashboard"), 200)

    def test_forced_change_still_allows_sign_out(self):
        _, uid, email = self.new_user("patient")
        execute(self.app, "UPDATE users SET must_change_password = 1 WHERE id = ?", uid)
        b = self.browser(email, PASSWORD)
        self.assertRedirects(b.get("/dashboard"), "/account")
        self.assertRedirects(b.logout(), "/login")
        self.assertFalse(b.signed_in())


class NextRedirectTests(AppCase):
    def test_returns_to_the_page_that_asked_for_sign_in(self):
        for wanted in ("/reports", "/lifestyle?tab=sleep", "/progress?period=month"):
            b = Browser(self.app)
            self.assertGoesToLogin(b.get(wanted))
            response = b.login(PATIENT)
            self.assertStatus(response, 302)
            self.assertEqual(response.headers["Location"], wanted)
            self.assertStatus(b.get(wanted), 200)
            # used once
            b.logout()
            self.assertEqual(b.login(PATIENT).headers["Location"], "/dashboard")

    def test_next_cannot_leave_the_site(self):
        hostile = ["//evil.example", "//evil.example/path", "https://evil.example", "http://evil.example/",
                   "/\\evil.example", "\\\\evil.example", "/\t/evil.example", "/\n/evil.example", "/\r\n/evil.example",
                   "javascript:alert(1)", "evil.example", " //evil.example", "///evil.example", "", 5, ["//evil.example"]]
        for target in hostile:
            b = Browser(self.app)
            b.token()
            with b.client.session_transaction() as sess:
                sess["next"] = target
            response = b.login(PATIENT)
            self.assertStatus(response, 302, repr(target))
            self.assertEqual(response.headers["Location"], "/dashboard", f"next={target!r}")

    def test_next_for_another_roles_page_or_no_page_is_dropped(self):
        for wanted in ("/admin/users", "/doctor", "/doctor/patients/3", "/no/such/page"):
            b = Browser(self.app)
            b.token()
            with b.client.session_transaction() as sess:
                sess["next"] = wanted
            self.assertEqual(b.login(PATIENT).headers["Location"], "/dashboard", wanted)
        b = Browser(self.app)
        self.assertGoesToLogin(b.get("/admin/audit?action=login"))
        self.assertEqual(b.login(ADMIN).headers["Location"], "/admin/audit?action=login")
        b = Browser(self.app)
        self.assertGoesToLogin(b.get("/model"))
        self.assertEqual(b.login(DOCTOR).headers["Location"], "/model")

    def test_next_parameter_in_the_address_is_ignored(self):
        b = Browser(self.app)
        response = b.post("/login?next=https://evil.example", {"email": PATIENT, "password": DEMO, "next": "https://evil.example"})
        self.assertEqual(response.headers["Location"], "/dashboard")

    def test_post_to_a_protected_page_is_not_remembered(self):
        b = Browser(self.app)
        self.assertGoesToLogin(b.post("/glucose/clear"))
        self.assertEqual(b.login(PATIENT).headers["Location"], "/dashboard")


class StaleSessionTests(AppCase):
    def test_cookie_of_a_deleted_account_cannot_become_someone_else(self):
        """SQLite reuses the highest row id after a delete unless told not to. A session cookie is only
        'user id + session version', so the cookie of a deleted account must not fit the next account."""
        old, old_id, _ = self.new_patient("Old Person")
        self.assertStatus(old.get("/dashboard"), 200)
        admin = self.browser(ADMIN)
        self.assertStatus(admin.post(f"/admin/users/{old_id}/delete"), 302)
        self.assertIsNone(one(self.app, "SELECT 1 FROM users WHERE id = ?", old_id))

        _, new_id, _ = self.new_patient("New Person")
        self.assertNotEqual(new_id, old_id, "a deleted account's id was given to a new account")
        self.assertGoesToLogin(old.get("/dashboard"))

    def test_session_is_bound_to_the_account_not_only_to_the_id(self):
        """Same id, same session version, different account (for example after the database file was
        replaced while the signing key was kept): the old cookie must not work."""
        b, uid, email = self.new_patient("Bound Person")
        self.assertStatus(b.get("/dashboard"), 200)
        row = one(self.app, "SELECT * FROM users WHERE id = ?", uid)
        execute(self.app, "DELETE FROM users WHERE id = ?", uid)
        execute(self.app, "INSERT INTO users (id, email, password_hash, full_name, role, session_version) "
                          "VALUES (?, ?, ?, 'Somebody Else', 'patient', ?)",
                uid, unique_email("else"), generate_password_hash("Other-pass9", method="pbkdf2:sha256:1000"),
                row["session_version"])
        self.assertGoesToLogin(b.get("/dashboard"))
        self.assertFalse(b.signed_in())

    def test_tampered_cookie_is_ignored(self):
        b = self.browser(PATIENT)
        cookie = b.client.get_cookie("diacare_session")
        self.assertIsNotNone(cookie)
        payload, rest = cookie.value.split(".", 1)
        forged = Browser(self.app)
        forged.client.set_cookie("diacare_session", ("A" if payload[0] != "A" else "B") + payload[1:] + "." + rest)
        self.assertGoesToLogin(forged.get("/dashboard"))


class AccountDeletionTests(AppCase):
    def fill(self, b: Browser, uid: int) -> None:
        """Give the patient at least one row in every patient table, and an uploaded file."""
        self.assertStatus(b.post("/profile", {"full_name": "Leaving Person", "date_of_birth": "1980-05-05", "sex": "female",
                                              "height_cm": "160", "weight_kg": "82"}), 302)
        response = b.upload(sample_pdf(5))
        self.assertStatus(response, 302)
        report_id = int(response.headers["Location"].rsplit("/", 1)[1])
        page = b.page(f"/reports/{report_id}")
        self.assertStatus(b.submit(f"/reports/{report_id}", having="rows"), 302, page[:200])
        self.assertStatus(b.post("/labs/add", {"test": "fpg", "value": "101", "unit": "mg/dL", "date": "2026-01-05"}), 302)
        self.assertStatus(b.post("/screening/model", {"glucose": "150", "bmi": "31", "age": "45"}), 302)
        for kind, data in (("food", {"meal": "lunch", "description": "Dal and rice"}),
                           ("activity", {"activity": "Walking", "minutes": "30", "intensity": "moderate"}),
                           ("sleep", {"hours": "7"}), ("weight", {"weight_kg": "81"})):
            self.assertStatus(b.post(f"/lifestyle/{kind}/add", {"logged_on": val(self.app, "SELECT date('now', 'localtime')"), **data}), 302)
        self.assertStatus(b.post("/glucose/generate", {"pattern": "normal"}), 302)
        self.assertStatus(b.post("/care-team/add", {"doctor_id": str(user_id(self.app, DOCTOR))}), 302)
        self.assertStatus(b.post("/care-team/note", {"body": "A note"}), 302)
        self.assertStatus(b.get("/plan"), 200)
        data = patient_rows(self.app, uid)
        empty = [t for t in PATIENT_TABLES if not data[t]]
        self.assertEqual(empty, [], "test set-up: these tables have no rows for the patient")
        self.assertEqual(len(upload_files(self.app, uid)), 1)

    def test_wrong_password_deletes_nothing(self):
        b, uid, _ = self.new_patient("Staying Person")
        self.fill(b, uid)
        before = patient_rows(self.app, uid)
        for password in ("Wrong-pass1", "", None):
            data = {} if password is None else {"password": password}
            response = b.post("/account/delete", data, follow=True)
            self.assertIn("The password was not correct, so nothing was deleted.", text(response))
        self.assertIsNotNone(one(self.app, "SELECT 1 FROM users WHERE id = ?", uid))
        self.assertEqual(patient_rows(self.app, uid), before)
        self.assertEqual(len(upload_files(self.app, uid)), 1)
        self.assertTrue(b.signed_in())

    def test_delete_removes_every_row_and_file_and_ends_the_session(self):
        b, uid, email = self.new_patient("Leaving Person")
        other, other_id, _ = self.new_patient("Bystander")
        self.fill(other, other_id)
        self.fill(b, uid)
        bystander_before = patient_rows(self.app, other_id)
        folder = Path(self.app.config["UPLOAD_DIR"]) / str(uid)
        self.assertTrue(folder.is_dir())

        response = b.submit("/account", "/account/delete", data={"password": PASSWORD})
        self.assertRedirects(response, "/login")
        self.assertFalse(b.signed_in())
        self.assertIn("Your account and all of your data have been deleted.", b.page("/login"))
        self.assertGoesToLogin(b.get("/dashboard"))

        self.assertIsNone(one(self.app, "SELECT 1 FROM users WHERE id = ?", uid))
        left = {t: n for t, n in ((t, len(r)) for t, r in patient_rows(self.app, uid).items()) if n}
        self.assertEqual(left, {}, "rows of the deleted patient are still in the database")
        self.assertFalse(folder.exists(), "the upload folder of the deleted patient is still on disk")
        self.assertIn(GENERIC, text(Browser(self.app).login(email, PASSWORD)))

        # The audit log keeps the event but no longer names the person.
        entries = rows(self.app, "SELECT * FROM audit_log WHERE actor_id = ?", uid)
        self.assertTrue(any(e["action"] == "account.delete" for e in entries))
        self.assertTrue(all(e["actor_label"] == "deleted patient account" for e in entries))
        self.assertIsNone(one(self.app, "SELECT 1 FROM audit_log WHERE actor_label LIKE ?", f"%{email}%"))

        # Nobody else lost anything.
        self.assertEqual(patient_rows(self.app, other_id), bystander_before)
        self.assertEqual(len(upload_files(self.app, other_id)), 1)

    def test_doctor_and_admin_cannot_delete_themselves_here(self):
        for email in (DOCTOR, ADMIN):
            b = self.browser(email)
            response = b.post("/account/delete", {"password": DEMO}, follow=True)
            self.assertIn("removed by an administrator", text(response))
            self.assertIsNotNone(one(self.app, "SELECT 1 FROM users WHERE email = ?", email))
            self.assertTrue(b.signed_in())
