"""What a patient does, end to end: profile, report upload and review, manual labs, screening,
lifestyle log, plan and tasks, progress, glucose sensor data, care team, FHIR import, PDF summary."""
from __future__ import annotations

import io
import json
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from diacare import config
from diacare.services import fhir

from .helpers import (DOCTOR, PATIENT, TODAY, AppCase, Browser, days_back, forms, one, quiet, rows, sample_pdf, text,
                      upload_files, user_id, val)

TOMORROW = (date.today() + timedelta(days=1)).isoformat()


def report_id_from(response) -> int:
    return int(response.headers["Location"].rsplit("/", 1)[1])


class ProfileTests(AppCase):
    VALID = {"full_name": "Priya Sharma", "date_of_birth": "1985-06-15", "sex": "female", "height_cm": "162",
             "weight_kg": "70.5", "pregnancies": "2", "family_history": "parent_or_sibling", "known_condition": "none",
             "phone": "+91 98765 43210", "diet_type": "vegetarian", "foods_to_avoid": "peanuts",
             "preferred_activity": "walking", "activity_goal_min": "180", "sleep_goal_hours": "7.5", "target_weight_kg": "64"}

    def test_save_valid_profile_through_the_form(self):
        b, uid, _ = self.new_patient("Before Name")
        response = b.submit("/profile", having="height_cm", data=self.VALID, follow=True)
        self.assertStatus(response, 200)
        page = text(response)
        self.assertIn("Your profile has been saved.", page)
        profile = one(self.app, "SELECT * FROM patient_profiles WHERE user_id = ?", uid)
        expected = {"date_of_birth": "1985-06-15", "sex": "female", "height_cm": 162.0, "weight_kg": 70.5, "pregnancies": 2,
                    "family_history": "parent_or_sibling", "known_condition": "none", "phone": "+91 98765 43210",
                    "diet_type": "vegetarian", "foods_to_avoid": "peanuts", "preferred_activity": "walking",
                    "activity_goal_min": 180, "sleep_goal_hours": 7.5, "target_weight_kg": 64.0}
        self.assertEqual({k: profile[k] for k in expected}, expected)
        self.assertIsNotNone(profile["updated_at"])
        self.assertEqual(val(self.app, "SELECT full_name FROM users WHERE id = ?", uid), "Priya Sharma")
        # the weight also starts the weight log, and the page shows what was saved
        self.assertEqual([tuple(r) for r in rows(self.app, "SELECT logged_on, weight_kg FROM weight_logs WHERE patient_id = ?", uid)],
                         [(TODAY, 70.5)])
        for shown in ('value="Priya Sharma"', 'value="162', 'value="1985-06-15"', "26.9"):
            self.assertIn(shown, page)
        self.assertIsNotNone(one(self.app, "SELECT 1 FROM audit_log WHERE action = 'profile.update' AND actor_id = ?", uid))

    def test_saving_again_keeps_values_and_does_not_duplicate_the_weight(self):
        b, uid, _ = self.new_patient()
        for _ in range(2):
            self.assertStatus(b.post("/profile", self.VALID), 302)
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM weight_logs WHERE patient_id = ?", uid), 1)
        self.assertStatus(b.post("/profile", {**self.VALID, "weight_kg": "69"}), 302)
        self.assertEqual([r[0] for r in rows(self.app, "SELECT weight_kg FROM weight_logs WHERE patient_id = ?", uid)], [69.0])
        # re-submitting the form exactly as the page rendered it changes nothing
        before = tuple(one(self.app, "SELECT * FROM patient_profiles WHERE user_id = ?", uid))[:-1]
        self.assertStatus(b.submit("/profile", having="height_cm"), 302)
        self.assertEqual(tuple(one(self.app, "SELECT * FROM patient_profiles WHERE user_id = ?", uid))[:-1], before)

    def test_optional_fields_can_be_cleared(self):
        b, uid, _ = self.new_patient()
        self.assertStatus(b.post("/profile", self.VALID), 302)
        self.assertStatus(b.post("/profile", {"full_name": "Only Name"}), 302)
        profile = one(self.app, "SELECT * FROM patient_profiles WHERE user_id = ?", uid)
        self.assertEqual([profile[k] for k in ("date_of_birth", "sex", "height_cm", "phone", "diet_type", "activity_goal_min")], [None] * 6)

    def test_pregnancies_are_dropped_for_men(self):
        b, uid, _ = self.new_patient()
        self.assertStatus(b.post("/profile", {**self.VALID, "sex": "male", "pregnancies": "3"}), 302)
        self.assertIsNone(val(self.app, "SELECT pregnancies FROM patient_profiles WHERE user_id = ?", uid))

    def test_invalid_values_are_explained_and_nothing_is_saved(self):
        b, uid, _ = self.new_patient("Unchanged Name")
        cases = [
            ({"full_name": ""}, "Your name is required."),
            ({"height_cm": "20"}, "Height must be between 80 and 250."),
            ({"height_cm": "300"}, "Height must be between 80 and 250."),
            ({"height_cm": "tall"}, "Height must be a number."),
            ({"height_cm": "1_62"}, "Height must be a number."),
            ({"weight_kg": "5"}, "Weight must be between 20 and 400."),
            ({"date_of_birth": TOMORROW}, "Date of birth cannot be in the future."),
            ({"date_of_birth": "1850-01-01"}, "Date of birth is too far in the past."),
            ({"date_of_birth": "15/06/1985"}, "Date of birth must be a valid date."),
            ({"sex": "robot"}, "Sex has an unknown value."),
            ({"pregnancies": "-1"}, "Number of pregnancies must be between 0 and 20."),
            ({"pregnancies": "1.5"}, "Number of pregnancies must be a whole number."),
            ({"family_history": "everyone"}, "Family history has an unknown value."),
            ({"known_condition": "type3"}, "Known condition has an unknown value."),
            ({"diet_type": "carnivore"}, "Diet has an unknown value."),
            ({"activity_goal_min": "10"}, "Weekly activity goal must be between 30 and 1500."),
            ({"sleep_goal_hours": "2"}, "Sleep goal must be between 4 and 12."),
            ({"target_weight_kg": "1000"}, "Target weight must be between 20 and 400."),
        ]
        blank = tuple(one(self.app, "SELECT * FROM patient_profiles WHERE user_id = ?", uid))
        for change, message in cases:
            response = b.post("/profile", {**self.VALID, "full_name": "Changed Name", **change})
            self.assertStatus(response, 200, str(change))
            page = text(response)
            self.assertIn(message, page, str(change))
            self.assertIn('value="+91 98765 43210"', page, "what was typed must still be in the form")
        self.assertEqual(tuple(one(self.app, "SELECT * FROM patient_profiles WHERE user_id = ?", uid)), blank)
        self.assertEqual(val(self.app, "SELECT full_name FROM users WHERE id = ?", uid), "Unchanged Name")
        self.assertIsNone(one(self.app, "SELECT 1 FROM weight_logs WHERE patient_id = ?", uid))

    def test_decimal_comma_is_accepted(self):
        b, uid, _ = self.new_patient()
        self.assertStatus(b.post("/profile", {**self.VALID, "weight_kg": "70,5", "height_cm": "162,5"}), 302)
        profile = one(self.app, "SELECT * FROM patient_profiles WHERE user_id = ?", uid)
        self.assertEqual((profile["weight_kg"], profile["height_cm"]), (70.5, 162.5))


