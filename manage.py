r"""DiaCare AI maintenance commands.   Usage:  scripts\manage.bat <command>   (or  python manage.py <command>)

  init              create the database if it does not exist (safe to repeat)
  seed-demo         add the synthetic demo accounts and their data
  remove-demo       delete the demo accounts and their data
  create-user       create an account:  create-user --role admin --email a@b.org --name "A B"
  reset-password    set a new password: reset-password --email a@b.org
  retention         delete old audit entries, stale unconfirmed uploads and orphaned files
  make-samples      regenerate the sample lab report PDF in the samples folder
  status            show what this installation has
"""
from __future__ import annotations

import argparse
import getpass
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from diacare import config, create_app
from diacare.db import ex, q, q1, scalar
from diacare.security import hash_password, password_problems, temporary_password
from diacare.utils import EMAIL_RE


def someone_can_type() -> bool:
    """True when the command runs in a console window where a person can answer a question."""
    try:
        if not sys.stdin or not sys.stdin.isatty():
            return False
        if os.name == "nt":
            # On Windows the NUL device (scripts\manage.bat ... < NUL) also claims to be a terminal; a real console has a mode.
            import ctypes
            import msvcrt
            handle = ctypes.c_void_p(msvcrt.get_osfhandle(sys.stdin.fileno()))
            return bool(ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(ctypes.c_ulong())))
        return True
    except (OSError, ValueError, AttributeError):
        return False


def ask_password(email: str, given: str | None) -> tuple[str, bool]:
    """Return (password, was_generated)."""
    if given is not None:
        problems = password_problems(given, email)
        if problems:
            sys.exit("Password not accepted: " + " ".join(problems))
        return given, False
    if someone_can_type():
        first = getpass.getpass("Password (leave empty to generate one): ")
        if first:
            problems = password_problems(first, email)
            if problems:
                sys.exit("Password not accepted: " + " ".join(problems))
            if getpass.getpass("Repeat the password: ") != first:
                sys.exit("The two passwords are not the same.")
            return first, False
    return temporary_password(), True


def cmd_init(app, args):
    print(f"Database ready: {app.config['DATABASE']}")


def cmd_seed_demo(app, args):
    from diacare.demo import seed_demo
    if seed_demo(app.config["UPLOAD_DIR"]):
        print("Demo data created. Sign in with any of these (password: %s)" % config.DEMO_PASSWORD)
        for email, role in config.DEMO_ACCOUNTS:
            print(f"   {role:<8} {email}")
    else:
        print("Demo accounts already exist; nothing changed.")


def cmd_remove_demo(app, args):
    from diacare.demo import remove_demo
    print(f"Removed {remove_demo()} demo account(s).")


def cmd_create_user(app, args):
    email = args.email.strip().lower()
    if not EMAIL_RE.match(email):
        sys.exit("That does not look like an e-mail address.")
    if q1("SELECT 1 FROM users WHERE email = ?", email):
        sys.exit("An account with this e-mail address already exists.")
    if not args.name.strip():
        sys.exit("Give the person's name, for example --name \"Asha Rao\".")
    password, generated = ask_password(email, args.password)
    uid = ex("INSERT INTO users (email, password_hash, full_name, role, must_change_password) VALUES (?, ?, ?, ?, ?)",
             email, hash_password(password), args.name.strip()[:80], args.role, 1 if generated else 0).lastrowid
    if args.role == "patient":
        ex("INSERT OR IGNORE INTO patient_profiles (user_id) VALUES (?)", uid)
    print(f"Created {args.role} account for {email}.")
    if generated:
        print(f"Temporary password: {password}   (must be changed at first sign-in)")


def cmd_reset_password(app, args):
    email = args.email.strip().lower()
    user = q1("SELECT * FROM users WHERE email = ?", email)
    if not user:
        sys.exit("No account has that e-mail address.")
    password, generated = ask_password(email, args.password)
    ex("UPDATE users SET password_hash = ?, must_change_password = ?, failed_logins = 0, locked_until = NULL, "
       "is_active = 1, session_version = session_version + 1 WHERE id = ?",
       hash_password(password), 1 if generated else 0, user["id"])
    print(f"Password reset for {email}. The account is unlocked and active.")
    if generated:
        print(f"Temporary password: {password}   (must be changed at first sign-in)")


