"""Rule-based recommendations: which rule fires for which situation, priorities and review fingerprints."""
import re
import unittest
from datetime import date

from diacare.services import recommender
from diacare.services.clinical import assess, bmi_band
from diacare.services.ml_model import RISK_LABELS

TODAY = date(2026, 12, 22)
DAY = "2026-12-14"
GOOD_WEEK = {"active_minutes": 180, "activity_days": 5, "sugary": 0, "food_days": 6, "sleep_nights": 6, "sleep_avg": 7.6}


def lab(code, value):
    units = {"hba1c": "%", "sbp": "mmHg", "dbp": "mmHg"}
    return {"test_code": code, "value": value, "unit": units.get(code, "mg/dL"), "measured_on": DAY}


def ctx(labs=(), ml=None, bmi=22.0, weight=64.0, sex="female", stats=None, **profile):
    """A context like services/plan.py::build_context makes. ``ml`` is a risk level or None."""
    clinical = assess({row["test_code"]: row for row in labs}, sex=sex, bmi_value=bmi, today=TODAY)
    ml_part = None
    if ml:
        ml_part = {"risk_level": ml, "risk_label": RISK_LABELS[ml],
                   "probability": {"lower": 0.12, "elevated": 0.41, "high": 0.73}[ml]}
    base = {
        "clinical": clinical, "ml": ml_part, "bmi": bmi, "bmi_band": bmi_band(bmi), "weight": weight,
        "stats": {**GOOD_WEEK, **(stats or {})},
        "activity_goal": 150, "sleep_goal": 7.5, "diet_type": "vegetarian", "preferred_activity": "Brisk walking",
        "foods_to_avoid": None, "family_history": "none", "known_condition": "none",
    }
    base.update(profile)
    return base


def build(**kwargs):
    return recommender.build(ctx(**kwargs))


def codes(**kwargs):
    return [r.rule_code for r in build(**kwargs)]


def rec(rule_code, **kwargs):
    found = [r for r in build(**kwargs) if r.rule_code == rule_code]
    if len(found) != 1:
        raise AssertionError(f"{rule_code} fired {len(found)} times; rules: {codes(**kwargs)}")
    return found[0]


class SafetyWording(unittest.TestCase):
    """Situations where a bland or contradictory recommendation would be the wrong thing to show."""

    def test_a_low_reading_is_not_followed_by_all_normal_carry_on(self):
        found = codes(labs=[lab("fpg", 62)])
        self.assertIn("G_LOW", found)
        self.assertNotIn("G_NORMAL", found)
        self.assertIn("G_NORMAL", codes(labs=[lab("fpg", 88)]))

    def test_a_very_low_reading_gets_urgent_wording(self):
        mild, severe = rec("G_LOW", labs=[lab("fpg", 62)]), rec("G_LOW", labs=[lab("fpg", 48)])
        self.assertIn("today", severe.title)
        self.assertIn("54 mg/dL", severe.body)
        self.assertNotIn("today", mild.title)
        self.assertNotEqual(mild.fingerprint, severe.fingerprint)
        self.assertEqual((mild.priority, severe.priority), (1, 1))

    def test_very_high_blood_pressure_gets_urgent_wording(self):
        usual = rec("BP_HIGH", labs=[lab("sbp", 146), lab("dbp", 92)])
        urgent = rec("BP_HIGH", labs=[lab("sbp", 186), lab("dbp", 124)])
        self.assertIn("promptly", urgent.title)
        self.assertIn("emergency care", urgent.body)
        self.assertNotIn("emergency", usual.body)
        self.assertEqual(urgent.priority, 1)
        self.assertNotEqual(usual.fingerprint, urgent.fingerprint)

    def test_a_raised_random_glucose_makes_the_baseline_test_urgent(self):
        r = rec("G_NO_LABS", labs=[lab("rbg", 165)])
        self.assertEqual(r.priority, 1)
        self.assertIn("higher than expected", r.rationale)
        self.assertEqual(rec("G_NO_LABS", labs=[lab("rbg", 110)]).priority, 2)

    def test_someone_with_diabetes_is_not_told_about_preventing_it(self):
        found = build(labs=[lab("hba1c", 5.4)], ml="high", bmi=31.0, weight=90.0, known_condition="type2")
        by_code = {r.rule_code: r for r in found}
        self.assertIn("G_KNOWN", by_code)
        self.assertNotIn("ML_VS_LABS", by_code)
        self.assertNotIn("developing type 2 diabetes", by_code["W_LOSS"].body)
        self.assertIn("with your doctor first", by_code["W_LOSS"].body)
        without = rec("W_LOSS", labs=[lab("hba1c", 5.4)], bmi=31.0, weight=90.0)
        self.assertIn("developing type 2 diabetes", without.body)

    def test_overweight_without_labs_is_not_top_priority(self):
        self.assertEqual(rec("W_LOSS", bmi=27.0, weight=74.0).priority, 2)
        self.assertEqual(rec("W_LOSS", bmi=27.0, weight=74.0, labs=[lab("hba1c", 6.0)]).priority, 1)
        self.assertEqual(rec("W_LOSS", bmi=32.0, weight=90.0).priority, 1)


