"""Administrator pages: users, care assignments, audit log and system status."""
from __future__ import annotations

import importlib.metadata
import importlib.util
import platform
import sqlite3
from pathlib import Path

from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, url_for

from .. import config, repo
from ..db import ex, q, q1, scalar
from ..security import audit, hash_password, password_problems, role_required, temporary_password
from ..services import extraction
from ..services.clinical import thresholds
from ..services.ml_model import ModelNotAvailable, get_model
from ..utils import EMAIL_RE, Form, to_int

bp = Blueprint("admin", __name__, url_prefix="/admin")
admin_only = role_required("admin")
PAGE = 50


def _folder_size(path: Path) -> int:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) if path.exists() else 0


def _version(package: str) -> str | None:
    try:
        return importlib.metadata.version(package)
    except importlib.metadata.PackageNotFoundError:
        return None


def system_status() -> dict:
    try:
        model = get_model(config.MODEL_PATH)
        model_info = {"ok": True, "version": model.version, "training": model.spec.get("training", {})}
    except ModelNotAvailable as exc:
        model_info = {"ok": False, "problem": str(exc)}
    db_path = Path(current_app.config["DATABASE"])
    return {
        "model": model_info,
        "thresholds_version": thresholds()["version"],
        "ocr": extraction.ocr_status(),
        "db_bytes": db_path.stat().st_size if db_path.exists() else 0,
        "upload_bytes": _folder_size(Path(current_app.config["UPLOAD_DIR"])),
        "data_dir": current_app.config["DATA_DIR"],
        "python": platform.python_version(),
        "sqlite": sqlite3.sqlite_version,
        "packages": {name: _version(name) for name in ("flask", "waitress", "pypdf", "fpdf2", "scikit-learn")},
        "fhir_url": config.fhir_base_url(),
    }


@bp.route("")
@admin_only
def overview():
    counts = {r["role"]: r["n"] for r in q("SELECT role, COUNT(*) AS n FROM users GROUP BY role")}
    return render_template(
        "admin/overview.html", counts=counts, status=system_status(),
        totals={
            "reports": scalar("SELECT COUNT(*) FROM reports"),
            "unconfirmed": scalar("SELECT COUNT(*) FROM reports WHERE status = 'needs_review'"),
            "screenings": scalar("SELECT COUNT(*) FROM screenings"),
            "pending_reviews": scalar("SELECT COUNT(*) FROM recommendations WHERE status = 'active' AND review_status = 'pending'"),
            "unassigned": scalar("SELECT COUNT(*) FROM users u WHERE role = 'patient' AND NOT EXISTS "
                                 "(SELECT 1 FROM care_assignments a WHERE a.patient_id = u.id)"),
            "locked": scalar("SELECT COUNT(*) FROM users WHERE locked_until > datetime('now', 'localtime')"),
        },
        demo_users=scalar("SELECT COUNT(*) FROM users WHERE is_demo = 1"),
        recent=q("SELECT * FROM audit_log ORDER BY id DESC LIMIT 8"))


# ---------------------------------------------------------------- users
@bp.route("/users", methods=["GET", "POST"])
@admin_only
def users():
    form = Form(request.form)
    if request.method == "POST":
        name = form.text("full_name", "Name", required=True, max_len=80)
        email = (form.text("email", "E-mail address", required=True, max_len=190) or "").lower()
        role = form.choice("role", "Role", ("patient", "doctor", "admin"), required=True)
        password = request.form.get("password") or ""
        if email and not EMAIL_RE.match(email):
            form.error("email", "Enter an e-mail address like name@example.com.")
        if password:
            problems = password_problems(password, email)
            if problems:
                form.error("password", " ".join(problems))
        if form.ok and q1("SELECT 1 FROM users WHERE email = ?", email):
            form.error("email", "An account with this e-mail address already exists.")
        if form.ok:
            generated = not password
            password = password or temporary_password()
            new_id = ex("INSERT INTO users (email, password_hash, full_name, role, must_change_password) VALUES (?, ?, ?, ?, 1)",
                        email, hash_password(password), name, role).lastrowid
            if role == "patient":
                repo.get_profile(new_id)
            audit("admin.user_create", f"user:{new_id}", f"role {role}")
            message = f"Account created for {name}."
            if generated:
                message += f" Temporary password: {password}  (shown once; they must change it when they first sign in)"
            flash(message, "success")
            return redirect(url_for("admin.users"))
    term = (request.args.get("q") or "").strip()[:60]
    role_filter = request.args.get("role") if request.args.get("role") in ("patient", "doctor", "admin") else ""
    sql, params = "SELECT * FROM users WHERE 1 = 1", []
    if term:
        like = "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        sql += " AND (full_name LIKE ? ESCAPE '\\' OR email LIKE ? ESCAPE '\\')"
        params += [like, like]
    if role_filter:
        sql += " AND role = ?"
        params.append(role_filter)
    return render_template("admin/users.html", people=q(sql + " ORDER BY role, full_name LIMIT 300", *params),
                           term=term, role_filter=role_filter, errors=form.errors, values=request.form)


