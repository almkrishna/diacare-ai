"""Doctor pages: the patient list and its search, the patient record, reviewing recommendations,
notes, report files, the PDF summary and the audit trail of record views."""
from __future__ import annotations

from .helpers import (DEMO, DOCTOR, NEHA, PATIENT, RAVI, TODAY, AppCase, execute, forms, one, rows, sample_pdf, text,
                      user_id, val)


class DoctorCase(AppCase):
    def setUp(self):
        super().setUp()
        self.doctor_id = user_id(self.app, DOCTOR)

    def patient_with_plan(self, name: str = "Review Person"):
        """A new patient assigned to the demo doctor, with no labs: the 'get a blood test' recommendation
        applies, and it comes with a task ('lab_test') on every day of the week."""
        b, pid, _ = self.new_patient(name)
        self.assign(self.doctor_id, pid)
        self.assertStatus(b.get("/plan"), 200)
        rec = one(self.app, "SELECT * FROM recommendations WHERE patient_id = ? AND rule_code = 'G_NO_LABS' AND status = 'active'", pid)
        self.assertIsNotNone(rec)
        self.assertIn("lab_test", self.tasks_today(pid))
        return b, pid, rec

    def tasks_today(self, pid: int) -> list[str]:
        return [r["task_code"] for r in rows(self.app, "SELECT task_code FROM daily_tasks WHERE patient_id = ? AND task_date = ? ORDER BY id", pid, TODAY)]

    def rec(self, rec_id: int):
        return one(self.app, "SELECT * FROM recommendations WHERE id = ?", rec_id)


class PatientListTests(DoctorCase):
    def test_list_shows_assigned_patients_most_urgent_first(self):
        doctor = self.browser(DOCTOR)
        page = doctor.page("/doctor")
        positions = [page.find(name) for name in ("Ravi Kumar", "Asha Verma", "Neha Joshi")]
        self.assertTrue(all(p > 0 for p in positions), "a demo patient is missing from the list")
        self.assertEqual(positions, sorted(positions), "expected diabetes range, then prediabetes, then normal")
        for pid in (user_id(self.app, e) for e in (PATIENT, RAVI, NEHA)):
            self.assertIn(f"/doctor/patients/{pid}", page)

    def test_search_by_name(self):
        doctor = self.browser(DOCTOR)
        for term, expected in (("asha", {"Asha Verma"}), ("ASHA", {"Asha Verma"}), ("  kumar ", {"Ravi Kumar"}),
                               ("a", {"Asha Verma", "Ravi Kumar", "Neha Joshi"}), ("zzz", set()), ("patient@diacare", set())):
            page = doctor.client.get("/doctor", query_string={"q": term}).get_data(as_text=True)
            found = {name for name in ("Asha Verma", "Ravi Kumar", "Neha Joshi") if name in page}
            self.assertEqual(found, expected, f"search for {term!r}")

    def test_search_treats_percent_and_underscore_as_plain_characters(self):
        names = ["100% Real", "Under_score Person", "Back\\slash Person", "Plain Person", "O'Brien Person"]
        for name in names:
            _, pid, _ = self.new_user("patient", name=name)
            self.assign(self.doctor_id, pid)
        doctor = self.browser(DOCTOR)
        everyone = names + ["Asha Verma", "Ravi Kumar", "Neha Joshi"]
        for term, expected in (("%", {"100% Real"}), ("_", {"Under_score Person"}), ("\\", {"Back\\slash Person"}),
                               ("'", {"O'Brien Person"}), ("%%", set()), ("r_s", {"Under_score Person"}),
                               ("0% R", {"100% Real"}), ("_x", set()), ("%a%", set()), ("Person", set(names) - {"100% Real"})):
            response = doctor.client.get("/doctor", query_string={"q": term})
            self.assertNoCrash(response, f"search for {term!r}")
            self.assertStatus(response, 200)
            page = response.get_data(as_text=True)
            found = {name for name in everyone if name.replace("'", "&#39;") in page}
            self.assertEqual(found, expected, f"search for {term!r}")

    def test_deactivated_and_unassigned_patients_are_not_listed(self):
        _, gone, _ = self.new_user("patient", name="Deactivated Person")
        self.assign(self.doctor_id, gone)
        execute(self.app, "UPDATE users SET is_active = 0 WHERE id = ?", gone)
        self.new_user("patient", name="Nobodys Patient")
        other_doctor, other_id, _ = self.new_user("doctor", name="Dr. Other")
        page = self.browser(DOCTOR).page("/doctor")
        self.assertNotIn("Deactivated Person", page)
        self.assertNotIn("Nobodys Patient", page)
        # a doctor with nobody assigned gets an empty list, not somebody else's
        page = other_doctor.page("/doctor")
        for name in ("Asha Verma", "Ravi Kumar", "Neha Joshi"):
            self.assertNotIn(name, page)
        self.assertStatus(other_doctor.get(f"/doctor/patients/{user_id(self.app, PATIENT)}"), 404)


