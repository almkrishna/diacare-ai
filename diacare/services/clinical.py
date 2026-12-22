"""Clinical-threshold screening on the patient's confirmed lab values.

Published cut-offs (clinical/thresholds.json) are applied to the most recent confirmed value of
each test. The output describes which range a value falls in. It is not a diagnosis: guidelines
require confirmation by a clinician, usually with a repeat test.
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from functools import lru_cache

from .. import config
from ..utils import fmt_date, fmt_num
from .labs import TESTS

CATEGORY_LABELS = {
    "normal": "Normal range",
    "prediabetes": "Prediabetes range",
    "diabetes_range": "Diabetes range",
    "insufficient": "Not enough lab data",
}
SEVERITY = {"insufficient": 0, "normal": 1, "prediabetes": 2, "diabetes_range": 3}


@lru_cache(maxsize=1)
def thresholds() -> dict:
    with open(config.THRESHOLDS_PATH, encoding="utf-8") as fh:
        return json.load(fh)


def bmi_band(value: float | None) -> str | None:
    if value is None:
        return None
    cfg = thresholds()["bmi"]
    cut = cfg[cfg.get("scheme", "who")]
    if value < cut["underweight"]:
        return "underweight"
    if value < cut["overweight"]:
        return "healthy"
    if value < cut["obese"]:
        return "overweight"
    return "obese"


def _finding(row, band: str, text: str) -> dict:
    test = TESTS[row["test_code"]]
    return {
        "test_code": row["test_code"], "name": test["short"], "value": row["value"], "unit": row["unit"],
        "measured_on": row["measured_on"], "band": band, "text": text,
        "display": f"{test['short']} {fmt_num(row['value'])} {row['unit']} on {fmt_date(row['measured_on'])}",
    }


def assess(latest: dict, sex: str | None = None, bmi_value: float | None = None, today: date | None = None) -> dict:
    """Classify the latest confirmed labs.

    ``latest`` maps a test code to its most recent confirmed row (dict-like with test_code, value,
    unit, measured_on). Values older than ``max_age_days`` are reported as out of date and not used.
    """
    cfg = thresholds()
    today = today or date.today()
    cutoff = (today - timedelta(days=cfg["max_age_days"])).isoformat()
    fresh = {code: row for code, row in latest.items() if row["measured_on"] >= cutoff}
    stale = [
        {"name": TESTS[code]["short"], "measured_on": row["measured_on"]}
        for code, row in latest.items() if row["measured_on"] < cutoff and code in ("hba1c", "fpg", "ogtt2h")
    ]
    g = cfg["glycaemic"]
    findings, category, diagnostic_hits = [], "insufficient", 0

    for code in ("hba1c", "fpg", "ogtt2h"):
        row = fresh.get(code)
        if not row:
            continue
        cut, unit = g[code], g[code]["unit"]
        if row["value"] >= cut["diabetes"]:
            band = "diabetes_range"
            text = f"In the diabetes range ({fmt_num(cut['diabetes'])} {unit} or higher)."
            diagnostic_hits += 1
        elif row["value"] >= cut["prediabetes"]:
            band = "prediabetes"
            text = f"In the prediabetes range ({fmt_num(cut['prediabetes'])} to below {fmt_num(cut['diabetes'])} {unit})."
        elif code != "hba1c" and row["value"] < g["low"]["low"]:
            band = "normal"          # not raised; the low value gets its own finding below
            text = f"Not in the prediabetes or diabetes range, but lower than normal (below {g['low']['low']} mg/dL)."
        else:
            band = "normal"
            text = f"In the normal range (below {fmt_num(cut['prediabetes'])} {unit})."
        findings.append(_finding(row, band, text))
        if SEVERITY[band] > SEVERITY[category]:
            category = band

    spot = g["random_or_post_meal"]
    for code in ("ppg", "rbg"):
        row = fresh.get(code)
        if not row:
            continue
        if row["value"] >= spot["diabetes_with_symptoms"]:
            findings.append(_finding(row, "diabetes_range",
                                     f"At or above {spot['diabetes_with_symptoms']} mg/dL. Together with symptoms such as "
                                     "thirst, frequent urination or weight loss this is in the diabetes range."))
            category = "diabetes_range"
        elif row["value"] >= spot["elevated"]:
            findings.append(_finding(row, "elevated",
                                     f"Higher than expected ({spot['elevated']} mg/dL or more). This kind of reading cannot "
                                     "classify on its own; a fasting glucose or HbA1c test can."))
        else:
            findings.append(_finding(row, "normal", "Not raised. This kind of reading cannot rule diabetes out on its own."))

    low = g["low"]
    for code in ("fpg", "ppg", "rbg", "ogtt2h"):
        row = fresh.get(code)
        if row and row["value"] < low["low"]:
            very_low = row["value"] < low["very_low"]
            finding = _finding(row, "low", f"This glucose value is {'very low' if very_low else 'low'} "
                                           f"(below {low['very_low'] if very_low else low['low']} mg/dL).")
            finding["urgent"] = very_low
            findings.append(finding)

    if category == "diabetes_range":
        if diagnostic_hits >= 2:
            summary = ("More than one test is in the diabetes range. That matches the pattern guidelines use to confirm "
                       "diabetes, but only a clinician can make the diagnosis.")
        else:
            summary = ("A result is in the diabetes range. Guidelines normally ask for a second test to confirm before "
                       "a diagnosis is made. Please see a doctor.")
    elif category == "prediabetes":
        summary = ("A result is in the prediabetes range: higher than normal but below the diabetes range. "
                   "This stage often improves with changes in eating, activity and weight.")
    elif category == "normal" and any(f["band"] == "low" for f in findings):
        summary = ("Your confirmed glucose results are not in the prediabetes or diabetes range, "
                   f"but a glucose value is low (below {low['low']} mg/dL).")
    elif category == "normal":
        summary = "Your confirmed glucose results are in the normal range."
    else:
        summary = ("There is no confirmed HbA1c, fasting glucose or OGTT result from the last "
                   f"{cfg['max_age_days'] // 30} months, so your glucose status cannot be classified yet.")

    return {
        "category": category, "label": CATEGORY_LABELS[category], "summary": summary,
        "findings": findings, "diagnostic_hits": diagnostic_hits, "stale": stale,
        "other": _other_findings(fresh, sex, bmi_value, cfg),
        "thresholds_version": cfg["version"],
    }


def _other_findings(fresh: dict, sex: str | None, bmi_value: float | None, cfg: dict) -> list[dict]:
    out = []
    bp = cfg["blood_pressure"]
    s, d = fresh.get("sbp"), fresh.get("dbp")
    if s and d:
        sv, dv = s["value"], d["value"]
        reading = f"{fmt_num(sv, 0)}/{fmt_num(dv, 0)} mmHg on {fmt_date(s['measured_on'])}"
        urgent = sv >= bp.get("crisis_systolic", 180) or dv >= bp.get("crisis_diastolic", 120)
        if urgent:
            band, text = "high", "Very high (180/120 or above). A reading like this needs prompt medical attention."
        elif sv >= bp["stage2_systolic"] or dv >= bp["stage2_diastolic"]:
            band, text = "high", "High (140/90 or above)."
        elif sv >= bp["stage1_systolic"] or dv >= bp["stage1_diastolic"]:
            band, text = "elevated", "Raised (130/80 or above)."
        elif sv >= bp["elevated_systolic"]:
            band, text = "borderline", "Slightly raised systolic value (120 to 129)."
        else:
            band, text = "normal", "Normal (below 120/80)."
        out.append({"key": "bp", "name": "Blood pressure", "display": f"Blood pressure {reading}", "band": band,
                    "text": text, "urgent": urgent})

    lip = cfg["lipids"]
    for code in ("chol", "ldl", "tg"):
        row = fresh.get(code)
        if not row:
            continue
        cut = lip[code]
        if row["value"] >= cut["high"]:
            band, text = "high", f"High ({cut['high']} mg/dL or above)."
        elif row["value"] >= cut["borderline"]:
            band, text = "borderline", f"Borderline high ({cut['borderline']} to {cut['high'] - 1} mg/dL)."
        else:
            band, text = "normal", f"Desirable (below {cut['borderline']} mg/dL)."
        item = _finding(row, band, text)
        item["key"] = code
        out.append(item)
    row = fresh.get("hdl")
    if row:
        limit = lip["hdl"]["low_male"] if sex == "male" else lip["hdl"]["low_female"]
        if row["value"] < limit:
            item = _finding(row, "low", f"Low (below {limit} mg/dL). HDL is the protective cholesterol.")
        else:
            item = _finding(row, "normal", f"Not low ({limit} mg/dL or above).")
        item["key"] = "hdl"
        out.append(item)

    band = bmi_band(bmi_value)
    if band:
        texts = {"underweight": "Underweight.", "healthy": "Healthy weight range.",
                 "overweight": "Overweight range.", "obese": "Obesity range."}
        out.append({"key": "bmi", "name": "Body-mass index", "display": f"BMI {fmt_num(bmi_value)} kg/m²",
                    "band": {"healthy": "normal", "overweight": "borderline", "obese": "high", "underweight": "low"}[band],
                    "text": texts[band], "bmi_band": band})
    return out