def _target(user_id: int):
    user = q1("SELECT * FROM users WHERE id = ?", user_id)
    if not user:
        abort(404)
    return user


def _other_active_admins(user_id: int) -> int:
    return scalar("SELECT COUNT(*) FROM users WHERE role = 'admin' AND is_active = 1 AND id != ?", user_id)


@bp.route("/users/<int:user_id>")
@admin_only
def user(user_id: int):
    person = _target(user_id)
    return render_template(
        "admin/user.html", person=person, is_self=person["id"] == g.user["id"],
        assignments=q("SELECT a.id, p.full_name AS patient, d.full_name AS doctor FROM care_assignments a "
                      "JOIN users p ON p.id = a.patient_id JOIN users d ON d.id = a.doctor_id "
                      "WHERE a.patient_id = ? OR a.doctor_id = ? ORDER BY p.full_name", user_id, user_id),
        activity=q("SELECT * FROM audit_log WHERE actor_id = ? ORDER BY id DESC LIMIT 15", user_id))


@bp.route("/users/<int:user_id>/<action>", methods=["POST"])
@admin_only
def user_action(user_id: int, action: str):
    person = _target(user_id)
    back = redirect(url_for("admin.user", user_id=user_id))
    is_self = person["id"] == g.user["id"]
    if action == "toggle":
        if is_self:
            flash("You cannot deactivate your own account.", "error")
        elif person["is_active"] and person["role"] == "admin" and not _other_active_admins(user_id):
            flash("This is the only active administrator, so it cannot be deactivated.", "error")
        else:
            ex("UPDATE users SET is_active = ?, session_version = session_version + 1 WHERE id = ?",
               0 if person["is_active"] else 1, user_id)
            audit("admin.user_deactivate" if person["is_active"] else "admin.user_activate", f"user:{user_id}")
            flash("The account has been " + ("deactivated and signed out." if person["is_active"] else "activated."), "success")
    elif action == "unlock":
        ex("UPDATE users SET failed_logins = 0, locked_until = NULL WHERE id = ?", user_id)
        audit("admin.user_unlock", f"user:{user_id}")
        flash("The account has been unlocked.", "success")
    elif action == "reset-password":
        if is_self:
            # Resetting signs the account out, and the message carrying the temporary password would be
            # lost with the session: the administrator would be locked out of their own account.
            flash("Change your own password on the Account page.", "error")
            return back
        password = temporary_password()
        ex("UPDATE users SET password_hash = ?, must_change_password = 1, failed_logins = 0, locked_until = NULL, "
           "session_version = session_version + 1 WHERE id = ?", hash_password(password), user_id)
        audit("admin.password_reset", f"user:{user_id}")
        flash(f"Temporary password for {person['full_name']}: {password}  (shown once; they must change it when they sign in)",
              "success")
    elif action == "delete":
        if is_self:
            flash("You cannot delete your own account.", "error")
        elif person["role"] == "admin" and person["is_active"] and not _other_active_admins(user_id):
            flash("This is the only active administrator, so it cannot be deleted.", "error")
        else:
            audit("admin.user_delete", f"user:{user_id}", f"role {person['role']}")
            ex("UPDATE audit_log SET actor_label = ? WHERE actor_id = ?", f"deleted {person['role']} account", user_id)
            repo.delete_patient_files(user_id)
            ex("DELETE FROM users WHERE id = ?", user_id)
            flash(f"{person['full_name']}'s account and data have been deleted.", "success")
            return redirect(url_for("admin.users"))
    else:
        abort(404)
    return back


