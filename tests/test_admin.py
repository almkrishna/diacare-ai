"""Administrator pages: users, care assignments, the audit log, removing the demo accounts; and the demo data itself."""
from __future__ import annotations

import re
from pathlib import Path

from diacare import config, demo
from diacare.security import password_problems

from .helpers import (ADMIN, DEMO, DOCTOR, NEHA, PASSWORD, PATIENT, RAVI, AppCase, Browser, execute, forms, one,
                      patient_rows, rows, sample_pdf, snapshot, text, unique_email, upload_files, user_id, val)

TEMP_RE = re.compile(r"Temporary password: (Dc-[\w-]+)")


class UserAdminTests(AppCase):
    def test_overview_and_user_pages(self):
        admin = self.browser(ADMIN)
        page = admin.page("/admin")
        self.assertIn("demo account", page)
        self.assertRedirects(admin.get("/"), "/admin")
        page = admin.page("/admin/users")
        for email in (ADMIN, DOCTOR, PATIENT, RAVI, NEHA):
            self.assertIn(email, page)
        for uid in (r["id"] for r in rows(self.app, "SELECT id FROM users")):
            self.assertStatus(admin.get(f"/admin/users/{uid}"), 200)
        self.assertStatus(admin.get("/admin/users/999999"), 404)
        self.assertStatus(admin.get("/admin/assignments"), 200)

    def test_user_list_filters(self):
        admin = self.browser(ADMIN)
        for name in ("50% Off", "snake_case", "back\\slash"):
            self.new_user("patient", name=name)
        emails = {r["email"]: r["full_name"] for r in rows(self.app, "SELECT email, full_name FROM users")}

        def listed(**query) -> set[str]:
            response = admin.client.get("/admin/users", query_string=query)
            self.assertNoCrash(response, str(query))
            self.assertStatus(response, 200)
            page = response.get_data(as_text=True)
            return {email for email in emails if f">{email}<" in page or f"{email}</" in page}

        doctors = {r["email"] for r in rows(self.app, "SELECT email FROM users WHERE role = 'doctor'")}
        self.assertIn(DOCTOR, doctors)
        self.assertEqual(listed(role="doctor"), doctors)
        self.assertEqual(listed(q="ravi"), {RAVI})
        self.assertEqual(listed(q="RAVI@DIACARE"), {RAVI})
        self.assertEqual(listed(q="diacare.demo", role="admin"), {ADMIN})
        self.assertEqual({emails[e] for e in listed(q="%")}, {"50% Off"})
        self.assertEqual({emails[e] for e in listed(q="_")}, {"snake_case"})
        self.assertEqual({emails[e] for e in listed(q="\\")}, {"back\\slash"})
        self.assertEqual(listed(q="no such person"), set())
        self.assertEqual(listed(role="superuser"), listed())

    def test_create_user_without_a_password_gives_a_one_time_temporary_one(self):
        admin = self.browser(ADMIN)
        for role in ("patient", "doctor", "admin"):
            email = unique_email("made")
            response = admin.submit("/admin/users", having="role", follow=True,
                                    data={"full_name": f"Made {role}", "email": email.upper(), "role": role})
            self.assertStatus(response, 200)
            page = text(response)
            self.assertIn(f"Account created for Made {role}.", page)
            match = TEMP_RE.search(page)
            self.assertIsNotNone(match, "the temporary password was not shown")
            temporary = match.group(1)
            self.assertGreaterEqual(len(temporary), 12)
            self.assertEqual(password_problems(temporary), [], "the temporary password breaks the password rules")
            self.assertNotIn(temporary, admin.page("/admin/users"), "shown more than once")
            user = one(self.app, "SELECT * FROM users WHERE email = ?", email)
            self.assertEqual((user["role"], user["must_change_password"], user["is_active"], user["is_demo"]), (role, 1, 1, 0))
            self.assertNotIn(temporary, user["password_hash"])
            self.assertEqual(one(self.app, "SELECT 1 FROM patient_profiles WHERE user_id = ?", user["id"]) is not None, role == "patient")
            entry = one(self.app, "SELECT * FROM audit_log WHERE action = 'admin.user_create' AND target = ?", f"user:{user['id']}")
            self.assertEqual(entry["detail"], f"role {role}")
            self.assertIsNone(one(self.app, "SELECT 1 FROM audit_log WHERE detail LIKE ?", f"%{temporary}%"))

            b = Browser(self.app)
            home = {"patient": "/dashboard", "doctor": "/doctor", "admin": "/admin"}[role]
            self.assertRedirects(b.login(email, temporary), home)
            self.assertRedirects(b.get(home), "/account", "a temporary password must be changed first")
            self.assertRedirects(b.post("/account", {"current_password": temporary, "new_password": "Chosen-pass5", "confirm": "Chosen-pass5"}), "/account")
            self.assertStatus(b.get(home), 200)

    def test_create_user_with_a_password(self):
        admin = self.browser(ADMIN)
        email = unique_email("given")
        response = admin.post("/admin/users", {"full_name": "Given Password", "email": email, "role": "doctor", "password": "Given-pass77"}, follow=True)
        page = text(response)
        self.assertIn("Account created for Given Password.", page)
        self.assertIsNone(TEMP_RE.search(page), "no temporary password is needed when the administrator chose one")
        self.assertNotIn("Given-pass77", page)
        self.assertEqual(val(self.app, "SELECT must_change_password FROM users WHERE email = ?", email), 1)
        b = Browser(self.app)
        self.assertRedirects(b.login(email, "Given-pass77"), "/doctor")
        self.assertRedirects(b.get("/doctor"), "/account")

    def test_create_user_validation(self):
        admin = self.browser(ADMIN)
        good = {"full_name": "Valid Name", "email": "valid-new@example.org", "role": "patient"}
        before = val(self.app, "SELECT COUNT(*) FROM users")
        cases = [
            ({"email": PATIENT}, "An account with this e-mail address already exists."),
            ({"email": PATIENT.upper()}, "An account with this e-mail address already exists."),
            ({"email": "not-an-email"}, "Enter an e-mail address like name@example.com."),
            ({"email": ""}, "E-mail address is required."),
            ({"full_name": ""}, "Name is required."),
            ({"full_name": "N" * 81}, "Name must be at most 80 characters."),
            ({"role": "superuser"}, "Role has an unknown value."),
            ({"role": ""}, "Choose a value for role."),
            ({"password": "short"}, "Use at least"),
            ({"password": "password123"}, "That password is too common."),
        ]
        for change, message in cases:
            response = admin.post("/admin/users", {**good, **change})
            self.assertStatus(response, 200, str(change))
            self.assertIn(message, text(response), str(change))
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM users"), before)
        self.assertIn('value="Valid Name"', text(admin.post("/admin/users", {**good, "email": "bad"})))

    def test_deactivate_and_activate(self):
        _, uid, email = self.new_user("doctor", name="Toggle Doctor")
        admin = self.browser(ADMIN)
        version = val(self.app, "SELECT session_version FROM users WHERE id = ?", uid)
        response = admin.submit(f"/admin/users/{uid}", f"/admin/users/{uid}/toggle", follow=True)
        self.assertIn("The account has been deactivated and signed out.", text(response))
        self.assertIn("Deactivated", text(response))
        user = one(self.app, "SELECT * FROM users WHERE id = ?", uid)
        self.assertEqual((user["is_active"], user["session_version"]), (0, version + 1))
        self.assertIsNotNone(one(self.app, "SELECT 1 FROM audit_log WHERE action = 'admin.user_deactivate' AND target = ?", f"user:{uid}"))
        self.assertStatus(Browser(self.app).login(email, PASSWORD), 200)
        # a deactivated doctor is not offered to patients, nor to the admin for new assignments
        patient, _, _ = self.new_patient()
        self.assertNotIn("Toggle Doctor", patient.page("/care-team"))
        assign_form = next(f for f in forms(admin.page("/admin/assignments")) if "doctor_id" in f["names"])
        self.assertNotIn("Toggle Doctor", admin.page("/admin/assignments").split("</form>")[0] if assign_form else "")

        response = admin.submit(f"/admin/users/{uid}", f"/admin/users/{uid}/toggle", follow=True)
        self.assertIn("The account has been activated.", text(response))
        self.assertEqual(val(self.app, "SELECT is_active FROM users WHERE id = ?", uid), 1)
        self.assertIsNotNone(one(self.app, "SELECT 1 FROM audit_log WHERE action = 'admin.user_activate' AND target = ?", f"user:{uid}"))
        self.assertRedirects(Browser(self.app).login(email, PASSWORD), "/doctor")

    def test_admin_cannot_deactivate_delete_or_reset_themselves(self):
        admin = self.browser(ADMIN)
        me = user_id(self.app, ADMIN)
        before = tuple(one(self.app, "SELECT * FROM users WHERE id = ?", me))
        for action, message in (("toggle", "You cannot deactivate your own account."),
                                ("delete", "You cannot delete your own account."),
                                ("reset-password", "Change your own password on the Account page.")):
            response = admin.post(f"/admin/users/{me}/{action}", follow=True)
            self.assertStatus(response, 200, action)
            self.assertIn(message, text(response), action)
            self.assertEqual(tuple(one(self.app, "SELECT * FROM users WHERE id = ?", me)), before, action)
            self.assertTrue(admin.signed_in(), action)
        self.assertStatus(admin.get("/admin"), 200)
        # the page for one's own account does not offer the two destructive buttons
        own = [f["action"] for f in forms(admin.page(f"/admin/users/{me}"))]
        self.assertFalse(any(a.endswith(("/toggle", "/delete")) for a in own), own)
        self.assertRedirects(Browser(self.app).login(ADMIN, DEMO), "/admin")

    def test_there_is_always_an_active_administrator(self):
        first = self.browser(ADMIN)
        second, second_id, second_email = self.new_user("admin", name="Second Admin")
        first_id = user_id(self.app, ADMIN)
        # (administrators made by other tests in this class are switched off, so exactly these two are active)
        execute(self.app, "UPDATE users SET is_active = 0 WHERE role = 'admin' AND id NOT IN (?, ?)", first_id, second_id)
        active = lambda: val(self.app, "SELECT COUNT(*) FROM users WHERE role = 'admin' AND is_active = 1")
        self.assertEqual(active(), 2)
        # one administrator may deactivate another...
        response = first.post(f"/admin/users/{second_id}/toggle", follow=True)
        self.assertIn("deactivated and signed out", text(response))
        self.assertEqual(active(), 1)
        self.assertGoesToLogin(second.get("/admin"), "the deactivated administrator's open session")
        # ...the deactivated one can do nothing, even with a request prepared beforehand
        self.assertGoesToLogin(second.post(f"/admin/users/{first_id}/toggle"))
        self.assertGoesToLogin(second.post(f"/admin/users/{first_id}/delete"))
        # ...and the last one standing cannot remove themselves
        for action in ("toggle", "delete"):
            first.post(f"/admin/users/{first_id}/{action}")
            self.assertEqual(active(), 1, f"the last active administrator was removed by {action}")
        self.assertStatus(first.get("/admin"), 200)
        # an inactive administrator can be deleted; the active count is untouched
        self.assertStatus(first.post(f"/admin/users/{second_id}/delete"), 302)
        self.assertIsNone(one(self.app, "SELECT 1 FROM users WHERE id = ?", second_id))
        self.assertEqual(active(), 1)

    def test_delete_patient_removes_rows_and_files(self):
        patient, pid, email = self.new_patient("Doomed Person")
        self.assertStatus(patient.upload(sample_pdf(4)), 302)
        report_id = val(self.app, "SELECT id FROM reports WHERE patient_id = ?", pid)
        self.assertStatus(patient.submit(f"/reports/{report_id}", having="rows"), 302)
        patient.post("/care-team/add", {"doctor_id": str(user_id(self.app, DOCTOR))})
        patient.post("/care-team/note", {"body": "hello"})
        patient.post("/glucose/generate", {"pattern": "normal"})
        folder = Path(self.app.config["UPLOAD_DIR"]) / str(pid)
        self.assertEqual(len(upload_files(self.app, pid)), 1)
        asha = user_id(self.app, PATIENT)
        asha_before, asha_files = patient_rows(self.app, asha), upload_files(self.app, asha)

        admin = self.browser(ADMIN)
        response = admin.submit(f"/admin/users/{pid}", f"/admin/users/{pid}/delete", follow=True)
        self.assertStatus(response, 200)
        self.assertIn("Doomed Person&#39;s account and data have been deleted.", text(response))
        self.assertIsNone(one(self.app, "SELECT 1 FROM users WHERE id = ?", pid))
        left = {t: len(r) for t, r in patient_rows(self.app, pid).items() if r}
        self.assertEqual(left, {})
        self.assertFalse(folder.exists(), "the deleted patient's upload folder is still on disk")
        self.assertGoesToLogin(patient.get("/dashboard"))
        self.assertStatus(Browser(self.app).login(email, PASSWORD), 200)
        entry = one(self.app, "SELECT * FROM audit_log WHERE action = 'admin.user_delete' AND target = ?", f"user:{pid}")
        self.assertEqual((entry["actor_id"], entry["detail"]), (user_id(self.app, ADMIN), "role patient"))
        self.assertIsNone(one(self.app, "SELECT 1 FROM audit_log WHERE actor_label LIKE ?", f"%{email}%"),
                          "the audit log still names the deleted patient")
        self.assertEqual(patient_rows(self.app, asha), asha_before)
        self.assertEqual(upload_files(self.app, asha), asha_files)
        self.assertStatus(admin.get(f"/admin/users/{pid}"), 404)
        self.assertStatus(admin.post(f"/admin/users/{pid}/delete"), 404)
        self.assertStatus(admin.get("/admin/audit"), 200)

    def test_delete_doctor_keeps_the_patients_record_intact(self):
        doctor, did, _ = self.new_user("doctor", name="Dr. Leaving")
        patient, pid, _ = self.new_patient("Staying Patient")
        self.assign(did, pid)
        patient.get("/plan")
        rec = val(self.app, "SELECT id FROM recommendations WHERE patient_id = ? AND status = 'active'", pid)
        self.assertStatus(doctor.post(f"/doctor/patients/{pid}/recommendations/{rec}", {"action": "approve", "note": "ok"}), 302)
        self.assertStatus(doctor.post(f"/doctor/patients/{pid}/note", {"body": "A parting note"}), 302)

        admin = self.browser(ADMIN)
        self.assertStatus(admin.post(f"/admin/users/{did}/delete"), 302)
        self.assertIsNone(one(self.app, "SELECT 1 FROM users WHERE id = ?", did))
        self.assertIsNone(one(self.app, "SELECT 1 FROM care_assignments WHERE doctor_id = ?", did))
        after = one(self.app, "SELECT * FROM recommendations WHERE id = ?", rec)
        self.assertEqual((after["review_status"], after["reviewed_by"], after["reviewer_name"]), ("approved", None, "Dr. Leaving"))
        note = one(self.app, "SELECT * FROM comments WHERE patient_id = ?", pid)
        self.assertEqual((note["author_id"], note["author_name"], note["body"]), (None, "Dr. Leaving", "A parting note"))
        for path in ("/plan", "/care-team", "/dashboard"):
            self.assertStatus(patient.get(path), 200, path)
        self.assertIn("Approved by Dr. Leaving", patient.page("/plan"))
        self.assertGoesToLogin(doctor.get("/doctor"))

    def test_unlock_and_unknown_action(self):
        _, uid, _ = self.new_user("patient")
        execute(self.app, "UPDATE users SET locked_until = '2999-01-01 00:00:00', failed_logins = 3 WHERE id = ?", uid)
        admin = self.browser(ADMIN)
        self.assertIn("Locked until", admin.page(f"/admin/users/{uid}"))
        self.assertIn("1", admin.page("/admin"))
        self.assertStatus(admin.post(f"/admin/users/{uid}/unlock"), 302)
        user = one(self.app, "SELECT * FROM users WHERE id = ?", uid)
        self.assertEqual((user["locked_until"], user["failed_logins"]), (None, 0))
        self.assertNotIn("Locked until", admin.page(f"/admin/users/{uid}"))
        for action in ("promote", "make-admin", "toggle2", "DELETE"):
            self.assertStatus(admin.post(f"/admin/users/{uid}/{action}"), 404, action)
        self.assertEqual(val(self.app, "SELECT role FROM users WHERE id = ?", uid), "patient")


