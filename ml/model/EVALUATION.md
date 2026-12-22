# DiaCare AI – model evaluation

Generated 2026-12-22 00:53 by `python -m ml.train` (scikit-learn 1.10.0, NumPy 2.5.5, Python 3.13.7, random seed 42).

## Data

Pima Indians Diabetes dataset: 768 women, 268 with diabetes (34.9 %). Zeros in glucose, blood pressure, skinfold thickness, insulin and BMI are physiologically impossible and were treated as missing, then filled with the training median inside the pipeline (so nothing leaks from validation folds).

| Feature | Missing | Median | Median (diabetes) | Median (no diabetes) | Correlation with outcome |
|---|---:|---:|---:|---:|---:|
| Number of pregnancies | 0 (0.0 %) | 3 | 4 | 2 | +0.222 |
| Plasma glucose 2 h after a glucose drink (OGTT) | 5 (0.7 %) | 117 | 140 | 107 | +0.495 |
| Diastolic blood pressure | 35 (4.6 %) | 72 | 74.5 | 70 | +0.171 |
| Triceps skinfold thickness | 227 (29.6 %) | 29 | 32 | 27 | +0.259 |
| 2-hour serum insulin | 374 (48.7 %) | 125 | 169.5 | 102.5 | +0.303 |
| Body-mass index | 11 (1.4 %) | 32.3 | 34.3 | 30.1 | +0.314 |
| Diabetes pedigree function (family history score) | 0 (0.0 %) | 0.3725 | 0.449 | 0.336 | +0.174 |
| Age | 0 (0.0 %) | 29 | 36 | 27 | +0.238 |

Split: 614 training rows (214 positive) and 154 held-out test rows (54 positive), stratified.

## Model comparison (nested 5×5 cross-validation on the training set)

| Model | ROC-AUC mean | SD | Sensitivity* | Specificity* |
|---|---:|---:|---:|---:|
| Logistic regression | 0.845 | 0.017 | 0.56 | 0.90 |
| k-nearest neighbours | 0.833 | 0.032 | 0.56 | 0.87 |
| Support vector machine (RBF) | 0.837 | 0.025 | 0.54 | 0.91 |
| Random forest | 0.837 | 0.024 | 0.53 | 0.90 |
| Gradient boosting | 0.826 | 0.020 | 0.57 | 0.88 |

\* at each model's default decision rule, before any threshold tuning.

**Selection:** Logistic regression had the highest nested-CV ROC-AUC (0.845) and is also the simplest and most explainable candidate, so it is deployed.

## Decision threshold

Chosen on out-of-fold training predictions as the highest threshold with sensitivity ≥ 0.80: **0.3013** (out-of-fold sensitivity 0.80, specificity 0.70). Scores at or above **0.5012** are shown as "high": above that value 90 % of people without diabetes are excluded.

## Held-out test set (used once)

| Metric | Value | 95 % bootstrap CI |
|---|---:|---:|
| ROC-AUC | 0.813 | 0.74 – 0.87 |
| Sensitivity (recall) | 0.796 | 0.69 – 0.90 |
| Specificity | 0.710 | 0.62 – 0.80 |
| Positive predictive value | 0.597 | |
| Negative predictive value | 0.866 | |
| Accuracy | 0.740 | |
| F1 score | 0.683 | |
| Average precision (PR-AUC) | 0.672 | |
| Brier score | 0.176 | |

Confusion matrix at the threshold (n = 154): true positives 43, false negatives 11, false positives 29, true negatives 71.

## Deployed model

Logistic regression, C = 10, on standardised inputs. A positive coefficient raises the score when the measurement is above the training average.

| Feature | Coefficient (per SD) | Odds ratio per SD |
|---|---:|---:|
| Plasma glucose 2 h after a glucose drink (OGTT) | +1.204 | 3.33 |
| Body-mass index | +0.704 | 2.02 |
| Number of pregnancies | +0.385 | 1.47 |
| Diabetes pedigree function (family history score) | +0.236 | 1.27 |
| Age | +0.146 | 1.16 |
| 2-hour serum insulin | -0.075 | 0.93 |
| Diastolic blood pressure | -0.050 | 0.95 |
| Triceps skinfold thickness | +0.022 | 1.02 |

## Limitations

- Trained on 768 women aged 21 or older of Pima Indian heritage (NIDDK, 1988). It has not been validated for men, for people under 21 or for other populations.
- The glucose input is the 2-hour value of an oral glucose tolerance test, not a fasting value and not HbA1c.
- The score reflects how common diabetes was in that study (about 35 %), which is far higher than in the general population, so it is a relative screening score and not a personal probability of disease.
- It is a screening aid for an academic prototype. It does not diagnose and must not replace a laboratory test or a clinician's judgement.
