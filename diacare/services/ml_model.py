"""Screening model inference in plain Python.

The model is a logistic regression trained by ``ml/train.py`` and exported to
``ml/model/model.json`` (medians for imputation, scaler means and scales,
coefficients, intercept, thresholds). Prediction is therefore just arithmetic,
so the web app needs neither scikit-learn nor NumPy at run time, and there is
no pickle file to trust or to keep in step with a library version.

This module has no imports from the rest of the package on purpose: the training
script loads it by path to prove that it reproduces scikit-learn's probabilities.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

DEFAULT_MODEL_PATH = Path(__file__).resolve().parents[2] / "ml" / "model" / "model.json"

RISK_LABELS = {
    "lower": "Lower likelihood",
    "elevated": "Elevated likelihood",
    "high": "High likelihood",
}


class ModelNotAvailable(RuntimeError):
    """The model file is missing or unreadable."""


class ScreeningModel:
    def __init__(self, spec: dict):
        self.spec = spec
        self.features: list[dict] = spec["features"]
        self.intercept: float = float(spec["intercept"])
        self.threshold: float = float(spec["threshold"])
        self.high_threshold: float = float(spec["high_threshold"])
        self.version: str = str(spec.get("version", "unknown"))

    @classmethod
    def load(cls, path: str | Path | None = None) -> "ScreeningModel":
        path = Path(path) if path else DEFAULT_MODEL_PATH
        try:
            with open(path, encoding="utf-8") as fh:
                spec = json.load(fh)
        except (OSError, ValueError) as exc:
            raise ModelNotAvailable(f"Could not read the model file {path}: {exc}") from exc
        if not isinstance(spec, dict) or spec.get("model_type") != "logistic_regression" or not spec.get("features"):
            raise ModelNotAvailable(f"{path} is not a DiaCare logistic-regression model file")
        try:
            model = cls(spec)
            for f in model.features:
                str(f["key"]), str(f["label"])
                numbers = [float(f[name]) for name in ("median", "mean", "scale", "coef", "min", "max")]
                if numbers[2] == 0 or not all(math.isfinite(n) for n in numbers):
                    raise ValueError(f"bad numbers for feature {f['key']}")
        except (KeyError, TypeError, ValueError) as exc:
            raise ModelNotAvailable(f"{path} is incomplete or damaged ({exc}). Run scripts\\train_model.bat.") from exc
        return model

    @property
    def baseline_probability(self) -> float:
        """Score of a person with the training-set average for every measurement."""
        return _sigmoid(self.intercept)

    def predict(self, values: dict) -> dict:
        """Score one person.

        ``values`` maps feature keys (see ``model.json``) to numbers; a missing key
        or ``None`` means "not measured" and the training median is used instead,
        exactly as the training pipeline does.
        """
        logit = self.intercept
        factors = []
        for f in self.features:
            raw = values.get(f["key"])
            imputed = raw is None
            x = float(f["median"]) if imputed else float(raw)
            z = (x - float(f["mean"])) / float(f["scale"])
            contribution = float(f["coef"]) * z
            logit += contribution
            factors.append({
                "key": f["key"],
                "label": f["label"],
                "unit": f.get("unit", ""),
                "value": x,
                "imputed": imputed,
                "contribution": contribution,
                "train_mean": float(f["mean"]),
                "outside_training_range": (not imputed) and not (float(f["min"]) <= x <= float(f["max"])),
            })
        probability = _sigmoid(logit)
        if probability >= self.high_threshold:
            level = "high"
        elif probability >= self.threshold:
            level = "elevated"
        else:
            level = "lower"
        factors.sort(key=lambda item: abs(item["contribution"]), reverse=True)
        return {
            "probability": probability,
            "logit": logit,
            "risk_level": level,
            "risk_label": RISK_LABELS[level],
            "threshold": self.threshold,
            "high_threshold": self.high_threshold,
            "baseline_probability": self.baseline_probability,
            "factors": factors,
            "model_version": self.version,
        }


def _sigmoid(x: float) -> float:
    if x >= 0:
        return 1.0 / (1.0 + math.exp(-x))
    e = math.exp(x)
    return e / (1.0 + e)


_cache: dict[str, tuple[float, ScreeningModel]] = {}


def get_model(path: str | Path | None = None) -> ScreeningModel:
    """Load the model once and reload it automatically if the file changes (after retraining)."""
    path = Path(path) if path else DEFAULT_MODEL_PATH
    try:
        mtime = path.stat().st_mtime
    except OSError as exc:
        raise ModelNotAvailable(f"The model file {path} does not exist. Run scripts\\train_model.bat.") from exc
    cached = _cache.get(str(path))
    if cached and cached[0] == mtime:
        return cached[1]
    model = ScreeningModel.load(path)
    _cache[str(path)] = (mtime, model)
    return model
