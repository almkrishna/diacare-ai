"""Train, compare and export the DiaCare diabetes-screening model.

Run from the project folder:   python -m ml.train        (or double-click train_model.bat in the scripts folder)

What it does
1. Loads the Pima Indians Diabetes dataset (ml/data/pima_diabetes.csv) and recodes the
   physiologically impossible zeros (glucose, blood pressure, skinfold, insulin, BMI) as missing.
2. Holds out a stratified 20 % test set that is not touched until the very end.
3. Compares five model families on the training set with nested cross-validation
   (outer 5-fold for an honest estimate, inner 5-fold grid search for tuning).
4. Keeps logistic regression unless another model beats it by more than one standard error:
   it is the simplest model, every prediction can be explained exactly, and it can be
   exported as plain numbers.
5. Chooses the decision threshold on out-of-fold training predictions so that sensitivity
   is at least 0.80 (a screening tool should miss few cases), then measures everything
   once on the held-out test set.
6. Writes ml/model/model.json (used by the web app), ml/model/evaluation.json (shown on the
   "Model" page) and ml/model/EVALUATION.md (for the project report).
"""
from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import math
import platform
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import sklearn
from sklearn.ensemble import GradientBoostingClassifier, RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score, roc_curve
from sklearn.model_selection import GridSearchCV, StratifiedKFold, cross_val_predict, train_test_split
from sklearn.neighbors import KNeighborsClassifier
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVC

ROOT = Path(__file__).resolve().parent.parent
DATA_PATH = ROOT / "ml" / "data" / "pima_diabetes.csv"
OUT_DIR = ROOT / "ml" / "model"
SEED = 42
TARGET_SENSITIVITY = 0.80
HIGH_BAND_SPECIFICITY = 0.90

# column in the CSV, key used by the app, label shown to people, unit, zero means "not measured"
FEATURES = [
    ("Pregnancies", "pregnancies", "Number of pregnancies", "", False),
    ("Glucose", "glucose", "Plasma glucose 2 h after a glucose drink (OGTT)", "mg/dL", True),
    ("BloodPressure", "blood_pressure", "Diastolic blood pressure", "mmHg", True),
    ("SkinThickness", "skin_thickness", "Triceps skinfold thickness", "mm", True),
    ("Insulin", "insulin", "2-hour serum insulin", "µU/mL", True),
    ("BMI", "bmi", "Body-mass index", "kg/m²", True),
    ("DiabetesPedigreeFunction", "pedigree", "Diabetes pedigree function (family history score)", "", False),
    ("Age", "age", "Age", "years", False),
]

LIMITATIONS = [
    "Trained on 768 women aged 21 or older of Pima Indian heritage (NIDDK, 1988). "
    "It has not been validated for men, for people under 21 or for other populations.",
    "The glucose input is the 2-hour value of an oral glucose tolerance test, not a fasting value and not HbA1c.",
    "The score reflects how common diabetes was in that study (about 35 %), which is far higher than in the "
    "general population, so it is a relative screening score and not a personal probability of disease.",
    "It is a screening aid for an academic prototype. It does not diagnose and must not replace a laboratory "
    "test or a clinician's judgement.",
]


def load_dataset():
    with open(DATA_PATH, newline="", encoding="ascii") as fh:
        rows = [r for r in csv.reader(fh) if r]
    header, body = rows[0], rows[1:]
    expected = [f[0] for f in FEATURES] + ["Outcome"]
    if header != expected:
        raise SystemExit(f"Unexpected columns in {DATA_PATH}: {header}")
    data = np.array(body, dtype=float)
    X, y = data[:, :8].copy(), data[:, 8].astype(int)
    for j, (_, _, _, _, zero_is_missing) in enumerate(FEATURES):
        if zero_is_missing:
            X[X[:, j] == 0, j] = np.nan
    return X, y


def make_pipeline(classifier):
    return Pipeline([
        ("impute", SimpleImputer(strategy="median")),
        ("scale", StandardScaler()),
        ("clf", classifier),
    ])


