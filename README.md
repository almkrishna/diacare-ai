# DiaCare AI – web edition

An AI-based **diabetes screening, medical-report analysis and personalised lifestyle recommendation** system
with patient, doctor and administrator roles. College major project (CSE – AI & Data Science).

This is the web rebuild of the original Flutter + FastAPI + PostgreSQL project. It does the same job, but the
only thing you install is **Python**. A start file sets up everything else and starts the app: `start_pc_only.bat`.
A small **Android app** (`dist\DiaCare_AI.apk`) shows it on a phone.

**How to run it, and which script to use when: [HOW_TO_USE.md](HOW_TO_USE.md).**

> **Academic decision-support prototype.** It is a screening aid. It does not diagnose, and it must not be used
> to make treatment decisions. All demo data is synthetic.

---

## 1. Quick start (Windows)

Get the project first: on the GitHub page choose **Code → Download ZIP** and extract the whole folder, or clone it
with git.

1. Install **Python 3.10 or newer** from <https://www.python.org/downloads/> and tick **"Add python.exe to PATH"**.
   (Already have Python? Skip this.)
2. Double-click **`start_pc_only.bat`** (or `start_pc_and_phone.bat` if a phone should be able to connect).
   The first run installs the Python packages and takes a few minutes. After that it starts within seconds.
3. Your browser opens at <http://127.0.0.1:8000>.

Sign in with a demo account (password for all of them: `Demo@1234`):

| Role | E-mail | What you see |
|------|--------|--------------|
| Patient | `patient@diacare.demo` | Asha: prediabetes-range labs read from an uploaded report, 30 days of logs, a plan |
| Doctor | `doctor@diacare.demo` | Three assigned patients, recommendations waiting for review |
| Administrator | `admin@diacare.demo` | Users, care assignments, audit log, system status |

Two more demo patients exist for the doctor's list: `ravi@diacare.demo` (diabetes-range labs) and
`neha@diacare.demo` (normal labs).

To stop the app, close the black window or press `Ctrl+C` in it.

### What you do not need

| The original project needed | The web edition uses instead |
|---|---|
| PostgreSQL 17 server, a database role, Alembic migrations | **SQLite**, which is built into Python. One file: `instance/diacare.db` |
| Tesseract OCR installer | The **OCR engine built into Windows 10/11** (Tesseract is used too, if you happen to have it) |
| Flutter SDK, Android SDK, emulator | A **responsive web app** for any browser, and a 33 KB **Android app** that is already built. Rebuilding it needs no Android Studio or Gradle |
| scikit-learn pinned to one exact version, a pickled model with a checksum | The trained model saved as **plain numbers in JSON**. The app does the arithmetic itself, so it runs even without scikit-learn |
| XGBoost and SHAP | Five scikit-learn models compared; logistic-regression scores are explained **exactly**, so no SHAP is needed |
| A `.env` file to edit, a JWT secret to generate | Nothing to edit. A random session key is generated on first run |

Packages installed by the start files (into a private `.venv` folder, nothing system-wide): Flask, waitress, pypdf,
fpdf2 and what they depend on. That is all the app needs.

scikit-learn (about 60 MB more, with NumPy and SciPy) is needed only to **retrain** the model. It is not
installed by default: `scripts\train_model.bat` installs it the first time you use it, or run
`scripts\setup.bat full` to get it up front, for example before a demonstration somewhere without internet.

---

## 2. What it does

**Patient**
- **Reports and labs** – upload a PDF, JPG or PNG lab report. Text is extracted (text layer for PDFs, OCR for
  photos and scans), a parser finds HbA1c, glucose (fasting / post-meal / random / OGTT), cholesterol,
  triglycerides, creatinine and blood pressure, converts units, and shows them for you to **check and confirm**.
  Nothing is used until you confirm it. Values can also be typed in.
- **Screening** – two independent views: published clinical cut-offs applied to your confirmed labs, and a
  machine-learning score with a chart of what raised or lowered it.
- **Lifestyle log** – food, activity, sleep, weight; preferences in the profile.
- **My plan** – rule-based recommendations, each with its reason, turned into daily tasks.
- **Progress** – weekly and monthly charts and comparisons.
- **Glucose sensor** – a clearly labelled *simulated* CGM trace with time in range, GMI and variability.
- **Connect data** – import lab values from a FHIR R4 server (the public SMART sandbox with synthetic patients).
- **Care team** – choose which doctors can see your record, and exchange messages with them.
- **Summary PDF**, change password, delete account and all data.
- **Android app** – the same screens on a phone, with the phone's camera for photographing a report and the
  PDF summary saved to Downloads. It connects to the computer running DiaCare over the local Wi-Fi. A **QR code**
  in the start window and on the sign-in page downloads the app to the phone when scanned.

