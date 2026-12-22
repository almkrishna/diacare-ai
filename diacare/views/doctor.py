"""Doctor pages: the patients assigned to this doctor, review of recommendations, notes.

A doctor can only open patients linked to them by a care assignment. Anything else answers
"not found", so the app does not reveal which accounts exist. Every record view is audited.
"""
from __future__ import annotations

import json

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .. import repo
from ..db import ex, q, q1, scalar
from ..security import audit, role_required
from ..services import charts, plan
from ..services.clinical import SEVERITY
from ..services.labs import TESTS
from ..utils import days_ago, now_str
from .patient import explanation_chart, glucose_view, serve_report_file, summary_response

bp = Blueprint("doctor", __name__, url_prefix="/doctor")
doctor_only = role_required("doctor")


def _patient(patient_id: int):
    if not repo.doctor_can_access(g.user["id"], patient_id):
        abort(404)
    user = q1("SELECT * FROM users WHERE id = ? AND role = 'patient'", patient_id)
    if not user:
        abort(404)
    return user


@bp.route("")
@doctor_only
def patients():
    term = (request.args.get("q") or "").strip()[:60]
    sql = ("SELECT u.id, u.full_name, u.email FROM care_assignments a JOIN users u ON u.id = a.patient_id "
           "WHERE a.doctor_id = ? AND u.is_active = 1")
    params = [g.user["id"]]
    if term:
        sql += " AND u.full_name LIKE ? ESCAPE '\\'"
        params.append("%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
    people = []
    for row in q(sql + " ORDER BY u.full_name", *params):
        pid = row["id"]
        plan.refresh(pid)
        profile = repo.get_profile(pid)
        clinical = repo.assessment(pid, profile)
        people.append({
            "id": pid, "name": row["full_name"], "email": row["email"],
            "age": repo.patient_age(profile), "sex": profile["sex"],
            "clinical": clinical, "ml": repo.latest_screening(pid, "ml"),
            "bmi": repo.current_bmi(pid, profile),
            "pending": scalar("SELECT COUNT(*) FROM recommendations WHERE patient_id = ? AND status = 'active' "
                              "AND review_status = 'pending'", pid),
            "unconfirmed": scalar("SELECT COUNT(*) FROM reports WHERE patient_id = ? AND status = 'needs_review'", pid),
        })
    people.sort(key=lambda p: (-SEVERITY[p["clinical"]["category"]], -p["pending"], p["name"].lower()))
    return render_template("doctor/patients.html", people=people, term=term)


@bp.route("/patients/<int:patient_id>")
@doctor_only
def patient(patient_id: int):
    user = _patient(patient_id)
    plan.refresh(patient_id)
    profile = repo.get_profile(patient_id)
    ml = repo.latest_screening(patient_id, "ml")
    result = json.loads(ml["result_json"]) if ml else None
    weights = q("SELECT logged_on, weight_kg FROM weight_logs WHERE patient_id = ? AND logged_on >= ? ORDER BY logged_on",
                patient_id, days_ago(90))
    weight_chart = None
    if len(weights) >= 2:
        weight_chart = charts.line([w["logged_on"] for w in weights],
                                   [{"name": "Weight", "values": [w["weight_kg"] for w in weights]}],
                                   unit="kg", end_label=True)
    series = repo.daily_series(patient_id, 30)
    audit("doctor.view_patient", f"user:{patient_id}")
    return render_template(
        "doctor/patient.html", patient=user, profile=profile, age=repo.patient_age(profile),
        bmi=repo.current_bmi(patient_id, profile), weight=repo.current_weight(patient_id, profile),
        clinical=repo.assessment(patient_id, profile), ml=ml, result=result,
        ml_chart=explanation_chart(result) if result else None,
        labs=q("SELECT * FROM lab_values WHERE patient_id = ? AND verified = 1 ORDER BY measured_on DESC, id DESC LIMIT 40", patient_id),
        reports=q("SELECT * FROM reports WHERE patient_id = ? ORDER BY id DESC LIMIT 20", patient_id),
        tests=TESTS, week=repo.lifestyle_stats(patient_id, 7), month=repo.lifestyle_stats(patient_id, 30),
        weight_chart=weight_chart,
        activity_chart=charts.columns(series["dates"], series["activity"], name="Activity", unit="min"),
        glucose=glucose_view(patient_id, 14),
        recs=plan.active_recommendations(patient_id, include_rejected=True), categories=plan.recommender.CATEGORIES,
        notes=q("SELECT * FROM comments WHERE patient_id = ? ORDER BY id DESC LIMIT 60", patient_id),
        history=q("SELECT * FROM screenings WHERE patient_id = ? ORDER BY id DESC LIMIT 15", patient_id))


@bp.route("/patients/<int:patient_id>/recommendations/<int:rec_id>", methods=["POST"])
@doctor_only
def review(patient_id: int, rec_id: int):
    _patient(patient_id)
    rec = q1("SELECT * FROM recommendations WHERE id = ? AND patient_id = ? AND status = 'active'", rec_id, patient_id)
    if not rec:
        abort(404)
    action = request.form.get("action")
    note = (request.form.get("note") or "").strip()[:1000] or None
    title, body = rec["title"], rec["body"]
    if action == "approve":
        status = "approved"
    elif action == "reject":
        status = "rejected"
        if not note:
            flash("Add a short note saying why the recommendation does not apply.", "error")
            return redirect(url_for("doctor.patient", patient_id=patient_id) + f"#rec-{rec_id}")
    elif action == "edit":
        status = "edited"
        title = (request.form.get("title") or "").strip()[:160]
        body = (request.form.get("body") or "").strip()[:2000]
        if not title or not body:
            flash("An edited recommendation needs both a title and a text.", "error")
            return redirect(url_for("doctor.patient", patient_id=patient_id) + f"#rec-{rec_id}")
    else:
        abort(400)
    ex("UPDATE recommendations SET review_status = ?, title = ?, body = ?, doctor_note = ?, reviewed_by = ?, "
       "reviewer_name = ?, reviewed_at = ? WHERE id = ?",
       status, title, body, note, g.user["id"], g.user["full_name"], now_str(), rec_id)
    plan.ensure_tasks(patient_id)
    audit("recommendation." + status, f"recommendation:{rec_id}", f"patient {patient_id}, rule {rec['rule_code']}")
    flash({"approved": "Recommendation approved.", "rejected": "Recommendation withdrawn for this patient.",
           "edited": "Your wording has been saved and is now what the patient sees."}[status], "success")
    return redirect(url_for("doctor.patient", patient_id=patient_id) + "#recommendations")


@bp.route("/patients/<int:patient_id>/note", methods=["POST"])
@doctor_only
def note(patient_id: int):
    _patient(patient_id)
    body = (request.form.get("body") or "").strip()
    if not body or len(body) > 2000:
        flash("Write a note of up to 2000 characters.", "error")
    else:
        ex("INSERT INTO comments (patient_id, author_id, author_name, author_role, body, created_at) "
           "VALUES (?, ?, ?, 'doctor', ?, ?)", patient_id, g.user["id"], g.user["full_name"], body, now_str())
        audit("doctor.note", f"user:{patient_id}")
        flash("Your note has been added. The patient can see it.", "success")
    return redirect(url_for("doctor.patient", patient_id=patient_id) + "#notes")


@bp.route("/patients/<int:patient_id>/reports/<int:report_id>/file")
@doctor_only
def report_file(patient_id: int, report_id: int):
    _patient(patient_id)
    report = q1("SELECT * FROM reports WHERE id = ? AND patient_id = ?", report_id, patient_id)
    if not report:
        abort(404)
    audit("doctor.view_report", f"report:{report_id}", f"patient {patient_id}")
    return serve_report_file(report)


@bp.route("/patients/<int:patient_id>/summary.pdf")
@doctor_only
def summary_pdf(patient_id: int):
    _patient(patient_id)
    audit("doctor.summary_download", f"user:{patient_id}")
    return summary_response(patient_id)
