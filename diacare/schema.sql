-- DiaCare AI database (SQLite). Timestamps are local time, 'YYYY-MM-DD HH:MM:SS'; dates are 'YYYY-MM-DD'.

-- AUTOINCREMENT: the id of a deleted account is never given to a later one, so audit-log entries and
-- old session cookies that name the deleted account can never point at somebody else.
CREATE TABLE IF NOT EXISTS users (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    email                TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash        TEXT NOT NULL,
    full_name            TEXT NOT NULL,
    role                 TEXT NOT NULL CHECK (role IN ('patient', 'doctor', 'admin')),
    is_active            INTEGER NOT NULL DEFAULT 1,
    is_demo              INTEGER NOT NULL DEFAULT 0,
    must_change_password INTEGER NOT NULL DEFAULT 0,
    failed_logins        INTEGER NOT NULL DEFAULT 0,
    locked_until         TEXT,
    session_version      INTEGER NOT NULL DEFAULT 1,
    created_at           TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    last_login_at        TEXT
);

-- One row per patient: profile and lifestyle preferences.
CREATE TABLE IF NOT EXISTS patient_profiles (
    user_id            INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    date_of_birth      TEXT,
    sex                TEXT CHECK (sex IN ('female', 'male', 'other')),
    height_cm          REAL,
    weight_kg          REAL,
    pregnancies        INTEGER,
    family_history     TEXT CHECK (family_history IN ('none', 'parent_or_sibling', 'other_relative', 'unknown')),
    known_condition    TEXT CHECK (known_condition IN ('none', 'prediabetes', 'type1', 'type2', 'gestational', 'unknown')),
    phone              TEXT,
    diet_type          TEXT CHECK (diet_type IN ('vegetarian', 'eggetarian', 'non_vegetarian', 'vegan')),
    foods_to_avoid     TEXT,
    preferred_activity TEXT,
    activity_goal_min  INTEGER,
    sleep_goal_hours   REAL,
    target_weight_kg   REAL,
    updated_at         TEXT
);

-- A report is an uploaded file, or a batch imported from a FHIR server. Its values need the patient's confirmation.
CREATE TABLE IF NOT EXISTS reports (
    id                INTEGER PRIMARY KEY,
    patient_id        INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind              TEXT NOT NULL DEFAULT 'upload' CHECK (kind IN ('upload', 'fhir')),
    original_name     TEXT NOT NULL,
    stored_name       TEXT UNIQUE,
    mime              TEXT,
    size_bytes        INTEGER,
    sha256            TEXT,
    report_date       TEXT,
    extracted_text    TEXT,
    extraction_method TEXT,
    extraction_note   TEXT,
    status            TEXT NOT NULL DEFAULT 'needs_review' CHECK (status IN ('needs_review', 'verified')),
    uploaded_at       TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    verified_at       TEXT
);
CREATE INDEX IF NOT EXISTS ix_reports_patient ON reports(patient_id, uploaded_at);

