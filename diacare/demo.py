"""Synthetic demo accounts and data, so every screen has something to show on first run.

All people here are invented. The accounts are flagged ``is_demo`` and can be removed in one
click from the administrator's Overview page (or with ``manage.bat remove-demo`` from the scripts folder).
"""
from __future__ import annotations

import json
import random
import uuid
from datetime import date, datetime, timedelta

from . import config, repo
from .db import ex, get_db, q1
from .security import hash_password
from .services import cgm, extraction, labs, plan
from .services.ml_model import ModelNotAvailable, get_model

SAMPLE_ROWS = [
    ("HbA1c (Glycated Haemoglobin)", "6.1", "%", "4.0 - 5.6"),
    ("Fasting Blood Sugar (FBS)", "112", "mg/dL", "70 - 100"),
    ("Post Prandial Blood Sugar (PPBS)", "168", "mg/dL", "< 140"),
    ("Total Cholesterol", "214", "mg/dL", "< 200"),
    ("HDL Cholesterol", "42", "mg/dL", "> 40"),
    ("LDL Cholesterol", "138", "mg/dL", "< 100"),
    ("Triglycerides", "171", "mg/dL", "< 150"),
    ("Serum Creatinine", "0.9", "mg/dL", "0.6 - 1.2"),
]


def sample_report_pdf(collected: date, patient_name: str = "Demo Patient") -> bytes:
    """A made-up lab report with a real text layer, for trying the upload and parsing flow."""
    from fpdf import FPDF
    from fpdf.enums import XPos, YPos

    pdf = FPDF(format="A4")
    pdf.set_margins(18, 18, 18)
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 15)
    pdf.cell(0, 9, "CITY DIAGNOSTIC LABORATORY (SYNTHETIC SAMPLE)", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(0, 6, "This is not a real report. It was generated for testing DiaCare AI.", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(3)
    pdf.cell(0, 6, f"Patient: {patient_name}", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.cell(0, 6, f"Sample collected: {collected.strftime('%d/%m/%Y')}", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(4)
    widths = (78, 26, 26, 44)
    pdf.set_font("Helvetica", "B", 10)
    for text, width in zip(("Test", "Result", "Unit", "Reference range"), widths):
        pdf.cell(width, 8, text, border="B")
    pdf.ln(8)
    pdf.set_font("Helvetica", "", 10)
    for row in SAMPLE_ROWS:
        for text, width in zip(row, widths):
            pdf.cell(width, 8, text)
        pdf.ln(8)
    pdf.ln(2)
    pdf.cell(0, 8, "Blood Pressure: 132/84 mmHg", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    return bytes(pdf.output())


def _day(back: int) -> str:
    return (date.today() - timedelta(days=back)).isoformat()


def _user(email: str, name: str, role: str) -> int:
    return ex("INSERT INTO users (email, password_hash, full_name, role, is_demo) VALUES (?, ?, ?, ?, 1)",
              email, hash_password(config.DEMO_PASSWORD), name, role).lastrowid


def _profile(pid: int, **fields) -> None:
    repo.get_profile(pid)
    columns = ", ".join(f"{name} = ?" for name in fields)
    ex(f"UPDATE patient_profiles SET {columns} WHERE user_id = ?", *fields.values(), pid)


def _lab(pid: int, code: str, value: float, back: int, source: str = "manual", report_id: int | None = None) -> None:
    unit = labs.TESTS[code]["unit"]
    ex("INSERT INTO lab_values (patient_id, report_id, test_code, value, unit, original_value, original_unit, "
       "measured_on, source, verified) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1)",
       pid, report_id, code, value, unit, value, unit, _day(back), source)


def _lifestyle(pid: int, rng: random.Random, *, active_days: float, minutes: tuple, intensity: str, activity: str,
               sleep: tuple, sugary_rate: float, weight_from: float, weight_to: float, meals: list) -> None:
    for back in range(29, -1, -1):
        day = _day(back)
        if rng.random() < active_days:
            ex("INSERT INTO activity_logs (patient_id, logged_on, activity, minutes, intensity) VALUES (?, ?, ?, ?, ?)",
               pid, day, activity, rng.randrange(minutes[0], minutes[1] + 1, 5), intensity)
        ex("INSERT INTO sleep_logs (patient_id, logged_on, hours, quality) VALUES (?, ?, ?, ?)",
           pid, day, round(rng.uniform(*sleep) * 2) / 2, rng.randint(2, 4))
        if rng.random() < 0.85:
            for meal, options in meals:
                description, carbs = rng.choice(options)
                ex("INSERT INTO food_logs (patient_id, logged_on, meal, description, carbs_g, sugary) VALUES (?, ?, ?, ?, ?, 0)",
                   pid, day, meal, description, carbs)
            if rng.random() < sugary_rate:
                snack, carbs = rng.choice([("Sweet lassi", 34), ("Gulab jamun, 2 pieces", 40), ("Cola, 1 can", 35), ("Milk tea with 2 spoons sugar", 14)])
                ex("INSERT INTO food_logs (patient_id, logged_on, meal, description, carbs_g, sugary) VALUES (?, ?, 'snack', ?, ?, 1)",
                   pid, day, snack, carbs)
        if back % 7 == 1:
            weight = weight_to + (weight_from - weight_to) * back / 29 + rng.uniform(-0.2, 0.2)
            ex("INSERT INTO weight_logs (patient_id, logged_on, weight_kg) VALUES (?, ?, ?)", pid, day, round(weight, 1))
    latest = q1("SELECT weight_kg FROM weight_logs WHERE patient_id = ? ORDER BY logged_on DESC LIMIT 1", pid)
    if latest:
        ex("UPDATE patient_profiles SET weight_kg = ? WHERE user_id = ?", latest["weight_kg"], pid)


def _ml_screening(pid: int, values: dict, cautions: list[str], back: int = 6) -> None:
    try:
        result = get_model(config.MODEL_PATH).predict(values)
    except ModelNotAvailable:
        return
    result["cautions"] = cautions
    when = (datetime.now() - timedelta(days=back)).strftime("%Y-%m-%d %H:%M:%S")
    ex("INSERT INTO screenings (patient_id, kind, risk_level, probability, inputs_json, result_json, model_version, created_at) "
       "VALUES (?, 'ml', ?, ?, ?, ?, ?, ?)", pid, result["risk_level"], result["probability"], json.dumps(values),
       json.dumps(result), result["model_version"], when)


def _cgm(pid: int, pattern: str) -> None:
    readings = cgm.generate(days=14, pattern=pattern, seed=1000 + pid)
    get_db().executemany("INSERT INTO cgm_readings (patient_id, ts, mgdl, source) VALUES (?, ?, ?, 'synthetic')",
                         [(pid, ts, value) for ts, value in readings])


def _tasks(pid: int, rng: random.Random, done_rate: float) -> None:
    plan.refresh(pid)
    for back in range(13, -1, -1):
        day = date.today() - timedelta(days=back)
        plan.ensure_tasks(pid, day)
        if back == 0:
            continue
        for row in get_db().execute("SELECT id FROM daily_tasks WHERE patient_id = ? AND task_date = ?", (pid, day.isoformat())).fetchall():
            if rng.random() < done_rate:
                ex("UPDATE daily_tasks SET done = 1, done_at = ? WHERE id = ?", day.isoformat() + " 20:00:00", row["id"])


VEG_MEALS = [
    ("breakfast", [("Poha with peanuts", 45), ("2 idlis with sambar", 40), ("Oats with milk", 35), ("Vegetable upma", 42)]),
    ("lunch", [("2 rotis, dal, mixed vegetables, salad", 60), ("Rice, rajma, curd", 75), ("2 rotis, paneer bhurji, salad", 50)]),
    ("dinner", [("Khichdi with curd", 55), ("2 rotis, lauki sabzi, dal", 55), ("Vegetable pulao, raita", 65)]),
]
MIXED_MEALS = [
    ("breakfast", [("2 parathas with butter", 60), ("Bread omelette", 30), ("Puri bhaji", 70)]),
    ("lunch", [("Chicken biryani, raita", 85), ("Rice, fish curry", 70), ("3 rotis, mutton curry", 65)]),
    ("dinner", [("Rice, dal, fried fish", 75), ("Butter chicken, 2 naan", 80), ("Egg curry, 3 rotis", 60)]),
]
LIGHT_MEALS = [
    ("breakfast", [("Boiled eggs, toast, fruit", 30), ("Oats with nuts and banana", 40), ("Moong chilla", 28)]),
    ("lunch", [("2 rotis, dal, salad, curd", 50), ("Brown rice, egg curry, vegetables", 55)]),
    ("dinner", [("Vegetable soup, 1 roti, paneer", 30), ("Grilled vegetables, dal, 1 roti", 35)]),
]


def seed_demo(upload_root) -> bool:
    """Create the demo accounts. Returns False if they already exist. Call inside an app context."""
    if q1("SELECT 1 FROM users WHERE is_demo = 1"):
        return False
    rng = random.Random(7)
    admin = _user("admin@diacare.demo", "Demo Administrator", "admin")
    doctor = _user("doctor@diacare.demo", "Dr. Meera Nair", "doctor")

    # --- Asha: prediabetes-range labs, read from an uploaded (synthetic) report -----------------
    asha = _user("patient@diacare.demo", "Asha Verma", "patient")
    _profile(asha, date_of_birth="1984-03-12", sex="female", height_cm=160, weight_kg=75.5, pregnancies=2,
             family_history="parent_or_sibling", known_condition="none", diet_type="vegetarian",
             preferred_activity="brisk walking", activity_goal_min=150, sleep_goal_hours=7.5, target_weight_kg=68)
    collected = date.today() - timedelta(days=8)
    pdf = sample_report_pdf(collected, "Asha Verma")
    folder = repo.upload_dir(asha)
    folder.mkdir(parents=True, exist_ok=True)
    stored = uuid.uuid4().hex + ".pdf"
    (folder / stored).write_bytes(pdf)
    read = extraction.extract_text(folder / stored, "application/pdf")
    found = labs.parse_lab_text(read["text"])
    import hashlib
    report_id = ex(
        "INSERT INTO reports (patient_id, kind, original_name, stored_name, mime, size_bytes, sha256, report_date, "
        "extracted_text, extraction_method, status, uploaded_at, verified_at) "
        "VALUES (?, 'upload', 'lab_report_synthetic.pdf', ?, 'application/pdf', ?, ?, ?, ?, ?, 'verified', ?, ?)",
        asha, stored, len(pdf), hashlib.sha256(pdf).hexdigest(), collected.isoformat(), read["text"], read["method"],
        collected.isoformat() + " 18:30:00", collected.isoformat() + " 18:34:00").lastrowid
    if len(found) >= 8:
        for item in found:
            ex("INSERT INTO lab_values (patient_id, report_id, test_code, value, unit, original_value, original_unit, "
               "measured_on, source, verified) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'report', 1)",
               asha, report_id, item["test_code"], item["value"], item["unit"], item["original_value"],
               item["original_unit"], collected.isoformat())
    else:       # the PDF could not be read on this machine: store the same values directly
        for code, value in (("hba1c", 6.1), ("fpg", 112), ("ppg", 168), ("chol", 214), ("hdl", 42), ("ldl", 138),
                            ("tg", 171), ("creat", 0.9), ("sbp", 132), ("dbp", 84)):
            _lab(asha, code, value, 8, "report", report_id)
    _lab(asha, "ogtt2h", 158, 8)
    _lab(asha, "hba1c", 5.9, 210)
    _lab(asha, "fpg", 106, 210)
    _lifestyle(asha, rng, active_days=0.55, minutes=(20, 35), intensity="moderate", activity="Brisk walking",
               sleep=(5.5, 7.0), sugary_rate=0.55, weight_from=75.6, weight_to=74.0, meals=VEG_MEALS)
    _ml_screening(asha, {"pregnancies": 2, "glucose": 158.0, "blood_pressure": 84.0, "skin_thickness": None,
                         "insulin": None, "bmi": 28.9, "pedigree": None, "age": 42}, [])
    _cgm(asha, "prediabetes")

    # --- Ravi: diabetes-range labs, little activity ------------------------------------------------
    ravi = _user("ravi@diacare.demo", "Ravi Kumar", "patient")
    _profile(ravi, date_of_birth="1971-08-25", sex="male", height_cm=172, weight_kg=88.5,
             family_history="other_relative", known_condition="none", diet_type="non_vegetarian",
             preferred_activity="cycling")
    for code, value in (("hba1c", 7.4), ("fpg", 148), ("sbp", 142), ("dbp", 92), ("ldl", 164), ("tg", 210), ("hdl", 38), ("chol", 238)):
        _lab(ravi, code, value, 15)
    _lifestyle(ravi, rng, active_days=0.2, minutes=(15, 25), intensity="light", activity="Walking",
               sleep=(6.5, 8.0), sugary_rate=0.7, weight_from=88.2, weight_to=88.6, meals=MIXED_MEALS)
    _ml_screening(ravi, {"pregnancies": 0, "glucose": None, "blood_pressure": 92.0, "skin_thickness": None,
                         "insulin": None, "bmi": 29.9, "pedigree": None, "age": 55},
                  ["The model was trained only on women, so it has not been validated for you.",
                   "No glucose value was given. Glucose is the strongest input, so this score is much less informative."])
    _cgm(ravi, "diabetes")

    # --- Neha: normal labs, active ------------------------------------------------------------------
    neha = _user("neha@diacare.demo", "Neha Joshi", "patient")
    _profile(neha, date_of_birth="1997-01-30", sex="female", height_cm=165, weight_kg=58.0, pregnancies=0,
             family_history="none", known_condition="none", diet_type="eggetarian", preferred_activity="yoga")
    for code, value in (("hba1c", 5.2), ("fpg", 88), ("sbp", 112), ("dbp", 72), ("chol", 172), ("hdl", 58), ("ldl", 98)):
        _lab(neha, code, value, 30)
    _lifestyle(neha, rng, active_days=0.8, minutes=(30, 50), intensity="moderate", activity="Yoga",
               sleep=(7.0, 8.5), sugary_rate=0.08, weight_from=58.2, weight_to=58.0, meals=LIGHT_MEALS)
    _ml_screening(neha, {"pregnancies": 0, "glucose": None, "blood_pressure": 72.0, "skin_thickness": None,
                         "insulin": None, "bmi": 21.3, "pedigree": None, "age": 29},
                  ["No glucose value was given. Glucose is the strongest input, so this score is much less informative."])
    _cgm(neha, "normal")

    # --- care team, history, tasks, one review, notes -----------------------------------------------
    for pid in (asha, ravi, neha):
        ex("INSERT INTO care_assignments (patient_id, doctor_id, assigned_by) VALUES (?, ?, ?)", pid, doctor, admin)
        repo.record_clinical_screening(pid)
    _tasks(asha, rng, 0.65)
    _tasks(ravi, rng, 0.25)
    _tasks(neha, rng, 0.9)
    reviewed = (datetime.now() - timedelta(days=5)).strftime("%Y-%m-%d %H:%M:%S")
    ex("UPDATE recommendations SET review_status = 'approved', reviewed_by = ?, reviewer_name = 'Dr. Meera Nair', "
       "reviewed_at = ?, doctor_note = 'Agreed. We will repeat the HbA1c in three months.' "
       "WHERE patient_id = ? AND rule_code = 'G_PREDIABETES'", doctor, reviewed, asha)
    ex("INSERT INTO comments (patient_id, author_id, author_name, author_role, body, created_at) VALUES (?, ?, ?, 'doctor', ?, ?)",
       asha, doctor, "Dr. Meera Nair",
       "Your HbA1c and fasting glucose are in the prediabetes range. This is the stage where changes work best. "
       "Keep up the walking and let us repeat the test in three months.", reviewed)
    ex("INSERT INTO comments (patient_id, author_id, author_name, author_role, body, created_at) VALUES (?, ?, ?, 'patient', ?, ?)",
       asha, asha, "Asha Verma", "Thank you, doctor. I have started walking after dinner on most days.",
       (datetime.now() - timedelta(days=4)).strftime("%Y-%m-%d %H:%M:%S"))
    return True


def remove_demo() -> int:
    removed = 0
    for row in get_db().execute("SELECT id FROM users WHERE is_demo = 1").fetchall():
        repo.delete_patient_files(row["id"])
        ex("DELETE FROM users WHERE id = ?", row["id"])
        removed += 1
    return removed