class GlucoseRules(unittest.TestCase):
    def test_no_labs_low_urgency(self):
        r = rec("G_NO_LABS")
        self.assertEqual((r.priority, r.category), (2, "medical"))
        self.assertIn("12 months", r.rationale)
        self.assertEqual([t["code"] for t in r.tasks], ["lab_test"])

    def test_no_labs_is_urgent_when_the_screening_score_is_raised(self):
        for level in ("elevated", "high"):
            r = rec("G_NO_LABS", ml=level)
            self.assertEqual(r.priority, 1, level)
            self.assertIn(RISK_LABELS[level].lower(), r.rationale)
        self.assertEqual(rec("G_NO_LABS", ml="lower").priority, 2)

    def test_no_labs_is_urgent_with_a_close_relative(self):
        r = rec("G_NO_LABS", family_history="parent_or_sibling")
        self.assertEqual(r.priority, 1)
        self.assertIn("parent or sibling", r.rationale)
        self.assertEqual(rec("G_NO_LABS", family_history="other_relative").priority, 2)

    def test_no_labs_is_urgent_when_overweight(self):
        for bmi in (27.0, 33.0):
            r = rec("G_NO_LABS", bmi=bmi)
            self.assertEqual(r.priority, 1, bmi)
            self.assertIn("BMI", r.rationale)

    def test_elevated_random_glucose_alone_still_asks_for_a_baseline_test(self):
        self.assertIn("G_NO_LABS", codes(labs=[lab("rbg", 170)]))

    def test_prediabetes(self):
        got = codes(labs=[lab("hba1c", 6.1)])
        self.assertIn("G_PREDIABETES", got)
        for other in ("G_NO_LABS", "G_NORMAL", "G_DIABETES_RANGE", "G_KNOWN"):
            self.assertNotIn(other, got)
        r = rec("G_PREDIABETES", labs=[lab("hba1c", 6.1)])
        self.assertEqual((r.priority, r.category), (1, "medical"))
        self.assertIn("HbA1c 6.1 % on 14 Dec 2026", r.rationale)
        self.assertIn("prediabetes range", r.rationale)

    def test_diabetes_range(self):
        got = codes(labs=[lab("fpg", 140)])
        self.assertIn("G_DIABETES_RANGE", got)
        self.assertNotIn("G_PREDIABETES", got)
        r = rec("G_DIABETES_RANGE", labs=[lab("fpg", 140)])
        self.assertEqual(r.priority, 1)
        self.assertEqual([t["code"] for t in r.tasks], ["appointment"])
        self.assertIn("Fasting glucose 140 mg/dL", r.rationale)
        self.assertIn("cannot diagnose", r.body)
        self.assertIn("Do not start, stop or change any medicine", r.body)

    def test_diabetes_range_from_a_random_glucose(self):
        r = rec("G_DIABETES_RANGE", labs=[lab("rbg", 240)])
        self.assertIn("Random glucose 240 mg/dL", r.rationale)

    def test_normal(self):
        r = rec("G_NORMAL", labs=[lab("hba1c", 5.2)])
        self.assertEqual((r.priority, r.category), (3, "monitoring"))
        self.assertNotIn("Because a parent or sibling", r.body)
        with_family = rec("G_NORMAL", labs=[lab("hba1c", 5.2)], family_history="parent_or_sibling")
        self.assertIn("Because a parent or sibling has diabetes", with_family.body)
        self.assertNotEqual(r.fingerprint, with_family.fingerprint)

    def test_known_diabetes_replaces_the_screening_rules(self):
        for condition in ("type1", "type2"):
            for labs in ([], [lab("hba1c", 6.1)], [lab("hba1c", 8.2)], [lab("hba1c", 5.2)]):
                got = codes(labs=labs, known_condition=condition)
                self.assertIn("G_KNOWN", got)
                for other in ("G_NO_LABS", "G_PREDIABETES", "G_DIABETES_RANGE", "G_NORMAL"):
                    self.assertNotIn(other, got)
        r = rec("G_KNOWN", known_condition="type2")
        self.assertEqual(r.priority, 1)
        self.assertIn("do not start, stop or change any medicine", r.body)

    def test_other_known_conditions_do_not_trigger_g_known(self):
        for condition in ("none", None, "prediabetes", "gestational"):
            self.assertNotIn("G_KNOWN", codes(known_condition=condition), condition)

    def test_exactly_one_glucose_status_rule(self):
        status = {"G_KNOWN", "G_DIABETES_RANGE", "G_PREDIABETES", "G_NORMAL", "G_NO_LABS"}
        for labs in ([], [lab("hba1c", 5.0)], [lab("hba1c", 6.0)], [lab("hba1c", 7.0)], [lab("rbg", 150)], [lab("rbg", 250)]):
            for condition in ("none", "type1", "type2"):
                got = codes(labs=labs, known_condition=condition)
                self.assertEqual(len(status.intersection(got)), 1, (labs, condition, got))

    def test_low_glucose(self):
        r = rec("G_LOW", labs=[lab("fpg", 62)])
        self.assertEqual((r.priority, r.category), (1, "medical"))
        self.assertIn("Fasting glucose 62 mg/dL on 14 Dec 2026.", r.rationale)
        self.assertIn("below 70 mg/dL", r.body)
        self.assertNotIn("G_LOW", codes(labs=[lab("fpg", 70)]))
        self.assertIn("G_LOW", codes(labs=[lab("rbg", 50)], known_condition="type1"))

    def test_model_versus_labs(self):
        r = rec("ML_VS_LABS", labs=[lab("hba1c", 5.2)], ml="high")
        self.assertEqual((r.priority, r.category), (3, "monitoring"))
        self.assertEqual(r.rationale, "Screening score 73 % (high likelihood).")
        self.assertIn("ML_VS_LABS", codes(labs=[lab("hba1c", 5.2)], ml="elevated"))
        self.assertNotIn("ML_VS_LABS", codes(labs=[lab("hba1c", 5.2)], ml="lower"))
        self.assertNotIn("ML_VS_LABS", codes(labs=[lab("hba1c", 5.2)]))
        self.assertNotIn("ML_VS_LABS", codes(labs=[lab("hba1c", 6.1)], ml="high"))
        self.assertNotIn("ML_VS_LABS", codes(ml="high"))


