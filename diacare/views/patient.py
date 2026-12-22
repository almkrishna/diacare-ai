"""Everything a patient does: profile, reports and labs, screening, lifestyle log, plan, progress,
glucose sensor data, care team and data import."""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

from flask import Blueprint, Response, abort, flash, g, redirect, render_template, request, send_file, url_for

from .. import config, repo
from ..db import ex, get_db, q, q1, scalar
from ..security import audit, role_required
from ..services import cgm, charts, extraction, fhir, labs, plan
from ..services.clinical import thresholds
from ..services.ml_model import ModelNotAvailable, get_model
from ..services.pdf_summary import build_summary
from ..utils import Form, days_ago, fmt_num, now_str, parse_date, parse_number, to_int, today_str

bp = Blueprint("patient", __name__)
patient_only = role_required("patient")

MEALS = ["breakfast", "lunch", "dinner", "snack"]
ACTIVITIES = ["Walking", "Brisk walking", "Running", "Cycling", "Yoga", "Strength training", "Swimming",
              "Sports", "Household work", "Other"]
INTENSITIES = ["light", "moderate", "vigorous"]
LOG_TABLES = {"food": "food_logs", "activity": "activity_logs", "sleep": "sleep_logs", "weight": "weight_logs"}
MAGIC = {".pdf": (b"%PDF-",), ".png": (b"\x89PNG\r\n\x1a\n",), ".jpg": (b"\xff\xd8\xff",), ".jpeg": (b"\xff\xd8\xff",)}
PROFILE_CHOICES = {
    "sex": {"female": "Female", "male": "Male", "other": "Other / prefer not to say"},
    "family_history": {"none": "No relative with diabetes", "parent_or_sibling": "A parent, brother or sister",
                       "other_relative": "Another relative", "unknown": "I do not know"},
    "known_condition": {"none": "None", "prediabetes": "Prediabetes", "type2": "Type 2 diabetes",
                        "type1": "Type 1 diabetes", "gestational": "Diabetes during a pregnancy (in the past)",
                        "unknown": "I do not know"},
    "diet_type": {"vegetarian": "Vegetarian", "eggetarian": "Vegetarian plus eggs",
                  "non_vegetarian": "Non-vegetarian", "vegan": "Vegan"},
}


def uid() -> int:
    return g.user["id"]


# =============================================================== dashboard
@bp.route("/dashboard")
@patient_only
def dashboard():
    profile = repo.get_profile(uid())
    plan.refresh(uid())
    clinical = repo.assessment(uid(), profile)
    ml = repo.latest_screening(uid(), "ml")
    stats = repo.lifestyle_stats(uid(), 7)
    goal = profile["activity_goal_min"] or thresholds()["lifestyle"]["activity_minutes_per_week"]

    todo = []
    if not (profile["date_of_birth"] and profile["sex"] and profile["height_cm"] and profile["weight_kg"]):
        todo.append(("Complete your profile", "Age, sex, height and weight are needed for screening.",
                     url_for("patient.profile"), "Open profile"))
    waiting = q1("SELECT MIN(id) AS id, COUNT(*) AS n FROM reports WHERE patient_id = ? AND status = 'needs_review'", uid())
    if waiting["n"]:
        todo.append((f"{waiting['n']} report{'s' if waiting['n'] > 1 else ''} waiting for you to confirm the values",
                     "Values are only used after you have checked them.",
                     url_for("patient.report_review", report_id=waiting["id"]), "Review now"))
    if clinical["category"] == "insufficient":
        todo.append(("Add a lab result", "Upload a report, or type in an HbA1c or fasting glucose value.",
                     url_for("patient.reports"), "Add labs"))
    if not ml:
        todo.append(("Run the screening model", "It takes a minute and explains what drives your score.",
                     url_for("patient.screening_ml"), "Start"))

    weights = q("SELECT logged_on, weight_kg FROM weight_logs WHERE patient_id = ? AND logged_on >= ? ORDER BY logged_on",
                uid(), days_ago(90))
    weight_chart = None
    if len(weights) >= 2:
        weight_chart = charts.line([w["logged_on"] for w in weights],
                                   [{"name": "Weight", "values": [w["weight_kg"] for w in weights]}],
                                   unit="kg", end_label=True)
    return render_template(
        "patient/dashboard.html", profile=profile, clinical=clinical, ml=ml, stats=stats, goal=goal, todo=todo,
        tasks=plan.tasks_for(uid()), recs=plan.active_recommendations(uid())[:3],
        bmi=repo.current_bmi(uid(), profile), weight_chart=weight_chart,
        notes=q("SELECT * FROM comments WHERE patient_id = ? ORDER BY id DESC LIMIT 3", uid()))


