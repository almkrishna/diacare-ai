"""Clinical-threshold screening: every band boundary, staleness, and the secondary findings."""
import json
import unittest
from datetime import date, timedelta

from diacare import config
from diacare.services.clinical import CATEGORY_LABELS, assess, bmi_band, thresholds

TODAY = date(2026, 12, 22)
RECENT = "2026-12-14"


def lab(code, value, measured_on=RECENT, unit=None):
    units = {"hba1c": "%", "sbp": "mmHg", "dbp": "mmHg"}
    return {"test_code": code, "value": value, "unit": unit or units.get(code, "mg/dL"), "measured_on": measured_on}


def run(*rows, sex=None, bmi=None, today=TODAY):
    return assess({row["test_code"]: row for row in rows}, sex=sex, bmi_value=bmi, today=today)


def bands(result):
    return {(f["test_code"], f["band"]) for f in result["findings"]}


def other(result, key):
    return next((item for item in result["other"] if item["key"] == key), None)


class ThresholdFile(unittest.TestCase):
    def test_published_cut_offs(self):
        with open(config.THRESHOLDS_PATH, encoding="utf-8") as fh:
            cfg = json.load(fh)
        self.assertEqual(cfg, thresholds())
        g = cfg["glycaemic"]
        self.assertEqual((g["hba1c"]["prediabetes"], g["hba1c"]["diabetes"]), (5.7, 6.5))
        self.assertEqual((g["fpg"]["prediabetes"], g["fpg"]["diabetes"]), (100, 126))
        self.assertEqual((g["ogtt2h"]["prediabetes"], g["ogtt2h"]["diabetes"]), (140, 200))
        self.assertEqual(g["random_or_post_meal"]["diabetes_with_symptoms"], 200)
        self.assertEqual((g["low"]["low"], g["low"]["very_low"]), (70, 54))
        self.assertEqual(cfg["max_age_days"], 365)
        bp = cfg["blood_pressure"]
        self.assertEqual((bp["elevated_systolic"], bp["stage1_systolic"], bp["stage1_diastolic"],
                          bp["stage2_systolic"], bp["stage2_diastolic"]), (120, 130, 80, 140, 90))
        lip = cfg["lipids"]
        self.assertEqual((lip["chol"]["borderline"], lip["chol"]["high"]), (200, 240))
        self.assertEqual((lip["ldl"]["borderline"], lip["ldl"]["high"]), (130, 160))
        self.assertEqual((lip["tg"]["borderline"], lip["tg"]["high"]), (150, 200))
        self.assertEqual((lip["hdl"]["low_male"], lip["hdl"]["low_female"]), (40, 50))
        self.assertEqual(cfg["bmi"][cfg["bmi"]["scheme"]], {"underweight": 18.5, "overweight": 25.0, "obese": 30.0})
        self.assertEqual((cfg["cgm"]["range_low"], cfg["cgm"]["range_high"], cfg["cgm"]["time_in_range_goal_pct"]), (70, 180, 70))
        life = cfg["lifestyle"]
        self.assertEqual((life["activity_minutes_per_week"], life["sleep_hours_min"], life["sleep_hours_max"]), (150, 7, 9))


class GlycaemicBoundaries(unittest.TestCase):
    def check(self, code, value, category):
        result = run(lab(code, value))
        self.assertEqual(result["category"], category, f"{code} {value}")
        self.assertEqual(result["label"], CATEGORY_LABELS[category])
        self.assertIn((code, category), bands(result))
        self.assertEqual(result["diagnostic_hits"], 1 if category == "diabetes_range" else 0)
        return result

    def test_hba1c(self):
        self.check("hba1c", 5.6, "normal")
        self.check("hba1c", 5.7, "prediabetes")
        self.check("hba1c", 6.4, "prediabetes")
        self.check("hba1c", 6.5, "diabetes_range")
        self.check("hba1c", 4.8, "normal")
        self.check("hba1c", 11.0, "diabetes_range")

    def test_fasting_glucose(self):
        self.check("fpg", 99, "normal")
        self.check("fpg", 99.9, "normal")
        self.check("fpg", 100, "prediabetes")
        self.check("fpg", 125, "prediabetes")
        self.check("fpg", 125.9, "prediabetes")
        self.check("fpg", 126, "diabetes_range")

    def test_ogtt(self):
        self.check("ogtt2h", 139, "normal")
        self.check("ogtt2h", 140, "prediabetes")
        self.check("ogtt2h", 199, "prediabetes")
        self.check("ogtt2h", 200, "diabetes_range")

    def test_worst_test_sets_the_category(self):
        self.assertEqual(run(lab("hba1c", 5.2), lab("fpg", 110))["category"], "prediabetes")
        self.assertEqual(run(lab("hba1c", 6.0), lab("fpg", 130))["category"], "diabetes_range")
        self.assertEqual(run(lab("hba1c", 6.9), lab("fpg", 90))["category"], "diabetes_range")
        self.assertEqual(run(lab("hba1c", 5.2), lab("fpg", 90), lab("ogtt2h", 120))["category"], "normal")

    def test_finding_text_names_the_range(self):
        finding = run(lab("hba1c", 6.1))["findings"][0]
        self.assertEqual(finding["text"], "In the prediabetes range (5.7 to below 6.5 %).")
        self.assertEqual(finding["display"], "HbA1c 6.1 % on 14 Dec 2026")
        self.assertEqual(finding["name"], "HbA1c")
        self.assertEqual((finding["value"], finding["unit"], finding["measured_on"]), (6.1, "%", RECENT))
        self.assertEqual(run(lab("fpg", 126))["findings"][0]["text"], "In the diabetes range (126 mg/dL or higher).")
        self.assertEqual(run(lab("fpg", 92))["findings"][0]["text"], "In the normal range (below 100 mg/dL).")

    def test_result_keys(self):
        result = run(lab("hba1c", 6.1))
        self.assertEqual(set(result), {"category", "label", "summary", "findings", "diagnostic_hits", "stale", "other",
                                       "thresholds_version"})
        self.assertEqual(result["thresholds_version"], thresholds()["version"])