class WeightRules(unittest.TestCase):
    def test_weight_loss_numbers(self):
        r = rec("W_LOSS", bmi=27.3, weight=80.0, labs=[lab("hba1c", 5.2)])
        self.assertIn("about 4 to 5.6 kg", r.body)
        self.assertIn("58 %", r.body)
        self.assertEqual(r.rationale, "Your BMI is 27.3 kg/m², in the overweight range.")
        self.assertEqual(r.tasks, [{"code": "weigh_in", "title": "Weigh yourself and log it", "category": "weight", "weekdays": [0]}])
        r = rec("W_LOSS", bmi=31.0, weight=93.5)
        self.assertIn("about 4.7 to 6.5 kg", r.body)
        self.assertIn("obesity range", r.rationale)

    def test_weight_loss_priority(self):
        normal = [lab("hba1c", 5.2)]
        self.assertEqual(rec("W_LOSS", bmi=27.0, labs=normal).priority, 2)
        self.assertEqual(rec("W_LOSS", bmi=32.0, labs=normal).priority, 1)
        self.assertEqual(rec("W_LOSS", bmi=27.0, labs=[lab("hba1c", 6.1)]).priority, 1)

    def test_healthy_weight_has_no_weight_rule(self):
        got = codes(bmi=22.0)
        self.assertNotIn("W_LOSS", got)
        self.assertNotIn("W_UNDER", got)

    def test_no_weight_rule_without_measurements(self):
        got = codes(bmi=None, weight=None)
        self.assertNotIn("W_LOSS", got)
        self.assertNotIn("W_UNDER", got)

    def test_underweight(self):
        r = rec("W_UNDER", bmi=17.2, weight=48.0)
        self.assertEqual((r.priority, r.category), (2, "weight"))
        self.assertEqual(r.rationale, "Your BMI is 17.2 kg/m².")
        self.assertNotIn("W_LOSS", codes(bmi=17.2, weight=48.0))