class AssignmentTests(AppCase):
    def test_add_duplicate_and_remove(self):
        admin = self.browser(ADMIN)
        patient, pid, _ = self.new_patient("Assigned Person")
        doctor, did, _ = self.new_user("doctor", name="Dr. Assigned")
        self.assertStatus(doctor.get(f"/doctor/patients/{pid}"), 404)

        response = admin.submit("/admin/assignments", having="doctor_id", follow=True,
                                data={"patient_id": str(pid), "doctor_id": str(did)})
        self.assertIn("Dr. Assigned can now see Assigned Person&#39;s records.", text(response))
        row = one(self.app, "SELECT * FROM care_assignments WHERE patient_id = ? AND doctor_id = ?", pid, did)
        self.assertEqual(row["assigned_by"], user_id(self.app, ADMIN))
        entry = one(self.app, "SELECT * FROM audit_log WHERE action = 'admin.assign' AND target = ?", f"user:{pid}")
        self.assertEqual(entry["detail"], f"doctor {did}")
        self.assertStatus(doctor.get(f"/doctor/patients/{pid}"), 200)
        self.assertIn("Dr. Assigned", patient.page("/care-team"))

        response = admin.post("/admin/assignments", {"patient_id": str(pid), "doctor_id": str(did)}, follow=True)
        self.assertNoCrash(response)
        self.assertIn("Dr. Assigned is already assigned to Assigned Person.", text(response))
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM care_assignments WHERE patient_id = ?", pid), 1)

        response = admin.submit("/admin/assignments", f"/admin/assignments/{row['id']}/remove", follow=True)
        self.assertIn("The assignment has been removed.", text(response))
        self.assertIsNone(one(self.app, "SELECT 1 FROM care_assignments WHERE id = ?", row["id"]))
        self.assertIsNotNone(one(self.app, "SELECT 1 FROM audit_log WHERE action = 'admin.unassign' AND target = ?", f"user:{pid}"))
        self.assertStatus(doctor.get(f"/doctor/patients/{pid}"), 404)
        response = admin.post(f"/admin/assignments/{row['id']}/remove", follow=True)
        self.assertNotIn("The assignment has been removed.", text(response))

    def test_only_a_patient_and_a_doctor_can_be_linked(self):
        admin = self.browser(ADMIN)
        asha, ravi = user_id(self.app, PATIENT), user_id(self.app, RAVI)
        doctor, me = user_id(self.app, DOCTOR), user_id(self.app, ADMIN)
        before = snapshot(self.app, ["care_assignments"])
        for patient_id, doctor_id in ((asha, ravi), (doctor, doctor), (asha, me), (me, doctor), ("", doctor), (asha, ""),
                                      ("abc", "def"), (999999, doctor), (asha, "9" * 30), ("-1", "0")):
            response = admin.post("/admin/assignments", {"patient_id": str(patient_id), "doctor_id": str(doctor_id)}, follow=True)
            self.assertNoCrash(response, f"{patient_id!r}, {doctor_id!r}")
            self.assertIn("Choose both a patient and a doctor.", text(response))
        self.assertEqual(snapshot(self.app, ["care_assignments"]), before)