# =============================================================== profile
@bp.route("/profile", methods=["GET", "POST"])
@patient_only
def profile():
    current = repo.get_profile(uid())
    form = Form(request.form)
    if request.method == "POST":
        name = form.text("full_name", "Your name", required=True, max_len=80)
        data = {
            "date_of_birth": form.date("date_of_birth", "Date of birth", earliest="1900-01-01"),
            "sex": form.choice("sex", "Sex", PROFILE_CHOICES["sex"]),
            "height_cm": form.number("height_cm", "Height", lo=80, hi=250),
            "weight_kg": form.number("weight_kg", "Weight", lo=20, hi=400),
            "pregnancies": form.number("pregnancies", "Number of pregnancies", lo=0, hi=20, integer=True),
            "family_history": form.choice("family_history", "Family history", PROFILE_CHOICES["family_history"]),
            "known_condition": form.choice("known_condition", "Known condition", PROFILE_CHOICES["known_condition"]),
            "phone": form.text("phone", "Phone", max_len=30),
            "diet_type": form.choice("diet_type", "Diet", PROFILE_CHOICES["diet_type"]),
            "foods_to_avoid": form.text("foods_to_avoid", "Foods to avoid", max_len=200),
            "preferred_activity": form.text("preferred_activity", "Preferred activity", max_len=60),
            "activity_goal_min": form.number("activity_goal_min", "Weekly activity goal", lo=30, hi=1500, integer=True),
            "sleep_goal_hours": form.number("sleep_goal_hours", "Sleep goal", lo=4, hi=12),
            "target_weight_kg": form.number("target_weight_kg", "Target weight", lo=20, hi=400),
        }
        if data["sex"] == "male":
            data["pregnancies"] = None
        if form.ok:
            columns = ", ".join(f"{name_} = ?" for name_ in data)
            ex(f"UPDATE patient_profiles SET {columns}, updated_at = ? WHERE user_id = ?", *data.values(), now_str(), uid())
            ex("UPDATE users SET full_name = ? WHERE id = ?", name, uid())
            if data["weight_kg"] and data["weight_kg"] != current["weight_kg"]:
                ex("INSERT INTO weight_logs (patient_id, logged_on, weight_kg) VALUES (?, ?, ?) "
                   "ON CONFLICT (patient_id, logged_on) DO UPDATE SET weight_kg = excluded.weight_kg",
                   uid(), today_str(), data["weight_kg"])
            audit("profile.update", f"user:{uid()}")
            flash("Your profile has been saved.", "success")
            return redirect(url_for("patient.profile"))
    values = request.form if request.method == "POST" else {**dict(current), "full_name": g.user["full_name"]}
    return render_template("patient/profile.html", values=values, errors=form.errors, choices=PROFILE_CHOICES,
                           bmi=repo.current_bmi(uid(), current))


# =============================================================== reports and labs
def _own_report(report_id: int):
    report = q1("SELECT * FROM reports WHERE id = ? AND patient_id = ?", report_id, uid())
    if not report:
        abort(404)
    return report


def _clean_filename(name: str) -> str:
    name = re.sub(r"[\x00-\x1f<>:\"/\\|?*]", "_", Path(name or "report").name).strip() or "report"
    return name[:120]