**Doctor** – list of assigned patients sorted by urgency; full record view; approve, reword or withdraw each
recommendation; notes; summary PDF. A doctor can only open patients assigned to them, and every view is logged.

**Administrator** – create users, reset passwords, lock/unlock, deactivate, delete; care assignments; audit log;
system status. Administrators cannot open patients' health records.

A sample report to try the upload with is in `samples/` (a PDF and a photo-style PNG, both synthetic).

---

## 3. Running it

Two files in the main folder start DiaCare. Both install on the first run, create the database and the demo
data when there is none, then start it. They differ only in who can connect:

| File | Who can use DiaCare |
|------|---------------------|
| **`start_pc_only.bat`** | This computer only |
| **`start_pc_and_phone.bat`** | This computer, and phones or other computers on the same Wi-Fi. Needed for the Android app and the QR code |

Run one of them at a time. The `scripts` folder holds the things you need only now and then:

| File | When you need it |
|------|------------------|
| `scripts\setup.bat` | To prepare a computer in advance without starting the app (`full` also installs scikit-learn) |
| `scripts\train_model.bat` | To retrain the screening model (about 2 minutes; installs scikit-learn if missing) |
| `scripts\run_tests.bat` | To run the automated tests |
| `scripts\manage.bat` | To create accounts, reset a password, remove the demo data, clean up |
| `scripts\make_offline_bundle.bat` | To install on a computer that has no internet |
| `scripts\build_apk.bat` | To rebuild the Android app after changing the `android` folder |
| `dist\DiaCare_AI.apk` | The Android app, ready to install on a phone |

[HOW_TO_USE.md](HOW_TO_USE.md) explains each one: when to use it, how, and what to expect. It also covers
demonstration day, installing without internet, and what to do when something goes wrong.

**Moving the project to another computer:** copy the folder **without `.venv`** and `android\.tools`, and start it
there. A copied `.venv` does not work on another PC; the start file notices and rebuilds it. Copy `instance/` too
if you want to keep the data.

---

## 4. Project layout

```
start_pc_only.bat      start DiaCare for this computer only (installs on first use)
start_pc_and_phone.bat start DiaCare for this computer and for phones on the same Wi-Fi
HOW_TO_USE.md          which file to use when, and how
scripts/               setup, train_model, run_tests, manage, make_offline_bundle, build_apk (.bat)
run.py                 starts the web server (waitress); the start files call it
manage.py              maintenance commands
requirements.txt       packages the app needs
requirements-ml.txt    scikit-learn, only for retraining

diacare/               the web app
  __init__.py          app factory, navigation, error pages
  config.py            settings (all have working defaults)
  schema.sql  db.py    SQLite tables and access
  security.py          sessions, CSRF, lockout, password rules, security headers, audit log
  repo.py              shared data access (latest labs, weekly statistics ...)
  demo.py              synthetic demo accounts and the sample report
  views/               pages: auth, patient, doctor, admin, main
  services/
    labs.py            lab-test catalogue, unit conversion, report parser
    extraction.py      PDF text and OCR (winocr.ps1 drives the Windows OCR engine)
    clinical.py        clinical-threshold screening
    ml_model.py        model inference in plain Python
    recommender.py     the recommendation rules
    plan.py            stores recommendations, builds daily tasks
    cgm.py             simulated glucose-sensor data and its metrics
    fhir.py            FHIR import
    pdf_summary.py     the PDF summary
    charts.py          chart descriptions for the pages
    qr.py              QR codes in plain Python (for the "get the app" code; no library needed)
  clinical/thresholds.json   every clinical cut-off, with its source
  templates/  static/        pages, one stylesheet, three small scripts (no CDN, works offline)

ml/
  data/pima_diabetes.csv     the dataset (bundled, with its source in data/README.md)
  train.py                   training, model comparison, evaluation, export
  model/model.json           the deployed model
  model/evaluation.json      figures for the "Model and evidence" page
  model/EVALUATION.md        the evaluation written out for the project report

android/               the Android app: manifest, screens (res), Java sources (src), build_apk.py
dist/DiaCare_AI.apk    the built Android app
samples/               a synthetic lab report as PDF and as PNG
tests/                 automated tests (Python's built-in unittest)
instance/              created on first run: database, uploads, session key. Not for sharing
```