class AuditLogTests(AppCase):
    def table_rows(self, page: str) -> list[str]:
        body = page.split("<tbody>")[1].split("</tbody>")[0] if "<tbody>" in page else ""
        return re.findall(r"<tr>.*?</tr>", body, re.S)

    def test_filters(self):
        self.browser(DOCTOR).get(f"/doctor/patients/{user_id(self.app, PATIENT)}")
        Browser(self.app).login(PATIENT, "Wrong-pass1")
        execute(self.app, "UPDATE users SET failed_logins = 0 WHERE email = ?", PATIENT)
        admin = self.browser(ADMIN)
        get = lambda **query: admin.client.get("/admin/audit", query_string=query).get_data(as_text=True)

        everything = self.table_rows(get())
        self.assertGreaterEqual(len(everything), 4)
        logins = self.table_rows(get(action="login"))
        self.assertTrue(logins)
        self.assertTrue(all(re.search(r"<td>login\.\w+</td>", row) for row in logins), logins[:2])
        doctors = self.table_rows(get(who="doctor@"))
        self.assertTrue(doctors)
        self.assertTrue(all(f"{DOCTOR} (doctor)" in row for row in doctors))
        both = self.table_rows(get(action="doctor", who="DOCTOR@DIACARE"))
        self.assertTrue(both)
        self.assertTrue(all("doctor.view_patient" in row for row in both))
        for query in ({"who": "%"}, {"who": "_"}, {"action": "%"}, {"action": "_"}, {"action": "ogin"}, {"who": "nobody@nowhere"}):
            page = get(**query)
            self.assertEqual(self.table_rows(page), [], f"{query} should match nothing")
            self.assertIn("No entries match.", page)
        self.assertIn("login.failed", get(action="login.failed"))
        # the page of filters offers the kinds of action that exist
        options = next(f for f in forms(get()) if f["method"] == "get")
        self.assertIn("action", options["names"])

    def test_paging(self):
        execute(self.app, "DELETE FROM audit_log")
        for i in range(120):
            execute(self.app, "INSERT INTO audit_log (ts, actor_label, action, target) VALUES (?, 'bulk (test)', 'bulk.entry', ?)",
                    f"2025-01-01 00:{i // 60:02d}:{i % 60:02d}", f"n:{i}")
        admin = self.browser(ADMIN)       # its own sign-in adds one more entry: 121 in all
        get = lambda **query: admin.client.get("/admin/audit", query_string=query).get_data(as_text=True)
        total = val(self.app, "SELECT COUNT(*) FROM audit_log")
        self.assertEqual(total, 121)
        sizes = [len(self.table_rows(get(page=n))) for n in (1, 2, 3)]
        self.assertEqual(sizes, [50, 50, 21])
        first, second, third = get(page=1), get(page=2), get(page=3)
        self.assertIn("Page 1 of 3", first)
        self.assertIn("121 entries", first)
        self.assertIn("n:119", first)                  # newest first
        self.assertIn("n:69", second)
        self.assertIn("n:0", third)
        self.assertNotIn("n:119<", second)
        self.assertIn("page=2", first)
        self.assertNotIn("page=4", third)
        # no entry is shown twice or skipped
        seen = [m for n in (1, 2, 3) for m in re.findall(r"<td>(n:\d+)</td>", get(page=n))]
        self.assertEqual(len(seen), 120)
        self.assertEqual(len(set(seen)), 120)
        # the filter is kept while paging
        filtered = get(action="bulk", page=1)
        self.assertIn("Page 1 of 3", filtered)
        self.assertIn("action=bulk", filtered)
        self.assertEqual(len(self.table_rows(get(action="bulk", page=3))), 20)
        for odd in ("0", "-5", "abc", "", "1.5", " 1 "):
            self.assertIn("Page 1 of 3", get(page=odd), f"page={odd!r}")
        for beyond in ("4", "999", "1000000"):
            response = admin.client.get("/admin/audit", query_string={"page": beyond})
            self.assertNoCrash(response, f"page={beyond}")
            self.assertStatus(response, 200)
            self.assertEqual(self.table_rows(response.get_data(as_text=True)), [])
        # a number no database could hold is treated like any other nonsense: page 1
        response = admin.client.get("/admin/audit", query_string={"page": "9" * 30})
        self.assertNoCrash(response, "absurd page number")
        self.assertIn("Page 1 of 3", response.get_data(as_text=True))