# scikit-learn 1.10 renamed logistic regression's C (inverse penalty) to alpha = 1 / C.
# Work with whichever this installation has, and always report it as C.
LOGREG_PARAM = "alpha" if "alpha" in LogisticRegression().get_params() else "C"
LOGREG_C_VALUES = [0.01, 0.03, 0.1, 0.3, 1.0, 3.0, 10.0]


def logreg_grid():
    if LOGREG_PARAM == "alpha":
        return {"clf__alpha": [1.0 / c for c in LOGREG_C_VALUES]}
    return {"clf__C": LOGREG_C_VALUES}


def logreg_c(clf) -> float:
    value = float(getattr(clf, LOGREG_PARAM))
    return round(1.0 / value, 6) if LOGREG_PARAM == "alpha" else value


def tidy_params(params):
    out = {}
    for name, value in params.items():
        name = name.replace("clf__", "")
        if name == "alpha":
            name, value = "C", round(1.0 / value, 6)
        out[name] = value
    return out


def candidates():
    return {
        "logreg": ("Logistic regression", make_pipeline(LogisticRegression(max_iter=2000)), logreg_grid()),
        "knn": ("k-nearest neighbours", make_pipeline(KNeighborsClassifier()),
                {"clf__n_neighbors": [5, 9, 15, 21, 31], "clf__weights": ["uniform", "distance"]}),
        "svm": ("Support vector machine (RBF)", make_pipeline(SVC(kernel="rbf")),
                {"clf__C": [0.1, 1.0, 10.0], "clf__gamma": ["scale", 0.01, 0.1]}),
        "rf": ("Random forest", make_pipeline(RandomForestClassifier(n_estimators=200, random_state=SEED)),
               {"clf__max_depth": [3, 5, None], "clf__min_samples_leaf": [1, 5]}),
        "gb": ("Gradient boosting", make_pipeline(GradientBoostingClassifier(random_state=SEED)),
               {"clf__n_estimators": [100, 200], "clf__learning_rate": [0.03, 0.1], "clf__max_depth": [2, 3]}),
    }


def scores_of(model, X):
    if hasattr(model, "predict_proba"):
        return model.predict_proba(X)[:, 1]
    return model.decision_function(X)


def confusion(y, positive):
    tp = int(np.sum(positive & (y == 1)))
    fn = int(np.sum(~positive & (y == 1)))
    tn = int(np.sum(~positive & (y == 0)))
    fp = int(np.sum(positive & (y == 0)))
    return tp, fp, tn, fn


def ratio(a, b):
    return float(a) / float(b) if b else float("nan")


def nested_cv(pipeline, grid, X, y, jobs):
    outer = StratifiedKFold(n_splits=5, shuffle=True, random_state=SEED)
    inner = StratifiedKFold(n_splits=5, shuffle=True, random_state=SEED + 1)
    aucs, sens, spec, chosen = [], [], [], []
    for train_idx, test_idx in outer.split(X, y):
        search = GridSearchCV(pipeline, grid, scoring="roc_auc", cv=inner, n_jobs=jobs)
        search.fit(X[train_idx], y[train_idx])
        best = search.best_estimator_
        aucs.append(float(roc_auc_score(y[test_idx], scores_of(best, X[test_idx]))))
        tp, fp, tn, fn = confusion(y[test_idx], best.predict(X[test_idx]) == 1)
        sens.append(ratio(tp, tp + fn))
        spec.append(ratio(tn, tn + fp))
        chosen.append(tidy_params(search.best_params_))
    return {
        "auc_folds": [round(a, 4) for a in aucs],
        "auc_mean": float(np.mean(aucs)),
        "auc_std": float(np.std(aucs, ddof=1)),
        "sensitivity_mean": float(np.mean(sens)),
        "specificity_mean": float(np.mean(spec)),
        "best_params": chosen,
    }


def pick_threshold(y, p, target_sensitivity):
    """Highest threshold that still catches at least the target share of true cases."""
    for t in np.unique(p)[::-1]:
        if np.mean(p[y == 1] >= t) >= target_sensitivity:
            return math.floor(float(t) * 1e4) / 1e4
    return 0.0


