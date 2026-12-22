"""Synthetic CGM generator and the standard summary metrics."""
import statistics
import unittest
from datetime import datetime, timedelta

from diacare.services import cgm
from diacare.services.clinical import thresholds

END = datetime(2026, 12, 22, 10, 37, 41)


class Generate(unittest.TestCase):
    def test_deterministic_for_a_seed(self):
        for pattern in cgm.PATTERNS:
            first = cgm.generate(days=3, pattern=pattern, end=END, seed=7)
            self.assertEqual(first, cgm.generate(days=3, pattern=pattern, end=END, seed=7), pattern)
            self.assertNotEqual(first, cgm.generate(days=3, pattern=pattern, end=END, seed=8), pattern)

    def test_count_and_spacing(self):
        for days in (1, 3, 14):
            readings = cgm.generate(days=days, pattern="normal", end=END, seed=1)
            self.assertEqual(len(readings), days * 96 + 1)
            stamps = [datetime.strptime(ts, "%Y-%m-%d %H:%M:%S") for ts, _ in readings]
            self.assertEqual({b - a for a, b in zip(stamps, stamps[1:])}, {timedelta(minutes=15)})
            self.assertEqual(stamps[-1], datetime(2026, 12, 22, 10, 30))       # end rounded down to the 15-minute grid
            self.assertEqual(stamps[0], stamps[-1] - timedelta(days=days))
            self.assertEqual(len(set(stamps)), len(stamps))

    def test_end_already_on_the_grid_is_kept(self):
        readings = cgm.generate(days=1, end=datetime(2026, 12, 22, 9, 45), seed=1)
        self.assertEqual(readings[-1][0], "2026-12-22 09:45:00")

    def test_values_stay_within_sensor_limits(self):
        for pattern in cgm.PATTERNS:
            for seed in (1, 2, 3):
                values = [v for _, v in cgm.generate(days=14, pattern=pattern, end=END, seed=seed)]
                self.assertGreaterEqual(min(values), 48.0, pattern)
                self.assertLessEqual(max(values), 380.0, pattern)
                self.assertTrue(all(isinstance(v, float) and round(v, 1) == v for v in values))

    def test_patterns_are_ordered_by_mean_glucose(self):
        for seed in (1, 2, 3):
            means = {p: statistics.fmean(v for _, v in cgm.generate(days=14, pattern=p, end=END, seed=seed)) for p in cgm.PATTERNS}
            self.assertLess(means["normal"], means["prediabetes"])
            self.assertLess(means["prediabetes"], means["diabetes"])

    def test_patterns_look_like_what_their_label_says(self):
        summaries = {p: cgm.summarise([v for _, v in cgm.generate(days=14, pattern=p, end=END, seed=5)]) for p in cgm.PATTERNS}
        self.assertGreater(summaries["normal"]["time_in_range"], 95)
        self.assertLess(summaries["normal"]["gmi"], 6.0)
        self.assertLess(summaries["diabetes"]["time_in_range"], summaries["prediabetes"]["time_in_range"])
        self.assertLess(summaries["diabetes"]["time_in_range"], 70)        # misses the usual time-in-range goal
        self.assertGreater(summaries["diabetes"]["gmi"], 6.5)
        self.assertTrue(summaries["normal"]["gmi"] < summaries["prediabetes"]["gmi"] < summaries["diabetes"]["gmi"])

    def test_meals_raise_glucose(self):
        readings = cgm.generate(days=14, pattern="normal", end=END, seed=4)
        after_lunch = [v for ts, v in readings if ts[11:13] == "14"]
        small_hours = [v for ts, v in readings if ts[11:13] == "03"]
        self.assertGreater(statistics.fmean(after_lunch), statistics.fmean(small_hours) + 8)

    def test_unknown_pattern_is_rejected(self):
        with self.assertRaises(KeyError):
            cgm.generate(days=1, pattern="hypo", end=END, seed=1)

    def test_default_arguments(self):
        readings = cgm.generate(seed=1)
        self.assertEqual(len(readings), 14 * 96 + 1)
        last = datetime.strptime(readings[-1][0], "%Y-%m-%d %H:%M:%S")
        self.assertLess(abs((datetime.now() - last).total_seconds()), 16 * 60)

    def test_pattern_labels(self):
        self.assertEqual(list(cgm.PATTERNS), ["normal", "prediabetes", "diabetes"])
        for cfg in cgm.PATTERNS.values():
            self.assertTrue(cfg["label"])