class RemoveDemoTests(AppCase):
    def test_demo_admin_removes_the_other_demo_accounts(self):
        real_patient, real_id, _ = self.new_patient("Real Person")
        self.assertStatus(real_patient.upload(sample_pdf(4)), 302)
        asha = user_id(self.app, PATIENT)
        asha_folder = Path(self.app.config["UPLOAD_DIR"]) / str(asha)
        self.assertTrue(asha_folder.is_dir())
        demo_ids = [r["id"] for r in rows(self.app, "SELECT id FROM users WHERE is_demo = 1 AND email != ?", ADMIN)]
        patient_session = self.browser(PATIENT)

        admin = self.browser(ADMIN)
        response = admin.submit("/admin", "/admin/demo/remove", follow=True)
        page = text(response)
        self.assertIn("4 demo accounts and their data have been removed.", page)
        self.assertIn("Your own demo administrator account was kept", page)
        self.assertEqual([r["email"] for r in rows(self.app, "SELECT email FROM users WHERE is_demo = 1")], [ADMIN])
        for pid in demo_ids:
            left = {t: len(r) for t, r in patient_rows(self.app, pid).items() if r}
            self.assertEqual(left, {}, f"rows of demo user {pid} are left")
        self.assertFalse(asha_folder.exists(), "the demo patient's files are still on disk")
        self.assertGoesToLogin(patient_session.get("/dashboard"))
        self.assertStatus(Browser(self.app).login(PATIENT, DEMO), 200)
        # real accounts and their files are untouched
        self.assertIsNotNone(one(self.app, "SELECT 1 FROM users WHERE id = ?", real_id))
        self.assertEqual(len(upload_files(self.app, real_id)), 1)
        self.assertStatus(real_patient.get("/reports"), 200)
        self.assertIsNotNone(one(self.app, "SELECT 1 FROM audit_log WHERE action = 'admin.demo_remove'"))
        for path in ("/admin", "/admin/users", "/admin/assignments", "/admin/audit"):
            self.assertStatus(admin.get(path), 200, path)

        # A real administrator finishes the job; then nothing on the sign-in page advertises demo accounts.
        real_admin, _, _ = self.new_user("admin", name="Real Admin")
        self.assertIn(DEMO, Browser(self.app).page("/login"), "the demo hint should still show while a demo account exists")
        response = real_admin.post("/admin/demo/remove", follow=True)
        self.assertIn("1 demo account and their data have been removed.", text(response))
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM users WHERE is_demo = 1"), 0)
        self.assertGoesToLogin(admin.get("/admin"))
        login_page = Browser(self.app).page("/login")
        self.assertNotIn(DEMO, login_page)
        self.assertNotIn(ADMIN, login_page)
        response = real_admin.post("/admin/demo/remove", follow=True)
        self.assertIn("0 demo accounts", text(response))