class ActivityRules(unittest.TestCase):
    def test_start(self):
        r = rec("A_START", stats={"active_minutes": 0, "activity_days": 0})
        self.assertEqual((r.priority, r.category), (2, "activity"))
        self.assertEqual(r.title, "Build up to 150 active minutes a week")
        self.assertIn("brisk walking", r.body)
        self.assertEqual(r.tasks, [{"code": "move", "title": "30 minutes of brisk walking", "category": "activity"}])

    def test_more(self):
        r = rec("A_MORE", stats={"active_minutes": 80, "activity_days": 3})
        self.assertEqual(r.priority, 2)
        self.assertIn("You are 70 minutes short", r.body)
        self.assertIn("About 10 more minutes a day", r.body)
        self.assertEqual(r.rationale, "You logged 80 active minutes in the last 7 days (target 150).")

    def test_more_never_suggests_zero_minutes(self):
        r = rec("A_MORE", stats={"active_minutes": 145, "activity_days": 4})
        self.assertIn("You are 5 minutes short", r.body)
        self.assertIn("About 5 more minutes a day", r.body)

    def test_suggested_daily_minutes_close_the_gap(self):
        for minutes in range(0, 150, 7):
            r = rec("A_MORE", stats={"active_minutes": minutes, "activity_days": 2})
            gap = 150 - minutes
            self.assertIn(f"You are {gap} minutes short", r.body)
            per_day = int(re.search(r"About (\d+) more minutes a day", r.body).group(1))
            self.assertEqual(per_day % 5, 0)
            self.assertGreaterEqual(per_day * 7, gap, minutes)
            self.assertLess((per_day - 5) * 7, gap, minutes)        # and not more than needed

    def test_light_activity_only_counts_as_below_target(self):
        r = rec("A_MORE", stats={"active_minutes": 0, "activity_days": 2})
        self.assertIn("150 minutes short", r.body)
        self.assertIn("About 25 more minutes a day", r.body)

    def test_keep(self):
        for minutes in (150, 320):
            r = rec("A_KEEP", stats={"active_minutes": minutes, "activity_days": 5})
            self.assertEqual((r.priority, r.category), (3, "activity"))
            self.assertIn(f"{minutes} active minutes", r.rationale)

    def test_exactly_one_activity_rule(self):
        for stats in ({"active_minutes": 0, "activity_days": 0}, {"active_minutes": 10, "activity_days": 1},
                      {"active_minutes": 149, "activity_days": 6}, {"active_minutes": 150, "activity_days": 3}):
            got = [c for c in codes(stats=stats) if c.startswith("A_")]
            self.assertEqual(len(got), 1, stats)

    def test_personal_goal_and_preferred_activity(self):
        r = rec("A_MORE", stats={"active_minutes": 150, "activity_days": 4}, activity_goal=200, preferred_activity="Cycling")
        self.assertEqual(r.title, "Build up to 200 active minutes a week")
        self.assertIn("50 minutes short", r.body)
        self.assertEqual(r.tasks[0]["title"], "30 minutes of cycling")

    def test_defaults_when_profile_fields_are_empty(self):
        for blank in (None, "", "   "):
            r = rec("A_START", stats={"active_minutes": 0, "activity_days": 0}, activity_goal=None, preferred_activity=blank)
            self.assertEqual(r.title, "Build up to 150 active minutes a week")
            self.assertEqual(r.tasks[0]["title"], "30 minutes of brisk walking")