def cmd_retention(app, args):
    if min(args.audit_days, args.unconfirmed_days, args.cgm_days) < 0:
        sys.exit("The number of days cannot be negative.")
    audit_cut = (datetime.now() - timedelta(days=args.audit_days)).strftime("%Y-%m-%d %H:%M:%S")
    upload_cut = (datetime.now() - timedelta(days=args.unconfirmed_days)).strftime("%Y-%m-%d %H:%M:%S")
    cgm_cut = (datetime.now() - timedelta(days=args.cgm_days)).strftime("%Y-%m-%d %H:%M:%S")
    uploads = Path(app.config["UPLOAD_DIR"])
    stale = q("SELECT id, patient_id, stored_name FROM reports WHERE status = 'needs_review' AND uploaded_at < ?", upload_cut)
    referenced = {(str(r["patient_id"]), r["stored_name"]) for r in q("SELECT patient_id, stored_name FROM reports WHERE stored_name IS NOT NULL")}
    referenced -= {(str(r["patient_id"]), r["stored_name"]) for r in stale}
    orphans = [f for f in uploads.glob("*/*") if f.is_file() and (f.parent.name, f.name) not in referenced]
    counts = {
        "audit entries older than %d days" % args.audit_days: scalar("SELECT COUNT(*) FROM audit_log WHERE ts < ?", audit_cut),
        "unconfirmed reports older than %d days" % args.unconfirmed_days: len(stale),
        "sensor readings older than %d days" % args.cgm_days: scalar("SELECT COUNT(*) FROM cgm_readings WHERE ts < ?", cgm_cut),
        "superseded recommendations older than %d days" % args.audit_days:
            scalar("SELECT COUNT(*) FROM recommendations WHERE status = 'superseded' AND created_at < ?", audit_cut),
        "files with no report record": len(orphans),
    }
    for label, n in counts.items():
        print(f"  {n:>6}  {label}")
    if args.dry_run:
        print("Dry run: nothing was deleted.")
        return
    ex("DELETE FROM audit_log WHERE ts < ?", audit_cut)
    for r in stale:
        ex("DELETE FROM reports WHERE id = ?", r["id"])
    ex("DELETE FROM cgm_readings WHERE ts < ?", cgm_cut)
    ex("DELETE FROM recommendations WHERE status = 'superseded' AND created_at < ?", audit_cut)
    for f in orphans:
        f.unlink(missing_ok=True)
    print("Deleted.")


def cmd_make_samples(app, args):
    from diacare.demo import sample_report_pdf
    target = config.BASE_DIR / "samples" / "sample_lab_report_synthetic.pdf"
    target.parent.mkdir(exist_ok=True)
    target.write_bytes(sample_report_pdf(date.today() - timedelta(days=8)))
    print(f"Wrote {target}")


def cmd_status(app, args):
    from diacare.views.admin import system_status
    status = system_status()
    model = status["model"]
    print(f"{config.APP_NAME} {config.APP_VERSION}")
    print(f"  Data folder      {status['data_dir']}")
    print(f"  Database         {status['db_bytes'] // 1024} KB, SQLite {status['sqlite']}")
    print(f"  Users            " + ", ".join(f"{r['n']} {r['role']}" for r in q("SELECT role, COUNT(*) AS n FROM users GROUP BY role")))
    print(f"  Demo accounts    {scalar('SELECT COUNT(*) FROM users WHERE is_demo = 1')}")
    print(f"  Screening model  " + (f"version {model['version']}" if model["ok"] else "MISSING: " + model["problem"]))
    print(f"  Text recognition Windows OCR: {status['ocr']['windows'] or 'no'}; Tesseract: {status['ocr']['tesseract'] or 'no'}")
    print(f"  Python           {status['python']}; " + ", ".join(f"{k} {v or 'not installed'}" for k, v in status["packages"].items()))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", metavar="command")
    sub.add_parser("init").set_defaults(func=cmd_init)
    sub.add_parser("seed-demo").set_defaults(func=cmd_seed_demo)
    sub.add_parser("remove-demo").set_defaults(func=cmd_remove_demo)
    p = sub.add_parser("create-user")
    p.add_argument("--role", required=True, choices=["patient", "doctor", "admin"])
    p.add_argument("--email", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--password", help="omit to be asked, or to have one generated")
    p.set_defaults(func=cmd_create_user)
    p = sub.add_parser("reset-password")
    p.add_argument("--email", required=True)
    p.add_argument("--password", help="omit to be asked, or to have one generated")
    p.set_defaults(func=cmd_reset_password)
    p = sub.add_parser("retention")
    p.add_argument("--audit-days", type=int, default=365)
    p.add_argument("--unconfirmed-days", type=int, default=90)
    p.add_argument("--cgm-days", type=int, default=90)
    p.add_argument("--dry-run", action="store_true", help="only show what would be deleted")
    p.set_defaults(func=cmd_retention)
    sub.add_parser("make-samples").set_defaults(func=cmd_make_samples)
    sub.add_parser("status").set_defaults(func=cmd_status)

    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        return
    app = create_app()
    try:
        with app.app_context():
            args.func(app, args)
    except KeyboardInterrupt:
        sys.exit("\nCancelled. Nothing was changed.")


if __name__ == "__main__":
    main()