# ---------------------------------------------------------------- care assignments
@bp.route("/assignments", methods=["GET", "POST"])
@admin_only
def assignments():
    if request.method == "POST":
        patient = q1("SELECT id, full_name FROM users WHERE id = ? AND role = 'patient'", to_int(request.form.get("patient_id")))
        doctor = q1("SELECT id, full_name FROM users WHERE id = ? AND role = 'doctor'", to_int(request.form.get("doctor_id")))
        if not patient or not doctor:
            flash("Choose both a patient and a doctor.", "error")
        elif repo.doctor_can_access(doctor["id"], patient["id"]):
            flash(f"{doctor['full_name']} is already assigned to {patient['full_name']}.", "info")
        else:
            ex("INSERT OR IGNORE INTO care_assignments (patient_id, doctor_id, assigned_by) VALUES (?, ?, ?)",
               patient["id"], doctor["id"], g.user["id"])
            audit("admin.assign", f"user:{patient['id']}", f"doctor {doctor['id']}")
            flash(f"{doctor['full_name']} can now see {patient['full_name']}'s records.", "success")
        return redirect(url_for("admin.assignments"))
    return render_template(
        "admin/assignments.html",
        rows=q("SELECT a.id, a.created_at, p.full_name AS patient, p.id AS patient_id, d.full_name AS doctor, d.id AS doctor_id, "
               "(SELECT role FROM users WHERE id = a.assigned_by) AS by_role FROM care_assignments a "
               "JOIN users p ON p.id = a.patient_id JOIN users d ON d.id = a.doctor_id ORDER BY d.full_name, p.full_name"),
        patients=q("SELECT id, full_name, email FROM users WHERE role = 'patient' AND is_active = 1 ORDER BY full_name"),
        doctors=q("SELECT id, full_name, email FROM users WHERE role = 'doctor' AND is_active = 1 ORDER BY full_name"))


@bp.route("/assignments/<int:assignment_id>/remove", methods=["POST"])
@admin_only
def assignment_remove(assignment_id: int):
    row = q1("SELECT * FROM care_assignments WHERE id = ?", assignment_id)
    if row:
        ex("DELETE FROM care_assignments WHERE id = ?", assignment_id)
        audit("admin.unassign", f"user:{row['patient_id']}", f"doctor {row['doctor_id']}")
        flash("The assignment has been removed.", "success")
    return redirect(url_for("admin.assignments"))


# ---------------------------------------------------------------- audit log
@bp.route("/audit")
@admin_only
def audit_log():
    page = to_int(request.args.get("page"), default=1, lo=1, hi=1_000_000)
    action = (request.args.get("action") or "").strip()[:40]
    who = (request.args.get("who") or "").strip()[:60]
    where, params = "WHERE 1 = 1", []
    if action:
        where += " AND action LIKE ? ESCAPE '\\'"
        params.append(action.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
    if who:
        where += " AND actor_label LIKE ? ESCAPE '\\'"
        params.append("%" + who.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
    total = scalar(f"SELECT COUNT(*) FROM audit_log {where}", *params)
    rows = q(f"SELECT * FROM audit_log {where} ORDER BY id DESC LIMIT ? OFFSET ?", *params, PAGE, (page - 1) * PAGE)
    return render_template("admin/audit.html", rows=rows, page=page, pages=max(1, -(-total // PAGE)), total=total,
                           action=action, who=who,
                           groups=[r[0] for r in q("SELECT DISTINCT substr(action, 1, instr(action || '.', '.') - 1) FROM audit_log ORDER BY 1")])


@bp.route("/demo/remove", methods=["POST"])
@admin_only
def remove_demo():
    removed = 0
    for person in q("SELECT * FROM users WHERE is_demo = 1 AND id != ?", g.user["id"]):
        repo.delete_patient_files(person["id"])
        ex("DELETE FROM users WHERE id = ?", person["id"])
        removed += 1
    audit("admin.demo_remove", None, f"{removed} demo accounts")
    kept = " Your own demo administrator account was kept; create a real one, then delete it." if g.user["is_demo"] else ""
    flash(f"{removed} demo account{'s' if removed != 1 else ''} and their data have been removed.{kept}", "success")
    return redirect(url_for("admin.overview"))
