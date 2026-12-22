"""Rule-based lifestyle recommendations.

Every recommendation comes from an explicit rule and carries its reason ("because your HbA1c of
6.1 % is in the prediabetes range"), so a patient or doctor can see exactly why it appears.
Nothing here is learned from data, and nothing here prescribes medicine.

``build`` is a pure function of a context dict, which makes the rules easy to test.
``state`` on each recommendation names the clinical situation it answers; a doctor's review
is kept for as long as that state stays the same.
"""
from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field

from .clinical import thresholds

CATEGORIES = {
    "medical": "Medical follow-up",
    "diet": "Eating",
    "activity": "Activity",
    "sleep": "Sleep",
    "weight": "Weight",
    "monitoring": "Monitoring",
}

PROTEIN_EXAMPLES = {
    "vegetarian": "dal, chana, rajma, paneer or curd",
    "eggetarian": "eggs, dal, chana, paneer or curd",
    "non_vegetarian": "fish, chicken, eggs or dal",
    "vegan": "dal, chana, rajma, tofu or soya",
}


@dataclass
class Rec:
    rule_code: str
    category: str
    priority: int               # 1 = act first, 3 = good to know
    title: str
    body: str
    rationale: str
    state: str = ""
    tasks: list = field(default_factory=list)

    @property
    def fingerprint(self) -> str:
        return hashlib.sha256(f"{self.rule_code}|{self.state}".encode()).hexdigest()[:16]


def _task(code: str, title: str, category: str, weekdays: list[int] | None = None) -> dict:
    task = {"code": code, "title": title, "category": category}
    if weekdays is not None:
        task["weekdays"] = weekdays       # 0 = Monday
    return task