class EatingRules(unittest.TestCase):
    def test_sugary(self):
        self.assertNotIn("D_SUGARY", codes(stats={"sugary": 2}))
        r = rec("D_SUGARY", stats={"sugary": 3})
        self.assertEqual((r.priority, r.category), (2, "diet"))
        self.assertEqual(r.rationale, "You logged 3 sugary items in the last 7 days.")
        self.assertEqual([t["code"] for t in r.tasks], ["no_sugary"])

    def test_plate_fires_for_raised_glucose_or_excess_weight(self):
        self.assertNotIn("D_PLATE", codes(labs=[lab("hba1c", 5.2)]))
        self.assertNotIn("D_PLATE", codes())
        self.assertEqual(rec("D_PLATE", labs=[lab("hba1c", 6.1)]).rationale, "Suggested because of your glucose results.")
        self.assertEqual(rec("D_PLATE", labs=[lab("hba1c", 7.1)]).rationale, "Suggested because of your glucose results.")
        self.assertEqual(rec("D_PLATE", labs=[lab("hba1c", 5.2)], bmi=27.0).rationale, "Suggested because of your weight.")
        self.assertIn("D_PLATE", codes(bmi=31.0))

    def test_plate_protein_follows_the_diet_type(self):
        labs = [lab("hba1c", 6.1)]
        vegetarian = rec("D_PLATE", labs=labs, diet_type="vegetarian").body
        self.assertIn("paneer", vegetarian)
        for word in ("fish", "chicken", "egg", "meat"):
            self.assertNotIn(word, vegetarian.lower())
        vegan = rec("D_PLATE", labs=labs, diet_type="vegan").body
        self.assertIn("tofu", vegan)
        for word in ("paneer", "curd", "egg", "fish", "chicken", "meat"):
            self.assertNotIn(word, vegan.lower())
        self.assertIn("eggs", rec("D_PLATE", labs=labs, diet_type="eggetarian").body)
        self.assertNotIn("fish", rec("D_PLATE", labs=labs, diet_type="eggetarian").body)
        self.assertIn("fish", rec("D_PLATE", labs=labs, diet_type="non_vegetarian").body)
        self.assertIn("dal, beans, eggs, fish or lean meat", rec("D_PLATE", labs=labs, diet_type=None).body)

    def test_plate_mentions_foods_to_avoid(self):
        labs = [lab("hba1c", 6.1)]
        self.assertNotIn("asked to avoid", rec("D_PLATE", labs=labs).body)
        self.assertNotIn("asked to avoid", rec("D_PLATE", labs=labs, foods_to_avoid="   ").body)
        body = rec("D_PLATE", labs=labs, foods_to_avoid=" peanuts, brinjal. ").body
        self.assertTrue(body.endswith("Foods you asked to avoid are left to you to swap out: peanuts, brinjal."), body)

    def test_log_meals(self):
        self.assertNotIn("D_LOG", codes())
        r = rec("D_LOG", stats={"food_days": 0})
        self.assertEqual((r.priority, r.category), (3, "diet"))


class SleepRules(unittest.TestCase):
    def test_short(self):
        r = rec("S_SHORT", stats={"sleep_nights": 5, "sleep_avg": 5.8})
        self.assertEqual((r.priority, r.category), (2, "sleep"))
        self.assertEqual(r.rationale, "You averaged 5.8 hours over 5 logged nights.")
        self.assertEqual(r.tasks[0]["title"], "In bed in time for 7.5 hours of sleep")
        self.assertEqual(rec("S_SHORT", stats={"sleep_nights": 5, "sleep_avg": 5.8}, sleep_goal=None).tasks[0]["title"],
                         "In bed in time for 7 hours of sleep")

    def test_boundaries(self):
        def sleep_codes(avg, nights=5):
            return [c for c in codes(stats={"sleep_nights": nights, "sleep_avg": avg}) if c.startswith("S_")]
        self.assertEqual(sleep_codes(6.9), ["S_SHORT"])
        self.assertEqual(sleep_codes(7.0), [])
        self.assertEqual(sleep_codes(9.5), [])
        self.assertEqual(sleep_codes(9.6), ["S_LONG"])

    def test_long(self):
        r = rec("S_LONG", stats={"sleep_nights": 7, "sleep_avg": 10.2})
        self.assertEqual((r.priority, r.category), (3, "sleep"))
        self.assertEqual(r.tasks, [])

    def test_too_few_nights_gives_no_verdict(self):
        for nights in (1, 2):
            got = [c for c in codes(stats={"sleep_nights": nights, "sleep_avg": 4.0}) if c.startswith("S_")]
            self.assertEqual(got, [], nights)
        self.assertIn("S_SHORT", codes(stats={"sleep_nights": 3, "sleep_avg": 4.0}))

    def test_log_sleep(self):
        r = rec("S_LOG", stats={"sleep_nights": 0, "sleep_avg": None})
        self.assertEqual((r.priority, r.category), (3, "sleep"))
        self.assertEqual([t["code"] for t in r.tasks], ["log_sleep"])