def pick_high_threshold(y, p, target_specificity, floor):
    """Lowest threshold above which at most (1 - target) of people without diabetes fall."""
    for t in np.unique(p):
        if np.mean(p[y == 0] < t) >= target_specificity:
            return max(math.ceil(float(t) * 1e4) / 1e4, round(floor + 0.05, 4))
    return min(0.95, round(floor + 0.2, 4))


def bootstrap_ci(y, p, threshold, rounds=2000):
    rng = np.random.default_rng(SEED)
    n = len(y)
    out = {"roc_auc": [], "sensitivity": [], "specificity": []}
    for _ in range(rounds):
        idx = rng.integers(0, n, n)
        yy, pp = y[idx], p[idx]
        if yy.min() == yy.max():
            continue
        tp, fp, tn, fn = confusion(yy, pp >= threshold)
        out["roc_auc"].append(roc_auc_score(yy, pp))
        out["sensitivity"].append(ratio(tp, tp + fn))
        out["specificity"].append(ratio(tn, tn + fp))
    return {k: [round(float(v), 4) for v in np.percentile(vals, [2.5, 97.5])] for k, vals in out.items()}


def eda_summary(X, y):
    rows = []
    for j, (_, key, label, unit, zero_is_missing) in enumerate(FEATURES):
        col = X[:, j]
        present = ~np.isnan(col)
        corr = float(np.corrcoef(col[present], y[present])[0, 1])
        rows.append({
            "key": key, "label": label, "unit": unit,
            "missing": int(np.sum(~present)),
            "missing_pct": round(100.0 * float(np.mean(~present)), 1),
            "min": float(np.nanmin(col)), "max": float(np.nanmax(col)),
            "mean": round(float(np.nanmean(col)), 2),
            "median": float(np.nanmedian(col)),
            "median_diabetes": float(np.nanmedian(col[y == 1])),
            "median_no_diabetes": float(np.nanmedian(col[y == 0])),
            "correlation_with_outcome": round(corr, 3),
            "zero_is_missing": zero_is_missing,
        })
    return rows