class ReportUploadTests(AppCase):
    def review_form(self, b: Browser, report_id: int) -> dict:
        found = [f for f in forms(b.page(f"/reports/{report_id}")) if "rows" in f["names"]]
        self.assertEqual(len(found), 1)
        return found[0]["fields"]

    def row_of(self, fields: dict, test_code: str) -> int:
        return next(i for i in range(int(fields["rows"])) if fields[f"test_{i}"] == test_code)

    def test_upload_review_confirm(self):
        b, uid, _ = self.new_patient("Flow Person")
        self.assertStatus(b.post("/profile", {"full_name": "Flow Person", "sex": "female", "height_cm": "160", "weight_kg": "60"}), 302)
        pdf = sample_pdf(8)
        response = b.submit("/reports", "/reports/upload", data={"file": (io.BytesIO(pdf), "my bloods.pdf")})
        self.assertStatus(response, 302)
        report_id = report_id_from(response)
        report = one(self.app, "SELECT * FROM reports WHERE id = ?", report_id)
        self.assertEqual((report["patient_id"], report["kind"], report["original_name"], report["mime"], report["size_bytes"],
                          report["status"], report["report_date"], report["extraction_method"]),
                         (uid, "upload", "my bloods.pdf", "application/pdf", len(pdf), "needs_review", days_back(8), "PDF text"))
        stored = Path(self.app.config["UPLOAD_DIR"]) / str(uid) / report["stored_name"]
        self.assertEqual(stored.read_bytes(), pdf)

        proposed = rows(self.app, "SELECT * FROM lab_values WHERE report_id = ? ORDER BY id", report_id)
        self.assertEqual({r["test_code"]: r["value"] for r in proposed},
                         {"hba1c": 6.1, "fpg": 112.0, "ppg": 168.0, "chol": 214.0, "hdl": 42.0, "ldl": 138.0, "tg": 171.0,
                          "creat": 0.9, "sbp": 132.0, "dbp": 84.0})
        self.assertTrue(all(r["verified"] == 0 and r["source"] == "report" and r["measured_on"] == days_back(8) for r in proposed))

        # Until the patient confirms, the values count for nothing.
        page = b.page(f"/reports/{report_id}")
        self.assertIn("10 values found.", page)
        self.assertIn("Needs your check", page)
        self.assertIn("1 report waiting for you to confirm the values", b.page("/dashboard"))
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM screenings WHERE patient_id = ?", uid), 0)
        self.assertNotIn("prediabetes", b.page("/screening").lower())

        fields = self.review_form(b, report_id)
        self.assertEqual(fields["rows"], "13", "ten proposed values and three empty lines")
        hba1c, creat, blank = self.row_of(fields, "hba1c"), self.row_of(fields, "creat"), 10
        self.assertEqual((fields[f"value_{hba1c}"], fields[f"unit_{hba1c}"], fields[f"date_{hba1c}"]), ("6.1", "%", days_back(8)))
        self.assertEqual((fields[f"test_{blank}"], fields[f"value_{blank}"]), ("", ""))
        response = b.submit(f"/reports/{report_id}", having="rows", data={
            f"value_{hba1c}": "6.3",                                                   # corrected
            f"remove_{creat}": "1",                                                    # removed
            f"test_{blank}": "ogtt2h", f"value_{blank}": "8.5", f"unit_{blank}": "mmol/L", f"date_{blank}": days_back(8),  # added
        })
        self.assertRedirects(response, "/screening")

        stored_values = rows(self.app, "SELECT * FROM lab_values WHERE patient_id = ? ORDER BY id", uid)
        self.assertEqual({r["test_code"]: r["value"] for r in stored_values},
                         {"hba1c": 6.3, "fpg": 112.0, "ppg": 168.0, "chol": 214.0, "hdl": 42.0, "ldl": 138.0, "tg": 171.0,
                          "sbp": 132.0, "dbp": 84.0, "ogtt2h": 153.1})
        self.assertTrue(all(r["verified"] == 1 and r["source"] == "report" and r["report_id"] == report_id for r in stored_values))
        added = next(r for r in stored_values if r["test_code"] == "ogtt2h")
        self.assertEqual((added["unit"], added["original_value"], added["original_unit"]), ("mg/dL", 8.5, "mmol/L"))
        report = one(self.app, "SELECT * FROM reports WHERE id = ?", report_id)
        self.assertEqual(report["status"], "verified")
        self.assertIsNotNone(report["verified_at"])

        page = b.page("/screening")
        self.assertIn("10 values confirmed. Your screening has been updated.", page)
        self.assertIn("prediabetes", page.lower())
        self.assertIn("6.3", page)
        screening = one(self.app, "SELECT * FROM screenings WHERE patient_id = ? AND kind = 'clinical'", uid)
        self.assertEqual(screening["risk_level"], "prediabetes")
        self.assertStatus(b.get(f"/screening/{screening['id']}"), 200)
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM recommendations WHERE patient_id = ? AND status = 'active' "
                                       "AND rule_code = 'G_PREDIABETES'", uid), 1)
        self.assertIn("Act early on a prediabetes-range result", b.page("/plan"))
        reports_page = b.page("/reports")
        self.assertIn("my bloods.pdf", reports_page)
        self.assertIn("Confirmed", b.page(f"/reports/{report_id}"))
        self.assertNotIn("waiting for you to confirm", b.page("/dashboard"))

        # Confirming the same page again is harmless.
        self.assertRedirects(b.submit(f"/reports/{report_id}", having="rows"), "/screening")
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM lab_values WHERE patient_id = ?", uid), 10)
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM screenings WHERE patient_id = ? AND kind = 'clinical'", uid), 1)

    def test_review_form_validation(self):
        b, uid, _ = self.new_patient()
        report_id = report_id_from(b.upload(sample_pdf(8)))
        fields = self.review_form(b, report_id)
        hba1c, fpg = self.row_of(fields, "hba1c"), self.row_of(fields, "fpg")
        before = [tuple(r) for r in rows(self.app, "SELECT * FROM lab_values WHERE patient_id = ? ORDER BY id", uid)]
        everything_removed = {f"remove_{i}": "1" for i in range(10)}
        cases = [
            ({f"test_{hba1c}": "zzz"}, "Choose the test."),
            ({"test_10": "", "value_10": "5.5"}, "Choose the test."),
            ({f"value_{hba1c}": "six"}, "Enter the result as a number."),
            ({f"value_{hba1c}": ""}, "Enter the result as a number."),
            ({f"unit_{hba1c}": "mg/dL"}, "HbA1c is given in % or mmol/mol."),
            ({f"unit_{fpg}": "%"}, "Fasting glucose is given in mg/dL or mmol/L."),
            ({f"value_{fpg}": "5000"}, "is outside the possible range for Fasting glucose"),
            ({f"value_{hba1c}": "61"}, "is outside the possible range for HbA1c"),
            ({f"value_{fpg}": "-5"}, "is outside the possible range"),
            ({f"date_{fpg}": TOMORROW}, "Enter the date the sample was taken (not in the future)."),
            ({f"date_{fpg}": "1890-01-01"}, "Enter the date the sample was taken (not in the future)."),
            ({f"date_{fpg}": "yesterday"}, "Enter the date the sample was taken (not in the future)."),
            ({"test_10": "hba1c", "value_10": "6.0", "unit_10": "%"}, "This test is listed twice for the same date."),
            (everything_removed, "Add at least one value, or delete the report"),
            ({"rows": "0"}, "Add at least one value, or delete the report"),
            ({"rows": "many"}, "Add at least one value, or delete the report"),
        ]
        for change, message in cases:
            response = b.post(f"/reports/{report_id}", {**fields, **change})
            self.assertNoCrash(response, str(change))
            self.assertStatus(response, 200, str(change))
            page = text(response)
            self.assertIn(message, page, str(change))
            if "Add at least" not in message:
                self.assertIn("Some rows need attention. Nothing has been saved yet.", page)
        self.assertEqual([tuple(r) for r in rows(self.app, "SELECT * FROM lab_values WHERE patient_id = ? ORDER BY id", uid)], before)
        self.assertEqual(val(self.app, "SELECT status FROM reports WHERE id = ?", report_id), "needs_review")
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM screenings WHERE patient_id = ?", uid), 0)
        # what the patient typed is still there after an error
        page = text(b.post(f"/reports/{report_id}", {**fields, f"value_{hba1c}": "six", "test_10": "rbg", "value_10": "141"}))
        self.assertIn('value="six"', page)
        self.assertIn('value="141"', page)

    def test_same_test_on_two_dates_and_other_units_are_fine(self):
        b, uid, _ = self.new_patient()
        report_id = report_id_from(b.upload(sample_pdf(8)))
        fields = self.review_form(b, report_id)
        response = b.post(f"/reports/{report_id}", {
            **fields, "test_10": "hba1c", "value_10": "42", "unit_10": "mmol/mol", "date_10": days_back(100),
            "test_11": "fpg", "value_11": "6,2", "unit_11": "mmol/L", "date_11": days_back(100),
            "test_12": "creat", "value_12": "88.4", "unit_12": "µmol/L", "date_12": days_back(100)})
        self.assertRedirects(response, "/screening")
        older = {r["test_code"]: (r["value"], r["unit"]) for r in
                 rows(self.app, "SELECT * FROM lab_values WHERE patient_id = ? AND measured_on = ?", uid, days_back(100))}
        self.assertEqual(older, {"hba1c": (6.0, "%"), "fpg": (111.7, "mg/dL"), "creat": (1.0, "mg/dL")})
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM lab_values WHERE patient_id = ? AND verified = 1", uid), 13)
        # the report is dated by its newest sample
        self.assertEqual(val(self.app, "SELECT report_date FROM reports WHERE id = ?", report_id), days_back(8))
        # a unit left empty means the test's usual unit
        fields = self.review_form(b, report_id)
        self.assertStatus(b.post(f"/reports/{report_id}", {**fields, "test_13": "rbg", "value_13": "140", "unit_13": "", "date_13": TODAY}), 302)
        self.assertEqual(val(self.app, "SELECT unit FROM lab_values WHERE patient_id = ? AND test_code = 'rbg'", uid), "mg/dL")

    def test_upload_validation(self):
        b, uid, _ = self.new_patient()
        pdf = sample_pdf(8)
        png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
        refused = [
            (pdf, "report.txt", "Only PDF, JPG and PNG files can be uploaded."),
            (pdf, "report.pdf.exe", "Only PDF, JPG and PNG files can be uploaded."),
            (pdf, "report.html", "Only PDF, JPG and PNG files can be uploaded."),
            (pdf, "report.svg", "Only PDF, JPG and PNG files can be uploaded."),
            # No extension at all: judged by content (a real PDF named "report" is accepted, see test_followups).
            (b"plain text with no extension", "report", "Only PDF, JPG and PNG files can be uploaded."),
            (b"<html><script>alert(1)</script></html>", "page.pdf", "content does not match its type"),
            (png, "scan.pdf", "content does not match its type"),
            (pdf, "scan.png", "content does not match its type"),
            (pdf, "scan.jpg", "content does not match its type"),
            (b"MZ\x90\x00 this is a program", "photo.jpeg", "content does not match its type"),
            (b" %PDF-1.4", "leading-space.pdf", "content does not match its type"),
            (b"", "empty.pdf", "That file is empty."),
        ]
        for content, name, message in refused:
            response = b.upload(content, name, follow=True)
            self.assertStatus(response, 200, name)
            self.assertIn(message, text(response), name)
        response = b.post("/reports/upload", {}, follow=True)
        self.assertIn("Choose a PDF, JPG or PNG file first.", text(response))
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM reports WHERE patient_id = ?", uid), 0)
        self.assertEqual(upload_files(self.app, uid), [], "a refused upload was left on disk")

    def test_too_large_upload_is_413(self):
        b, uid, _ = self.new_patient()
        for size in (config.MAX_UPLOAD_BYTES + 1, config.MAX_UPLOAD_BYTES + 3 * 1024 * 1024):
            response = b.upload_large(b"%PDF-1.4\n" + b"0" * (size - 9), "huge.pdf")
            self.assertStatus(response, 413, f"{size} bytes")
            self.assertIn("That file is too large", text(response))
            self.assertIn("10 MB", text(response))
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM reports WHERE patient_id = ?", uid), 0)
        self.assertEqual(upload_files(self.app, uid), [])
        self.assertTrue(b.signed_in())
        self.assertStatus(b.get("/reports"), 200)
        # the same route through upload_large() accepts a file of ordinary size, so the 413 above is about size
        response = b.upload_large(sample_pdf(8), "normal.pdf")
        self.assertStatus(response, 302)
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM lab_values WHERE patient_id = ?", uid), 10)

    def test_same_file_twice_is_stored_once(self):
        b, uid, _ = self.new_patient()
        pdf = sample_pdf(8)
        first = report_id_from(b.upload(pdf, "one.pdf"))
        response = b.upload(pdf, "another name.pdf")
        self.assertStatus(response, 302)
        self.assertEqual(report_id_from(response), first)
        self.assertIn("You have already uploaded this file.", b.page(f"/reports/{first}"))
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM reports WHERE patient_id = ?", uid), 1)
        self.assertEqual(len(upload_files(self.app, uid)), 1)
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM lab_values WHERE patient_id = ?", uid), 10)
        # ...but another patient uploading the same file gets a copy of their own
        other, other_id, _ = self.new_patient()
        second = report_id_from(other.upload(pdf, "one.pdf"))
        self.assertNotEqual(second, first)
        self.assertEqual(len(upload_files(self.app, other_id)), 1)
        self.assertEqual(val(self.app, "SELECT patient_id FROM reports WHERE id = ?", second), other_id)

    def test_unreadable_pdf_can_be_typed_in(self):
        b, uid, _ = self.new_patient()
        response = b.upload(b"%PDF-1.4\nthis is not really a pdf\n%%EOF", "broken.pdf")
        self.assertStatus(response, 302)
        report_id = report_id_from(response)
        page = b.page(f"/reports/{report_id}")
        self.assertIn("No lab values could be read automatically.", page)
        fields = self.review_form(b, report_id)
        self.assertEqual(fields["rows"], "3")
        response = b.submit(f"/reports/{report_id}", having="rows",
                            data={"test_0": "hba1c", "value_0": "5.4", "unit_0": "%", "date_0": days_back(3)})
        self.assertRedirects(response, "/screening")
        row = one(self.app, "SELECT * FROM lab_values WHERE patient_id = ?", uid)
        self.assertEqual((row["test_code"], row["value"], row["verified"], row["measured_on"]), ("hba1c", 5.4, 1, days_back(3)))
        self.assertIn("normal", b.page("/screening").lower())

    def test_image_upload_without_ocr(self):
        b, uid, _ = self.new_patient()
        response = b.upload(b"\xff\xd8\xff\xe0" + b"\x00" * 200, "photo.JPEG")
        self.assertStatus(response, 302)
        report = one(self.app, "SELECT * FROM reports WHERE patient_id = ?", uid)
        self.assertEqual(report["mime"], "image/jpeg")
        self.assertTrue(report["stored_name"].endswith(".jpg"))
        page = b.page(f"/reports/{report['id']}")
        self.assertIn("Text recognition is not available on this computer.", page)
        self.assertIn(f"/reports/{report['id']}/file", page)

    def test_delete_report_removes_file_and_values(self):
        b, uid, _ = self.new_patient()
        report_id = report_id_from(b.upload(sample_pdf(8)))
        self.assertStatus(b.submit(f"/reports/{report_id}", having="rows"), 302)
        keep = report_id_from(b.upload(sample_pdf(40)))
        self.assertEqual(len(upload_files(self.app, uid)), 2)
        stored = val(self.app, "SELECT stored_name FROM reports WHERE id = ?", report_id)
        self.assertEqual(val(self.app, "SELECT risk_level FROM screenings WHERE patient_id = ? ORDER BY id DESC", uid), "prediabetes")

        response = b.submit("/reports", f"/reports/{report_id}/delete", follow=True)
        self.assertIn("The report and the values taken from it have been deleted.", text(response))
        self.assertIsNone(one(self.app, "SELECT 1 FROM reports WHERE id = ?", report_id))
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM lab_values WHERE report_id = ?", report_id), 0)
        self.assertNotIn(stored, upload_files(self.app, uid), "the file is still on disk")
        self.assertEqual(len(upload_files(self.app, uid)), 1, "the other report's file must stay")
        self.assertIsNotNone(one(self.app, "SELECT 1 FROM reports WHERE id = ?", keep))
        # the screening follows the data
        self.assertEqual(val(self.app, "SELECT risk_level FROM screenings WHERE patient_id = ? ORDER BY id DESC", uid), "insufficient")
        self.assertStatus(b.get(f"/reports/{report_id}"), 404)
        self.assertStatus(b.post(f"/reports/{report_id}/delete"), 404)
        # the same file can be uploaded again afterwards
        self.assertStatus(b.upload(sample_pdf(8)), 302)
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM reports WHERE patient_id = ?", uid), 2)


