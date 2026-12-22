"""Lab catalogue, unit conversion, the report-text parser, report dates and OCR row rebuilding."""
import unittest
from datetime import date

from diacare.services import labs
from diacare.services.labs import find_report_date, parse_lab_text, to_canonical, words_to_lines

TODAY = date(2026, 12, 22)


def parsed(text):
    """{test code: candidate} for a piece of report text."""
    return {c["test_code"]: c for c in parse_lab_text(text)}


class ParserCase(unittest.TestCase):
    def one(self, line, code, value, original_unit=None):
        found = parse_lab_text(line)
        self.assertEqual([c["test_code"] for c in found], [code], line)
        cand = found[0]
        self.assertAlmostEqual(cand["value"], value, places=2, msg=line)
        self.assertEqual(cand["unit"], labs.TESTS[code]["unit"], line)
        self.assertTrue(cand["plausible"], line)
        if original_unit:
            self.assertEqual(cand["original_unit"], original_unit, line)
        return cand

    def nothing(self, line):
        self.assertEqual(parse_lab_text(line), [], line)


class ParserFindsValues(ParserCase):
    def test_hba1c_with_method_and_reference_range(self):
        cand = self.one("HbA1c (HPLC) 6.8 % 4.0-5.6", "hba1c", 6.8, "%")
        self.assertEqual(cand["original_value"], 6.8)
        self.assertIsNone(cand["note"])
        self.assertEqual(cand["raw"], "HbA1c (HPLC) 6.8 % 4.0-5.6")

    def test_hba1c_spellings(self):
        for line in ("Glycosylated Haemoglobin (HbA1c) 6.1 %", "Glycated Hemoglobin 6.1 %", "HBA1C, GLYCATED HEMOGLOBIN 6.10 %",
                     "HbA1c: 6.1% (Normal: <5.7)", "HbA1C 6.1 % 4.0 to 5.6", "Hb A1c - 6.1 %", "A1c 6.1 %",
                     "HbA1c (Glycosylated Hemoglobin) H 6.1 %", "Glycated Hb 6.1 %"):
            self.one(line, "hba1c", 6.1, "%")

    def test_hba1c_in_mmol_per_mol_is_converted(self):
        cand = self.one("HbA1c 48 mmol/mol", "hba1c", 6.5, "mmol/mol")
        self.assertEqual(cand["original_value"], 48.0)
        self.one("HbA1c IFCC 43 mmol/mol", "hba1c", 6.1, "mmol/mol")

    def test_hba1c_percent_wins_when_both_units_are_printed(self):
        self.one("HbA1c 6.1 % (43 mmol/mol)", "hba1c", 6.1, "%")

    def test_fasting_glucose_formats(self):
        self.one("Fasting Blood Sugar (FBS) : 132 mg/dL", "fpg", 132, "mg/dL")
        for line in ("FBS 112 mg/dl (70 - 100)", "Plasma Glucose - Fasting (GOD-POD) 112 mg/dL",
                     "Plasma Glucose Fasting (FPG) 112.0 mg/dl 70.0-100.0", "Fasting Plasma Glucose 112 mg/dL 70-100",
                     "Blood Sugar Fasting 112 mg%", "Glucose fasting plasma 112 mg/dl 74-99", "FPG: 112 mg/dL"):
            self.one(line, "fpg", 112, "mg/dL")

    def test_fasting_glucose_in_mmol_is_converted(self):
        cand = self.one("Glucose, Fasting 7.2 mmol/L", "fpg", 129.7, "mmol/L")
        self.assertEqual(cand["original_value"], 7.2)
        self.one("Fasting Blood Glucose [FBG] 5.6 mmol/l", "fpg", 100.9, "mmol/L")

    def test_post_meal_glucose(self):
        for line in ("PPBS 168 mg/dl", "Post Prandial Blood Sugar (PPBS) 168 mg/dL 70 - 140",
                     "Blood Sugar Post-Prandial (2 hrs) 168 mg/dL", "Glucose - Post Prandial (2 Hrs) 168 mg/dL",
                     "PP2BS 168 mg/dl", "Postprandial glucose 168 mg/dL", "Glucose after meal 168 mg/dL",
                     "Post Prandial Blood Sugar (PPBS) 168 mg/dL < 140"):
            self.one(line, "ppg", 168, "mg/dL")

    def test_random_glucose(self):
        self.one("Random Blood Sugar 210 mg/dL", "rbg", 210, "mg/dL")
        self.one("Glucose (Random) 11.7 mmol/L", "rbg", 210.8, "mmol/L")
        self.one("RBS: 210 mg/dL", "rbg", 210, "mg/dL")

    def test_glucose_without_timing_is_treated_as_random_with_a_note(self):
        cand = self.one("Glucose 105 mg/dL", "rbg", 105)
        self.assertIn("random", cand["note"])

    def test_ogtt_two_hour(self):
        for line in ("OGTT 2-hour glucose 162 mg/dL", "Glucose Tolerance Test - 2 Hour 162 mg/dL",
                     "75 g OGTT 120 min 162 mg/dL", "OGTT (75 g) 2 hr: 162 mg/dL", "GTT 2 hours 162 mg/dL"):
            self.one(line, "ogtt2h", 162, "mg/dL")

    def test_ogtt_fasting_sample_counts_as_fasting_glucose(self):
        self.one("OGTT fasting 98 mg/dL", "fpg", 98)

    def test_ogtt_one_hour_sample_is_ignored(self):
        self.nothing("OGTT 1 hour 180 mg/dL")
        self.nothing("Glucose tolerance 60 min 180 mg/dL")

    def test_lipids(self):
        for line in ("Total Cholesterol 214 mg/dL < 200", "Cholesterol - Total 214 mg/dL", "Serum Cholesterol 214 mg/dL",
                     "Cholesterol Total : 214.0 mg/dL", "Total Cholesterol 214 mg/dL Desirable: < 200", "T. Chol 214 mg/dL"):
            self.one(line, "chol", 214, "mg/dL")
        for line in ("LDL Cholesterol 138 mg/dL", "LDL Cholesterol (Direct) 138 mg/dL", "Direct LDL 138 mg/dL",
                     "LDL-C 138 mg/dL", "LDL Cholesterol 138 mg/dL < 100"):
            self.one(line, "ldl", 138, "mg/dL")
        for line in ("HDL Cholesterol 42 mg/dL", "HDL Cholesterol 42 mg/dL > 40", "HDL cholesterol : 42 mg / dl", "HDL-C 42 mg/dL"):
            self.one(line, "hdl", 42, "mg/dL")
        for line in ("Triglycerides 171 mg/dL", "Triglycerides (TG) 171 mg/dL <150", "Serum Triglyceride 171 mg/dl", "TG 171 mg/dL"):
            self.one(line, "tg", 171, "mg/dL")

    def test_lipids_in_mmol_are_converted(self):
        self.one("Cholesterol, Total 5.5 mmol/L", "chol", 212.7, "mmol/L")
        self.one("LDL-C 3.6 mmol/L", "ldl", 139.2, "mmol/L")
        self.one("HDL-C 1.1 mmol/L", "hdl", 42.5, "mmol/L")
        self.one("Triglycerides 1.9 mmol/L", "tg", 168.3, "mmol/L")

    def test_creatinine(self):
        self.one("Serum Creatinine 0.9 mg/dL", "creat", 0.9, "mg/dL")
        self.one("Creatinine, Serum 0.9 mg/dL 0.6 - 1.2", "creat", 0.9, "mg/dL")
        self.one("S. Creatinine 1.24 mg/dl", "creat", 1.24, "mg/dL")
        for line in ("Creatinine 80 µmol/L", "Creatinine 80 umol/L", "Creatinine 80 μmol/L"):
            cand = self.one(line, "creat", 0.9, "µmol/L")
            self.assertEqual(cand["original_value"], 80.0)

    def test_blood_pressure(self):
        for line in ("BP: 132/84 mmHg", "Blood Pressure 132 / 84 mm Hg", "B.P. 132/84", "Blood Pressure: 132/84 mmHg",
                     "Pulse 72 bpm BP 132/84"):
            found = parsed(line)
            self.assertEqual(set(found), {"sbp", "dbp"}, line)
            self.assertEqual(found["sbp"]["value"], 132.0)
            self.assertEqual(found["dbp"]["value"], 84.0)
            self.assertEqual(found["sbp"]["unit"], "mmHg")

    def test_blood_pressure_that_makes_no_sense_is_ignored(self):
        self.nothing("Blood pressure: 84/132")       # diastolic above systolic
        self.nothing("BP 400/20")


