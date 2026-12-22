"""Sign in, sign out, registration, password change and account deletion."""
from __future__ import annotations

from flask import Blueprint, current_app, flash, g, redirect, render_template, request, session, url_for
from werkzeug.exceptions import HTTPException

from .. import config, demo_hint_visible, repo
from ..db import ex, q1
from ..security import (audit, hash_password, home_endpoint, is_locked, login_required, password_problems,
                        register_failed_login, register_successful_login, sign_in, sign_out, verify_password)
from ..utils import EMAIL_RE, Form, fmt_datetime

bp = Blueprint("auth", __name__)


def _safe_next(role: str) -> str | None:
    """Where the visitor was going before they were sent to sign in: a page of this app that the
    account signing in may open, or nothing."""
    target = session.pop("next", None)
    if not isinstance(target, str) or not target.startswith("/") or target.startswith("//"):
        return None
    # Browsers treat "\" like "/" and drop tabs and line breaks, so "/\evil.example" or "/<tab>/evil.example"
    # would leave the site.
    if "\\" in target or any(ord(ch) < 32 or ord(ch) == 127 for ch in target):
        return None
    try:
        endpoint, _ = current_app.url_map.bind("").match(target.split("?")[0], method="GET")
    except HTTPException:
        return None
    # Somebody else's last page (a doctor's, on a shared computer) would only greet a patient with "no access".
    area = endpoint.split(".")[0]
    if area in ("patient", "doctor", "admin") and area != role:
        return None
    return target


@bp.route("/login", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(url_for(home_endpoint(g.user["role"])))
    email = ""
    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password") or ""
        user = q1("SELECT * FROM users WHERE email = ?", email) if email else None
        if user and is_locked(user):
            verify_password(None, password)
            audit("login.blocked", f"user:{user['id']}", "account locked", actor=user)
            flash(f"This account is locked after too many wrong passwords. Try again after "
                  f"{fmt_datetime(user['locked_until'])}, or ask an administrator to unlock it.", "error")
        elif user and user["is_active"] and verify_password(user["password_hash"], password):
            register_successful_login(user)
            target = _safe_next(user["role"])       # read it first: signing in starts a fresh session
            sign_in(user)
            audit("login.success", f"user:{user['id']}", actor=user)
            return redirect(target or url_for(home_endpoint(user["role"])))
        else:
            if not user or not user["is_active"]:
                # Same effort as a real check, so timing does not show which addresses have (deactivated) accounts.
                verify_password(None, password)
            elif register_failed_login(user):
                audit("login.locked", f"user:{user['id']}", f"locked for {config.LOCKOUT_MINUTES} minutes", actor=user)
            else:
                audit("login.failed", f"user:{user['id']}", actor=user)
            flash("The e-mail address or password is not correct.", "error")
    return render_template("auth/login.html", email=email, demo=demo_hint_visible(),
                           demo_accounts=config.DEMO_ACCOUNTS, demo_password=config.DEMO_PASSWORD)


@bp.route("/logout", methods=["POST"])
def logout():
    if g.user:
        audit("logout", f"user:{g.user['id']}")
        # The sign-in state lives in the cookie, so deleting the cookie alone would leave a copy of it
        # usable. Raising the version makes every existing cookie for this account worthless.
        ex("UPDATE users SET session_version = session_version + 1 WHERE id = ?", g.user["id"])
    sign_out()
    flash("You have signed out.", "success")
    return redirect(url_for("auth.login"))


@bp.route("/register", methods=["GET", "POST"])
def register():
    if g.user:
        return redirect(url_for(home_endpoint(g.user["role"])))
    form = Form(request.form)
    if request.method == "POST":
        name = form.text("full_name", "Your name", required=True, max_len=80)
        email = (form.text("email", "E-mail address", required=True, max_len=190) or "").lower()
        password = request.form.get("password") or ""
        if email and not EMAIL_RE.match(email):
            form.error("email", "Enter an e-mail address like name@example.com.")
        problems = password_problems(password, email)
        if problems:
            form.error("password", " ".join(problems))
        if password != (request.form.get("confirm") or ""):
            form.error("confirm", "The two passwords are not the same.")
        if not request.form.get("consent"):
            form.error("consent", "Please confirm that you understand this is a screening aid.")
        if form.ok and q1("SELECT 1 FROM users WHERE email = ?", email):
            form.error("email", "An account with this e-mail address already exists. Sign in instead.")
        if form.ok:
            uid = ex("INSERT INTO users (email, password_hash, full_name, role) VALUES (?, ?, ?, 'patient')",
                     email, hash_password(password), name).lastrowid
            user = q1("SELECT * FROM users WHERE id = ?", uid)
            repo.get_profile(uid)
            sign_in(user)
            audit("account.register", f"user:{uid}", actor=user)
            flash("Your account is ready. Start by filling in your profile.", "success")
            return redirect(url_for("patient.profile"))
    return render_template("auth/register.html", errors=form.errors, values=request.form,
                           min_length=config.PASSWORD_MIN_LENGTH)


@bp.route("/forgot-password")
def forgot_password():
    return render_template("auth/forgot.html")


@bp.route("/account", methods=["GET", "POST"])
@login_required
def account():
    form = Form(request.form)
    if request.method == "POST":
        current = request.form.get("current_password") or ""
        new = request.form.get("new_password") or ""
        if not verify_password(g.user["password_hash"], current):
            form.error("current_password", "That is not your current password.")
        problems = password_problems(new, g.user["email"])
        if problems:
            form.error("new_password", " ".join(problems))
        elif new == current:
            form.error("new_password", "Choose a password that is different from the current one.")
        if new != (request.form.get("confirm") or ""):
            form.error("confirm", "The two passwords are not the same.")
        if form.ok:
            # Raising session_version signs out every other browser that is still signed in.
            ex("UPDATE users SET password_hash = ?, must_change_password = 0, session_version = session_version + 1 "
               "WHERE id = ?", hash_password(new), g.user["id"])
            user = q1("SELECT * FROM users WHERE id = ?", g.user["id"])
            sign_in(user)
            audit("account.password_change", f"user:{user['id']}", actor=user)
            flash("Your password has been changed. Other devices have been signed out.", "success")
            return redirect(url_for("auth.account"))
    return render_template("auth/account.html", errors=form.errors)


@bp.route("/account/delete", methods=["POST"])
@login_required
def delete_account():
    if g.user["role"] != "patient":
        flash("Doctor and administrator accounts are removed by an administrator.", "error")
        return redirect(url_for("auth.account"))
    if not verify_password(g.user["password_hash"], request.form.get("password") or ""):
        flash("The password was not correct, so nothing was deleted.", "error")
        return redirect(url_for("auth.account"))
    uid = g.user["id"]
    audit("account.delete", f"user:{uid}", "deleted by the account holder")
    ex("UPDATE audit_log SET actor_label = 'deleted patient account' WHERE actor_id = ?", uid)
    repo.delete_patient_files(uid)
    ex("DELETE FROM users WHERE id = ?", uid)
    sign_out()
    flash("Your account and all of your data have been deleted.", "success")
    return redirect(url_for("auth.login"))