---

## 5. The screening model

- **Data:** Pima Indians Diabetes dataset, 768 women aged 21+, 268 with diabetes. Zeros in glucose, blood
  pressure, skinfold, insulin and BMI are treated as missing and filled with the training median.
- **Method:** stratified 80/20 split; five model families (logistic regression, k-nearest neighbours, SVM,
  random forest, gradient boosting) compared with **nested 5×5 cross-validation** on the training part only.
  Logistic regression scored highest (ROC-AUC 0.845) and is also the simplest, so it is deployed.
- **Threshold:** chosen on out-of-fold training predictions so that sensitivity is at least 0.80, because a
  screening tool should miss few cases.
- **Held-out test set (154 people, used once):** sensitivity **0.80**, specificity **0.71**, ROC-AUC **0.81**
  (95 % interval 0.74–0.87), positive predictive value 0.60, negative predictive value 0.87.
- **Explanations:** for a logistic regression the effect of each measurement is exactly its coefficient times the
  distance from the training average. That is what the "What moved this score" chart shows.
- **Deployment:** `train.py` exports the model to `ml/model/model.json` and then checks that the app's
  plain-Python arithmetic reproduces scikit-learn's probability on every test row.

The full tables are in [ml/model/EVALUATION.md](ml/model/EVALUATION.md) and on the app's **Model and evidence**
page. Retrain with `scripts\train_model.bat`; the numbers above are regenerated (training is seeded, so they repeat).

---

## 6. Settings

Nothing needs to be set. If you want to change something, set an environment variable before starting it:

| Variable | Meaning | Default |
|----------|---------|---------|
| `DIACARE_DATA_DIR` | Folder for the database and uploads | `instance` in the project |
| `DIACARE_SECRET_KEY` | Session signing key | generated once into `instance/secret_key` |
| `DIACARE_HTTPS` | Set to `1` behind HTTPS so the session cookie is marked Secure | off |
| `DIACARE_FHIR_BASE_URL` | FHIR server for imports | the public SMART sandbox |

Clinical cut-offs live in `diacare/clinical/thresholds.json` with their sources (ADA, ACC/AHA, ATP III, WHO).
They **must be reviewed by a clinician before any real use**. The BMI scheme can be switched from `who` to
`asian` (23 / 25) there. Restart the app after editing the file.

---

## 7. Maintenance commands

```
scripts\manage.bat status
scripts\manage.bat create-user --role admin --email you@example.org --name "Your Name"
scripts\manage.bat reset-password --email you@example.org
scripts\manage.bat remove-demo          delete the demo accounts and their data
scripts\manage.bat seed-demo            create them again
scripts\manage.bat retention --dry-run  show what the clean-up would delete
scripts\manage.bat retention            delete old audit entries, stale unconfirmed uploads, orphaned files
scripts\manage.bat make-samples         regenerate the sample report
```

Run these from a Command Prompt in the project folder. [HOW_TO_USE.md](HOW_TO_USE.md) describes each one.

There is no e-mail service, so there is no "forgot password" link. An administrator resets a password from the
Users page (or with `scripts\manage.bat reset-password`), and the user must choose a new one at the next sign-in.

**Before using real data:** create your own administrator, then remove the demo accounts (Administrator →
Overview → *Remove the demo accounts*). Their password is published in this file.

### Tests

`scripts\run_tests.bat` runs the automated tests: 446 of them, in one to two minutes. They use Python's built-in
`unittest`, so nothing extra is installed, and each test class works on its own temporary database.

| Area | Test files | What is checked |
|------|-----------|-----------------|
| Report parsing and OCR | `test_labs`, `test_extraction` | Report layouts and units, things that must not be picked up (VLDL, eGFR, reference limits, dates), the sample PDF and PNG end to end |
| Screening | `test_clinical`, `test_ml_model` | Every cut-off boundary; the model reproduces scikit-learn's stored predictions |
| Recommendations, sensor, FHIR | `test_recommender`, `test_cgm`, `test_fhir` | Which rule fires when, urgent wording, metrics, parsing of server replies |
| Sign-in and accounts | `test_auth`, `test_admin` | Registration, lockout, password change and reset, user management |
| Patient and doctor flows | `test_patient_flow`, `test_doctor`, `test_followups` | Upload → confirm → screening → plan; review of recommendations; account deletion |
| Security | `test_security` | Every form refuses a missing CSRF token; one patient cannot reach another's data; roles; headers; script injection in names and notes |