-- Values are stored in one canonical unit per test; what the patient or the report said is kept alongside.
CREATE TABLE IF NOT EXISTS lab_values (
    id             INTEGER PRIMARY KEY,
    patient_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    report_id      INTEGER REFERENCES reports(id) ON DELETE CASCADE,
    test_code      TEXT NOT NULL,
    value          REAL NOT NULL,
    unit           TEXT NOT NULL,
    original_value REAL,
    original_unit  TEXT,
    measured_on    TEXT NOT NULL,
    source         TEXT NOT NULL CHECK (source IN ('report', 'manual', 'fhir')),
    verified       INTEGER NOT NULL DEFAULT 0,
    note           TEXT,
    created_at     TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS ix_labs_patient ON lab_values(patient_id, test_code, measured_on);

CREATE TABLE IF NOT EXISTS screenings (
    id            INTEGER PRIMARY KEY,
    patient_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind          TEXT NOT NULL CHECK (kind IN ('ml', 'clinical')),
    risk_level    TEXT NOT NULL,
    probability   REAL,
    inputs_json   TEXT NOT NULL,
    result_json   TEXT NOT NULL,
    model_version TEXT,
    created_at    TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS ix_screenings_patient ON screenings(patient_id, kind, created_at);

CREATE TABLE IF NOT EXISTS food_logs (
    id          INTEGER PRIMARY KEY,
    patient_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    logged_on   TEXT NOT NULL,
    meal        TEXT NOT NULL CHECK (meal IN ('breakfast', 'lunch', 'dinner', 'snack')),
    description TEXT NOT NULL,
    carbs_g     REAL,
    calories    REAL,
    sugary      INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS ix_food_patient ON food_logs(patient_id, logged_on);

CREATE TABLE IF NOT EXISTS activity_logs (
    id         INTEGER PRIMARY KEY,
    patient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    logged_on  TEXT NOT NULL,
    activity   TEXT NOT NULL,
    minutes    INTEGER NOT NULL,
    intensity  TEXT NOT NULL CHECK (intensity IN ('light', 'moderate', 'vigorous')),
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS ix_activity_patient ON activity_logs(patient_id, logged_on);

CREATE TABLE IF NOT EXISTS sleep_logs (
    id         INTEGER PRIMARY KEY,
    patient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    logged_on  TEXT NOT NULL,
    hours      REAL NOT NULL,
    quality    INTEGER CHECK (quality BETWEEN 1 AND 5),
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    UNIQUE (patient_id, logged_on)
);

CREATE TABLE IF NOT EXISTS weight_logs (
    id         INTEGER PRIMARY KEY,
    patient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    logged_on  TEXT NOT NULL,
    weight_kg  REAL NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    UNIQUE (patient_id, logged_on)
);

-- Rule-based recommendations. 'fingerprint' identifies what the rules generated, so an unchanged
-- recommendation keeps its doctor review when the rules are run again.
CREATE TABLE IF NOT EXISTS recommendations (
    id            INTEGER PRIMARY KEY,
    patient_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    rule_code     TEXT NOT NULL,
    fingerprint   TEXT NOT NULL,
    category      TEXT NOT NULL,
    priority      INTEGER NOT NULL,
    title         TEXT NOT NULL,
    body          TEXT NOT NULL,
    rationale     TEXT NOT NULL,
    tasks_json    TEXT NOT NULL DEFAULT '[]',
    status        TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'superseded')),
    review_status TEXT NOT NULL DEFAULT 'pending' CHECK (review_status IN ('pending', 'approved', 'edited', 'rejected')),
    reviewed_by   INTEGER REFERENCES users(id) ON DELETE SET NULL,
    reviewer_name TEXT,
    reviewed_at   TEXT,
    doctor_note   TEXT,
    created_at    TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS ix_recs_patient ON recommendations(patient_id, status);

CREATE TABLE IF NOT EXISTS daily_tasks (
    id         INTEGER PRIMARY KEY,
    patient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    task_date  TEXT NOT NULL,
    task_code  TEXT NOT NULL,
    title      TEXT NOT NULL,
    category   TEXT NOT NULL,
    done       INTEGER NOT NULL DEFAULT 0,
    done_at    TEXT,
    UNIQUE (patient_id, task_date, task_code)
);

CREATE TABLE IF NOT EXISTS cgm_readings (
    id         INTEGER PRIMARY KEY,
    patient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    ts         TEXT NOT NULL,
    mgdl       REAL NOT NULL,
    source     TEXT NOT NULL DEFAULT 'synthetic'
);
CREATE INDEX IF NOT EXISTS ix_cgm_patient ON cgm_readings(patient_id, ts);

CREATE TABLE IF NOT EXISTS care_assignments (
    id          INTEGER PRIMARY KEY,
    patient_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    doctor_id   INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    assigned_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    UNIQUE (patient_id, doctor_id)
);

-- Notes between a patient and their care team.
CREATE TABLE IF NOT EXISTS comments (
    id          INTEGER PRIMARY KEY,
    patient_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    author_id   INTEGER REFERENCES users(id) ON DELETE SET NULL,
    author_name TEXT NOT NULL,
    author_role TEXT NOT NULL,
    body        TEXT NOT NULL,
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS ix_comments_patient ON comments(patient_id, created_at);

-- Who did what. Not linked by foreign key, so it survives account deletion.
CREATE TABLE IF NOT EXISTS audit_log (
    id          INTEGER PRIMARY KEY,
    ts          TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    actor_id    INTEGER,
    actor_label TEXT,
    action      TEXT NOT NULL,
    target      TEXT,
    detail      TEXT,
    ip          TEXT
);
CREATE INDEX IF NOT EXISTS ix_audit_ts ON audit_log(ts);
