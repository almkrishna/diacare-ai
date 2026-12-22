"""Screening-model inference: the exported logistic regression is reproduced exactly in plain Python."""
import json
import math
import shutil
import tempfile
import unittest
from pathlib import Path

from diacare import config
from diacare.services import ml_model
from diacare.services.ml_model import ModelNotAvailable, ScreeningModel, get_model

TYPICAL = {"pregnancies": 2, "glucose": 120, "blood_pressure": 72, "skin_thickness": 29, "insulin": 125,
           "bmi": 30, "pedigree": 0.4, "age": 35}


class ModelFile(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(config.MODEL_PATH, encoding="utf-8") as fh:
            cls.spec = json.load(fh)
        cls.model = ScreeningModel.load(config.MODEL_PATH)

    def test_paths_agree(self):
        self.assertEqual(Path(config.MODEL_PATH).resolve(), ml_model.DEFAULT_MODEL_PATH.resolve())
        self.assertEqual(ScreeningModel.load().version, self.model.version)

    def test_file_is_complete(self):
        self.assertEqual(self.spec["model_type"], "logistic_regression")
        self.assertEqual([f["key"] for f in self.spec["features"]],
                         ["pregnancies", "glucose", "blood_pressure", "skin_thickness", "insulin", "bmi", "pedigree", "age"])
        for f in self.spec["features"]:
            for name in ("label", "unit", "median", "mean", "scale", "coef", "min", "max"):
                self.assertIn(name, f, f["key"])
            self.assertGreater(f["scale"], 0, f["key"])
            self.assertLessEqual(f["min"], f["median"])
            self.assertLessEqual(f["median"], f["max"])
        self.assertTrue(0 < self.spec["threshold"] < self.spec["high_threshold"] < 1)
        self.assertGreaterEqual(len(self.spec["reference_predictions"]), 5)

    def test_reference_predictions_are_reproduced(self):
        for i, ref in enumerate(self.spec["reference_predictions"]):
            got = self.model.predict(ref["inputs"])["probability"]
            self.assertAlmostEqual(got, ref["probability"], delta=1e-9, msg=f"reference prediction {i}")

    def test_reference_predictions_cover_missing_values(self):
        self.assertTrue(any(v is None for ref in self.spec["reference_predictions"] for v in ref["inputs"].values()))


class Predict(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = ScreeningModel.load(config.MODEL_PATH)

    def test_result_shape(self):
        result = self.model.predict(TYPICAL)
        self.assertEqual(set(result), {"probability", "logit", "risk_level", "risk_label", "threshold", "high_threshold",
                                       "baseline_probability", "factors", "model_version"})
        self.assertTrue(0.0 < result["probability"] < 1.0)
        self.assertEqual(len(result["factors"]), len(self.model.features))
        for factor in result["factors"]:
            self.assertEqual(set(factor), {"key", "label", "unit", "value", "imputed", "contribution", "train_mean",
                                           "outside_training_range"})
        json.dumps(result)          # the views store it as JSON

    def test_contributions_and_intercept_add_up_to_the_logit(self):
        for values in (TYPICAL, {}, {"glucose": 190, "bmi": 41, "age": 60}, {"glucose": 70, "bmi": 19, "age": 22, "pregnancies": 0}):
            result = self.model.predict(values)
            total = self.model.intercept + sum(f["contribution"] for f in result["factors"])
            self.assertAlmostEqual(total, result["logit"], delta=1e-9)
            self.assertAlmostEqual(result["probability"], 1 / (1 + math.exp(-result["logit"])), delta=1e-12)

    def test_factors_are_sorted_by_size_of_contribution(self):
        sizes = [abs(f["contribution"]) for f in self.model.predict({**TYPICAL, "glucose": 190})["factors"]]
        self.assertEqual(sizes, sorted(sizes, reverse=True))

    def test_missing_key_and_none_are_imputed_with_the_training_median(self):
        medians = {f["key"]: f["median"] for f in self.model.features}
        values = dict(TYPICAL)
        del values["insulin"]
        values["skin_thickness"] = None
        factors = {f["key"]: f for f in self.model.predict(values)["factors"]}
        for key in ("insulin", "skin_thickness"):
            self.assertTrue(factors[key]["imputed"], key)
            self.assertEqual(factors[key]["value"], medians[key])
            self.assertFalse(factors[key]["outside_training_range"])
        for key in ("glucose", "bmi", "age", "pregnancies", "blood_pressure", "pedigree"):
            self.assertFalse(factors[key]["imputed"], key)
            self.assertEqual(factors[key]["value"], float(TYPICAL[key]))

    def test_imputing_equals_entering_the_median(self):
        medians = {f["key"]: f["median"] for f in self.model.features}
        self.assertAlmostEqual(self.model.predict({})["probability"], self.model.predict(medians)["probability"], delta=1e-12)
        self.assertTrue(all(f["imputed"] for f in self.model.predict({})["factors"]))
        self.assertFalse(any(f["imputed"] for f in self.model.predict(medians)["factors"]))

    def test_zero_is_a_real_value_for_pregnancies(self):
        factors = {f["key"]: f for f in self.model.predict({**TYPICAL, "pregnancies": 0})["factors"]}
        self.assertFalse(factors["pregnancies"]["imputed"])
        self.assertEqual(factors["pregnancies"]["value"], 0.0)

    def test_probability_rises_with_glucose_and_bmi(self):
        for key, steps in (("glucose", (70, 90, 110, 130, 160, 190)), ("bmi", (19, 23, 27, 31, 36, 45))):
            probs = [self.model.predict({**TYPICAL, key: v})["probability"] for v in steps]
            self.assertEqual(probs, sorted(probs), key)
            self.assertEqual(len(set(probs)), len(probs), key)

    def test_risk_level_follows_the_thresholds(self):
        seen = set()
        for glucose in range(60, 200, 4):
            for bmi in (20, 28, 36, 44):
                result = self.model.predict({**TYPICAL, "glucose": glucose, "bmi": bmi})
                p = result["probability"]
                expected = "high" if p >= self.model.high_threshold else "elevated" if p >= self.model.threshold else "lower"
                self.assertEqual(result["risk_level"], expected)
                self.assertEqual(result["risk_label"], ml_model.RISK_LABELS[expected])
                seen.add(expected)
        self.assertEqual(seen, {"lower", "elevated", "high"})
        self.assertEqual(result["threshold"], self.model.threshold)
        self.assertEqual(result["high_threshold"], self.model.high_threshold)

    def test_threshold_is_inclusive(self):
        spec = json.loads(json.dumps(self.model.spec))
        p = self.model.predict(TYPICAL)["probability"]
        spec["threshold"], spec["high_threshold"] = p, 0.99
        self.assertEqual(ScreeningModel(spec).predict(TYPICAL)["risk_level"], "elevated")
        spec["threshold"], spec["high_threshold"] = 0.01, p
        self.assertEqual(ScreeningModel(spec).predict(TYPICAL)["risk_level"], "high")
        spec["threshold"], spec["high_threshold"] = p + 1e-9, 0.99
        self.assertEqual(ScreeningModel(spec).predict(TYPICAL)["risk_level"], "lower")

    def test_outside_training_range_is_flagged(self):
        factors = {f["key"]: f for f in self.model.predict({**TYPICAL, "glucose": 400, "age": 19})["factors"]}
        self.assertTrue(factors["glucose"]["outside_training_range"])
        self.assertTrue(factors["age"]["outside_training_range"])
        self.assertFalse(factors["bmi"]["outside_training_range"])

    def test_baseline_is_the_score_at_the_training_means(self):
        means = {f["key"]: f["mean"] for f in self.model.features}
        result = self.model.predict(means)
        self.assertAlmostEqual(result["probability"], self.model.baseline_probability, delta=1e-12)
        self.assertAlmostEqual(result["baseline_probability"], 1 / (1 + math.exp(-self.model.intercept)), delta=1e-12)

    def test_extreme_inputs_do_not_overflow(self):
        self.assertTrue(0.0 <= self.model.predict({**TYPICAL, "glucose": 1e9})["probability"] <= 1.0)
        self.assertTrue(0.0 <= self.model.predict({**TYPICAL, "glucose": -1e9})["probability"] <= 1.0)
        self.assertEqual(ml_model._sigmoid(-800), 0.0)
        self.assertEqual(ml_model._sigmoid(800), 1.0)

    def test_unknown_keys_are_ignored(self):
        self.assertEqual(self.model.predict({**TYPICAL, "shoe_size": 43})["probability"],
                         self.model.predict(TYPICAL)["probability"])


class Loading(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="diacare_model_test_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def write(self, name, content):
        path = self.tmp / name
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
        return path

    def test_missing_file(self):
        with self.assertRaises(ModelNotAvailable):
            ScreeningModel.load(self.tmp / "nope.json")
        with self.assertRaises(ModelNotAvailable):
            get_model(self.tmp / "nope.json")

    def test_garbage_files(self):
        good = json.loads(Path(config.MODEL_PATH).read_text(encoding="utf-8"))
        no_intercept = {k: v for k, v in good.items() if k != "intercept"}
        broken_feature = json.loads(json.dumps(good))
        del broken_feature["features"][0]["scale"]
        zero_scale = json.loads(json.dumps(good))
        zero_scale["features"][1]["scale"] = 0
        cases = {
            "empty.json": "",
            "text.json": "this is not json",
            "binary.json": bytes(range(256)) * 4,
            "truncated.json": json.dumps(good)[:200],
            "list.json": "[1, 2, 3]",
            "number.json": "42",
            "null.json": "null",
            "other_model.json": json.dumps({"model_type": "random_forest", "features": [{"key": "x"}]}),
            "no_features.json": json.dumps({"model_type": "logistic_regression", "features": []}),
            "no_intercept.json": json.dumps(no_intercept),
            "broken_feature.json": json.dumps(broken_feature),
            "zero_scale.json": json.dumps(zero_scale),
            "features_not_a_list.json": json.dumps({**good, "features": "glucose"}),
        }
        for name, content in cases.items():
            path = self.write(name, content)
            with self.assertRaises(ModelNotAvailable, msg=name):
                ScreeningModel.load(path)
            with self.assertRaises(ModelNotAvailable, msg=name):
                get_model(path)

    def test_a_directory_is_not_a_model(self):
        with self.assertRaises(ModelNotAvailable):
            ScreeningModel.load(self.tmp)

    def test_get_model_caches_and_reloads_when_the_file_changes(self):
        path = self.tmp / "model.json"
        shutil.copy(config.MODEL_PATH, path)
        first = get_model(path)
        self.assertIs(get_model(path), first)
        spec = json.loads(path.read_text(encoding="utf-8"))
        spec["version"] = "retrained"
        path.write_text(json.dumps(spec), encoding="utf-8")
        import os
        stamp = path.stat().st_mtime + 5
        os.utime(path, (stamp, stamp))
        second = get_model(path)
        self.assertIsNot(second, first)
        self.assertEqual(second.version, "retrained")

    def test_get_model_default_path(self):
        self.assertEqual(get_model().version, get_model(config.MODEL_PATH).version)


if __name__ == "__main__":
    unittest.main()