class PatientRecordTests(DoctorCase):
    def test_record_page_and_its_audit_entry(self):
        doctor = self.browser(DOCTOR)
        pid = user_id(self.app, PATIENT)
        views = lambda: val(self.app, "SELECT COUNT(*) FROM audit_log WHERE action = 'doctor.view_patient' AND target = ? AND actor_id = ?",
                            f"user:{pid}", self.doctor_id)
        before = views()
        page = doctor.page(f"/doctor/patients/{pid}")
        for shown in ("Asha Verma", "HbA1c", "6.1", "Act early on a prediabetes-range result", "lab_report_synthetic.pdf",
                      "Thank you, doctor.", "data-chart="):
            self.assertIn(shown, page)
        self.assertEqual(views(), before + 1, "opening a record must be written to the audit log")
        doctor.page(f"/doctor/patients/{pid}")
        self.assertEqual(views(), before + 2)
        entry = one(self.app, "SELECT * FROM audit_log WHERE action = 'doctor.view_patient' ORDER BY id DESC")
        self.assertEqual((entry["actor_label"], entry["ip"]), (f"{DOCTOR} (doctor)", "127.0.0.1"))
        # the audit entry survives a failed view too: none is written for a record the doctor may not open
        self.assertStatus(doctor.get("/doctor/patients/999999"), 404)
        self.assertIsNone(one(self.app, "SELECT 1 FROM audit_log WHERE target = 'user:999999'"))

    def test_every_demo_patient_and_an_empty_patient_render(self):
        doctor = self.browser(DOCTOR)
        for email in (PATIENT, RAVI, NEHA):
            self.assertStatus(doctor.get(f"/doctor/patients/{user_id(self.app, email)}"), 200, email)
        _, empty, _ = self.new_user("patient", name="Empty Person")
        self.assign(self.doctor_id, empty)
        page = doctor.page(f"/doctor/patients/{empty}")
        self.assertIn("Empty Person", page)
        self.assertStatus(doctor.get("/doctor"), 200)

    def test_unconfirmed_values_are_not_shown_as_results(self):
        b, pid, _ = self.new_patient("Unconfirmed Person")
        self.assign(self.doctor_id, pid)
        self.assertStatus(b.upload(sample_pdf(5)), 302)
        page = self.browser(DOCTOR).page(f"/doctor/patients/{pid}")
        self.assertNotIn("prediabetes", page.lower().split('id="recommendations"')[0],
                         "values the patient has not confirmed were used for the classification")
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM screenings WHERE patient_id = ?", pid), 0)

    def test_report_file_and_summary(self):
        b, pid, _ = self.new_patient("File Person")
        self.assign(self.doctor_id, pid)
        pdf = sample_pdf(5)
        self.assertStatus(b.upload(pdf, "from patient.pdf"), 302)
        report_id = val(self.app, "SELECT id FROM reports WHERE patient_id = ?", pid)
        fhir_report = execute(self.app, "INSERT INTO reports (patient_id, kind, original_name) VALUES (?, 'fhir', 'FHIR import: x')", pid)
        doctor = self.browser(DOCTOR)
        self.assertIn(f"/doctor/patients/{pid}/reports/{report_id}/file", doctor.page(f"/doctor/patients/{pid}"))

        response = doctor.get(f"/doctor/patients/{pid}/reports/{report_id}/file")
        self.assertStatus(response, 200)
        self.assertEqual(response.data, pdf)
        self.assertEqual(response.mimetype, "application/pdf")
        entry = one(self.app, "SELECT * FROM audit_log WHERE action = 'doctor.view_report' ORDER BY id DESC")
        self.assertEqual((entry["actor_id"], entry["target"], entry["detail"]), (self.doctor_id, f"report:{report_id}", f"patient {pid}"))
        self.assertStatus(doctor.get(f"/doctor/patients/{pid}/reports/{fhir_report}/file"), 404)
        self.assertStatus(doctor.get(f"/doctor/patients/{pid}/reports/999999/file"), 404)

        response = doctor.get(f"/doctor/patients/{pid}/summary.pdf")
        self.assertStatus(response, 200)
        self.assertEqual(response.mimetype, "application/pdf")
        self.assertTrue(response.data.startswith(b"%PDF"))
        self.assertIsNotNone(one(self.app, "SELECT 1 FROM audit_log WHERE action = 'doctor.summary_download' AND target = ? AND actor_id = ?",
                                 f"user:{pid}", self.doctor_id))

    def test_note(self):
        b, pid, _ = self.new_patient("Note Person")
        self.assign(self.doctor_id, pid)
        doctor = self.browser(DOCTOR)
        response = doctor.submit(f"/doctor/patients/{pid}", f"/doctor/patients/{pid}/note",
                                 data={"body": "Please bring your glucose diary next time."}, follow=True)
        self.assertIn("Your note has been added. The patient can see it.", text(response))
        note = one(self.app, "SELECT * FROM comments WHERE patient_id = ?", pid)
        self.assertEqual((note["author_id"], note["author_name"], note["author_role"], note["body"]),
                         (self.doctor_id, "Dr. Meera Nair", "doctor", "Please bring your glucose diary next time."))
        self.assertIsNotNone(one(self.app, "SELECT 1 FROM audit_log WHERE action = 'doctor.note' AND target = ?", f"user:{pid}"))
        page = b.page("/care-team")
        self.assertIn("Please bring your glucose diary next time.", page)
        self.assertIn("Dr. Meera Nair", page)
        for body in ("", "   ", "x" * 2001):
            response = doctor.post(f"/doctor/patients/{pid}/note", {"body": body}, follow=True)
            self.assertIn("Write a note of up to 2000 characters.", text(response))
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM comments WHERE patient_id = ?", pid), 1)