class ManualLabTests(AppCase):
    def test_add_in_other_units_is_converted(self):
        b, uid, _ = self.new_patient()
        response = b.submit("/reports", "/labs/add", follow=True,
                            data={"test": "fpg", "value": "7.0", "unit": "mmol/L", "date": days_back(2)})
        self.assertIn("Fasting glucose saved.", text(response))
        row = one(self.app, "SELECT * FROM lab_values WHERE patient_id = ?", uid)
        self.assertEqual((row["test_code"], row["value"], row["unit"], row["original_value"], row["original_unit"],
                          row["measured_on"], row["source"], row["verified"], row["report_id"]),
                         ("fpg", 126.1, "mg/dL", 7.0, "mmol/L", days_back(2), "manual", 1, None))
        self.assertIn("126.1", text(response))
        for data, expected in (({"test": "hba1c", "value": "48", "unit": "mmol/mol"}, 6.5),
                               ({"test": "chol", "value": "5.2", "unit": "mmol/L"}, 201.1),
                               ({"test": "tg", "value": "1,7", "unit": "mmol/L"}, 150.6),
                               ({"test": "creat", "value": "80", "unit": "µmol/L"}, 0.9),
                               ({"test": "sbp", "value": "128", "unit": ""}, 128.0),
                               ({"test": "ogtt2h", "value": "11.1", "unit": "mmol/L"}, 200.0)):
            self.assertStatus(b.post("/labs/add", {**data, "date": days_back(1)}), 302)
            self.assertEqual(val(self.app, "SELECT value FROM lab_values WHERE patient_id = ? AND test_code = ? ORDER BY id DESC",
                                 uid, data["test"]), expected, str(data))
        # a diabetes-range result is reflected straight away
        self.assertEqual(val(self.app, "SELECT risk_level FROM screenings WHERE patient_id = ? ORDER BY id DESC", uid), "diabetes_range")
        self.assertIn("See a doctor about your glucose results", b.page("/plan"))

    def test_add_validation(self):
        b, uid, _ = self.new_patient()
        cases = [
            ({"test": "", "value": "100", "unit": "mg/dL", "date": TODAY}, "Choose the test."),
            ({"test": "nope", "value": "100", "unit": "mg/dL", "date": TODAY}, "Choose the test."),
            ({"test": "fpg", "value": "", "unit": "mg/dL", "date": TODAY}, "Enter the result as a number."),
            ({"test": "fpg", "value": "abc", "unit": "mg/dL", "date": TODAY}, "Enter the result as a number."),
            ({"test": "fpg", "value": "1_26", "unit": "mg/dL", "date": TODAY}, "Enter the result as a number."),
            ({"test": "fpg", "value": "12 6", "unit": "mg/dL", "date": TODAY}, "Enter the result as a number."),
            ({"test": "fpg", "value": "0x7e", "unit": "mg/dL", "date": TODAY}, "Enter the result as a number."),
            ({"test": "fpg", "value": "100", "unit": "%", "date": TODAY}, "Fasting glucose is given in mg/dL or mmol/L."),
            ({"test": "fpg", "value": "7", "unit": "mg/dL", "date": TODAY}, "is outside the possible range"),
            ({"test": "fpg", "value": "100", "unit": "mg/dL", "date": TOMORROW}, "Enter the date the sample was taken"),
            ({"test": "fpg", "value": "100", "unit": "mg/dL", "date": ""}, "Enter the date the sample was taken"),
            ({}, "Choose the test."),
        ]
        for data, message in cases:
            response = b.post("/labs/add", data, follow=True)
            self.assertStatus(response, 200, str(data))
            self.assertIn(message, text(response), str(data))
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM lab_values WHERE patient_id = ?", uid), 0)

    def test_delete_value(self):
        b, uid, _ = self.new_patient()
        self.assertStatus(b.post("/labs/add", {"test": "hba1c", "value": "7.1", "unit": "%", "date": days_back(1)}), 302)
        self.assertStatus(b.post("/labs/add", {"test": "sbp", "value": "120", "unit": "mmHg", "date": days_back(1)}), 302)
        value_id = val(self.app, "SELECT id FROM lab_values WHERE patient_id = ? AND test_code = 'hba1c'", uid)
        self.assertEqual(val(self.app, "SELECT risk_level FROM screenings WHERE patient_id = ? ORDER BY id DESC", uid), "diabetes_range")
        response = b.submit("/reports", f"/labs/{value_id}/delete", follow=True)
        self.assertIn("The value has been deleted.", text(response))
        self.assertEqual([r["test_code"] for r in rows(self.app, "SELECT test_code FROM lab_values WHERE patient_id = ?", uid)], ["sbp"])
        self.assertEqual(val(self.app, "SELECT risk_level FROM screenings WHERE patient_id = ? ORDER BY id DESC", uid), "insufficient")
        # deleting it again, or something that never existed, is a quiet no-op
        for missing in (value_id, 999_999):
            response = b.post(f"/labs/{missing}/delete", follow=True)
            self.assertStatus(response, 200)
            self.assertNotIn("The value has been deleted.", text(response))