class DemoDataTests(AppCase):
    SEED = False
    PAGES = {
        None: ["/", "/login", "/register", "/forgot-password", "/about", "/nope"],
        PATIENT: ["/dashboard", "/profile", "/reports", "/reports/1", "/screening", "/screening/model", "/screening/1",
                  "/lifestyle", "/lifestyle?tab=activity", "/lifestyle?tab=sleep", "/lifestyle?tab=weight", "/plan",
                  "/progress", "/progress?period=month", "/glucose", "/glucose?days=14", "/connect", "/care-team",
                  "/summary.pdf", "/model", "/about", "/account", "/reports/1/file", "/doctor", "/admin"],
        DOCTOR: ["/doctor", "/doctor/patients/3", "/doctor/patients/4", "/doctor/patients/5", "/doctor/patients/3/summary.pdf",
                 "/doctor/patients/99", "/model", "/account", "/dashboard"],
        ADMIN: ["/admin", "/admin/users", "/admin/users/3", "/admin/assignments", "/admin/audit", "/model", "/account"],
    }
    EXPECTED = {"/": 302, "/nope": 404, "/doctor/patients/99": 404}

    def test_seed_is_complete_idempotent_and_every_page_opens(self):
        with self.app.app_context():
            self.assertIs(demo.seed_demo(self.app.config["UPLOAD_DIR"]), True)
        users = {r["email"]: r for r in rows(self.app, "SELECT * FROM users")}
        self.assertEqual({e: u["role"] for e, u in users.items()},
                         {ADMIN: "admin", DOCTOR: "doctor", PATIENT: "patient", RAVI: "patient", NEHA: "patient"})
        self.assertTrue(all(u["is_demo"] == 1 and u["is_active"] == 1 and u["must_change_password"] == 0 for u in users.values()))
        self.assertEqual([email for email, _ in config.DEMO_ACCOUNTS], [ADMIN, DOCTOR, PATIENT])
        levels = {r["email"]: r["risk_level"] for r in rows(
            self.app, "SELECT u.email, s.risk_level FROM screenings s JOIN users u ON u.id = s.patient_id WHERE s.kind = 'clinical'")}
        self.assertEqual(levels, {PATIENT: "prediabetes", RAVI: "diabetes_range", NEHA: "normal"})
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM care_assignments"), 3)
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM lab_values WHERE verified = 0"), 0)
        asha = users[PATIENT]["id"]
        self.assertEqual(len(upload_files(self.app, asha)), 1)
        for table in ("lab_values", "food_logs", "activity_logs", "sleep_logs", "weight_logs", "recommendations", "daily_tasks",
                      "cgm_readings", "comments", "screenings"):
            self.assertGreater(val(self.app, f"SELECT COUNT(*) FROM {table} WHERE patient_id = ?", asha), 0, table)

        before = snapshot(self.app)
        files = sorted(str(p.relative_to(self.app.config["UPLOAD_DIR"])) for p in Path(self.app.config["UPLOAD_DIR"]).rglob("*"))
        with self.app.app_context():
            self.assertIs(demo.seed_demo(self.app.config["UPLOAD_DIR"]), False, "a second call must do nothing")
        self.assertEqual(snapshot(self.app), before)
        self.assertEqual(sorted(str(p.relative_to(self.app.config["UPLOAD_DIR"])) for p in Path(self.app.config["UPLOAD_DIR"]).rglob("*")), files)

        failures = []
        for email, pages in self.PAGES.items():
            b = self.browser(email) if email else Browser(self.app)
            for path in pages:
                self.app.crashes.clear()
                response = b.get(path)
                wanted = 403 if (email == PATIENT and path in ("/doctor", "/admin")) or (email == DOCTOR and path == "/dashboard") \
                    else self.EXPECTED.get(path, 200)
                if response.status_code != wanted or self.app.crashes:
                    failures.append(f"{email or 'anonymous'} {path}: {response.status_code}, expected {wanted}\n{self.crash_report()}")
        self.assertEqual(failures, [])


