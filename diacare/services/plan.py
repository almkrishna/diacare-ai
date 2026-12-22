"""Keeps a patient's stored recommendations and daily tasks in step with the rules."""
from __future__ import annotations

import json
from datetime import date

from .. import repo
from ..db import ex, q
from ..utils import now_str
from . import recommender
from .clinical import bmi_band
from .ml_model import RISK_LABELS


def build_context(patient_id: int) -> dict:
    profile = repo.get_profile(patient_id)
    bmi_value = repo.current_bmi(patient_id, profile)
    ml_row = repo.latest_screening(patient_id, "ml")
    ml = None
    if ml_row:
        ml = {"risk_level": ml_row["risk_level"], "probability": ml_row["probability"],
              "risk_label": RISK_LABELS.get(ml_row["risk_level"], ml_row["risk_level"])}
    return {
        "clinical": repo.assessment(patient_id, profile),
        "ml": ml,
        "bmi": bmi_value,
        "bmi_band": bmi_band(bmi_value),
        "weight": repo.current_weight(patient_id, profile),
        "stats": repo.lifestyle_stats(patient_id, 7),
        "activity_goal": profile["activity_goal_min"],
        "sleep_goal": profile["sleep_goal_hours"],
        "diet_type": profile["diet_type"],
        "preferred_activity": profile["preferred_activity"],
        "foods_to_avoid": profile["foods_to_avoid"],
        "family_history": profile["family_history"],
        "known_condition": profile["known_condition"],
    }


def refresh(patient_id: int) -> None:
    """Run the rules and store the result.

    A recommendation whose rule and clinical state are unchanged keeps its row, and with it the
    doctor's review. Wording a doctor has edited is never overwritten.
    """
    new = recommender.build(build_context(patient_id))
    existing = {r["rule_code"]: r for r in
                q("SELECT * FROM recommendations WHERE patient_id = ? AND status = 'active'", patient_id)}
    for rec in new:
        old = existing.pop(rec.rule_code, None)
        tasks_json = json.dumps(rec.tasks)
        if old and old["fingerprint"] == rec.fingerprint:
            if old["review_status"] == "edited":
                ex("UPDATE recommendations SET rationale = ?, tasks_json = ?, priority = ? WHERE id = ?",
                   rec.rationale, tasks_json, rec.priority, old["id"])
            else:
                ex("UPDATE recommendations SET title = ?, body = ?, rationale = ?, tasks_json = ?, priority = ?, "
                   "category = ? WHERE id = ?",
                   rec.title, rec.body, rec.rationale, tasks_json, rec.priority, rec.category, old["id"])
            continue
        if old:
            ex("UPDATE recommendations SET status = 'superseded' WHERE id = ?", old["id"])
        ex("INSERT INTO recommendations (patient_id, rule_code, fingerprint, category, priority, title, body, "
           "rationale, tasks_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
           patient_id, rec.rule_code, rec.fingerprint, rec.category, rec.priority, rec.title, rec.body,
           rec.rationale, tasks_json, now_str())
    for old in existing.values():
        ex("UPDATE recommendations SET status = 'superseded' WHERE id = ?", old["id"])
    ensure_tasks(patient_id)


def active_recommendations(patient_id: int, include_rejected: bool = False) -> list:
    sql = "SELECT * FROM recommendations WHERE patient_id = ? AND status = 'active'"
    if not include_rejected:
        sql += " AND review_status != 'rejected'"
    return q(sql + " ORDER BY priority, id", patient_id)


def ensure_tasks(patient_id: int, day: date | None = None) -> None:
    """Create today's tasks from the active recommendations a doctor has not rejected."""
    day = day or date.today()
    wanted: dict[str, dict] = {}
    for rec in active_recommendations(patient_id):
        for task in json.loads(rec["tasks_json"] or "[]"):
            if "weekdays" in task and day.weekday() not in task["weekdays"]:
                continue
            wanted.setdefault(task["code"], task)
    iso = day.isoformat()
    for task in wanted.values():
        ex("INSERT INTO daily_tasks (patient_id, task_date, task_code, title, category) VALUES (?, ?, ?, ?, ?) "
           "ON CONFLICT (patient_id, task_date, task_code) DO UPDATE SET title = excluded.title",
           patient_id, iso, task["code"], task["title"], task["category"])
    for row in q("SELECT id, task_code FROM daily_tasks WHERE patient_id = ? AND task_date = ? AND done = 0", patient_id, iso):
        if row["task_code"] not in wanted:
            ex("DELETE FROM daily_tasks WHERE id = ?", row["id"])


def tasks_for(patient_id: int, day: date | None = None) -> list:
    return q("SELECT * FROM daily_tasks WHERE patient_id = ? AND task_date = ? ORDER BY done, id",
             patient_id, (day or date.today()).isoformat())