class ScreeningModelTests(AppCase):
    def test_form_is_prefilled_from_profile_and_labs(self):
        b, uid, _ = self.new_patient()
        b.post("/profile", {"full_name": "Model Person", "date_of_birth": "1980-01-01", "sex": "female", "height_cm": "160",
                            "weight_kg": "80", "pregnancies": "3"})
        b.post("/labs/add", {"test": "ogtt2h", "value": "155", "unit": "mg/dL", "date": TODAY})
        b.post("/labs/add", {"test": "dbp", "value": "88", "unit": "mmHg", "date": TODAY})
        fields = next(f["fields"] for f in forms(b.page("/screening/model")) if "bmi" in f["names"])
        age = date.today().year - 1980 - ((date.today().month, date.today().day) < (1, 1))
        self.assertEqual((fields["age"], fields["bmi"], fields["pregnancies"], fields["glucose"], fields["blood_pressure"]),
                         (str(age), "31.2", "3", "155", "88"))

    def test_valid_input_stores_a_screening(self):
        b, uid, _ = self.new_patient()
        response = b.submit("/screening/model", having="bmi", data={
            "pregnancies": "2", "glucose": "165", "blood_pressure": "86", "skin_thickness": "30", "insulin": "130",
            "bmi": "33.5", "pedigree": "0.6", "age": "48"})
        self.assertStatus(response, 302)
        row = one(self.app, "SELECT * FROM screenings WHERE patient_id = ?", uid)
        self.assertTrue(response.headers["Location"].endswith(f"/screening/{row['id']}"))
        self.assertEqual(row["kind"], "ml")
        self.assertIn(row["risk_level"], ("lower", "elevated", "high"))
        self.assertTrue(0.0 <= row["probability"] <= 1.0)
        self.assertEqual(json.loads(row["inputs_json"]), {"pregnancies": 2, "glucose": 165.0, "blood_pressure": 86.0,
                                                          "skin_thickness": 30.0, "insulin": 130.0, "bmi": 33.5,
                                                          "pedigree": 0.6, "age": 48})
        result = json.loads(row["result_json"])
        self.assertEqual(result["risk_level"], row["risk_level"])
        self.assertEqual(len(result["factors"]), 8)
        self.assertTrue(row["model_version"])
        percent = f"{round(100 * row['probability'])}"
        for path in (f"/screening/{row['id']}", "/screening", "/dashboard"):
            page = b.page(path)
            self.assertIn(percent, page, path)
            self.assertIn(result["risk_label"], page, path)
        self.assertIsNotNone(one(self.app, "SELECT 1 FROM audit_log WHERE action = 'screening.ml' AND actor_id = ?", uid))

    def test_higher_risk_inputs_score_higher(self):
        b, uid, _ = self.new_patient()
        self.assertStatus(b.post("/screening/model", {"glucose": "85", "bmi": "21", "age": "25", "blood_pressure": "70"}), 302)
        self.assertStatus(b.post("/screening/model", {"glucose": "190", "bmi": "38", "age": "55", "blood_pressure": "90", "pregnancies": "5"}), 302)
        low, high = [r["probability"] for r in rows(self.app, "SELECT probability FROM screenings WHERE patient_id = ? ORDER BY id", uid)]
        self.assertLess(low, 0.3)
        self.assertGreater(high, 0.6)
        self.assertIn("Model", b.page("/screening"))

    def test_cautions(self):
        b, uid, _ = self.new_patient()
        b.post("/profile", {"full_name": "A Man", "sex": "male"})
        response = b.post("/screening/model", {"bmi": "27", "age": "19"}, follow=True)
        page = text(response)
        self.assertStatus(response, 200)
        for caution in ("The model was trained only on women", "The model was trained on people aged 21 or older.",
                        "No glucose value was given."):
            self.assertIn(caution, page)

    def test_invalid_input_is_explained_and_nothing_is_stored(self):
        b, uid, _ = self.new_patient()
        good = {"glucose": "120", "bmi": "28", "age": "40"}
        cases = [
            ({"bmi": ""}, "BMI is required."),
            ({"age": ""}, "Age is required."),
            ({"bmi": "5"}, "BMI must be between 10 and 80."),
            ({"age": "17"}, "Age must be between 18 and 110."),
            ({"age": "40.5"}, "Age must be a whole number."),
            ({"glucose": "5"}, "Glucose must be between 40 and 600."),
            ({"glucose": "sweet"}, "Glucose must be a number."),
            ({"blood_pressure": "300"}, "Diastolic blood pressure must be between 30 and 160."),
            ({"skin_thickness": "1"}, "Skinfold thickness must be between 3 and 110."),
            ({"insulin": "2000"}, "Insulin must be between 5 and 900."),
            ({"pedigree": "9"}, "Diabetes pedigree function must be between 0.1 and 2.5."),
            ({"pregnancies": "30"}, "Number of pregnancies must be between 0 and 20."),
        ]
        for change, message in cases:
            response = b.post("/screening/model", {**good, **change})
            self.assertStatus(response, 200, str(change))
            page = text(response)
            self.assertIn(message, page, str(change))
        self.assertIn('value="120"', text(b.post("/screening/model", {**good, "age": ""})), "typed values must be kept")
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM screenings WHERE patient_id = ?", uid), 0)
        self.assertStatus(b.post("/screening/model", {}), 200)

    def test_detail_of_a_lab_based_screening_and_unknown_id(self):
        b, uid, _ = self.new_patient()
        b.post("/labs/add", {"test": "hba1c", "value": "6.0", "unit": "%", "date": TODAY})
        sid = val(self.app, "SELECT id FROM screenings WHERE patient_id = ? AND kind = 'clinical'", uid)
        page = b.page(f"/screening/{sid}")
        self.assertIn("prediabetes", page.lower())
        self.assertStatus(b.get("/screening/999999"), 404)