class DiagnosticHits(unittest.TestCase):
    def test_one_test_in_the_diabetes_range_asks_for_confirmation(self):
        result = run(lab("hba1c", 6.8), lab("fpg", 110))
        self.assertEqual(result["category"], "diabetes_range")
        self.assertEqual(result["diagnostic_hits"], 1)
        self.assertIn("second test", result["summary"])
        self.assertNotIn("More than one test", result["summary"])

    def test_two_tests_in_the_diabetes_range(self):
        result = run(lab("hba1c", 6.8), lab("fpg", 131))
        self.assertEqual(result["diagnostic_hits"], 2)
        self.assertIn("More than one test", result["summary"])
        self.assertIn("only a clinician", result["summary"])

    def test_three_tests(self):
        result = run(lab("hba1c", 7.0), lab("fpg", 140), lab("ogtt2h", 230))
        self.assertEqual(result["diagnostic_hits"], 3)
        self.assertIn("More than one test", result["summary"])      # the wording must not say "two" here

    def test_very_high_blood_pressure_is_marked_urgent(self):
        for systolic, diastolic, urgent in ((142, 90, False), (179, 119, False), (180, 95, True), (150, 120, True)):
            bp = other(run(lab("sbp", systolic), lab("dbp", diastolic)), "bp")
            self.assertEqual((bp["band"], bp["urgent"]), ("high", urgent), (systolic, diastolic))
        self.assertIn("prompt medical attention", other(run(lab("sbp", 185), lab("dbp", 125)), "bp")["text"])

    def test_very_low_glucose_is_marked_urgent(self):
        for value, urgent in ((68, False), (54, False), (53, True)):
            low = [f for f in run(lab("fpg", value))["findings"] if f["band"] == "low"]
            self.assertEqual([f["urgent"] for f in low], [urgent], value)

    def test_random_glucose_does_not_count_as_a_diagnostic_test(self):
        result = run(lab("hba1c", 6.8), lab("rbg", 240))
        self.assertEqual(result["diagnostic_hits"], 1)
        self.assertIn("second test", result["summary"])

    def test_summaries_for_the_other_categories(self):
        self.assertIn("prediabetes range", run(lab("hba1c", 6.0))["summary"])
        self.assertIn("normal range", run(lab("hba1c", 5.2))["summary"])
        self.assertIn("12 months", run()["summary"])


class RandomAndPostMeal(unittest.TestCase):
    def test_200_or_more_is_diabetes_range(self):
        for code in ("rbg", "ppg"):
            result = run(lab(code, 200))
            self.assertEqual(result["category"], "diabetes_range", code)
            self.assertIn((code, "diabetes_range"), bands(result))
            self.assertEqual(result["diagnostic_hits"], 0)
            self.assertIn("symptoms", result["findings"][0]["text"])

    def test_140_to_199_is_only_flagged(self):
        for code in ("rbg", "ppg"):
            for value in (140, 199):
                result = run(lab(code, value))
                self.assertEqual(result["category"], "insufficient", f"{code} {value}")
                self.assertIn((code, "elevated"), bands(result))

    def test_below_140_cannot_classify(self):
        result = run(lab("rbg", 139))
        self.assertEqual(result["category"], "insufficient")
        self.assertIn(("rbg", "normal"), bands(result))

    def test_does_not_lower_a_diagnostic_result(self):
        self.assertEqual(run(lab("hba1c", 6.0), lab("rbg", 110))["category"], "prediabetes")

    def test_raises_a_normal_diagnostic_result(self):
        self.assertEqual(run(lab("hba1c", 5.2), lab("ppg", 250))["category"], "diabetes_range")