class DemoAccountTests(AppCase):
    def test_demo_password_and_sign_in_hint(self):
        self.assertEqual(password_problems(DEMO), [], "the demo password would be refused by the app's own rules")
        local = Browser(self.app).page("/login")
        self.assertIn(DEMO, local)
        self.assertIn(PATIENT, local)
        # ...but only on the computer that runs the server
        for address in ("192.168.1.50", "10.0.0.7", "203.0.113.9", "::ffff:192.168.1.50"):
            remote = Browser(self.app).client.get("/login", environ_base={"REMOTE_ADDR": address}).get_data(as_text=True)
            self.assertNotIn(DEMO, remote, f"the demo password is shown to {address}")
            self.assertNotIn(PATIENT, remote)


class RemoveDemoFunctionTests(AppCase):
    def test_remove_demo_function(self):
        _, real_id, _ = self.new_patient("Kept Person")
        with self.app.app_context():
            from diacare.db import commit
            removed = demo.remove_demo()
            commit()
        self.assertEqual(removed, 5)
        self.assertEqual([r["id"] for r in rows(self.app, "SELECT id FROM users")], [real_id])
        for table in ("lab_values", "reports", "care_assignments", "comments", "cgm_readings", "recommendations"):
            self.assertEqual(val(self.app, f"SELECT COUNT(*) FROM {table}"), 0, table)
        self.assertEqual([p.name for p in Path(self.app.config["UPLOAD_DIR"]).iterdir() if any(p.iterdir())], [])
        with self.app.app_context():
            self.assertIs(demo.seed_demo(self.app.config["UPLOAD_DIR"]), True, "the demo data can be created again")
            commit()
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM users WHERE is_demo = 1"), 5)