class LifestyleTests(AppCase):
    ADD = {
        "food": {"meal": "breakfast", "description": "Idli with sambar", "carbs_g": "42", "calories": "310", "sugary": "1"},
        "activity": {"activity": "Brisk walking", "minutes": "35", "intensity": "moderate"},
        "sleep": {"hours": "6.5", "quality": "4"},
        "weight": {"weight_kg": "71.2"},
    }
    TABLE = {"food": "food_logs", "activity": "activity_logs", "sleep": "sleep_logs", "weight": "weight_logs"}

    def test_add_and_delete_each_kind_through_the_forms(self):
        b, uid, _ = self.new_patient()
        shown = {"food": "Idli with sambar", "activity": "Brisk walking", "sleep": "6.5", "weight": "71.2"}
        for kind, data in self.ADD.items():
            response = b.submit(f"/lifestyle?tab={kind}", f"/lifestyle/{kind}/add", data={"logged_on": days_back(1), **data}, follow=True)
            self.assertStatus(response, 200, kind)
            page = text(response)
            self.assertIn("Saved.", page, kind)
            self.assertIn(shown[kind], page, kind)
            row = one(self.app, f"SELECT * FROM {self.TABLE[kind]} WHERE patient_id = ?", uid)
            self.assertIsNotNone(row, kind)
            self.assertEqual(row["logged_on"], days_back(1))
        food = one(self.app, "SELECT * FROM food_logs WHERE patient_id = ?", uid)
        self.assertEqual((food["meal"], food["description"], food["carbs_g"], food["calories"], food["sugary"]),
                         ("breakfast", "Idli with sambar", 42.0, 310.0, 1))
        activity = one(self.app, "SELECT * FROM activity_logs WHERE patient_id = ?", uid)
        self.assertEqual((activity["activity"], activity["minutes"], activity["intensity"]), ("Brisk walking", 35, "moderate"))
        sleep = one(self.app, "SELECT * FROM sleep_logs WHERE patient_id = ?", uid)
        self.assertEqual((sleep["hours"], sleep["quality"]), (6.5, 4))
        self.assertEqual(val(self.app, "SELECT weight_kg FROM weight_logs WHERE patient_id = ?", uid), 71.2)
        self.assertEqual(val(self.app, "SELECT weight_kg FROM patient_profiles WHERE user_id = ?", uid), 71.2)
        for path in ("/dashboard", "/progress", "/progress?period=month"):
            self.assertStatus(b.get(path), 200, path)

        for kind, table in self.TABLE.items():
            entry = val(self.app, f"SELECT id FROM {table} WHERE patient_id = ?", uid)
            response = b.submit(f"/lifestyle?tab={kind}", f"/lifestyle/{kind}/{entry}/delete", follow=True)
            self.assertIn("The entry has been deleted.", text(response), kind)
            self.assertIsNone(one(self.app, f"SELECT 1 FROM {table} WHERE patient_id = ?", uid), kind)
            response = b.post(f"/lifestyle/{kind}/{entry}/delete", follow=True)
            self.assertNotIn("The entry has been deleted.", text(response), "deleting twice")

    def test_optional_numbers_may_be_left_out(self):
        b, uid, _ = self.new_patient()
        self.assertStatus(b.post("/lifestyle/food/add", {"logged_on": TODAY, "meal": "snack", "description": "Apple"}), 302)
        self.assertStatus(b.post("/lifestyle/sleep/add", {"logged_on": TODAY, "hours": "8"}), 302)
        food = one(self.app, "SELECT * FROM food_logs WHERE patient_id = ?", uid)
        self.assertEqual((food["carbs_g"], food["calories"], food["sugary"]), (None, None, 0))
        self.assertIsNone(val(self.app, "SELECT quality FROM sleep_logs WHERE patient_id = ?", uid))
        self.assertStatus(b.get("/lifestyle?tab=sleep"), 200)
        self.assertStatus(b.get("/progress"), 200)

    def test_validation(self):
        b, uid, _ = self.new_patient()
        ok = {kind: {"logged_on": TODAY, **data} for kind, data in self.ADD.items()}
        cases = [
            ("food", {"logged_on": ""}, "Date is required."),
            ("food", {"logged_on": TOMORROW}, "Date cannot be in the future."),
            ("food", {"logged_on": days_back(400)}, "Date is too far in the past."),
            ("food", {"logged_on": "31-12-2025"}, "Date must be a valid date."),
            ("food", {"meal": "brunch"}, "Meal has an unknown value."),
            ("food", {"meal": ""}, "Choose a value for meal."),
            ("food", {"description": "  "}, "What you ate is required."),
            ("food", {"carbs_g": "-1"}, "Carbohydrate must be between 0 and 600."),
            ("food", {"carbs_g": "lots"}, "Carbohydrate must be a number."),
            ("food", {"calories": "7000"}, "Calories must be between 0 and 6000."),
            ("activity", {"activity": "Skydiving"}, "Activity has an unknown value."),
            ("activity", {"minutes": "0"}, "Minutes must be between 1 and 720."),
            ("activity", {"minutes": "721"}, "Minutes must be between 1 and 720."),
            ("activity", {"minutes": "12.5"}, "Minutes must be a whole number."),
            ("activity", {"minutes": ""}, "Minutes is required."),
            ("activity", {"intensity": "extreme"}, "Intensity has an unknown value."),
            ("sleep", {"hours": "0"}, "Hours slept must be between 0.5 and 24."),
            ("sleep", {"hours": "25"}, "Hours slept must be between 0.5 and 24."),
            ("sleep", {"hours": ""}, "Hours slept is required."),
            ("sleep", {"quality": "6"}, "Sleep quality must be between 1 and 5."),
            ("sleep", {"quality": "2.5"}, "Sleep quality must be a whole number."),
            ("weight", {"weight_kg": "10"}, "Weight must be between 20 and 400."),
            ("weight", {"weight_kg": "500"}, "Weight must be between 20 and 400."),
            ("weight", {"weight_kg": ""}, "Weight is required."),
            ("weight", {"logged_on": TOMORROW}, "Date cannot be in the future."),
        ]
        for kind, change, message in cases:
            response = b.post(f"/lifestyle/{kind}/add", {**ok[kind], **change}, follow=True)
            self.assertStatus(response, 200, f"{kind} {change}")
            self.assertIn(message, text(response), f"{kind} {change}")
        for table in self.TABLE.values():
            self.assertEqual(val(self.app, f"SELECT COUNT(*) FROM {table} WHERE patient_id = ?", uid), 0, table)
        self.assertIsNone(val(self.app, "SELECT weight_kg FROM patient_profiles WHERE user_id = ?", uid))

    def test_sleep_and_weight_keep_one_entry_per_day(self):
        b, uid, _ = self.new_patient()
        for hours, quality in (("5", "2"), ("7.5", "4")):
            self.assertStatus(b.post("/lifestyle/sleep/add", {"logged_on": TODAY, "hours": hours, "quality": quality}), 302)
        self.assertEqual([tuple(r) for r in rows(self.app, "SELECT logged_on, hours, quality FROM sleep_logs WHERE patient_id = ?", uid)],
                         [(TODAY, 7.5, 4)])
        for weight in ("82", "81.4"):
            self.assertStatus(b.post("/lifestyle/weight/add", {"logged_on": TODAY, "weight_kg": weight}), 302)
        self.assertEqual([tuple(r) for r in rows(self.app, "SELECT logged_on, weight_kg FROM weight_logs WHERE patient_id = ?", uid)],
                         [(TODAY, 81.4)])
        # an older weigh-in typed in afterwards does not become the current weight
        self.assertStatus(b.post("/lifestyle/weight/add", {"logged_on": days_back(10), "weight_kg": "90"}), 302)
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM weight_logs WHERE patient_id = ?", uid), 2)
        self.assertEqual(val(self.app, "SELECT weight_kg FROM patient_profiles WHERE user_id = ?", uid), 81.4)
        # food and activity can have several entries a day
        for _ in range(2):
            b.post("/lifestyle/food/add", {"logged_on": TODAY, "meal": "lunch", "description": "Dal"})
            b.post("/lifestyle/activity/add", {"logged_on": TODAY, "activity": "Yoga", "minutes": "20", "intensity": "light"})
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM food_logs WHERE patient_id = ?", uid), 2)
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM activity_logs WHERE patient_id = ?", uid), 2)
        page = b.page("/progress")
        self.assertIn("40", page)

    def test_unknown_kind_and_tab(self):
        b, uid, _ = self.new_patient()
        self.assertStatus(b.post("/lifestyle/mood/add", {"logged_on": TODAY}), 404)
        self.assertStatus(b.post("/lifestyle/users/1/delete"), 404)
        self.assertStatus(b.post("/lifestyle/food_logs/1/delete"), 404)
        for tab in ("zzz", "", "users", "food;drop"):
            self.assertStatus(b.get(f"/lifestyle?tab={tab}"), 200, tab)