def load_app_inference():
    """Import the web app's inference module by path (no Flask needed)."""
    path = ROOT / "diacare" / "services" / "ml_model.py"
    spec = importlib.util.spec_from_file_location("diacare_ml_model", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def fmt(x, digits=3):
    return f"{x:.{digits}f}"


def write_markdown(ev, path):
    t, th, ci = ev["test"], ev["threshold"], ev["test"]["ci"]
    lines = [
        "# DiaCare AI – model evaluation",
        "",
        f"Generated {ev['generated_at']} by `python -m ml.train` "
        f"(scikit-learn {ev['environment']['scikit_learn']}, NumPy {ev['environment']['numpy']}, "
        f"Python {ev['environment']['python']}, random seed {SEED}).",
        "",
        "## Data",
        "",
        f"Pima Indians Diabetes dataset: {ev['dataset']['n']} women, {ev['dataset']['positives']} with diabetes "
        f"({fmt(100 * ev['dataset']['prevalence'], 1)} %). Zeros in glucose, blood pressure, skinfold thickness, "
        "insulin and BMI are physiologically impossible and were treated as missing, then filled with the "
        "training median inside the pipeline (so nothing leaks from validation folds).",
        "",
        "| Feature | Missing | Median | Median (diabetes) | Median (no diabetes) | Correlation with outcome |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for f in ev["eda"]:
        lines.append(f"| {f['label']} | {f['missing']} ({f['missing_pct']} %) | {f['median']:g} | "
                     f"{f['median_diabetes']:g} | {f['median_no_diabetes']:g} | {f['correlation_with_outcome']:+.3f} |")
    lines += [
        "",
        f"Split: {ev['split']['n_train']} training rows ({ev['split']['positives_train']} positive) and "
        f"{ev['split']['n_test']} held-out test rows ({ev['split']['positives_test']} positive), stratified.",
        "",
        "## Model comparison (nested 5×5 cross-validation on the training set)",
        "",
        "| Model | ROC-AUC mean | SD | Sensitivity* | Specificity* |",
        "|---|---:|---:|---:|---:|",
    ]
    for m in ev["nested_cv"]:
        lines.append(f"| {m['name']} | {fmt(m['auc_mean'])} | {fmt(m['auc_std'])} | "
                     f"{fmt(m['sensitivity_mean'], 2)} | {fmt(m['specificity_mean'], 2)} |")
    lines += [
        "",
        "\\* at each model's default decision rule, before any threshold tuning.",
        "",
        f"**Selection:** {ev['selection']['explanation']}",
        "",
        "## Decision threshold",
        "",
        f"Chosen on out-of-fold training predictions as the highest threshold with sensitivity ≥ "
        f"{TARGET_SENSITIVITY:.2f}: **{th['value']:.4f}** (out-of-fold sensitivity {fmt(th['oof_sensitivity'], 2)}, "
        f"specificity {fmt(th['oof_specificity'], 2)}). Scores at or above **{th['high_value']:.4f}** are shown as "
        f"\"high\": above that value {fmt(100 * th['high_oof_specificity'], 0)} % of people without diabetes are excluded.",
        "",
        "## Held-out test set (used once)",
        "",
        "| Metric | Value | 95 % bootstrap CI |",
        "|---|---:|---:|",
        f"| ROC-AUC | {fmt(t['roc_auc'])} | {ci['roc_auc'][0]:.2f} – {ci['roc_auc'][1]:.2f} |",
        f"| Sensitivity (recall) | {fmt(t['sensitivity'])} | {ci['sensitivity'][0]:.2f} – {ci['sensitivity'][1]:.2f} |",
        f"| Specificity | {fmt(t['specificity'])} | {ci['specificity'][0]:.2f} – {ci['specificity'][1]:.2f} |",
        f"| Positive predictive value | {fmt(t['ppv'])} | |",
        f"| Negative predictive value | {fmt(t['npv'])} | |",
        f"| Accuracy | {fmt(t['accuracy'])} | |",
        f"| F1 score | {fmt(t['f1'])} | |",
        f"| Average precision (PR-AUC) | {fmt(t['avg_precision'])} | |",
        f"| Brier score | {fmt(t['brier'])} | |",
        "",
        f"Confusion matrix at the threshold (n = {t['n']}): true positives {t['tp']}, false negatives {t['fn']}, "
        f"false positives {t['fp']}, true negatives {t['tn']}.",
        "",
        "## Deployed model",
        "",
        f"Logistic regression, C = {ev['deployed']['C']:g}, on standardised inputs. "
        "A positive coefficient raises the score when the measurement is above the training average.",
        "",
        "| Feature | Coefficient (per SD) | Odds ratio per SD |",
        "|---|---:|---:|",
    ]
    for c in ev["coefficients"]:
        lines.append(f"| {c['label']} | {c['coef']:+.3f} | {c['odds_ratio_per_sd']:.2f} |")
    lines += ["", "## Limitations", ""] + [f"- {item}" for item in LIMITATIONS] + [""]
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--jobs", type=int, default=1, help="parallel workers for the grid searches (default 1)")
    args = parser.parse_args(argv)
    started = time.time()

    X, y = load_dataset()
    print(f"Loaded {len(y)} rows, {int(y.sum())} with diabetes ({100 * y.mean():.1f} %).")
    X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.20, stratify=y, random_state=SEED)

    # --- model comparison -------------------------------------------------
    models = candidates()
    comparison = []
    for key, (name, pipeline, grid) in models.items():
        t0 = time.time()
        result = nested_cv(pipeline, grid, X_train, y_train, args.jobs)
        comparison.append({"key": key, "name": name, **result})
        print(f"  {name:<32} ROC-AUC {result['auc_mean']:.3f} +/- {result['auc_std']:.3f}   ({time.time() - t0:.0f} s)")

    best = max(comparison, key=lambda m: m["auc_mean"])
    logreg = next(m for m in comparison if m["key"] == "logreg")
    one_se = best["auc_std"] / math.sqrt(5)
    within = logreg["auc_mean"] >= best["auc_mean"] - one_se
    if best["key"] == "logreg":
        explanation = (f"Logistic regression had the highest nested-CV ROC-AUC ({logreg['auc_mean']:.3f}) "
                       "and is also the simplest and most explainable candidate, so it is deployed.")
    elif within:
        explanation = (f"{best['name']} scored highest ({best['auc_mean']:.3f}), but logistic regression "
                       f"({logreg['auc_mean']:.3f}) is within one standard error ({one_se:.3f}) of it. "
                       "The simpler, fully explainable model is deployed.")
    else:
        explanation = (f"{best['name']} scored highest ({best['auc_mean']:.3f}) and logistic regression "
                       f"({logreg['auc_mean']:.3f}) is NOT within one standard error ({one_se:.3f}). "
                       "Logistic regression is still deployed because the app requires an exactly explainable, "
                       "exportable model; this costs some discrimination and is stated here openly.")
    print("Selection:", explanation)

    # --- threshold on out-of-fold predictions ---------------------------
    _, lr_pipeline, lr_grid = models["logreg"]
    outer = StratifiedKFold(n_splits=5, shuffle=True, random_state=SEED)
    inner = StratifiedKFold(n_splits=5, shuffle=True, random_state=SEED + 1)
    tuned = GridSearchCV(lr_pipeline, lr_grid, scoring="roc_auc", cv=inner, n_jobs=args.jobs)
    oof = cross_val_predict(tuned, X_train, y_train, cv=outer, method="predict_proba")[:, 1]
    threshold = pick_threshold(y_train, oof, TARGET_SENSITIVITY)
    high = pick_high_threshold(y_train, oof, HIGH_BAND_SPECIFICITY, threshold)
    tp, fp, tn, fn = confusion(y_train, oof >= threshold)
    oof_sens, oof_spec = ratio(tp, tp + fn), ratio(tn, tn + fp)
    high_spec = float(np.mean(oof[y_train == 0] < high))

    # --- final fit on the whole training set, single look at the test set
    tuned.fit(X_train, y_train)
    final = tuned.best_estimator_
    p_test = final.predict_proba(X_test)[:, 1]
    tp, fp, tn, fn = confusion(y_test, p_test >= threshold)
    fpr, tpr, _ = roc_curve(y_test, p_test)
    order = np.argsort(p_test)
    calibration = []
    for chunk in np.array_split(order, 5):
        calibration.append({"mean_predicted": round(float(p_test[chunk].mean()), 3),
                            "observed_rate": round(float(y_test[chunk].mean()), 3), "n": int(len(chunk))})
    precision, recall = ratio(tp, tp + fp), ratio(tp, tp + fn)
    test = {
        "n": int(len(y_test)), "tp": tp, "fp": fp, "tn": tn, "fn": fn,
        "sensitivity": recall, "specificity": ratio(tn, tn + fp),
        "ppv": precision, "npv": ratio(tn, tn + fn),
        "accuracy": ratio(tp + tn, len(y_test)),
        "f1": ratio(2 * precision * recall, precision + recall),
        "roc_auc": float(roc_auc_score(y_test, p_test)),
        "avg_precision": float(average_precision_score(y_test, p_test)),
        "brier": float(brier_score_loss(y_test, p_test)),
        "ci": bootstrap_ci(y_test, p_test, threshold),
        "roc": {"fpr": [round(float(v), 4) for v in fpr], "tpr": [round(float(v), 4) for v in tpr]},
        "calibration": calibration,
    }

    # --- export -----------------------------------------------------------
    imputer, scaler, clf = final.named_steps["impute"], final.named_steps["scale"], final.named_steps["clf"]
    feature_specs = []
    for j, (_, key, label, unit, zero_is_missing) in enumerate(FEATURES):
        feature_specs.append({
            "key": key, "label": label, "unit": unit, "zero_is_missing": zero_is_missing,
            "median": float(imputer.statistics_[j]),
            "mean": float(scaler.mean_[j]), "scale": float(scaler.scale_[j]),
            "coef": float(clf.coef_[0][j]),
            "min": float(np.nanmin(X_train[:, j])), "max": float(np.nanmax(X_train[:, j])),
        })
    reference = []
    for i in range(8):
        inputs = {FEATURES[j][1]: (None if np.isnan(X_test[i, j]) else float(X_test[i, j])) for j in range(8)}
        reference.append({"inputs": inputs, "probability": float(p_test[i])})
    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M")
    model = {
        "model_type": "logistic_regression",
        "version": datetime.now().strftime("%Y.%m.%d") + "-lr",
        "trained_at": generated_at,
        "intercept": float(clf.intercept_[0]),
        "threshold": threshold,
        "high_threshold": high,
        "features": feature_specs,
        "training": {
            "dataset": "Pima Indians Diabetes (NIDDK), 768 women aged 21+",
            "n_train": int(len(y_train)), "n_test": int(len(y_test)),
            "regularisation_C": logreg_c(clf),
            "target_sensitivity": TARGET_SENSITIVITY,
            "test_sensitivity": round(test["sensitivity"], 4),
            "test_specificity": round(test["specificity"], 4),
            "test_roc_auc": round(test["roc_auc"], 4),
            "test_ppv": round(test["ppv"], 4),
            "test_npv": round(test["npv"], 4),
            "high_band_specificity": round(high_spec, 4),
            "scikit_learn": sklearn.__version__,
        },
        "limitations": LIMITATIONS,
        "reference_predictions": reference,
    }
    evaluation = {
        "generated_at": generated_at,
        "dataset": {"n": int(len(y)), "positives": int(y.sum()), "negatives": int(len(y) - y.sum()),
                    "prevalence": float(y.mean()),
                    "source": "Smith et al. 1988, National Institute of Diabetes and Digestive and Kidney Diseases"},
        "eda": eda_summary(X, y),
        "split": {"n_train": int(len(y_train)), "n_test": int(len(y_test)),
                  "positives_train": int(y_train.sum()), "positives_test": int(y_test.sum()), "seed": SEED},
        "nested_cv": comparison,
        "selection": {"best_key": best["key"], "deployed_key": "logreg",
                      "within_one_standard_error": bool(within), "explanation": explanation},
        "threshold": {"value": threshold, "target_sensitivity": TARGET_SENSITIVITY,
                      "oof_sensitivity": oof_sens, "oof_specificity": oof_spec,
                      "high_value": high, "high_oof_specificity": high_spec},
        "test": test,
        "deployed": {"C": logreg_c(clf), "intercept": float(clf.intercept_[0])},
        "coefficients": sorted(
            ({"key": f["key"], "label": f["label"], "coef": f["coef"],
              "odds_ratio_per_sd": float(math.exp(f["coef"]))} for f in feature_specs),
            key=lambda c: abs(c["coef"]), reverse=True),
        "limitations": LIMITATIONS,
        "environment": {"python": platform.python_version(), "scikit_learn": sklearn.__version__,
                        "numpy": np.__version__},
    }

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "model.json").write_text(json.dumps(model, indent=2, ensure_ascii=False), encoding="utf-8")
    (OUT_DIR / "evaluation.json").write_text(json.dumps(evaluation, indent=2, ensure_ascii=False), encoding="utf-8")
    write_markdown(evaluation, OUT_DIR / "EVALUATION.md")

    # --- prove the app's plain-Python arithmetic matches scikit-learn ----
    app_model = load_app_inference().ScreeningModel.load(OUT_DIR / "model.json")
    worst = 0.0
    for i in range(len(y_test)):
        inputs = {FEATURES[j][1]: (None if np.isnan(X_test[i, j]) else float(X_test[i, j])) for j in range(8)}
        worst = max(worst, abs(app_model.predict(inputs)["probability"] - float(p_test[i])))
    if worst > 1e-9:
        raise SystemExit(f"Exported model disagrees with scikit-learn (max difference {worst:.2e}).")

    print(f"Threshold {threshold:.4f} (out-of-fold sensitivity {oof_sens:.2f}, specificity {oof_spec:.2f}); "
          f"high band from {high:.4f}.")
    print(f"Test set (n={test['n']}): sensitivity {test['sensitivity']:.3f}, specificity {test['specificity']:.3f}, "
          f"ROC-AUC {test['roc_auc']:.3f}.")
    print(f"Exported model matches scikit-learn on every test row (max difference {worst:.1e}).")
    print(f"Wrote model.json, evaluation.json and EVALUATION.md to {OUT_DIR}  ({time.time() - started:.0f} s)")


if __name__ == "__main__":
    main()