class ParserIgnoresLookalikes(ParserCase):
    def test_vldl_is_not_ldl_or_total_cholesterol(self):
        self.nothing("VLDL Cholesterol 34 mg/dL")
        self.nothing("VLDL 34 mg/dL")

    def test_non_hdl_is_not_hdl(self):
        self.nothing("Non-HDL Cholesterol 172 mg/dL")
        self.nothing("Non HDL Cholesterol 172 mg/dL")

    def test_ratios_are_ignored(self):
        for line in ("LDL/HDL Ratio 3.3", "LDL / HDL Ratio 3.3", "Total Cholesterol/HDL Ratio 5.1", "Chol/HDL ratio 5.1",
                     "BUN/Creatinine Ratio 15", "Albumin/Creatinine Ratio 12"):
            self.nothing(line)

    def test_estimated_average_glucose_is_ignored(self):
        for line in ("Estimated Average Glucose (eAG) 140 mg/dL", "eAG 140 mg/dL", "Mean Plasma Glucose 140 mg/dL",
                     "Average Blood Glucose 128", "Estimated average glucose (from HbA1c) 140 mg/dL"):
            self.nothing(line)

    def test_urine_glucose_is_ignored(self):
        for line in ("Urine Glucose Nil", "Urine Sugar (Fasting) 2 +", "Glucose (Urine) 50 mg/dL"):
            self.nothing(line)

    def test_reference_range_only_lines_are_ignored(self):
        for line in ("HbA1c 4.0 - 5.6", "HbA1c 4.0 - 5.6 %", "HbA1c 4.0 to 5.6 %", "Fasting glucose 70-100 mg/dL",
                     "Total Cholesterol < 200", "Post Prandial Blood Sugar (PPBS) <140 mg/dL", "HDL Cholesterol > 40",
                     "HbA1c: up to 5.6 %", "HbA1c below 5.7 % is normal", "Triglycerides less than 150 mg/dL"):
            self.nothing(line)

    def test_reference_limit_before_the_result_is_skipped(self):
        self.one("HbA1c  <5.7  6.1 %", "hba1c", 6.1, "%")

    def test_creatinine_lookalikes_are_ignored(self):
        for line in ("Creatinine Clearance 95 mL/min", "Urine Creatinine 110 mg/dL", "eGFR (Creatinine) 92 mL/min/1.73m2",
                     "Creatine Kinase 120 U/L"):
            self.nothing(line)

    def test_other_tests_are_ignored(self):
        for line in ("Hemoglobin 13.5 g/dL", "Fasting Insulin 12 µU/mL", "Tg antibodies 20 IU/mL",
                     "Glucose-6-Phosphate Dehydrogenase (G6PD) 12.5 U/g Hb", "Age 45 years", "T3 1.2 ng/mL", "", "   "):
            self.nothing(line)

    def test_dates_and_times_on_a_result_line_are_not_values(self):
        self.one("Fasting Blood Sugar (08:30) 112 mg/dL", "fpg", 112, "mg/dL")
        self.one("HbA1c 14/12/2026 6.1 %", "hba1c", 6.1, "%")
        self.one("HbA1c 14-Dec-2026 6.1 %", "hba1c", 6.1, "%")
        self.one("HbA1c 6.1 % 2026-12-14", "hba1c", 6.1, "%")

    def test_none_and_empty_text(self):
        self.assertEqual(parse_lab_text(None), [])
        self.assertEqual(parse_lab_text(""), [])