class PlanAndProgressTests(AppCase):
    def test_new_patient_gets_a_plan_and_can_tick_tasks(self):
        b, uid, _ = self.new_patient()
        page = b.page("/dashboard")
        for todo in ("Complete your profile", "Add a lab result", "Run the screening model"):
            self.assertIn(todo, page)
        page = b.page("/plan")
        self.assertIn("Get a baseline blood test", page)
        self.assertIn("Not yet reviewed by a doctor", page)
        task = one(self.app, "SELECT * FROM daily_tasks WHERE patient_id = ? AND task_date = ?", uid, TODAY)
        self.assertIsNotNone(task, "a new patient should have at least the 'arrange a test' task today")
        self.assertIn(task["title"], page)

        response = b.submit("/plan", f"/plan/tasks/{task['id']}/toggle")
        self.assertStatus(response, 302)
        self.assertTrue(response.headers["Location"].endswith("/plan#today"), response.headers["Location"])
        ticked = one(self.app, "SELECT * FROM daily_tasks WHERE id = ?", task["id"])
        self.assertEqual(ticked["done"], 1)
        self.assertIsNotNone(ticked["done_at"])
        self.assertIn('aria-pressed="true"', b.page("/plan"))
        # a finished task survives the plan being rebuilt
        self.assertStatus(b.get("/plan"), 200)
        self.assertEqual(val(self.app, "SELECT done FROM daily_tasks WHERE id = ?", task["id"]), 1)

        response = b.submit("/dashboard", f"/plan/tasks/{task['id']}/toggle")
        self.assertRedirects(response, "/dashboard")
        unticked = one(self.app, "SELECT * FROM daily_tasks WHERE id = ?", task["id"])
        self.assertEqual((unticked["done"], unticked["done_at"]), (0, None))
        self.assertStatus(b.post("/plan/tasks/999999/toggle"), 404)
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM daily_tasks WHERE patient_id = ? AND task_date = ?", uid, TODAY),
                         val(self.app, "SELECT COUNT(DISTINCT task_code) FROM daily_tasks WHERE patient_id = ? AND task_date = ?", uid, TODAY))

    def test_plan_follows_the_data(self):
        b, uid, _ = self.new_patient()
        self.assertStatus(b.get("/plan"), 200)
        active = lambda: {r["rule_code"] for r in rows(self.app, "SELECT rule_code FROM recommendations WHERE patient_id = ? AND status = 'active'", uid)}
        self.assertIn("G_NO_LABS", active())
        b.post("/profile", {"full_name": "Plan Person", "sex": "female", "height_cm": "160", "weight_kg": "85"})
        b.post("/labs/add", {"test": "hba1c", "value": "5.2", "unit": "%", "date": TODAY})
        self.assertStatus(b.get("/plan"), 200)
        codes = active()
        self.assertIn("G_NORMAL", codes)
        self.assertIn("W_LOSS", codes)
        self.assertNotIn("G_NO_LABS", codes)
        self.assertEqual(val(self.app, "SELECT status FROM recommendations WHERE patient_id = ? AND rule_code = 'G_NO_LABS'", uid), "superseded")
        # reloading does not pile up copies
        for _ in range(3):
            b.get("/plan")
            b.get("/dashboard")
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM recommendations WHERE patient_id = ? AND status = 'active'", uid), len(codes))
        self.assertIsNone(one(self.app, "SELECT 1 FROM daily_tasks WHERE patient_id = ? AND task_code = 'lab_test' AND task_date = ?", uid, TODAY),
                          "the task of a recommendation that no longer applies is still listed today")

    def test_progress_week_and_month(self):
        b = self.browser(PATIENT)
        week, month = b.page("/progress"), b.page("/progress?period=month")
        self.assertNotEqual(week, month)
        self.assertEqual(b.page("/progress?period=x"), b.page("/progress?period=week"))
        for page in (week, month):
            self.assertIn("data-chart=", page)
        empty, _, _ = self.new_patient()
        for path in ("/progress", "/progress?period=month", "/dashboard", "/lifestyle", "/plan", "/screening", "/reports", "/glucose",
                     "/care-team", "/connect", "/account", "/model", "/about", "/profile", "/screening/model"):
            self.assertStatus(empty.get(path), 200, f"{path} for a patient with no data at all")


class GlucoseTests(AppCase):
    def test_generate_view_clear(self):
        b, uid, _ = self.new_patient()
        self.assertStatus(b.get("/glucose"), 200)
        means, expected = {}, None
        for pattern in ("normal", "prediabetes", "diabetes"):
            response = b.submit("/glucose", "/glucose/generate", data={"pattern": pattern}, follow=True)
            self.assertStatus(response, 200, pattern)
            self.assertIn("14 days of simulated sensor data have been created.", text(response))
            count, mean, low, high = one(self.app, "SELECT COUNT(*), AVG(mgdl), MIN(mgdl), MAX(mgdl) FROM cgm_readings WHERE patient_id = ?", uid)
            self.assertTrue(14 * 96 <= count <= 14 * 96 + 1, f"{count} readings for 14 days at one every 15 minutes")
            expected = expected or count
            self.assertEqual(count, expected, "regenerating must replace the readings, not add to them")
            self.assertTrue(40 <= low and high <= 450, f"{pattern}: readings from {low} to {high}")
            means[pattern] = mean
            pages = {days: b.page(f"/glucose?days={days}") for days in (1, 3, 7, 14)}
            self.assertEqual(len(set(pages.values())), 4, "each period must show something different")
            for days, page in pages.items():
                self.assertIn("data-chart=", page, f"{pattern} {days} days")
            for odd in ("abc", "0", "2", "-1", "1000", ""):
                self.assertEqual(b.page(f"/glucose?days={odd}"), pages[1], f"days={odd!r} should fall back to one day")
        self.assertLess(means["normal"], means["prediabetes"])
        self.assertLess(means["prediabetes"], means["diabetes"])
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM audit_log WHERE action = 'cgm.generate' AND actor_id = ?", uid), 3)

        for bad in ("", "hypo", "NORMAL", "normal "):
            self.assertStatus(b.post("/glucose/generate", {"pattern": bad}), 400, repr(bad))
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM cgm_readings WHERE patient_id = ?", uid), expected)

        response = b.submit("/glucose", "/glucose/clear", follow=True)
        self.assertIn("The sensor data has been removed.", text(response))
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM cgm_readings WHERE patient_id = ?", uid), 0)
        self.assertNotIn("data-chart=", b.page("/glucose"))
        self.assertStatus(b.post("/glucose/clear"), 302)

    def test_one_patients_readings_do_not_touch_anothers(self):
        asha = user_id(self.app, PATIENT)
        before = val(self.app, "SELECT COUNT(*) FROM cgm_readings WHERE patient_id = ?", asha)
        self.assertGreater(before, 0)
        b, uid, _ = self.new_patient()
        b.post("/glucose/generate", {"pattern": "normal"})
        b.post("/glucose/clear")
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM cgm_readings WHERE patient_id = ?", asha), before)