class BloodPressureAndLipidRules(unittest.TestCase):
    def test_blood_pressure(self):
        self.assertNotIn("BP_HIGH", codes(labs=[lab("sbp", 118), lab("dbp", 76)]))
        self.assertNotIn("BP_HIGH", codes(labs=[lab("sbp", 125), lab("dbp", 76)]))
        r = rec("BP_HIGH", labs=[lab("sbp", 132), lab("dbp", 84)])
        self.assertEqual((r.priority, r.category), (2, "medical"))
        self.assertEqual(r.rationale, "Blood pressure 132/84 mmHg on 14 Dec 2026: Raised (130/80 or above).")
        r = rec("BP_HIGH", labs=[lab("sbp", 150), lab("dbp", 95)])
        self.assertEqual(r.priority, 1)
        self.assertIn("High (140/90 or above)", r.rationale)

    def test_lipids_high(self):
        r = rec("L_HIGH", labs=[lab("ldl", 170), lab("chol", 214)])
        self.assertEqual((r.priority, r.category), (2, "medical"))
        self.assertIn("LDL 170 mg/dL", r.rationale)
        self.assertNotIn("Total cholesterol", r.rationale)        # borderline values are not listed as high
        self.assertNotIn("L_BORDERLINE", codes(labs=[lab("ldl", 170), lab("chol", 214)]))

    def test_low_hdl_counts_as_flagged(self):
        self.assertIn("L_HIGH", codes(labs=[lab("hdl", 42)], sex="female"))
        self.assertNotIn("L_HIGH", codes(labs=[lab("hdl", 42)], sex="male"))
        self.assertIn("HDL 42 mg/dL", rec("L_HIGH", labs=[lab("hdl", 42)], sex="female").rationale)

    def test_lipids_borderline(self):
        r = rec("L_BORDERLINE", labs=[lab("chol", 214), lab("ldl", 138), lab("tg", 171), lab("hdl", 55)])
        self.assertEqual((r.priority, r.category), (3, "diet"))
        for name in ("LDL 138", "Total cholesterol 214", "Triglycerides 171"):
            self.assertIn(name, r.rationale)

    def test_normal_lipids_fire_nothing(self):
        got = codes(labs=[lab("chol", 170), lab("ldl", 95), lab("tg", 110), lab("hdl", 58)])
        self.assertNotIn("L_HIGH", got)
        self.assertNotIn("L_BORDERLINE", got)


class Ordering(unittest.TestCase):
    BUSY = dict(labs=[lab("hba1c", 6.1), lab("fpg", 62), lab("sbp", 150), lab("dbp", 95), lab("ldl", 170)],
                bmi=31.0, weight=92.0, ml="high",
                stats={"active_minutes": 40, "activity_days": 2, "sugary": 6, "food_days": 0, "sleep_nights": 5, "sleep_avg": 5.5})

    def test_sorted_by_priority_then_category(self):
        recs = build(**self.BUSY)
        order = list(recommender.CATEGORIES)
        keys = [(r.priority, order.index(r.category)) for r in recs]
        self.assertEqual(keys, sorted(keys))
        self.assertEqual(recs[0].priority, 1)
        self.assertEqual({r.rule_code for r in recs},
                         {"G_PREDIABETES", "G_LOW", "BP_HIGH", "W_LOSS", "A_MORE", "D_SUGARY", "D_PLATE", "D_LOG",
                          "S_SHORT", "L_HIGH"})

    def test_rule_codes_are_unique_and_fields_are_filled(self):
        for kwargs in (self.BUSY, {}, {"known_condition": "type2"}, {"labs": [lab("hba1c", 5.1)], "ml": "elevated"}):
            recs = build(**kwargs)
            seen = [r.rule_code for r in recs]
            self.assertEqual(len(seen), len(set(seen)))
            for r in recs:
                self.assertIn(r.category, recommender.CATEGORIES)
                self.assertIn(r.priority, (1, 2, 3))
                for text in (r.title, r.body, r.rationale):
                    self.assertTrue(text.strip(), r.rule_code)
                    self.assertNotIn("None", text, r.rule_code)
                    self.assertNotIn("  ", text, r.rule_code)
                    self.assertNotRegex(text, r"\.\.|\s[.,;]| $|^ ", r.rule_code)
                self.assertRegex(r.body, r"[.!?]$", r.rule_code)
                self.assertRegex(r.fingerprint, r"^[0-9a-f]{16}$")
                for task in r.tasks:
                    self.assertTrue({"code", "title", "category"} <= set(task))
                    self.assertIn(task["category"], recommender.CATEGORIES)

    def test_task_codes_are_unique_across_a_plan(self):
        tasks = [t["code"] for r in build(**self.BUSY) for t in r.tasks]
        self.assertEqual(len(tasks), len(set(tasks)))

    def test_build_does_not_change_its_input(self):
        import copy
        context = ctx(**self.BUSY)
        before = copy.deepcopy(context)
        recommender.build(context)
        self.assertEqual(context, before)

    def test_no_recommendation_prescribes_medicine(self):
        for kwargs in (self.BUSY, {}, {"known_condition": "type1"}, {"labs": [lab("hba1c", 9.0), lab("fpg", 210)]}):
            for r in build(**kwargs):
                self.assertNotRegex(r.title + " " + r.body,
                                    re.compile(r"metformin|insulin dose|\d\s*mg\b(?!\s*/)|tablet|take \d", re.I), r.rule_code)