class ParserDetails(ParserCase):
    def test_value_on_the_next_line(self):
        self.assertEqual(parsed("HbA1c\n6.8 %")["hba1c"]["value"], 6.8)
        self.assertEqual(parsed("Fasting Plasma Glucose\n: 112 mg/dL")["fpg"]["value"], 112.0)
        found = parsed("Test\nHbA1c (HPLC)\n6.8\n%\nTotal Cholesterol\n214 mg/dL")
        self.assertEqual(found["hba1c"]["value"], 6.8)
        self.assertEqual(found["chol"]["value"], 214.0)

    def test_next_line_is_not_used_when_it_is_another_test_or_a_range(self):
        self.assertEqual(set(parsed("HbA1c\nFasting glucose 112 mg/dL")), {"fpg"})
        self.assertEqual(parse_lab_text("HbA1c\n4.0 - 5.6"), [])

    def test_comma_decimal(self):
        cand = self.one("HbA1c 6,8 %", "hba1c", 6.8, "%")
        self.assertEqual(cand["original_value"], 6.8)
        self.one("Glucose, Fasting 7,2 mmol/L", "fpg", 129.7, "mmol/L")

    def test_missing_unit_is_guessed_and_noted(self):
        cand = self.one("HbA1c 6.8", "hba1c", 6.8, "%")
        self.assertIn("assumed", cand["note"])
        self.assertIn("%", cand["note"])
        cand = self.one("HbA1c 48", "hba1c", 6.5, "mmol/mol")
        self.assertIn("mmol/mol", cand["note"])
        cand = self.one("Fasting glucose 7.2", "fpg", 129.7, "mmol/L")
        self.assertIn("mmol/L", cand["note"])
        cand = self.one("Fasting glucose 132", "fpg", 132, "mg/dL")
        self.assertIn("mg/dL", cand["note"])
        self.one("Total Cholesterol 5.5", "chol", 212.7, "mmol/L")
        self.one("LDL 138", "ldl", 138, "mg/dL")
        self.one("Triglycerides 1.9", "tg", 168.3, "mmol/L")
        self.one("Creatinine 80", "creat", 0.9, "µmol/L")
        self.one("Creatinine 0.9", "creat", 0.9, "mg/dL")

    def test_printed_unit_gives_no_note(self):
        self.assertIsNone(self.one("Fasting glucose 132 mg/dL", "fpg", 132)["note"])

    def test_implausible_value_is_flagged_not_dropped(self):
        for line, code in (("HbA1c 25 %", "hba1c"), ("Fasting Plasma Glucose 1200 mg/dL", "fpg"),
                           ("Serum Creatinine 45 mg/dL", "creat")):
            found = parse_lab_text(line)
            self.assertEqual([c["test_code"] for c in found], [code], line)
            self.assertFalse(found[0]["plausible"], line)
            self.assertIn("implausible", found[0]["note"])

    def test_first_occurrence_wins(self):
        found = parse_lab_text("HbA1c 6.1 %\nHbA1c 7.5 %\nFasting glucose 112 mg/dL\nFBS 190 mg/dL")
        self.assertEqual([(c["test_code"], c["value"]) for c in found], [("hba1c", 6.1), ("fpg", 112.0)])

    def test_results_come_back_in_catalogue_order(self):
        text = ("BP: 132/84 mmHg\nSerum Creatinine 0.9 mg/dL\nTriglycerides 171 mg/dL\nHDL Cholesterol 42 mg/dL\n"
                "LDL Cholesterol 138 mg/dL\nTotal Cholesterol 214 mg/dL\nRandom glucose 150 mg/dL\nPPBS 168 mg/dL\n"
                "OGTT 2 hour 162 mg/dL\nFBS 112 mg/dL\nHbA1c 6.1 %")
        self.assertEqual([c["test_code"] for c in parse_lab_text(text)], list(labs.TESTS))

    def test_candidate_keys(self):
        cand = parse_lab_text("HbA1c 6.1 %")[0]
        self.assertEqual(set(cand), {"test_code", "value", "unit", "original_value", "original_unit", "plausible", "note", "raw"})

    def test_raw_line_is_capped(self):
        cand = parse_lab_text("HbA1c 6.1 % " + "x" * 400)[0]
        self.assertEqual(len(cand["raw"]), 160)

    def test_windows_line_endings(self):
        found = parsed("HbA1c 6.1 %\r\nFBS 112 mg/dL\r\n")
        self.assertEqual(set(found), {"hba1c", "fpg"})

    def test_whole_report(self):
        text = """CITY DIAGNOSTIC LABORATORY
Patient: Demo Patient                 Date of birth: 02/03/1980
Sample collected: 14/12/2026          Reported: 15/12/2026
Test Result Unit Reference range
HbA1c (Glycated Haemoglobin) 6.1 % 4.0 - 5.6
Estimated Average Glucose (eAG) 128 mg/dL
Fasting Blood Sugar (FBS) 112 mg/dL 70 - 100
Urine Sugar (Fasting) Nil
Post Prandial Blood Sugar (PPBS) 168 mg/dL < 140
Total Cholesterol 214 mg/dL < 200
HDL Cholesterol 42 mg/dL > 40
LDL Cholesterol 138 mg/dL < 100
VLDL Cholesterol 34 mg/dL < 30
Non-HDL Cholesterol 172 mg/dL < 130
Triglycerides 171 mg/dL < 150
LDL/HDL Ratio 3.3
Total Cholesterol/HDL Ratio 5.1
Serum Creatinine 0.9 mg/dL 0.6 - 1.2
eGFR (creatinine based) 96 mL/min/1.73m2
Blood Pressure: 132/84 mmHg"""
        got = {c["test_code"]: c["value"] for c in parse_lab_text(text)}
        self.assertEqual(got, {"hba1c": 6.1, "fpg": 112.0, "ppg": 168.0, "chol": 214.0, "ldl": 138.0, "hdl": 42.0,
                               "tg": 171.0, "creat": 0.9, "sbp": 132.0, "dbp": 84.0})
        self.assertTrue(all(c["note"] is None for c in parse_lab_text(text)))
        self.assertEqual(find_report_date(text, TODAY), "2026-12-14")