class CareTeamTests(AppCase):
    def test_add_note_remove(self):
        b, uid, _ = self.new_patient("Care Person")
        doctor_id = user_id(self.app, DOCTOR)
        page = b.page("/care-team")
        self.assertIn("Dr. Meera Nair", page)
        response = b.submit("/care-team", "/care-team/add", data={"doctor_id": str(doctor_id)}, follow=True)
        self.assertIn("Dr. Meera Nair can now see your records.", text(response))
        row = one(self.app, "SELECT * FROM care_assignments WHERE patient_id = ?", uid)
        self.assertEqual((row["doctor_id"], row["assigned_by"]), (doctor_id, uid))
        self.assertIsNotNone(one(self.app, "SELECT 1 FROM audit_log WHERE action = 'care.grant' AND actor_id = ?", uid))
        # the doctor is no longer offered, and adding twice does not duplicate
        add_form = [f for f in forms(b.page("/care-team")) if "/care-team/add" in f["action"]]
        self.assertTrue(not add_form or add_form[0]["fields"].get("doctor_id") != str(doctor_id))
        self.assertStatus(b.post("/care-team/add", {"doctor_id": str(doctor_id)}), 302)
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM care_assignments WHERE patient_id = ?", uid), 1)

        response = b.submit("/care-team", "/care-team/note", data={"body": "My sugar was high after the wedding."}, follow=True)
        self.assertIn("Your message has been added.", text(response))
        self.assertIn("My sugar was high after the wedding.", text(response))
        note = one(self.app, "SELECT * FROM comments WHERE patient_id = ?", uid)
        self.assertEqual((note["author_id"], note["author_name"], note["author_role"]), (uid, "Care Person", "patient"))
        for body in ("", "   ", "\n\t"):
            response = b.post("/care-team/note", {"body": body}, follow=True)
            self.assertIn("Write a message of up to 2000 characters.", text(response))
        self.assertStatus(b.post("/care-team/note", {"body": "x" * 2000}), 302)
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM comments WHERE patient_id = ?", uid), 2)
        # the doctor's reply shows up for the patient, on the care-team page and the dashboard
        doctor = self.browser(DOCTOR)
        self.assertStatus(doctor.post(f"/doctor/patients/{uid}/note", {"body": "Let us repeat the test next month."}), 302)
        self.assertIn("Let us repeat the test next month.", b.page("/care-team"))
        self.assertIn("Let us repeat the test next month.", b.page("/dashboard"))

        response = b.submit("/care-team", f"/care-team/{row['id']}/remove", follow=True)
        self.assertIn("That doctor can no longer see your records.", text(response))
        self.assertIsNone(one(self.app, "SELECT 1 FROM care_assignments WHERE patient_id = ?", uid))
        self.assertIsNotNone(one(self.app, "SELECT 1 FROM audit_log WHERE action = 'care.revoke' AND actor_id = ?", uid))
        self.assertStatus(b.post(f"/care-team/{row['id']}/remove"), 302)
        self.assertStatus(doctor.get(f"/doctor/patients/{uid}"), 404)
        # the conversation stays with the patient
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM comments WHERE patient_id = ?", uid), 3)


class SummaryPdfTests(AppCase):
    def check(self, b: Browser, note: str):
        response = b.get("/summary.pdf")
        self.assertStatus(response, 200, note)
        self.assertEqual(response.mimetype, "application/pdf", note)
        self.assertTrue(response.data.startswith(b"%PDF"), note)
        self.assertTrue(response.data.rstrip().endswith(b"%%EOF"), note)
        self.assertGreater(len(response.data), 1500, note)
        self.assertIn("attachment", response.headers["Content-Disposition"])
        self.assertIn(".pdf", response.headers["Content-Disposition"])
        return response.data

    def test_demo_patient_with_everything(self):
        b = self.browser(PATIENT)
        self.check(b, "demo patient")
        self.assertIsNotNone(one(self.app, "SELECT 1 FROM audit_log WHERE action = 'summary.download' AND actor_id = ?",
                                 user_id(self.app, PATIENT)))

    def test_patient_with_no_data(self):
        b, _, _ = self.new_patient()
        self.check(b, "empty patient")

    def test_names_and_notes_outside_latin_1(self):
        b, uid, _ = self.new_patient("आशा वर्मा 😀 Ñandú – “quoted” ≥ 5")
        b.post("/profile", {"full_name": "आशा वर्मा 😀 Ñandú – “quoted” ≥ 5", "sex": "female", "height_cm": "160", "weight_kg": "85",
                            "foods_to_avoid": "मूंगफली", "preferred_activity": "योग 🧘"})
        b.post("/labs/add", {"test": "hba1c", "value": "6.0", "unit": "%", "date": TODAY})
        b.post("/screening/model", {"bmi": "33", "age": "40"})
        doctor = self.browser(DOCTOR)
        self.assign(user_id(self.app, DOCTOR), uid)
        rec = val(self.app, "SELECT id FROM recommendations WHERE patient_id = ? AND status = 'active'", uid)
        self.assertStatus(doctor.post(f"/doctor/patients/{uid}/recommendations/{rec}",
                                      {"action": "edit", "title": "शीर्षक 😀", "body": "कृपया रोज़ टहलें — 30 मिनट", "note": "ठीक है ✓"}), 302)
        with quiet("fpdf"):
            self.check(b, "unicode patient")
            response = doctor.get(f"/doctor/patients/{uid}/summary.pdf")
        self.assertStatus(response, 200)
        self.assertTrue(response.data.startswith(b"%PDF"))

    def test_without_the_windows_fonts(self):
        """On a machine without Arial the summary falls back to the built-in font and must still be produced."""
        from diacare.services import pdf_summary
        b, uid, _ = self.new_patient("आशा Ünïcode 😀")
        b.post("/care-team/note", {"body": "x"})
        with mock.patch.object(pdf_summary, "_unicode_fonts", return_value=None):
            self.check(b, "no unicode font")
            self.check(self.browser(PATIENT), "demo patient, no unicode font")