class ReviewTests(DoctorCase):
    def test_approve_through_the_form(self):
        b, pid, rec = self.patient_with_plan()
        doctor = self.browser(DOCTOR)
        self.assertIn("Not yet reviewed by a doctor", b.page("/plan"))
        response = doctor.submit(f"/doctor/patients/{pid}", f"/recommendations/{rec['id']}",
                                 data={"action": "approve", "note": "Agreed."}, follow=True)
        self.assertIn("Recommendation approved.", text(response))
        after = self.rec(rec["id"])
        self.assertEqual((after["review_status"], after["reviewed_by"], after["reviewer_name"], after["doctor_note"],
                          after["title"], after["body"]),
                         ("approved", self.doctor_id, "Dr. Meera Nair", "Agreed.", rec["title"], rec["body"]))
        self.assertIsNotNone(after["reviewed_at"])
        page = b.page("/plan")
        self.assertIn("Approved by Dr. Meera Nair", page)
        self.assertIn("Agreed.", page)
        self.assertIn("lab_test", self.tasks_today(pid))
        entry = one(self.app, "SELECT * FROM audit_log WHERE action = 'recommendation.approved' ORDER BY id DESC")
        self.assertEqual((entry["actor_id"], entry["target"]), (self.doctor_id, f"recommendation:{rec['id']}"))
        # the approval survives the rules being run again
        b.get("/dashboard")
        b.get("/plan")
        self.assertEqual(self.rec(rec["id"])["review_status"], "approved")
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM recommendations WHERE patient_id = ? AND rule_code = 'G_NO_LABS'", pid), 1)

    def test_reject_needs_a_note_and_hides_the_recommendation_and_its_tasks(self):
        b, pid, rec = self.patient_with_plan()
        doctor = self.browser(DOCTOR)
        for note in ("", "   "):
            response = doctor.submit(f"/doctor/patients/{pid}", f"/recommendations/{rec['id']}",
                                     data={"action": "reject", "note": note}, follow=True)
            self.assertIn("Add a short note saying why the recommendation does not apply.", text(response))
            self.assertEqual(self.rec(rec["id"])["review_status"], "pending")
            self.assertIn("lab_test", self.tasks_today(pid))
        self.assertIn(rec["title"], b.page("/plan"))
        others = [code for code in self.tasks_today(pid) if code != "lab_test"]

        response = doctor.submit(f"/doctor/patients/{pid}", f"/recommendations/{rec['id']}",
                                 data={"action": "reject", "note": "Tested last week at my clinic."}, follow=True)
        page = text(response)
        self.assertIn("Recommendation withdrawn for this patient.", page)
        self.assertIn("Withdrawn by Dr. Meera Nair", page, "the doctor still sees what they withdrew")
        self.assertIn(rec["title"], page)
        after = self.rec(rec["id"])
        self.assertEqual((after["review_status"], after["status"], after["doctor_note"]), ("rejected", "active", "Tested last week at my clinic."))
        self.assertEqual(self.tasks_today(pid), others, "only the task of the withdrawn recommendation should go")

        # the patient no longer sees it, however often the plan is rebuilt
        for _ in range(2):
            for path in ("/plan", "/dashboard"):
                page = b.page(path)
                self.assertNotIn(rec["title"], page, path)
                self.assertNotIn("Arrange an HbA1c or fasting glucose test", page, path)
        self.assertEqual(self.tasks_today(pid), others)
        self.assertEqual(self.rec(rec["id"])["review_status"], "rejected")
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM recommendations WHERE patient_id = ? AND rule_code = 'G_NO_LABS'", pid), 1)
        self.assertTrue(b.get("/summary.pdf").data.startswith(b"%PDF"))

        # ...and the doctor can change their mind
        self.assertStatus(doctor.post(f"/doctor/patients/{pid}/recommendations/{rec['id']}", {"action": "approve"}), 302)
        self.assertIn(rec["title"], b.page("/plan"))
        self.assertEqual(sorted(self.tasks_today(pid)), sorted(others + ["lab_test"]))

    def test_a_task_already_done_is_kept_when_the_recommendation_is_withdrawn(self):
        b, pid, rec = self.patient_with_plan()
        task = val(self.app, "SELECT id FROM daily_tasks WHERE patient_id = ? AND task_date = ? AND task_code = 'lab_test'", pid, TODAY)
        self.assertStatus(b.post(f"/plan/tasks/{task}/toggle"), 302)
        doctor = self.browser(DOCTOR)
        self.assertStatus(doctor.post(f"/doctor/patients/{pid}/recommendations/{rec['id']}", {"action": "reject", "note": "n/a"}), 302)
        self.assertEqual(val(self.app, "SELECT done FROM daily_tasks WHERE id = ?", task), 1)
        self.assertStatus(b.get("/plan"), 200)
        self.assertStatus(b.get("/progress"), 200)

    def test_edited_wording_is_what_the_patient_sees_and_it_survives_refresh(self):
        b, pid, rec = self.patient_with_plan()
        doctor = self.browser(DOCTOR)
        response = doctor.submit(f"/doctor/patients/{pid}", f"/recommendations/{rec['id']}", follow=True, data={
            "action": "edit", "title": "Come to the Tuesday clinic for a fasting test",
            "body": "Do not eat after 10 pm on Monday. We will take the sample at 8 am.", "note": "See you then."})
        self.assertIn("Your wording has been saved and is now what the patient sees.", text(response))
        check = lambda: (self.rec(rec["id"])["review_status"], self.rec(rec["id"])["title"], self.rec(rec["id"])["body"])
        wording = ("edited", "Come to the Tuesday clinic for a fasting test",
                   "Do not eat after 10 pm on Monday. We will take the sample at 8 am.")
        self.assertEqual(check(), wording)

        # every one of these runs plan.refresh for the patient
        b.get("/plan")
        b.get("/dashboard")
        b.post("/lifestyle/sleep/add", {"logged_on": TODAY, "hours": "7"})
        b.post("/lifestyle/food/add", {"logged_on": TODAY, "meal": "lunch", "description": "Dal"})
        doctor.get("/doctor")
        doctor.get(f"/doctor/patients/{pid}")
        b.get("/summary.pdf")
        self.assertEqual(check(), wording, "the rules overwrote the doctor's wording")
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM recommendations WHERE patient_id = ? AND rule_code = 'G_NO_LABS'", pid), 1)
        page = b.page("/plan")
        for shown in ("Come to the Tuesday clinic for a fasting test", "Do not eat after 10 pm on Monday.",
                      "Adjusted by Dr. Meera Nair", "See you then."):
            self.assertIn(shown, page)
        self.assertNotIn(rec["title"], page)
        self.assertIn("lab_test", self.tasks_today(pid))
        # the form on the doctor's page now starts from the edited text
        form = next(f for f in forms(doctor.page(f"/doctor/patients/{pid}")) if f"/recommendations/{rec['id']}" in f["action"])
        self.assertEqual(form["fields"]["title"], "Come to the Tuesday clinic for a fasting test")

        # when the patient's situation changes, the old advice is retired and new advice starts unreviewed
        b.post("/labs/add", {"test": "hba1c", "value": "5.1", "unit": "%", "date": TODAY})
        self.assertEqual(self.rec(rec["id"])["status"], "superseded")
        self.assertNotIn("Come to the Tuesday clinic", b.page("/plan"))
        self.assertStatus(doctor.post(f"/doctor/patients/{pid}/recommendations/{rec['id']}", {"action": "approve"}), 404)

    def test_edit_needs_title_and_text(self):
        b, pid, rec = self.patient_with_plan()
        doctor = self.browser(DOCTOR)
        for data in ({"title": "", "body": "text"}, {"title": "title", "body": "  "}, {}):
            response = doctor.post(f"/doctor/patients/{pid}/recommendations/{rec['id']}", {"action": "edit", **data}, follow=True)
            self.assertIn("An edited recommendation needs both a title and a text.", text(response))
        after = self.rec(rec["id"])
        self.assertEqual((after["review_status"], after["title"], after["body"]), ("pending", rec["title"], rec["body"]))

    def test_unknown_action_and_wrong_ids(self):
        b, pid, rec = self.patient_with_plan()
        doctor = self.browser(DOCTOR)
        url = f"/doctor/patients/{pid}/recommendations/{rec['id']}"
        for data in ({}, {"action": ""}, {"action": "delete"}, {"action": "APPROVE"}):
            self.assertStatus(doctor.post(url, data), 400, str(data))
        self.assertEqual(self.rec(rec["id"])["review_status"], "pending")
        asha = user_id(self.app, PATIENT)
        asha_rec = val(self.app, "SELECT id FROM recommendations WHERE patient_id = ? AND status = 'active'", asha)
        # both patients are this doctor's, but a recommendation only answers under its own patient
        self.assertStatus(doctor.post(f"/doctor/patients/{pid}/recommendations/{asha_rec}", {"action": "approve"}), 404)
        self.assertStatus(doctor.post(f"/doctor/patients/{asha}/recommendations/{rec['id']}", {"action": "approve"}), 404)
        self.assertStatus(doctor.post(f"/doctor/patients/{pid}/recommendations/999999", {"action": "approve"}), 404)
        self.assertEqual(self.rec(rec["id"])["review_status"], "pending")

    def test_one_doctors_review_is_visible_to_a_second_doctor(self):
        b, pid, rec = self.patient_with_plan()
        second, second_id, _ = self.new_user("doctor", name="Dr. Second Opinion")
        self.assign(second_id, pid)
        self.assertStatus(self.browser(DOCTOR).post(f"/doctor/patients/{pid}/recommendations/{rec['id']}",
                                                    {"action": "approve"}), 302)
        self.assertIn("Approved by Dr. Meera Nair", second.page(f"/doctor/patients/{pid}"))
        self.assertStatus(second.post(f"/doctor/patients/{pid}/recommendations/{rec['id']}", {"action": "reject", "note": "Not needed."}), 302)
        after = self.rec(rec["id"])
        self.assertEqual((after["review_status"], after["reviewed_by"], after["reviewer_name"]), ("rejected", second_id, "Dr. Second Opinion"))

    def test_doctor_account_page_and_no_self_service_deletion(self):
        doctor = self.browser(DOCTOR)
        page = doctor.page("/account")
        self.assertNotIn("/account/delete", page, "the delete-my-account form is for patients only")
        self.assertStatus(doctor.get("/model"), 200)
        self.assertStatus(doctor.get("/about"), 200)
        self.assertRedirects(doctor.get("/"), "/doctor")
        self.assertRedirects(self.browser(DOCTOR, DEMO).get("/login"), "/doctor")