class LowGlucose(unittest.TestCase):
    def test_below_70_gives_a_low_finding(self):
        for code in ("fpg", "ppg", "rbg", "ogtt2h"):
            result = run(lab(code, 65))
            lows = [f for f in result["findings"] if f["band"] == "low"]
            self.assertEqual(len(lows), 1, code)
            self.assertEqual(lows[0]["test_code"], code)
            self.assertIn("low (below 70 mg/dL)", lows[0]["text"])
            self.assertNotIn("very low", lows[0]["text"])

    def test_below_54_is_very_low(self):
        self.assertEqual([f for f in run(lab("rbg", 50))["findings"] if f["band"] == "low"][0]["text"],
                         "This glucose value is very low (below 54 mg/dL).")
        self.assertEqual([f for f in run(lab("rbg", 54))["findings"] if f["band"] == "low"][0]["text"],
                         "This glucose value is low (below 70 mg/dL).")

    def test_70_is_not_low(self):
        self.assertFalse([f for f in run(lab("fpg", 70))["findings"] if f["band"] == "low"])

    def test_hba1c_has_no_low_finding(self):
        self.assertFalse([f for f in run(lab("hba1c", 4.0))["findings"] if f["band"] == "low"])

    def test_a_low_fasting_value_is_not_called_normal(self):
        result = run(lab("fpg", 50))
        self.assertEqual(result["category"], "normal")          # nothing is raised
        for finding in result["findings"]:
            self.assertNotIn("In the normal range", finding["text"])
        self.assertIn("low", result["summary"])
        self.assertNotEqual(result["summary"], "Your confirmed glucose results are in the normal range.")


class Staleness(unittest.TestCase):
    def test_exactly_365_days_old_is_still_used(self):
        day = (TODAY - timedelta(days=365)).isoformat()
        result = run(lab("hba1c", 6.1, day))
        self.assertEqual(result["category"], "prediabetes")
        self.assertEqual(result["stale"], [])

    def test_older_than_365_days_is_not_used_and_is_listed(self):
        day = (TODAY - timedelta(days=366)).isoformat()
        result = run(lab("hba1c", 6.8, day))
        self.assertEqual(result["category"], "insufficient")
        self.assertEqual(result["findings"], [])
        self.assertEqual(result["diagnostic_hits"], 0)
        self.assertEqual(result["stale"], [{"name": "HbA1c", "measured_on": day}])

    def test_fresh_and_stale_together(self):
        old = (TODAY - timedelta(days=500)).isoformat()
        result = run(lab("hba1c", 7.2, old), lab("fpg", 104))
        self.assertEqual(result["category"], "prediabetes")
        self.assertEqual(bands(result), {("fpg", "prediabetes")})
        self.assertEqual([s["name"] for s in result["stale"]], ["HbA1c"])

    def test_stale_lipids_and_blood_pressure_are_dropped_quietly(self):
        old = (TODAY - timedelta(days=400)).isoformat()
        result = run(lab("chol", 260, old), lab("sbp", 150, old), lab("dbp", 95, old), lab("rbg", 250, old))
        self.assertEqual(result["other"], [])
        self.assertEqual(result["stale"], [])
        self.assertEqual(result["category"], "insufficient")

    def test_today_defaults_to_the_real_date(self):
        result = assess({"hba1c": lab("hba1c", 6.1, date.today().isoformat())})
        self.assertEqual(result["category"], "prediabetes")


class NoData(unittest.TestCase):
    def test_insufficient_without_any_labs(self):
        result = run()
        self.assertEqual(result["category"], "insufficient")
        self.assertEqual(result["label"], "Not enough lab data")
        self.assertEqual((result["findings"], result["stale"], result["other"], result["diagnostic_hits"]), ([], [], [], 0))
        self.assertIn("cannot be classified", result["summary"])

    def test_lipids_alone_do_not_classify(self):
        result = run(lab("chol", 180), lab("hdl", 55))
        self.assertEqual(result["category"], "insufficient")
        self.assertEqual(len(result["other"]), 2)