class Fingerprints(unittest.TestCase):
    def prints(self, **kwargs):
        return {r.rule_code: r.fingerprint for r in build(**kwargs)}

    def test_same_state_with_different_weekly_numbers_keeps_the_fingerprint(self):
        first = self.prints(labs=[lab("hba1c", 6.1)], bmi=27.0, weight=80.0,
                            stats={"active_minutes": 60, "activity_days": 2, "sugary": 4, "sleep_nights": 4, "sleep_avg": 6.1})
        second = self.prints(labs=[lab("hba1c", 6.1)], bmi=27.0, weight=80.0,
                             stats={"active_minutes": 120, "activity_days": 5, "sugary": 9, "sleep_nights": 7, "sleep_avg": 6.6})
        self.assertEqual(first, second)
        self.assertTrue({"G_PREDIABETES", "W_LOSS", "A_MORE", "D_SUGARY", "D_PLATE", "S_SHORT"} <= set(first))

    def test_same_band_with_a_different_lab_value_keeps_the_fingerprint(self):
        self.assertEqual(self.prints(labs=[lab("hba1c", 5.8)])["G_PREDIABETES"],
                         self.prints(labs=[lab("hba1c", 6.3)])["G_PREDIABETES"])
        self.assertEqual(self.prints(bmi=26.0, weight=75.0)["W_LOSS"], self.prints(bmi=29.0, weight=84.0)["W_LOSS"])

    def test_changes_when_the_clinical_state_changes(self):
        one = self.prints(labs=[lab("hba1c", 6.1)])["G_PREDIABETES"]
        two = self.prints(labs=[lab("hba1c", 6.1), lab("fpg", 112)])["G_PREDIABETES"]
        self.assertNotEqual(one, two)
        self.assertNotEqual(self.prints(labs=[lab("hba1c", 6.8)])["G_DIABETES_RANGE"],
                            self.prints(labs=[lab("hba1c", 6.8), lab("fpg", 140)])["G_DIABETES_RANGE"])
        self.assertNotEqual(self.prints(bmi=27.0)["W_LOSS"], self.prints(bmi=32.0)["W_LOSS"])
        self.assertNotEqual(self.prints(labs=[lab("sbp", 132), lab("dbp", 84)])["BP_HIGH"],
                            self.prints(labs=[lab("sbp", 150), lab("dbp", 95)])["BP_HIGH"])
        self.assertNotEqual(self.prints(ml="elevated")["G_NO_LABS"], self.prints(ml="high")["G_NO_LABS"])
        self.assertNotEqual(self.prints(known_condition="type1")["G_KNOWN"], self.prints(known_condition="type2")["G_KNOWN"])
        self.assertNotEqual(self.prints(labs=[lab("ldl", 170)])["L_HIGH"],
                            self.prints(labs=[lab("ldl", 170), lab("tg", 260)])["L_HIGH"])

    def test_different_rules_never_share_a_fingerprint(self):
        prints = self.prints(**Ordering.BUSY)
        self.assertEqual(len(set(prints.values())), len(prints))

    def test_fingerprint_is_stable_between_runs(self):
        # sha256 of "rule|state": must not depend on hash randomisation, or reviews would be lost on restart.
        r = rec("A_START", stats={"active_minutes": 0, "activity_days": 0})
        import hashlib
        self.assertEqual(r.fingerprint, hashlib.sha256(b"A_START|none").hexdigest()[:16])


if __name__ == "__main__":
    unittest.main()