class UnitConversion(unittest.TestCase):
    def test_conversions(self):
        self.assertEqual(to_canonical("hba1c", 48, "mmol/mol"), 6.5)
        self.assertEqual(to_canonical("hba1c", 6.5, "%"), 6.5)
        self.assertEqual(to_canonical("fpg", 7.2, "mmol/L"), 129.7)
        self.assertEqual(to_canonical("fpg", 7.0, "mmol/L"), 126.1)
        self.assertEqual(to_canonical("chol", 5.5, "mmol/L"), 212.7)
        self.assertEqual(to_canonical("hdl", 1.0, "mmol/L"), 38.7)
        self.assertEqual(to_canonical("tg", 1.7, "mmol/L"), 150.6)
        self.assertEqual(to_canonical("creat", 88.4, "µmol/L"), 1.0)
        self.assertEqual(to_canonical("creat", 0.95, "mg/dL"), 0.95)      # creatinine keeps two decimals
        self.assertEqual(to_canonical("sbp", 132, "mmHg"), 132)

    def test_unit_a_test_cannot_have_raises(self):
        for code, unit in (("hba1c", "mg/dL"), ("fpg", "%"), ("fpg", "mmol/mol"), ("creat", "mmol/L"), ("sbp", "mg/dL"),
                           ("chol", "µmol/L"), ("hdl", "nonsense")):
            with self.assertRaises(ValueError, msg=f"{code} in {unit}"):
                to_canonical(code, 5, unit)

    def test_every_test_accepts_its_own_canonical_unit(self):
        for code, test in labs.TESTS.items():
            self.assertIn(test["unit"], test["units"])
            self.assertIn(test["unit"], labs.ALL_UNITS)
            self.assertLess(test["lo"], test["hi"])
            self.assertEqual(to_canonical(code, 50, test["unit"]), 50)

    def test_normalise_unit(self):
        for printed, unit in (("MG/DL", "mg/dL"), ("mg / dl", "mg/dL"), ("mgs/dl", "mg/dL"), ("mg%", "mg/dL"),
                              ("mmol / L", "mmol/L"), ("MMOL/L", "mmol/L"), ("mmol/mol", "mmol/mol"),
                              ("µmol/L", "µmol/L"), ("umol/l", "µmol/L"), ("mcmol/L", "µmol/L"),
                              ("mm[Hg]", "mmHg"), ("mm Hg", "mmHg"), ("mmHg", "mmHg"), ("%", "%"), (" % ", "%")):
            self.assertEqual(labs.normalise_unit(printed), unit, printed)
        for printed in (None, "", "g/dL", "U/L", "mL/min"):
            self.assertIsNone(labs.normalise_unit(printed), printed)

    def test_guess_unit(self):
        self.assertEqual(labs.guess_unit("hba1c", 6.1), "%")
        self.assertEqual(labs.guess_unit("hba1c", 43), "mmol/mol")
        self.assertEqual(labs.guess_unit("rbg", 6.0), "mmol/L")
        self.assertEqual(labs.guess_unit("rbg", 108), "mg/dL")
        self.assertEqual(labs.guess_unit("hdl", 1.2), "mmol/L")
        self.assertEqual(labs.guess_unit("tg", 150), "mg/dL")
        self.assertEqual(labs.guess_unit("creat", 80), "µmol/L")
        self.assertEqual(labs.guess_unit("sbp", 120), "mmHg")

    def test_is_plausible_bounds_are_inclusive(self):
        self.assertTrue(labs.is_plausible("hba1c", 3.0))
        self.assertTrue(labs.is_plausible("hba1c", 20.0))
        self.assertFalse(labs.is_plausible("hba1c", 2.9))
        self.assertFalse(labs.is_plausible("hba1c", 20.1))
        self.assertFalse(labs.is_plausible("fpg", 801))