The OCR test is skipped on a computer with no OCR engine. Not covered by automated tests: browsers other than
Edge, real phones, printing, an HTTPS deployment, and reports in languages other than English.

The Android app is checked differently, because no phone or emulator takes part in the tests: the build
verifies the package, its signature and its manifest; the app's connection code (address handling, finding the
computer) is run on the PC's Java against a live DiaCare server; and the server side of what the app does (the
address check, its sign-in page, uploads with and without a file extension, downloads, the app file itself) is
covered by the tests above.

---

## 8. Security and privacy, in short

- Everything stays on the computer that runs the app. The only outside connection is the optional FHIR import.
- Passwords are stored as salted scrypt hashes. Five wrong passwords lock an account for 15 minutes.
- Sign-in state is kept in a signed, HttpOnly, SameSite cookie. Signing out, changing a password or deactivating
  an account ends every session of that account, on every device.
- Every form is protected against cross-site request forgery.
- Strict Content-Security-Policy (no inline scripts or styles, nothing loaded from other sites), `nosniff`,
  frame blocking, and `Cache-Control: no-store` on pages with health data.
- Uploads: type checked by extension and by file signature, 10 MB limit, stored under random names outside the
  web root, served only to the patient and their assigned doctors.
- Role checks on every page; doctors see only assigned patients; record views by doctors are written to the
  audit log.
- Patients can delete their account and all of their data.

`start_pc_only.bat` listens on this computer only. `start_pc_and_phone.bat` opens it to the local network over plain http, which is
fine for a demonstration and not acceptable for real patient data (that needs HTTPS and a proper deployment).

---

## 9. Known limitations (worth stating in the report)

- The model is trained on one small, old, single-population dataset (Pima women, 21+). It uses 2-hour OGTT
  glucose, not HbA1c or fasting glucose. It is not validated for men, younger people or other populations, and
  its score is relative, not a personal probability.
- Recommendations are fixed rules, not learned from outcomes, and have not been clinically evaluated.
- The lab parser handles common report layouts; it will miss unusual ones. That is why every value must be
  confirmed by the patient.
- OCR quality depends on the photo. The built-in OCR is Windows-only; on other systems install Tesseract or type
  the values in.
- The glucose sensor data is simulated. There is no Dexcom connection and no ABDM integration in this edition.
- FHIR import talks only to a public test server with synthetic patients.
- No e-mail, so no self-service password reset and no notifications.
- The PDF summary prints names in Latin script only; a name written in Devanagari, for example, comes out as
  empty boxes.
- Sign-in protection is basic: after five wrong passwords the "account is locked" message confirms that the
  address exists, anyone who knows an address can lock that account for 15 minutes, and there is no limit on
  attempts per network address.
- The Android app is a window onto the computer, not a stand-alone app: the computer must be running DiaCare on
  the same Wi-Fi. It uses plain http and a debug signing key, so it is for demonstrations only. It has been
  built and checked on the PC, but not tried across different phone models and Android versions.
- SQLite and a single process: right for a demo or a small pilot, not for many simultaneous users.
- No clinical evaluation and no regulatory review of any kind.

### What changed compared with the original project

| Original | Web edition |
|---|---|
| Flutter app (Android + web), 35 screens, talking to a JSON API | Server-rendered web pages; no separate API |
| JWT access tokens with rotating refresh tokens | Signed cookie sessions (the usual choice for a server-rendered site) |
| PostgreSQL + SQLAlchemy + Alembic | SQLite + plain SQL (`schema.sql`) |
| Tesseract OCR | Windows built-in OCR, Tesseract optional |
| scikit-learn + XGBoost + SHAP at run time | scikit-learn only for training; JSON model at run time |
| Dexcom OAuth (tested only against a fake server), ABDM status endpoint | Left out; shown as "not in this edition" on the Connect data page |
| Flutter app in a debug-signed APK (about 58 MB) | A native Android app of about 33 KB that shows the web pages, built with a JDK and two Android SDK packages; still debug-signed and http-only |

---

## 10. Troubleshooting

See [HOW_TO_USE.md](HOW_TO_USE.md). Its **Something went wrong** table covers Python not found, packages that
will not install, a browser that does not open, locked accounts and photos that give no values. **Common
situations** covers a forgotten administrator password, installing without internet and demonstration day.