class FhirImportTests(AppCase):
    PEOPLE = [{"id": "smart-1288992", "name": "Daniel Adams", "birth_date": "1925-12-23", "gender": "male"},
              {"id": "abc.DEF-2", "name": "Lisa Smith", "birth_date": None, "gender": None}]

    def observations(self):
        return [
            {"test_code": "hba1c", "value": 6.8, "unit": "%", "original_value": 6.8, "original_unit": "%",
             "measured_on": days_back(20), "note": None, "raw": "Hemoglobin A1c/Hemoglobin.total in Blood"},
            {"test_code": "fpg", "value": 131.5, "unit": "mg/dL", "original_value": 7.3, "original_unit": "mmol/L",
             "measured_on": days_back(20), "note": None, "raw": "Fasting glucose"},
            {"test_code": "sbp", "value": 138.0, "unit": "mmHg", "original_value": 138.0, "original_unit": "mmHg",
             "measured_on": days_back(45), "note": None, "raw": "Systolic blood pressure"},
        ]

    def test_search(self):
        b, _, _ = self.new_patient()
        page = b.page("/connect")
        self.assertIn(config.fhir_base_url().split("//")[1].split("/")[0], page)
        with mock.patch.object(fhir, "search_patients", return_value=self.PEOPLE) as search:
            page = b.page("/connect?name=%20smith%20")
            search.assert_called_once_with("smith")
        for shown in ("Daniel Adams", "Lisa Smith", 'value="smart-1288992"', 'value="abc.DEF-2"'):
            self.assertIn(shown, page)
        with mock.patch.object(fhir, "search_patients", return_value=[]) as search:
            self.assertStatus(b.get("/connect?name=zz"), 200)
            search.assert_called_once()
        with mock.patch.object(fhir, "search_patients") as search:
            page = b.page("/connect?name=s")
            search.assert_not_called()
            self.assertIn("Type at least two letters of the name.", page)
            self.assertStatus(b.get("/connect?name=%20%20"), 200)
            search.assert_not_called()
            b.get("/connect?name=" + "x" * 500)
            self.assertEqual(len(search.call_args[0][0]), 60, "the search text sent to the server must be capped")

    def test_search_error_is_a_message(self):
        b, _, _ = self.new_patient()
        with mock.patch.object(fhir, "search_patients", side_effect=fhir.FhirError("The FHIR server could not be reached. Check the internet connection and try again.")):
            response = b.get("/connect?name=smith")
        self.assertStatus(response, 200)
        self.assertIn("The FHIR server could not be reached.", text(response))
        # the real client with the network switched off (see helpers.AppCase) behaves the same way
        response = b.get("/connect?name=smith")
        self.assertStatus(response, 200)
        self.assertIn("The FHIR server could not be reached.", text(response))

    def test_import_review_confirm(self):
        b, uid, _ = self.new_patient()
        with mock.patch.object(fhir, "search_patients", return_value=self.PEOPLE), \
                mock.patch.object(fhir, "fetch_observations", return_value=self.observations()) as fetch:
            response = b.submit("/connect?name=adams", "/connect/fhir/import")
            fetch.assert_called_once_with("smart-1288992")
        self.assertStatus(response, 302)
        report_id = report_id_from(response)
        report = one(self.app, "SELECT * FROM reports WHERE id = ?", report_id)
        self.assertEqual((report["patient_id"], report["kind"], report["original_name"], report["stored_name"], report["status"],
                          report["report_date"], report["extraction_method"]),
                         (uid, "fhir", "FHIR import: Daniel Adams", None, "needs_review", days_back(20), "FHIR R4"))
        values = rows(self.app, "SELECT * FROM lab_values WHERE report_id = ? ORDER BY id", report_id)
        self.assertEqual([(v["test_code"], v["value"], v["source"], v["verified"], v["measured_on"]) for v in values],
                         [("hba1c", 6.8, "fhir", 0, days_back(20)), ("fpg", 131.5, "fhir", 0, days_back(20)),
                          ("sbp", 138.0, "fhir", 0, days_back(45))])
        self.assertIsNotNone(one(self.app, "SELECT 1 FROM audit_log WHERE action = 'fhir.import' AND actor_id = ?", uid))

        page = b.page(f"/reports/{report_id}")
        for shown in ("3 values imported. Review them before they are used.", "FHIR import: Daniel Adams", "Needs your check",
                      "Hemoglobin A1c/Hemoglobin.total in Blood", "Keep only the values that really are yours."):
            self.assertIn(shown, page)
        self.assertNotIn(f"/reports/{report_id}/file", page, "an import has no file to open")
        self.assertStatus(b.get(f"/reports/{report_id}/file"), 404)
        # unverified values are not used anywhere
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM screenings WHERE patient_id = ?", uid), 0)
        self.assertNotIn("diabetes range", b.page("/screening").lower())
        fields = next(f["fields"] for f in forms(page) if "rows" in f["names"])
        self.assertEqual((fields["rows"], fields["test_1"], fields["value_1"], fields["unit_1"]), ("6", "fpg", "7.3", "mmol/L"))

        response = b.submit(f"/reports/{report_id}", having="rows", data={"remove_2": "1"})
        self.assertRedirects(response, "/screening")
        values = rows(self.app, "SELECT * FROM lab_values WHERE patient_id = ? ORDER BY id", uid)
        self.assertEqual([(v["test_code"], v["value"], v["source"], v["verified"]) for v in values],
                         [("hba1c", 6.8, "fhir", 1), ("fpg", 131.5, "fhir", 1)])
        self.assertEqual(val(self.app, "SELECT status FROM reports WHERE id = ?", report_id), "verified")
        self.assertEqual(val(self.app, "SELECT risk_level FROM screenings WHERE patient_id = ?", uid), "diabetes_range")
        self.assertStatus(b.get("/reports"), 200)
        self.assertStatus(b.post(f"/reports/{report_id}/delete"), 302)
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM lab_values WHERE patient_id = ?", uid), 0)

    def test_import_problems_are_messages_and_store_nothing(self):
        b, uid, _ = self.new_patient()
        with mock.patch.object(fhir, "fetch_observations", side_effect=fhir.FhirError("The FHIR server answered with an error (503).")):
            response = b.post("/connect/fhir/import", {"fhir_id": "abc", "label": "Someone"}, follow=True)
        self.assertStatus(response, 200)
        self.assertIn("The FHIR server answered with an error (503).", text(response))
        with mock.patch.object(fhir, "fetch_observations", return_value=[]):
            response = b.post("/connect/fhir/import", {"fhir_id": "abc", "label": "Someone"}, follow=True)
        self.assertIn("That record has no lab values DiaCare understands", text(response))
        # the real client refuses ids that are not FHIR ids before it goes anywhere near the network
        for bad in ("", "../Patient", "a b", "x" * 65, "abc?_format=xml", "http://evil.example/x", "1;DROP"):
            response = b.post("/connect/fhir/import", {"fhir_id": bad}, follow=True)
            self.assertStatus(response, 200, repr(bad))
            self.assertIn("That is not a valid FHIR patient id.", text(response), repr(bad))
        self.assertEqual(fhir._get.call_count, 0, "an invalid id reached the network layer")
        response = b.post("/connect/fhir/import", {"fhir_id": "valid-id"}, follow=True)
        self.assertIn("The FHIR server could not be reached.", text(response))
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM reports WHERE patient_id = ?", uid), 0)
        self.assertEqual(val(self.app, "SELECT COUNT(*) FROM lab_values WHERE patient_id = ?", uid), 0)

    def test_malformed_server_replies_are_not_server_errors(self):
        """The server is somebody else's: whatever it sends, the patient gets a message, not a crash."""
        b, uid, _ = self.new_patient()
        replies = [
            {"resourceType": "Bundle", "entry": [None, "text", 5, {"resource": None}, {"resource": "x"}, {}]},
            {"resourceType": "Bundle", "entry": "not a list"},
            {"resourceType": "Bundle", "entry": {"resource": {}}},
            {"resourceType": "Bundle", "entry": [{"resource": {"resourceType": "Patient", "id": "p1", "name": "plain text"}}]},
            {"resourceType": "Bundle", "entry": [{"resource": {"resourceType": "Patient", "id": "p1", "name": [None]}}]},
            {"resourceType": "Bundle", "entry": [{"resource": {"resourceType": "Patient", "id": "p1", "name": [{"given": "Al", "family": 7}]}}]},
            {"resourceType": "Bundle", "entry": [{"resource": {"resourceType": "Patient", "id": ["p1"], "name": [{"given": [1, None]}]}}]},
            {"resourceType": "Bundle", "entry": [{"resource": {"resourceType": "Observation", "effectiveDateTime": 20240101,
                                                               "code": "x", "valueQuantity": "y", "component": "z"}}]},
            {"resourceType": "Bundle", "entry": [{"resource": {"resourceType": "Observation", "effectiveDateTime": "2024-01-01",
                                                               "code": {"coding": [None, "x", {"code": "4548-4", "display": 5}]},
                                                               "valueQuantity": {"value": "6.1", "unit": 5}, "component": [None, 3]}}]},
            {"resourceType": "Bundle", "entry": [{"resource": {"resourceType": "Observation", "effectivePeriod": "x", "issued": None,
                                                               "code": {"coding": {"code": "4548-4"}}}}]},
            {"resourceType": "Bundle", "entry": [{"resource": {"resourceType": "Observation", "effectiveDateTime": "2024-13-45",
                                                               "code": {"coding": [{"code": "4548-4"}]},
                                                               "valueQuantity": {"value": 1e308, "unit": "%"}}}]},
        ]
        fhir._get.reset_mock()
        for reply in replies:
            with mock.patch.object(fhir, "_get", return_value=reply):
                for response in (b.get("/connect?name=smith"), b.post("/connect/fhir/import", {"fhir_id": "p1", "label": "x"}, follow=True)):
                    self.assertNoCrash(response, json.dumps(reply)[:160])
                    self.assertStatus(response, 200, json.dumps(reply)[:160])
        # A date that is not a date must never be stored as one.
        for row in rows(self.app, "SELECT measured_on FROM lab_values WHERE patient_id = ?", uid):
            self.assertIsNotNone(date.fromisoformat(row["measured_on"]))
        for report in rows(self.app, "SELECT id FROM reports WHERE patient_id = ?", uid):
            self.assertNoCrash(b.get(f"/reports/{report['id']}"))
        self.assertNoCrash(b.get("/reports"))
        self.assertNoCrash(b.get("/dashboard"))