class ReportDate(unittest.TestCase):
    def date_of(self, text):
        return find_report_date(text, TODAY)

    def test_formats(self):
        for text in ("Date: 14/12/2026", "Reported 14-Dec-2026", "2026-12-14", "Dec 14, 2026", "December 14, 2026",
                     "14 December 2026", "14.12.2026", "Date 14-12-2026", "Printed 14/12/2026 10:30", "2026-12-14T10:30:00",
                     "Date : 14 Dec, 2026"):
            self.assertEqual(self.date_of(text), "2026-12-14", text)

    def test_day_comes_before_month(self):
        self.assertEqual(self.date_of("Date: 05/06/2026"), "2026-06-05")

    def test_prefers_collection_date_over_report_date(self):
        self.assertEqual(self.date_of("Report date 20/12/2026\nSample collected 14/12/2026"), "2026-12-14")
        self.assertEqual(self.date_of("Sample collected 14/12/2026\nReport date 20/12/2026"), "2026-12-14")
        self.assertEqual(self.date_of("Registered on: 13/12/2026\nSpecimen drawn: 14/12/2026\nReported on: 15/12/2026"),
                         "2026-12-14")

    def test_prefers_labelled_date_over_unlabelled(self):
        self.assertEqual(self.date_of("Invoice 10/12/2026\nReport date 14/12/2026"), "2026-12-14")

    def test_several_dates_on_one_line(self):
        self.assertEqual(self.date_of("Collected on 1 Dec 2026 Reported 2 Dec 2026"), "2026-12-01")
        self.assertEqual(self.date_of("Reported 2 Dec 2026 Collected on 1 Dec 2026"), "2026-12-01")
        self.assertEqual(self.date_of("Reported: 15/12/2026 10:10   Collected: 14/12/2026 08:30"), "2026-12-14")

    def test_ignores_date_of_birth(self):
        self.assertIsNone(self.date_of("Date of birth 14/12/2001"))
        self.assertIsNone(self.date_of("DOB: 14-12-2001"))
        self.assertIsNone(self.date_of("D.O.B 14/12/2020"))
        self.assertEqual(self.date_of("DOB: 01-01-2001\nCollected: 14-12-2026"), "2026-12-14")

    def test_date_of_birth_on_the_same_line_as_the_sample_date(self):
        self.assertEqual(self.date_of("DOB: 01/01/2001    Collected: 14/12/2026"), "2026-12-14")
        self.assertEqual(self.date_of("Collected: 14/12/2026    Date of birth: 01/01/2001"), "2026-12-14")
        self.assertEqual(self.date_of("Birth date 2001-01-01 Collected 2026-12-14"), "2026-12-14")

    def test_ignores_future_dates(self):
        self.assertIsNone(self.date_of("Date 14/12/2027"))
        self.assertIsNone(self.date_of("Collected 23/12/2026"))
        self.assertEqual(self.date_of("Collected 22/12/2026"), "2026-12-22")       # today is allowed
        self.assertEqual(self.date_of("Next visit 14/03/2027\nReport date 14/12/2026"), "2026-12-14")

    def test_ignores_impossible_and_very_old_dates(self):
        self.assertIsNone(self.date_of("Date 31/02/2026"))
        self.assertIsNone(self.date_of("Date 12/14/2026"))       # month 14: US order is not guessed
        self.assertIsNone(self.date_of("Established 01/01/1995"))

    def test_no_date(self):
        for text in ("", None, "Age 45 Sex M", "HbA1c 6.1 % 4.0 - 5.6", "Ref range 70-100 2026"):
            self.assertIsNone(self.date_of(text), text)

    def test_default_today_is_the_real_today(self):
        self.assertEqual(find_report_date(f"Collected {date.today().isoformat()}"), date.today().isoformat())