class BloodPressure(unittest.TestCase):
    def band(self, systolic, diastolic):
        return other(run(lab("sbp", systolic), lab("dbp", diastolic)), "bp")["band"]

    def test_bands(self):
        self.assertEqual(self.band(119, 79), "normal")
        self.assertEqual(self.band(120, 79), "borderline")
        self.assertEqual(self.band(129, 79), "borderline")
        self.assertEqual(self.band(130, 79), "elevated")
        self.assertEqual(self.band(119, 80), "elevated")
        self.assertEqual(self.band(139, 89), "elevated")
        self.assertEqual(self.band(140, 70), "high")
        self.assertEqual(self.band(118, 90), "high")
        self.assertEqual(self.band(180, 120), "high")

    def test_display(self):
        item = other(run(lab("sbp", 132.0), lab("dbp", 84.0)), "bp")
        self.assertEqual(item["display"], "Blood pressure 132/84 mmHg on 14 Dec 2026")
        self.assertEqual(item["text"], "Raised (130/80 or above).")
        self.assertEqual(item["name"], "Blood pressure")

    def test_needs_both_numbers(self):
        self.assertIsNone(other(run(lab("sbp", 150)), "bp"))
        self.assertIsNone(other(run(lab("dbp", 95)), "bp"))


class Lipids(unittest.TestCase):
    def band(self, code, value, sex=None):
        return other(run(lab(code, value), sex=sex), code)["band"]

    def test_total_cholesterol(self):
        self.assertEqual([self.band("chol", v) for v in (199, 200, 239, 240)], ["normal", "borderline", "borderline", "high"])

    def test_ldl(self):
        self.assertEqual([self.band("ldl", v) for v in (129, 130, 159, 160)], ["normal", "borderline", "borderline", "high"])

    def test_triglycerides(self):
        self.assertEqual([self.band("tg", v) for v in (149, 150, 199, 200)], ["normal", "borderline", "borderline", "high"])

    def test_text_shows_the_range(self):
        self.assertEqual(other(run(lab("chol", 214)), "chol")["text"], "Borderline high (200 to 239 mg/dL).")
        self.assertEqual(other(run(lab("ldl", 170)), "ldl")["text"], "High (160 mg/dL or above).")
        self.assertEqual(other(run(lab("tg", 120)), "tg")["text"], "Desirable (below 150 mg/dL).")
        self.assertEqual(other(run(lab("chol", 214)), "chol")["display"], "Total cholesterol 214 mg/dL on 14 Dec 2026")

    def test_hdl_cut_off_depends_on_sex(self):
        self.assertEqual(self.band("hdl", 39, "male"), "low")
        self.assertEqual(self.band("hdl", 40, "male"), "normal")
        self.assertEqual(self.band("hdl", 45, "male"), "normal")
        self.assertEqual(self.band("hdl", 45, "female"), "low")
        self.assertEqual(self.band("hdl", 49, "female"), "low")
        self.assertEqual(self.band("hdl", 50, "female"), "normal")

    def test_hdl_text_names_the_cut_off_used(self):
        self.assertIn("below 40 mg/dL", other(run(lab("hdl", 35), sex="male"), "hdl")["text"])
        self.assertIn("below 50 mg/dL", other(run(lab("hdl", 35), sex="female"), "hdl")["text"])

    def test_lipids_do_not_change_the_glucose_category(self):
        result = run(lab("hba1c", 5.2), lab("chol", 300), lab("ldl", 200), lab("tg", 500), lab("hdl", 20))
        self.assertEqual(result["category"], "normal")
        self.assertEqual([item["key"] for item in result["other"]], ["chol", "ldl", "tg", "hdl"])


class Bmi(unittest.TestCase):
    def test_bands(self):
        self.assertIsNone(bmi_band(None))
        self.assertEqual(bmi_band(18.4), "underweight")
        self.assertEqual(bmi_band(18.5), "healthy")
        self.assertEqual(bmi_band(24.9), "healthy")
        self.assertEqual(bmi_band(25.0), "overweight")
        self.assertEqual(bmi_band(29.9), "overweight")
        self.assertEqual(bmi_band(30.0), "obese")
        self.assertEqual(bmi_band(45), "obese")

    def test_bmi_in_other_findings(self):
        item = other(run(bmi=27.4), "bmi")
        self.assertEqual((item["band"], item["bmi_band"], item["text"]), ("borderline", "overweight", "Overweight range."))
        self.assertEqual(item["display"], "BMI 27.4 kg/m²")
        self.assertEqual(other(run(bmi=22), "bmi")["band"], "normal")
        self.assertEqual(other(run(bmi=33), "bmi")["band"], "high")
        self.assertEqual(other(run(bmi=17), "bmi")["band"], "low")
        self.assertIsNone(other(run(), "bmi"))


if __name__ == "__main__":
    unittest.main()