def build(ctx: dict) -> list[Rec]:
    """ctx keys: clinical, ml, bmi, bmi_band, weight, stats (7-day lifestyle_stats), activity_goal,
    sleep_goal, diet_type, preferred_activity, foods_to_avoid, family_history, known_condition."""
    recs: list[Rec] = []
    clinical = ctx["clinical"]
    category = clinical["category"]
    stats = ctx["stats"]
    ml = ctx.get("ml")
    ml_raised = bool(ml) and ml["risk_level"] in ("elevated", "high")
    evidence = " ".join(f"{f['display']}: {f['text']}" for f in clinical["findings"]
                        if f["band"] in ("diabetes_range", "prediabetes", "normal", "elevated"))
    lab_state = "|".join(f"{f['test_code']}:{f['band']}" for f in clinical["findings"])
    known = ctx.get("known_condition")
    has_diabetes = known in ("type1", "type2")
    close_relative = ctx.get("family_history") == "parent_or_sibling"
    lows = [f for f in clinical["findings"] if f["band"] == "low"]
    spot_raised = [f for f in clinical["findings"] if f["band"] == "elevated"]   # raised random or post-meal reading

    # ---- glucose status -------------------------------------------------
    if has_diabetes:
        recs.append(Rec("G_KNOWN", "medical", 1, "Keep to the plan agreed with your doctor",
                        "You told us you already live with diabetes, so the screening results in this app are not meant "
                        "for you. Use the logs here to support the treatment and monitoring plan from your doctor, and "
                        "do not start, stop or change any medicine on your own.",
                        "Your profile says you have diabetes.", state=known))
    elif category == "diabetes_range":
        recs.append(Rec("G_DIABETES_RANGE", "medical", 1, "See a doctor about your glucose results",
                        "A result is in the range used to diagnose diabetes. This app cannot diagnose: book an "
                        "appointment, take your reports with you and ask whether a repeat test is needed. "
                        "Do not start, stop or change any medicine on your own.",
                        evidence, state=lab_state,
                        tasks=[_task("appointment", "Book or confirm a doctor's appointment", "medical")]))
    elif category == "prediabetes":
        recs.append(Rec("G_PREDIABETES", "medical", 1, "Act early on a prediabetes-range result",
                        "Results in this range often return to normal with changes in eating, activity and weight. "
                        "Ask your doctor about a prevention plan, and repeat the test in about a year or sooner if advised.",
                        evidence, state=lab_state))
    elif category == "normal":
        # With a low reading on file, "all normal, carry on" would contradict the low-glucose advice below.
        if not lows:
            extra = " Because a parent or sibling has diabetes, yearly screening is sensible." if close_relative else ""
            recs.append(Rec("G_NORMAL", "monitoring", 3, "Your glucose results are in the normal range",
                            "Keep your current habits going. Repeat a screening test about every 3 years, or yearly if you "
                            "have risk factors such as excess weight or a close relative with diabetes." + extra,
                            evidence, state=lab_state + ("|fh" if close_relative else "")))
    else:
        reasons = ["There is no confirmed HbA1c, fasting glucose or OGTT result from the last 12 months."]
        urgent = False
        if spot_raised:
            reasons.append(" ".join(f["display"] + " was higher than expected." for f in spot_raised))
            urgent = True
        if ml_raised:
            reasons.append(f"Your screening score is in the '{ml['risk_label'].lower()}' band.")
            urgent = True
        if close_relative:
            reasons.append("A parent or sibling has diabetes.")
            urgent = True
        if ctx.get("bmi_band") in ("overweight", "obese"):
            reasons.append("Your BMI is above the healthy range.")
            urgent = True
        recs.append(Rec("G_NO_LABS", "medical", 1 if urgent else 2, "Get a baseline blood test",
                        "Ask for an HbA1c or a fasting plasma glucose test, then upload the report here so your "
                        "results can be classified. A lab test tells you far more than a screening score.",
                        " ".join(reasons),
                        state=f"ml:{ml['risk_level'] if ml else 'none'}|fh:{int(close_relative)}|spot:{int(bool(spot_raised))}",
                        tasks=[_task("lab_test", "Arrange an HbA1c or fasting glucose test", "medical")]))

    if lows:
        seen = " ".join(f["display"] + "." for f in lows)
        if any(f.get("urgent") for f in lows):
            recs.append(Rec("G_LOW", "medical", 1, "Contact your doctor today about the very low glucose reading",
                            "A glucose value below 54 mg/dL is very low and needs medical advice, especially if you "
                            "take insulin or other glucose-lowering medicine. If you feel shaky, sweaty, confused or "
                            "faint right now, eat or drink something sugary and get medical help straight away.",
                            seen, state="very_low"))
        else:
            recs.append(Rec("G_LOW", "medical", 1, "Tell your doctor about the low glucose reading",
                            "A glucose value below 70 mg/dL is low. If you take glucose-lowering medicine, or you had "
                            "shakiness, sweating, confusion or a fast heartbeat, contact your doctor soon.",
                            seen, state="low"))

    # Not shown to someone who already has diabetes: for them the score has no meaning.
    if ml_raised and category == "normal" and not has_diabetes:
        recs.append(Rec("ML_VS_LABS", "monitoring", 3, "Screening score is raised although your labs are normal",
                        "Lab results take precedence over the screening score. The score reflects risk factors such as "
                        "weight, age and family history, so keep an eye on the ones you can change and re-test yearly.",
                        f"Screening score {round(100 * ml['probability'])} % ({ml['risk_label'].lower()}).",
                        state=ml["risk_level"]))

    # ---- weight -----------------------------------------------------------
    band, weight = ctx.get("bmi_band"), ctx.get("weight")
    if band in ("overweight", "obese") and weight:
        low_kg, high_kg = round(weight * 0.05, 1), round(weight * 0.07, 1)
        if has_diabetes:
            # The prevention evidence does not apply, and weight loss can change medicine needs.
            why = ("Agree the target and the pace with your doctor first, because losing weight can change how much "
                   "glucose-lowering medicine you need.")
        else:
            why = ("In the Diabetes Prevention Program, a lifestyle programme aiming for 7 % weight loss and "
                   "150 minutes of activity a week cut the risk of developing type 2 diabetes by 58 %.")
        recs.append(Rec("W_LOSS", "weight",
                        1 if band == "obese" or category in ("prediabetes", "diabetes_range") else 2,
                        "Work towards losing 5 to 7 % of your weight",
                        f"For you that is about {low_kg:g} to {high_kg:g} kg, at a pace of up to half a kilogram a week. " + why,
                        f"Your BMI is {ctx['bmi']:g} kg/m², in the {'obesity' if band == 'obese' else 'overweight'} range.",
                        state=band + ("|known" if has_diabetes else ""),
                        tasks=[_task("weigh_in", "Weigh yourself and log it", "weight", weekdays=[0])]))
    elif band == "underweight":
        recs.append(Rec("W_UNDER", "weight", 2, "Talk to a doctor or dietitian about your weight",
                        "Your BMI is below the healthy range. Unplanned weight loss together with thirst or frequent "
                        "urination should be checked by a doctor.",
                        f"Your BMI is {ctx['bmi']:g} kg/m².", state=band))

    # ---- activity ---------------------------------------------------------
    goal = ctx.get("activity_goal") or thresholds()["lifestyle"]["activity_minutes_per_week"]
    activity = (ctx.get("preferred_activity") or "").strip().lower() or "brisk walking"
    move_task = _task("move", f"30 minutes of {activity}", "activity")
    if stats["activity_days"] == 0:
        recs.append(Rec("A_START", "activity", 2, f"Build up to {goal} active minutes a week",
                        f"No activity is logged for the last 7 days. Start with 10 to 15 minutes of {activity} a day and "
                        "add a little each week; log it so your progress shows. If you have been inactive for a long "
                        "time or have a heart condition, check with your doctor first.",
                        "No activity logged in the last 7 days.", state="none", tasks=[move_task]))
    elif stats["active_minutes"] < goal:
        gap = goal - stats["active_minutes"]
        recs.append(Rec("A_MORE", "activity", 2, f"Build up to {goal} active minutes a week",
                        # Rounded up to the next 5 minutes, so that the suggestion really closes the gap.
                        f"You are {gap} minutes short of your weekly target. About {max(5, math.ceil(gap / 7 / 5) * 5)} more "
                        f"minutes a day of {activity} would close the gap. Moderate activity makes you breathe faster "
                        "but still able to talk; vigorous minutes count double.",
                        f"You logged {stats['active_minutes']} active minutes in the last 7 days (target {goal}).",
                        state="below", tasks=[move_task]))
    else:
        recs.append(Rec("A_KEEP", "activity", 3, "You are meeting your activity target",
                        "Keep it going. Adding muscle-strengthening exercise on two days a week brings extra benefit "
                        "for glucose control.",
                        f"You logged {stats['active_minutes']} active minutes in the last 7 days (target {goal}).",
                        state="met", tasks=[move_task]))

    # ---- eating -----------------------------------------------------------
    sugary_limit = thresholds()["lifestyle"]["sugary_items_per_week"]
    if stats["sugary"] >= sugary_limit:
        recs.append(Rec("D_SUGARY", "diet", 2, "Cut back on sugary drinks and sweets",
                        "Swap sweetened drinks for water, buttermilk or unsweetened tea or coffee, and keep sweets "
                        "for occasional small portions. Liquid sugar raises glucose fastest.",
                        f"You logged {stats['sugary']} sugary items in the last 7 days.", state="high",
                        tasks=[_task("no_sugary", "No sugary drinks today", "diet")]))
    if category in ("prediabetes", "diabetes_range") or band in ("overweight", "obese"):
        protein = PROTEIN_EXAMPLES.get(ctx.get("diet_type") or "", "dal, beans, eggs, fish or lean meat")
        avoid = (ctx.get("foods_to_avoid") or "").strip().rstrip(".;, ")
        note = f" Foods you asked to avoid are left to you to swap out: {avoid}." if avoid else ""
        recs.append(Rec("D_PLATE", "diet", 2, "Use the plate method at main meals",
                        "Fill half the plate with non-starchy vegetables or salad, a quarter with protein "
                        f"({protein}) and a quarter with whole grains such as whole-wheat roti, brown rice, millets "
                        "or oats. It controls portions without counting anything." + note,
                        "Suggested because of your " + ("glucose results" if category in ("prediabetes", "diabetes_range")
                                                        else "weight") + ".",
                        state=f"{ctx.get('diet_type') or 'any'}",
                        tasks=[_task("plate", "Use the plate method for lunch and dinner", "diet")]))
    if stats["food_days"] == 0:
        recs.append(Rec("D_LOG", "diet", 3, "Log your meals for a few days",
                        "A few days of honest logging shows where sugar and large portions come from. "
                        "Rough descriptions are enough.",
                        "No meals logged in the last 7 days.", state="none",
                        tasks=[_task("log_meals", "Log today's meals", "diet")]))

    # ---- sleep ------------------------------------------------------------
    life = thresholds()["lifestyle"]
    if stats["sleep_nights"] >= 3 and stats["sleep_avg"] is not None:
        target = ctx.get("sleep_goal") or life["sleep_hours_min"]
        if stats["sleep_avg"] < life["sleep_hours_min"]:
            recs.append(Rec("S_SHORT", "sleep", 2, "Aim for 7 to 9 hours of sleep",
                            "Short sleep is linked to higher glucose and stronger appetite. Keep a fixed bedtime and "
                            "wake time, and avoid screens, heavy meals and caffeine late in the evening.",
                            f"You averaged {stats['sleep_avg']:g} hours over {stats['sleep_nights']} logged nights.",
                            state="short", tasks=[_task("sleep", f"In bed in time for {target:g} hours of sleep", "sleep")]))
        elif stats["sleep_avg"] > life["sleep_hours_max"] + 0.5:
            recs.append(Rec("S_LONG", "sleep", 3, "Mention your long sleep to your doctor",
                            "Regularly sleeping much more than 9 hours can go with poor sleep quality or other "
                            "health problems. It is worth mentioning at your next visit.",
                            f"You averaged {stats['sleep_avg']:g} hours over {stats['sleep_nights']} logged nights.",
                            state="long"))
    elif stats["sleep_nights"] == 0:
        recs.append(Rec("S_LOG", "sleep", 3, "Log your sleep",
                        "Record how long you sleep for a week so that sleep can be taken into account.",
                        "No sleep logged in the last 7 days.", state="none",
                        tasks=[_task("log_sleep", "Log last night's sleep", "sleep")]))

    # ---- blood pressure and cholesterol ------------------------------------
    other = {item["key"]: item for item in clinical["other"]}
    bp = other.get("bp")
    if bp and bp.get("urgent"):
        recs.append(Rec("BP_HIGH", "medical", 1, "Get this very high blood pressure checked promptly",
                        "A reading of 180/120 or above needs prompt medical attention. Sit quietly for five minutes "
                        "and measure again. If it is still this high, contact a doctor today. If you also have chest "
                        "pain, shortness of breath, a severe headache, weakness, or changes in vision or speech, get "
                        "emergency care.",
                        f"{bp['display']}: {bp['text']}", state="urgent"))
    elif bp and bp["band"] in ("elevated", "high"):
        recs.append(Rec("BP_HIGH", "medical", 1 if bp["band"] == "high" else 2, "Have your blood pressure rechecked",
                        "One reading is not a diagnosis. Have it measured again after resting for five minutes, cut "
                        "down on salt and salty snacks, and show the readings to your doctor. High blood pressure and "
                        "raised glucose add to each other's risks.",
                        f"{bp['display']}: {bp['text']}", state=bp["band"]))
    flagged = [other[k] for k in ("ldl", "chol", "tg", "hdl") if k in other and other[k]["band"] in ("high", "low")]
    borderline = [other[k] for k in ("ldl", "chol", "tg") if k in other and other[k]["band"] == "borderline"]
    if flagged:
        recs.append(Rec("L_HIGH", "medical", 2, "Discuss your cholesterol results with a doctor",
                        "Take the report to your doctor, who will weigh it together with your age, blood pressure and "
                        "glucose. Meanwhile favour unsaturated fats (nuts, seeds, mustard or groundnut oil), more "
                        "fibre and less fried food.",
                        " ".join(f"{i['display']}: {i['text']}" for i in flagged),
                        state="|".join(f"{i['key']}:{i['band']}" for i in flagged)))
    elif borderline:
        recs.append(Rec("L_BORDERLINE", "diet", 3, "Borderline cholesterol: favour fibre and unsaturated fats",
                        "Oats, pulses, vegetables, nuts and seeds help; fried snacks, ghee-heavy dishes and bakery "
                        "items push the numbers up. Repeat the lipid test in about a year.",
                        " ".join(f"{i['display']}: {i['text']}" for i in borderline),
                        state="|".join(f"{i['key']}:{i['band']}" for i in borderline)))

    recs.sort(key=lambda r: (r.priority, list(CATEGORIES).index(r.category)))
    return recs