class WordsToLines(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(words_to_lines([]), [])

    def test_cells_of_one_row_are_joined_left_to_right(self):
        words = [
            (300, 101, 30, 12, "6.1"), (50, 100, 60, 12, "HbA1c"), (340, 103, 10, 12, "%"),
            (300, 129, 30, 12, "112"), (50, 130, 60, 12, "Fasting"), (120, 132, 60, 12, "glucose"), (340, 131, 40, 12, "mg/dL"),
        ]
        self.assertEqual(words_to_lines(words), ["HbA1c 6.1 %", "Fasting glucose 112 mg/dL"])

    def test_rows_are_returned_top_to_bottom(self):
        words = [(10, 300, 40, 10, "third"), (10, 100, 40, 10, "first"), (10, 200, 40, 10, "second")]
        self.assertEqual(words_to_lines(words), ["first", "second", "third"])

    def test_taller_word_on_the_same_row(self):
        # A large heading font next to small text: centres still line up.
        words = [(10, 100, 80, 20, "HbA1c"), (200, 105, 30, 10, "6.1"), (240, 104, 10, 12, "%")]
        self.assertEqual(words_to_lines(words), ["HbA1c 6.1 %"])

    def test_close_but_separate_rows_stay_apart(self):
        words = [(10, 100, 40, 12, "HbA1c"), (200, 100, 30, 12, "6.1"), (10, 118, 40, 12, "FBS"), (200, 118, 30, 12, "112")]
        self.assertEqual(words_to_lines(words), ["HbA1c 6.1", "FBS 112"])

    def test_rebuilt_rows_parse(self):
        words = [(300, 101, 30, 12, "6.1"), (50, 100, 60, 12, "HbA1c"), (340, 102, 10, 12, "%"),
                 (50, 130, 60, 12, "FBS"), (300, 131, 30, 12, "112"), (340, 129, 40, 12, "mg/dL")]
        got = {c["test_code"]: c["value"] for c in parse_lab_text("\n".join(words_to_lines(words)))}
        self.assertEqual(got, {"hba1c": 6.1, "fpg": 112.0})


if __name__ == "__main__":
    unittest.main()
