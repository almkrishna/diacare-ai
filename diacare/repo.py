"""Shared data access used by the patient, doctor and admin pages."""
from __future__ import annotations

import json
import shutil
from datetime import date, timedelta
from pathlib import Path

from flask import current_app

from .db import ex, q, q1, scalar
from .services import clinical
from .utils import age_on, bmi, now_str


def get_profile(patient_id: int):
    ex("INSERT OR IGNORE INTO patient_profiles (user_id) VALUES (?)", patient_id)
    return q1("SELECT * FROM patient_profiles WHERE user_id = ?", patient_id)


def latest_labs(patient_id: int) -> dict:
    """Most recent confirmed value of each test."""
    rows = q("SELECT * FROM lab_values WHERE patient_id = ? AND verified = 1 ORDER BY measured_on DESC, id DESC", patient_id)
    latest: dict = {}
    for row in rows:
        latest.setdefault(row["test_code"], row)
    return latest


def current_weight(patient_id: int, profile) -> float | None:
    logged = scalar("SELECT weight_kg FROM weight_logs WHERE patient_id = ? ORDER BY logged_on DESC LIMIT 1", patient_id)
    return logged if logged is not None else profile["weight_kg"]


def current_bmi(patient_id: int, profile) -> float | None:
    return bmi(current_weight(patient_id, profile), profile["height_cm"])


def assessment(patient_id: int, profile=None) -> dict:
    profile = profile or get_profile(patient_id)
    return clinical.assess(latest_labs(patient_id), profile["sex"], current_bmi(patient_id, profile))


def latest_screening(patient_id: int, kind: str):
    return q1("SELECT * FROM screenings WHERE patient_id = ? AND kind = ? ORDER BY id DESC LIMIT 1", patient_id, kind)


def record_clinical_screening(patient_id: int) -> None:
    """Keep a history entry whenever the lab-based classification changes."""
    result = assessment(patient_id)
    snapshot = {
        "category": result["category"], "label": result["label"], "summary": result["summary"],
        "findings": [{"display": f["display"], "band": f["band"], "text": f["text"]} for f in result["findings"]],
    }
    last = latest_screening(patient_id, "clinical")
    if last and json.loads(last["result_json"]) == snapshot:
        return
    if not last and result["category"] == "insufficient":
        return
    ex("INSERT INTO screenings (patient_id, kind, risk_level, inputs_json, result_json, model_version, created_at) "
       "VALUES (?, 'clinical', ?, '{}', ?, ?, ?)",
       patient_id, result["category"], json.dumps(snapshot), "thresholds " + result["thresholds_version"], now_str())


def doctor_can_access(doctor_id: int, patient_id: int) -> bool:
    return q1("SELECT 1 FROM care_assignments WHERE doctor_id = ? AND patient_id = ?", doctor_id, patient_id) is not None


def upload_dir(patient_id: int) -> Path:
    return Path(current_app.config["UPLOAD_DIR"]) / str(int(patient_id))


def delete_patient_files(patient_id: int) -> None:
    shutil.rmtree(upload_dir(patient_id), ignore_errors=True)


def patient_age(profile) -> int | None:
    return age_on(profile["date_of_birth"])


def lifestyle_stats(patient_id: int, days: int = 7, end: date | None = None) -> dict:
    """Totals for the ``days`` ending on ``end`` (inclusive)."""
    end = end or date.today()
    start = (end - timedelta(days=days - 1)).isoformat()
    stop = end.isoformat()
    act = q1("SELECT COALESCE(SUM(minutes), 0) AS total, "
             "COALESCE(SUM(CASE intensity WHEN 'moderate' THEN minutes WHEN 'vigorous' THEN 2 * minutes ELSE 0 END), 0) AS equivalent, "
             "COUNT(DISTINCT logged_on) AS days FROM activity_logs WHERE patient_id = ? AND logged_on BETWEEN ? AND ?",
             patient_id, start, stop)
    sleep = q1("SELECT AVG(hours) AS avg, COUNT(*) AS n FROM sleep_logs WHERE patient_id = ? AND logged_on BETWEEN ? AND ?",
               patient_id, start, stop)
    food = q1("SELECT COUNT(*) AS n, COUNT(DISTINCT logged_on) AS days, COALESCE(SUM(sugary), 0) AS sugary, "
              "SUM(carbs_g) AS carbs, COUNT(DISTINCT CASE WHEN carbs_g IS NOT NULL THEN logged_on END) AS carb_days "
              "FROM food_logs WHERE patient_id = ? AND logged_on BETWEEN ? AND ?", patient_id, start, stop)
    tasks = q1("SELECT COUNT(*) AS n, COALESCE(SUM(done), 0) AS done FROM daily_tasks "
               "WHERE patient_id = ? AND task_date BETWEEN ? AND ?", patient_id, start, stop)
    w_first = q1("SELECT weight_kg, logged_on FROM weight_logs WHERE patient_id = ? AND logged_on BETWEEN ? AND ? "
                 "ORDER BY logged_on ASC LIMIT 1", patient_id, start, stop)
    w_last = q1("SELECT weight_kg, logged_on FROM weight_logs WHERE patient_id = ? AND logged_on BETWEEN ? AND ? "
                "ORDER BY logged_on DESC LIMIT 1", patient_id, start, stop)
    change = None
    if w_first and w_last and w_first["logged_on"] != w_last["logged_on"]:
        change = round(w_last["weight_kg"] - w_first["weight_kg"], 1)
    return {
        "days": days, "start": start, "end": stop,
        "activity_minutes": act["total"], "active_minutes": act["equivalent"], "activity_days": act["days"],
        "sleep_avg": round(sleep["avg"], 1) if sleep["avg"] is not None else None, "sleep_nights": sleep["n"],
        "food_entries": food["n"], "food_days": food["days"], "sugary": food["sugary"],
        "carbs_per_day": round(food["carbs"] / food["carb_days"]) if food["carb_days"] else None,
        "tasks_total": tasks["n"], "tasks_done": tasks["done"],
        "task_rate": round(100 * tasks["done"] / tasks["n"]) if tasks["n"] else None,
        "weight_change": change, "weight_last": w_last["weight_kg"] if w_last else None,
    }


def daily_series(patient_id: int, days: int, end: date | None = None) -> dict:
    """Per-day values for the progress charts."""
    end = end or date.today()
    dates = [(end - timedelta(days=days - 1 - i)).isoformat() for i in range(days)]
    start, stop = dates[0], dates[-1]

    def by_day(sql):
        return {r[0]: r[1] for r in q(sql, patient_id, start, stop)}

    active = by_day("SELECT logged_on, SUM(minutes) FROM activity_logs WHERE patient_id = ? AND logged_on BETWEEN ? AND ? GROUP BY logged_on")
    sleep = by_day("SELECT logged_on, hours FROM sleep_logs WHERE patient_id = ? AND logged_on BETWEEN ? AND ?")
    weight = by_day("SELECT logged_on, weight_kg FROM weight_logs WHERE patient_id = ? AND logged_on BETWEEN ? AND ?")
    tasks = by_day("SELECT task_date, ROUND(100.0 * SUM(done) / COUNT(*)) FROM daily_tasks "
                   "WHERE patient_id = ? AND task_date BETWEEN ? AND ? GROUP BY task_date")
    return {
        "dates": dates,
        "activity": [active.get(d, 0) for d in dates],
        "sleep": [sleep.get(d) for d in dates],
        "weight": [(d, weight[d]) for d in dates if d in weight],
        "tasks": [tasks.get(d) for d in dates],
    }