class Summarise(unittest.TestCase):
    def test_empty(self):
        self.assertIsNone(cgm.summarise([]))

    def test_known_values(self):
        s = cgm.summarise([60, 100, 140, 200])
        self.assertEqual((s["n"], s["mean"], s["min"], s["max"]), (4, 125.0, 60, 200))
        self.assertEqual((s["time_below"], s["time_in_range"], s["time_above"]), (25.0, 50.0, 25.0))
        self.assertAlmostEqual(s["sd"], round(statistics.pstdev([60, 100, 140, 200]), 1))
        self.assertAlmostEqual(s["cv"], round(100 * statistics.pstdev([60, 100, 140, 200]) / 125, 1))
        self.assertEqual(s["gmi"], round(3.31 + 0.02392 * 125, 1))

    def test_range_limits_are_inclusive(self):
        s = cgm.summarise([70, 180])
        self.assertEqual((s["time_below"], s["time_in_range"], s["time_above"]), (0.0, 100.0, 0.0))
        s = cgm.summarise([69.9, 180.1])
        self.assertEqual((s["time_below"], s["time_in_range"], s["time_above"]), (50.0, 0.0, 50.0))

    def test_shares_sum_to_100(self):
        cases = [[60, 100, 200], [60, 60, 100, 200, 200, 200, 100], [60] + [100] * 5, [100] * 5 + [200],
                 [50, 60, 100, 110, 120, 190], [60] * 2 + [100] * 3 + [250] * 6, [60, 250], [60, 250, 250]]
        for pattern in cgm.PATTERNS:
            cases.append([v for _, v in cgm.generate(days=5, pattern=pattern, end=END, seed=11)])
        for values in cases:
            s = cgm.summarise(values)
            total = s["time_below"] + s["time_in_range"] + s["time_above"]
            self.assertAlmostEqual(total, 100.0, places=9, msg=str(values[:8]))
            self.assertEqual(round(total, 1), 100.0)
            for key in ("time_below", "time_in_range", "time_above"):
                self.assertGreaterEqual(s[key], 0.0)
                self.assertEqual(s[key], round(s[key], 1))
            exact = 100 * sum(1 for v in values if 70 <= v <= 180) / len(values)
            self.assertAlmostEqual(s["time_in_range"], exact, delta=0.11)

    def test_gmi_formula(self):
        for values in ([100.0], [154.0, 154.0], [83, 96, 121, 187, 240, 131], [v for _, v in cgm.generate(days=2, end=END, seed=3)]):
            s = cgm.summarise(values)
            mean = statistics.fmean(values)
            self.assertEqual(s["gmi"], round(3.31 + 0.02392 * mean, 1))
            self.assertAlmostEqual(s["gmi"], 3.31 + 0.02392 * mean, delta=0.05)
        self.assertEqual(cgm.summarise([154.0])["gmi"], 7.0)        # 154 mg/dL corresponds to about 7 %

    def test_single_reading(self):
        s = cgm.summarise([110.0])
        self.assertEqual((s["n"], s["mean"], s["sd"], s["cv"], s["min"], s["max"]), (1, 110.0, 0.0, 0.0, 110.0, 110.0))

    def test_thresholds_come_from_the_file(self):
        cfg = thresholds()["cgm"]
        s = cgm.summarise([100.0, 120.0])
        self.assertEqual((s["range_low"], s["range_high"], s["goal"]),
                         (cfg["range_low"], cfg["range_high"], cfg["time_in_range_goal_pct"]))

    def test_result_keys(self):
        self.assertEqual(set(cgm.summarise([100.0])), {"n", "mean", "sd", "cv", "gmi", "time_below", "time_in_range",
                                                       "time_above", "min", "max", "range_low", "range_high", "goal"})


if __name__ == "__main__":
    unittest.main()