@bp.route("/reports")
@patient_only
def reports():
    return render_template(
        "patient/reports.html",
        reports=q("SELECT r.*, (SELECT COUNT(*) FROM lab_values v WHERE v.report_id = r.id) AS n_values "
                  "FROM reports r WHERE r.patient_id = ? ORDER BY r.id DESC", uid()),
        values=q("SELECT * FROM lab_values WHERE patient_id = ? AND verified = 1 ORDER BY measured_on DESC, id DESC LIMIT 200", uid()),
        tests=labs.TESTS, units=labs.ALL_UNITS, errors={}, posted={}, ocr=extraction.ocr_status(),
        max_mb=config.MAX_UPLOAD_BYTES // (1024 * 1024))


@bp.route("/reports/upload", methods=["POST"])
@patient_only
def report_upload():
    upload = request.files.get("file")
    if not upload or not upload.filename:
        flash("Choose a PDF, JPG or PNG file first.", "error")
        return redirect(url_for("patient.reports"))
    ext = Path(upload.filename).suffix.lower()
    if ext and ext not in config.ALLOWED_UPLOADS:
        flash("Only PDF, JPG and PNG files can be uploaded.", "error")
        return redirect(url_for("patient.reports"))
    data = upload.read(config.MAX_UPLOAD_BYTES + 1)
    if not ext:
        # Some phone file pickers pass a name with no extension. Go by what the file is.
        ext = next((known for known, signature in MAGIC.items() if data.startswith(signature)), "")
        if not ext:
            flash("Only PDF, JPG and PNG files can be uploaded.", "error")
            return redirect(url_for("patient.reports"))
    if not data:
        flash("That file is empty.", "error")
        return redirect(url_for("patient.reports"))
    if len(data) > config.MAX_UPLOAD_BYTES:
        abort(413)
    if not data.startswith(MAGIC[ext]):
        flash("The file's content does not match its type. Upload the original PDF or image.", "error")
        return redirect(url_for("patient.reports"))

    digest = hashlib.sha256(data).hexdigest()
    duplicate = q1("SELECT id FROM reports WHERE patient_id = ? AND sha256 = ?", uid(), digest)
    if duplicate:
        flash("You have already uploaded this file. Here it is.", "info")
        return redirect(url_for("patient.report_review", report_id=duplicate["id"]))

    mime = config.ALLOWED_UPLOADS[ext]
    stored = uuid.uuid4().hex + (".jpg" if ext == ".jpeg" else ext)
    folder = repo.upload_dir(uid())
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / stored
    path.write_bytes(data)

    result = extraction.extract_text(path, mime)
    text = (result["text"] or "")[:200_000]
    found = labs.parse_lab_text(text)
    found_date = labs.find_report_date(text)
    report_date = found_date or today_str()
    note = result["note"]
    if found and not found_date:
        # Say so, rather than silently dating the values today.
        note = (note + " " if note else "") + ("No sample date was found in the report, so today's date has been "
                                               "filled in. Correct it if the sample was taken on another day.")
    report_id = ex(
        "INSERT INTO reports (patient_id, kind, original_name, stored_name, mime, size_bytes, sha256, report_date, "
        "extracted_text, extraction_method, extraction_note, uploaded_at) VALUES (?, 'upload', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        uid(), _clean_filename(upload.filename), stored, mime, len(data), digest, report_date, text,
        result["method"], note, now_str()).lastrowid
    for item in found:
        ex("INSERT INTO lab_values (patient_id, report_id, test_code, value, unit, original_value, original_unit, "
           "measured_on, source, verified, note) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'report', 0, ?)",
           uid(), report_id, item["test_code"], item["value"], item["unit"], item["original_value"],
           item["original_unit"], report_date, item["note"])
    audit("report.upload", f"report:{report_id}", f"{len(found)} values found by {result['method']}")
    if found:
        flash(f"{len(found)} value{'s' if len(found) != 1 else ''} found. Check each one against the report, then confirm.", "success")
    else:
        flash("No lab values could be read automatically. You can type them in below.", "warning")
    return redirect(url_for("patient.report_review", report_id=report_id))


def _rows_from_db(report) -> list[dict]:
    rows = []
    for v in q("SELECT * FROM lab_values WHERE report_id = ? ORDER BY id", report["id"]):
        rows.append({"test": v["test_code"],
                     "value": fmt_num(v["original_value"] if v["original_value"] is not None else v["value"], 2),
                     "unit": v["original_unit"] or v["unit"], "date": v["measured_on"], "remove": False,
                     "note": v["note"] or "", "error": None})
    return rows


def _blank_rows(count: int, default_date: str) -> list[dict]:
    return [{"test": "", "value": "", "unit": "", "date": default_date, "remove": False, "note": "", "error": None}
            for _ in range(count)]


def _validate_lab_row(row: dict) -> dict | None:
    """Check one posted row. Returns the entry to store, or sets row['error'] and returns None."""
    code = row["test"]
    if code not in labs.TESTS:
        row["error"] = "Choose the test."
        return None
    test = labs.TESTS[code]
    number = parse_number(row["value"])
    if number is None:
        row["error"] = "Enter the result as a number."
        return None
    unit = row["unit"] or test["unit"]
    if unit not in test["units"]:
        row["error"] = f"{test['short']} is given in {' or '.join(test['units'])}."
        return None
    value = labs.to_canonical(code, number, unit)
    if not labs.is_plausible(code, value):
        row["error"] = (f"{fmt_num(number, 2)} {unit} is outside the possible range for {test['short']} "
                        f"({fmt_num(test['lo'])} to {fmt_num(test['hi'])} {test['unit']}). Check the value and the unit.")
        return None
    when = parse_date(row["date"])
    if not when or when > date.today() or when.year < 1950:
        row["error"] = "Enter the date the sample was taken (not in the future)."
        return None
    return {"test_code": code, "value": value, "unit": test["unit"], "original_value": number,
            "original_unit": unit, "measured_on": when.isoformat()}


@bp.route("/reports/<int:report_id>", methods=["GET", "POST"])
@patient_only
def report_review(report_id: int):
    report = _own_report(report_id)
    default_date = report["report_date"] or today_str()
    problem = None
    if request.method == "POST":
        count = min(to_int(request.form.get("rows"), default=0, lo=0), 80)
        rows, entries, seen = [], [], set()
        for i in range(count):
            row = {key: (request.form.get(f"{key}_{i}") or "").strip() for key in ("test", "value", "unit", "date", "note")}
            row["remove"] = bool(request.form.get(f"remove_{i}"))
            row["error"] = None
            row["date"] = row["date"] or default_date
            rows.append(row)
            if row["remove"] or (not row["test"] and not row["value"]):
                continue
            entry = _validate_lab_row(row)
            if entry:
                key = (entry["test_code"], entry["measured_on"])
                if key in seen:
                    row["error"] = "This test is listed twice for the same date. Remove one of them."
                else:
                    seen.add(key)
                    entries.append(entry)
        if any(r["error"] for r in rows):
            problem = "Some rows need attention. Nothing has been saved yet."
        elif not entries:
            problem = "Add at least one value, or delete the report if it has nothing you need."
        else:
            source = "fhir" if report["kind"] == "fhir" else "report"
            ex("DELETE FROM lab_values WHERE report_id = ?", report_id)
            for e in entries:
                ex("INSERT INTO lab_values (patient_id, report_id, test_code, value, unit, original_value, original_unit, "
                   "measured_on, source, verified) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1)",
                   uid(), report_id, e["test_code"], e["value"], e["unit"], e["original_value"], e["original_unit"],
                   e["measured_on"], source)
            ex("UPDATE reports SET status = 'verified', verified_at = ?, report_date = ? WHERE id = ?",
               now_str(), max(e["measured_on"] for e in entries), report_id)
            repo.record_clinical_screening(uid())
            plan.refresh(uid())
            audit("report.verify", f"report:{report_id}", f"{len(entries)} values confirmed")
            flash(f"{len(entries)} value{'s' if len(entries) != 1 else ''} confirmed. Your screening has been updated.", "success")
            return redirect(url_for("patient.screening"))
    else:
        rows = _rows_from_db(report) + _blank_rows(3, default_date)
    return render_template("patient/report_review.html", report=report, rows=rows, tests=labs.TESTS,
                           units=labs.ALL_UNITS, problem=problem)


@bp.route("/reports/<int:report_id>/file")
@patient_only
def report_file(report_id: int):
    return serve_report_file(_own_report(report_id))


def serve_report_file(report):
    """Send a stored upload. Shared with the doctor pages, which do their own access check first."""
    if not report["stored_name"]:
        abort(404)
    path = repo.upload_dir(report["patient_id"]) / report["stored_name"]
    if not path.is_file():
        abort(404)
    g.skip_csp = True       # browsers' built-in PDF viewers refuse to render under a strict policy
    return send_file(path, mimetype=report["mime"], as_attachment=False, download_name=report["original_name"])


@bp.route("/reports/<int:report_id>/delete", methods=["POST"])
@patient_only
def report_delete(report_id: int):
    report = _own_report(report_id)
    if report["stored_name"]:
        (repo.upload_dir(uid()) / report["stored_name"]).unlink(missing_ok=True)
    ex("DELETE FROM reports WHERE id = ?", report_id)
    repo.record_clinical_screening(uid())
    plan.refresh(uid())
    audit("report.delete", f"report:{report_id}")
    flash("The report and the values taken from it have been deleted.", "success")
    return redirect(url_for("patient.reports"))


@bp.route("/labs/add", methods=["POST"])
@patient_only
def lab_add():
    row = {key: (request.form.get(key) or "").strip() for key in ("test", "value", "unit", "date")}
    row["error"] = None
    entry = _validate_lab_row(row)
    if not entry:
        flash(row["error"], "error")
        return redirect(url_for("patient.reports") + "#add-value")
    ex("INSERT INTO lab_values (patient_id, test_code, value, unit, original_value, original_unit, measured_on, "
       "source, verified) VALUES (?, ?, ?, ?, ?, ?, ?, 'manual', 1)",
       uid(), entry["test_code"], entry["value"], entry["unit"], entry["original_value"], entry["original_unit"],
       entry["measured_on"])
    repo.record_clinical_screening(uid())
    plan.refresh(uid())
    audit("lab.add", f"user:{uid()}", entry["test_code"])
    flash(f"{labs.TESTS[entry['test_code']]['short']} saved.", "success")
    return redirect(url_for("patient.reports") + "#values")


@bp.route("/labs/<int:value_id>/delete", methods=["POST"])
@patient_only
def lab_delete(value_id: int):
    if ex("DELETE FROM lab_values WHERE id = ? AND patient_id = ?", value_id, uid()).rowcount:
        repo.record_clinical_screening(uid())
        plan.refresh(uid())
        audit("lab.delete", f"lab:{value_id}")
        flash("The value has been deleted.", "success")
    return redirect(url_for("patient.reports") + "#values")


# =============================================================== screening
def explanation_chart(result: dict) -> dict:
    items = []
    for f in result["factors"]:
        shown = "not provided" if f["imputed"] else f"{fmt_num(f['value'])} {f['unit']}".strip()
        items.append({"label": f["label"], "value": round(f["contribution"], 3), "note": shown})
    return charts.diverging(items, positive="Raises the score", negative="Lowers the score")


@bp.route("/screening")
@patient_only
def screening():
    profile = repo.get_profile(uid())
    ml = repo.latest_screening(uid(), "ml")
    result = json.loads(ml["result_json"]) if ml else None
    return render_template(
        "patient/screening.html", clinical=repo.assessment(uid(), profile), ml=ml, result=result,
        chart=explanation_chart(result) if result else None,
        history=q("SELECT * FROM screenings WHERE patient_id = ? ORDER BY id DESC LIMIT 30", uid()))


@bp.route("/screening/model", methods=["GET", "POST"])
@patient_only
def screening_ml():
    try:
        model = get_model(config.MODEL_PATH)
    except ModelNotAvailable as exc:
        flash(str(exc), "error")
        return redirect(url_for("patient.screening"))
    profile = repo.get_profile(uid())
    form = Form(request.form)
    if request.method == "POST":
        values = {
            "pregnancies": form.number("pregnancies", "Number of pregnancies", lo=0, hi=20, integer=True) or 0,
            "glucose": form.number("glucose", "Glucose", lo=40, hi=600),
            "blood_pressure": form.number("blood_pressure", "Diastolic blood pressure", lo=30, hi=160),
            "skin_thickness": form.number("skin_thickness", "Skinfold thickness", lo=3, hi=110),
            "insulin": form.number("insulin", "Insulin", lo=5, hi=900),
            "bmi": form.number("bmi", "BMI", lo=10, hi=80, required=True),
            "pedigree": form.number("pedigree", "Diabetes pedigree function", lo=0.05, hi=2.5),
            "age": form.number("age", "Age", lo=18, hi=110, required=True, integer=True),
        }
        if form.ok:
            result = model.predict(values)
            cautions = []
            if profile["sex"] == "male":
                cautions.append("The model was trained only on women, so it has not been validated for you.")
            if values["age"] < 21:
                cautions.append("The model was trained on people aged 21 or older.")
            if values["glucose"] is None:
                cautions.append("No glucose value was given. Glucose is the strongest input, so this score is much less informative.")
            for f in result["factors"]:
                if f["outside_training_range"]:
                    cautions.append(f"{f['label']} of {fmt_num(f['value'])} is outside the range the model was trained on.")
            result["cautions"] = cautions
            screening_id = ex(
                "INSERT INTO screenings (patient_id, kind, risk_level, probability, inputs_json, result_json, "
                "model_version, created_at) VALUES (?, 'ml', ?, ?, ?, ?, ?, ?)",
                uid(), result["risk_level"], result["probability"], json.dumps(values), json.dumps(result),
                result["model_version"], now_str()).lastrowid
            plan.refresh(uid())
            audit("screening.ml", f"screening:{screening_id}", result["risk_level"])
            return redirect(url_for("patient.screening_detail", screening_id=screening_id))
        defaults = request.form
    else:
        latest = repo.latest_labs(uid())
        bmi_value = repo.current_bmi(uid(), profile)
        defaults = {
            "age": repo.patient_age(profile) or "",
            "bmi": fmt_num(bmi_value) if bmi_value else "",
            "pregnancies": profile["pregnancies"] if profile["pregnancies"] is not None else "",
            "glucose": fmt_num(latest["ogtt2h"]["value"]) if "ogtt2h" in latest else "",
            "blood_pressure": fmt_num(latest["dbp"]["value"]) if "dbp" in latest else "",
        }
    return render_template("patient/screening_form.html", values=defaults, errors=form.errors, profile=profile,
                           model=model.spec, features={f["key"]: f for f in model.features})


@bp.route("/screening/<int:screening_id>")
@patient_only
def screening_detail(screening_id: int):
    row = q1("SELECT * FROM screenings WHERE id = ? AND patient_id = ?", screening_id, uid())
    if not row:
        abort(404)
    result = json.loads(row["result_json"])
    try:
        training = get_model(config.MODEL_PATH).spec.get("training")
    except ModelNotAvailable:
        training = None
    return render_template("patient/screening_detail.html", row=row, result=result, training=training,
                           chart=explanation_chart(result) if row["kind"] == "ml" else None)


# =============================================================== lifestyle log
@bp.route("/lifestyle")
@patient_only
def lifestyle():
    tab = request.args.get("tab")
    tab = tab if tab in LOG_TABLES else "food"
    order = "logged_on DESC, id DESC"
    return render_template(
        "patient/lifestyle.html", tab=tab, meals=MEALS, activities=ACTIVITIES, intensities=INTENSITIES,
        entries=q(f"SELECT * FROM {LOG_TABLES[tab]} WHERE patient_id = ? ORDER BY {order} LIMIT 40", uid()),
        stats=repo.lifestyle_stats(uid(), 7))


@bp.route("/lifestyle/<kind>/add", methods=["POST"])
@patient_only
def lifestyle_add(kind: str):
    if kind not in LOG_TABLES:
        abort(404)
    form = Form(request.form)
    day = form.date("logged_on", "Date", required=True, earliest=days_ago(366))
    if kind == "food":
        meal = form.choice("meal", "Meal", MEALS, required=True)
        description = form.text("description", "What you ate", required=True, max_len=200)
        carbs = form.number("carbs_g", "Carbohydrate", lo=0, hi=600)
        calories = form.number("calories", "Calories", lo=0, hi=6000)
        if form.ok:
            ex("INSERT INTO food_logs (patient_id, logged_on, meal, description, carbs_g, calories, sugary) "
               "VALUES (?, ?, ?, ?, ?, ?, ?)", uid(), day, meal, description, carbs, calories, form.checkbox("sugary"))
    elif kind == "activity":
        activity = form.choice("activity", "Activity", ACTIVITIES, required=True)
        minutes = form.number("minutes", "Minutes", lo=1, hi=720, required=True, integer=True)
        intensity = form.choice("intensity", "Intensity", INTENSITIES, required=True)
        if form.ok:
            ex("INSERT INTO activity_logs (patient_id, logged_on, activity, minutes, intensity) VALUES (?, ?, ?, ?, ?)",
               uid(), day, activity, minutes, intensity)
    elif kind == "sleep":
        hours = form.number("hours", "Hours slept", lo=0.5, hi=24, required=True)
        quality = form.number("quality", "Sleep quality", lo=1, hi=5, integer=True)
        if form.ok:
            ex("INSERT INTO sleep_logs (patient_id, logged_on, hours, quality) VALUES (?, ?, ?, ?) "
               "ON CONFLICT (patient_id, logged_on) DO UPDATE SET hours = excluded.hours, quality = excluded.quality",
               uid(), day, hours, quality)
    else:
        weight = form.number("weight_kg", "Weight", lo=20, hi=400, required=True)
        if form.ok:
            ex("INSERT INTO weight_logs (patient_id, logged_on, weight_kg) VALUES (?, ?, ?) "
               "ON CONFLICT (patient_id, logged_on) DO UPDATE SET weight_kg = excluded.weight_kg", uid(), day, weight)
            latest = q1("SELECT weight_kg FROM weight_logs WHERE patient_id = ? ORDER BY logged_on DESC LIMIT 1", uid())
            ex("UPDATE patient_profiles SET weight_kg = ? WHERE user_id = ?", latest["weight_kg"], uid())
    if form.ok:
        plan.refresh(uid())
        flash("Saved.", "success")
    else:
        flash(" ".join(form.errors.values()), "error")
    return redirect(url_for("patient.lifestyle", tab=kind))


@bp.route("/lifestyle/<kind>/<int:entry_id>/delete", methods=["POST"])
@patient_only
def lifestyle_delete(kind: str, entry_id: int):
    if kind not in LOG_TABLES:
        abort(404)
    if ex(f"DELETE FROM {LOG_TABLES[kind]} WHERE id = ? AND patient_id = ?", entry_id, uid()).rowcount:
        plan.refresh(uid())
        flash("The entry has been deleted.", "success")
    return redirect(url_for("patient.lifestyle", tab=kind))


# =============================================================== plan and progress
@bp.route("/plan")
@patient_only
def my_plan():
    plan.refresh(uid())
    return render_template("patient/plan.html", recs=plan.active_recommendations(uid()),
                           tasks=plan.tasks_for(uid()), categories=plan.recommender.CATEGORIES)


@bp.route("/plan/tasks/<int:task_id>/toggle", methods=["POST"])
@patient_only
def task_toggle(task_id: int):
    task = q1("SELECT * FROM daily_tasks WHERE id = ? AND patient_id = ?", task_id, uid())
    if not task:
        abort(404)
    done = 0 if task["done"] else 1
    ex("UPDATE daily_tasks SET done = ?, done_at = ? WHERE id = ?", done, now_str() if done else None, task_id)
    target = request.form.get("back")
    return redirect(url_for("patient.dashboard") if target == "dashboard" else url_for("patient.my_plan") + "#today")


@bp.route("/progress")
@patient_only
def progress():
    period = "month" if request.args.get("period") == "month" else "week"
    days = 30 if period == "month" else 7
    profile = repo.get_profile(uid())
    life = thresholds()["lifestyle"]
    series = repo.daily_series(uid(), days)
    figures = {
        "activity": charts.columns(series["dates"], series["activity"], name="Activity", unit="min"),
        "sleep": charts.columns(series["dates"], series["sleep"], name="Sleep", unit="h", digits=1, y_max=10,
                                ref_lines=[{"value": life["sleep_hours_min"], "label": f"Minimum {life['sleep_hours_min']} h"}]),
        "tasks": charts.columns(series["dates"], series["tasks"], name="Tasks completed", unit="%", y_max=100),
    }
    if len(series["weight"]) >= 2:
        figures["weight"] = charts.line([d for d, _ in series["weight"]],
                                        [{"name": "Weight", "values": [w for _, w in series["weight"]]}],
                                        unit="kg", end_label=True)
    return render_template(
        "patient/progress.html", period=period, days=days, figures=figures,
        stats=repo.lifestyle_stats(uid(), days),
        previous=repo.lifestyle_stats(uid(), days, end=date.today() - timedelta(days=days)),
        goal=round((profile["activity_goal_min"] or life["activity_minutes_per_week"]) * days / 7))


# =============================================================== glucose sensor (synthetic CGM)
def glucose_view(patient_id: int, days: int) -> dict:
    """Readings, summary and chart specs for the last ``days`` days of data. Shared with the doctor pages."""
    latest = scalar("SELECT MAX(ts) FROM cgm_readings WHERE patient_id = ?", patient_id)
    if not latest:
        return {"summary": None}
    start = (datetime.strptime(latest, "%Y-%m-%d %H:%M:%S") - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    rows = q("SELECT ts, mgdl FROM cgm_readings WHERE patient_id = ? AND ts > ? ORDER BY ts", patient_id, start)
    values = [r["mgdl"] for r in rows]
    summary = cgm.summarise(values)
    low, high = summary["range_low"], summary["range_high"]
    by_day: dict[str, list[float]] = {}
    for r in rows:
        by_day.setdefault(r["ts"][:10], []).append(r["mgdl"])
    table = {"head": ["Day", "Average (mg/dL)", "Lowest", "Highest", "Time in range"],
             "rows": [[parse_date(d).strftime("%d %b %Y"), fmt_num(sum(v) / len(v), 0), fmt_num(min(v), 0), fmt_num(max(v), 0),
                       f"{round(100 * sum(1 for x in v if low <= x <= high) / len(v))} %"] for d, v in by_day.items()]}
    trace = charts.line([r["ts"] for r in rows], [{"name": "Glucose", "values": values}], x_kind="datetime",
                        unit="mg/dL", digits=0, y_min=40,
                        ref_lines=[{"value": high, "label": f"Upper target {high}"}, {"value": low, "label": f"Lower target {low}"}],
                        table=table)
    split = charts.segments([
        {"label": f"Below {low} mg/dL", "value": summary["time_below"], "status": "critical"},
        {"label": f"In range {low} to {high} mg/dL", "value": summary["time_in_range"], "status": "good"},
        {"label": f"Above {high} mg/dL", "value": summary["time_above"], "status": "warning"},
    ], digits=1)
    return {"summary": summary, "trace": trace, "split": split, "latest": latest, "first": rows[0]["ts"]}


@bp.route("/glucose")
@patient_only
def glucose():
    days = request.args.get("days", type=int)
    days = days if days in (1, 3, 7, 14) else 1
    category = repo.assessment(uid())["category"]
    suggested = {"prediabetes": "prediabetes", "diabetes_range": "diabetes"}.get(category, "normal")
    return render_template("patient/glucose.html", days=days, patterns=cgm.PATTERNS, suggested=suggested,
                           **glucose_view(uid(), days))


@bp.route("/glucose/generate", methods=["POST"])
@patient_only
def glucose_generate():
    pattern = request.form.get("pattern")
    if pattern not in cgm.PATTERNS:
        abort(400)
    readings = cgm.generate(days=14, pattern=pattern, seed=uid() * 100_000 + date.today().toordinal())
    ex("DELETE FROM cgm_readings WHERE patient_id = ?", uid())
    get_db().executemany("INSERT INTO cgm_readings (patient_id, ts, mgdl, source) VALUES (?, ?, ?, 'synthetic')",
                         [(uid(), ts, value) for ts, value in readings])
    audit("cgm.generate", f"user:{uid()}", f"{len(readings)} synthetic readings, pattern {pattern}")
    flash("14 days of simulated sensor data have been created.", "success")
    return redirect(url_for("patient.glucose", days=1))


@bp.route("/glucose/clear", methods=["POST"])
@patient_only
def glucose_clear():
    ex("DELETE FROM cgm_readings WHERE patient_id = ?", uid())
    audit("cgm.clear", f"user:{uid()}")
    flash("The sensor data has been removed.", "success")
    return redirect(url_for("patient.glucose"))


# =============================================================== connect data (FHIR import)
@bp.route("/connect")
@patient_only
def connect():
    name = (request.args.get("name") or "").strip()[:60]
    people, problem = None, None
    if name:
        if len(name) < 2:
            problem = "Type at least two letters of the name."
        else:
            try:
                people = fhir.search_patients(name)
            except fhir.FhirError as exc:
                problem = str(exc)
    return render_template("patient/connect.html", name=name, people=people, problem=problem,
                           fhir_url=config.fhir_base_url())


@bp.route("/connect/fhir/import", methods=["POST"])
@patient_only
def fhir_import():
    fhir_id = (request.form.get("fhir_id") or "").strip()
    label = (request.form.get("label") or "FHIR record").strip()[:80]
    try:
        found = fhir.fetch_observations(fhir_id)
    except fhir.FhirError as exc:
        flash(str(exc), "error")
        return redirect(url_for("patient.connect"))
    if not found:
        flash("That record has no lab values DiaCare understands (HbA1c, glucose, cholesterol, blood pressure).", "warning")
        return redirect(url_for("patient.connect"))
    listing = "\n".join(f"{v['measured_on']}  {v['raw']}: {v['original_value']} {v['original_unit']}" for v in found)
    report_id = ex(
        "INSERT INTO reports (patient_id, kind, original_name, report_date, extracted_text, extraction_method, "
        "extraction_note, uploaded_at) VALUES (?, 'fhir', ?, ?, ?, 'FHIR R4', ?, ?)",
        uid(), f"FHIR import: {label}", max(v["measured_on"] for v in found), listing,
        "Imported from a FHIR test server holding synthetic patients. Keep only the values that really are yours.",
        now_str()).lastrowid
    for v in found:
        ex("INSERT INTO lab_values (patient_id, report_id, test_code, value, unit, original_value, original_unit, "
           "measured_on, source, verified) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'fhir', 0)",
           uid(), report_id, v["test_code"], v["value"], v["unit"], v["original_value"], v["original_unit"], v["measured_on"])
    audit("fhir.import", f"report:{report_id}", f"{len(found)} values from FHIR record {fhir_id}")
    flash(f"{len(found)} values imported. Review them before they are used.", "success")
    return redirect(url_for("patient.report_review", report_id=report_id))


# =============================================================== care team
@bp.route("/care-team")
@patient_only
def care_team():
    return render_template(
        "patient/care_team.html",
        team=q("SELECT a.id, u.full_name, u.email, a.created_at FROM care_assignments a JOIN users u ON u.id = a.doctor_id "
               "WHERE a.patient_id = ? ORDER BY u.full_name", uid()),
        available=q("SELECT id, full_name FROM users WHERE role = 'doctor' AND is_active = 1 AND id NOT IN "
                    "(SELECT doctor_id FROM care_assignments WHERE patient_id = ?) ORDER BY full_name", uid()),
        notes=q("SELECT * FROM comments WHERE patient_id = ? ORDER BY id DESC LIMIT 60", uid()))


@bp.route("/care-team/add", methods=["POST"])
@patient_only
def care_team_add():
    doctor = q1("SELECT id, full_name FROM users WHERE id = ? AND role = 'doctor' AND is_active = 1",
                to_int(request.form.get("doctor_id")))
    if not doctor:
        flash("Choose a doctor from the list.", "error")
    else:
        ex("INSERT OR IGNORE INTO care_assignments (patient_id, doctor_id, assigned_by) VALUES (?, ?, ?)",
           uid(), doctor["id"], uid())
        audit("care.grant", f"user:{doctor['id']}", "patient gave the doctor access")
        flash(f"{doctor['full_name']} can now see your records.", "success")
    return redirect(url_for("patient.care_team"))


@bp.route("/care-team/<int:assignment_id>/remove", methods=["POST"])
@patient_only
def care_team_remove(assignment_id: int):
    row = q1("SELECT * FROM care_assignments WHERE id = ? AND patient_id = ?", assignment_id, uid())
    if row:
        ex("DELETE FROM care_assignments WHERE id = ?", assignment_id)
        audit("care.revoke", f"user:{row['doctor_id']}", "patient withdrew the doctor's access")
        flash("That doctor can no longer see your records.", "success")
    return redirect(url_for("patient.care_team"))


@bp.route("/care-team/note", methods=["POST"])
@patient_only
def care_team_note():
    body = (request.form.get("body") or "").strip()
    if not body or len(body) > 2000:
        flash("Write a message of up to 2000 characters.", "error")
    else:
        ex("INSERT INTO comments (patient_id, author_id, author_name, author_role, body, created_at) VALUES (?, ?, ?, 'patient', ?, ?)",
           uid(), uid(), g.user["full_name"], body, now_str())
        flash("Your message has been added.", "success")
    return redirect(url_for("patient.care_team") + "#messages")


# =============================================================== PDF summary
def summary_response(patient_id: int) -> Response:
    pdf = build_summary(patient_id)
    return Response(pdf, mimetype="application/pdf",
                    headers={"Content-Disposition": 'attachment; filename="diacare_screening_summary.pdf"'})


@bp.route("/summary.pdf")
@patient_only
def summary_pdf():
    audit("summary.download", f"user:{uid()}")
    return summary_response(uid())
