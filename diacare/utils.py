"""Small helpers: dates, numbers and form validation."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta

EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s.]{2,}$")
MAX_ID = 2 ** 63 - 1        # the largest integer SQLite can store; anything bigger cannot be a row id


def to_int(text, default: int | None = None, lo: int = 1, hi: int = MAX_ID) -> int | None:
    """A posted or query-string number (a row id, a page, a count) as an int within ``lo``..``hi``.

    Returns ``default`` when it is missing, not a whole number or out of range, so a mistyped or
    hostile value can never reach SQLite as something it cannot store.
    """
    try:
        number = int(str(text).strip())
    except (TypeError, ValueError):
        return default
    return number if lo <= number <= hi else default


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def today() -> date:
    return date.today()


def today_str() -> str:
    return date.today().isoformat()


def days_ago(n: int) -> str:
    return (date.today() - timedelta(days=n)).isoformat()


def parse_date(text: str | None) -> date | None:
    try:
        return date.fromisoformat((text or "").strip())
    except ValueError:
        return None


def parse_number(text: str | None) -> float | None:
    """A typed number ('6.1' or '6,1') as a float, or None if it is not one.

    Python's float() also reads '1_26' as 126; here that is a typing mistake, not a number.
    """
    text = (text or "").strip().replace(",", ".")
    if not text or "_" in text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def age_on(dob: str | None, when: date | None = None) -> int | None:
    born = parse_date(dob)
    if not born:
        return None
    when = when or date.today()
    return when.year - born.year - ((when.month, when.day) < (born.month, born.day))


def bmi(weight_kg, height_cm) -> float | None:
    if not weight_kg or not height_cm:
        return None
    return round(float(weight_kg) / (float(height_cm) / 100.0) ** 2, 1)


def fmt_num(value, digits: int = 1) -> str:
    """Format a number without a pointless trailing '.0'."""
    if value is None:
        return "–"
    text = f"{float(value):.{digits}f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def fmt_date(text: str | None) -> str:
    d = parse_date((text or "")[:10])
    return f"{d.day} {d.strftime('%b %Y')}" if d else "–"


def fmt_datetime(text: str | None) -> str:
    try:
        dt = datetime.strptime((text or "")[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return fmt_date(text)
    return f"{dt.day} {dt.strftime('%b %Y, %H:%M')}"


class Form:
    """Reads and validates posted fields, collecting one message per field.

        f = Form(request.form)
        height = f.number("height_cm", "Height", lo=80, hi=250)
        if f.ok: ...
        # otherwise re-render with errors=f.errors
    """

    def __init__(self, data):
        self.data = data
        self.errors: dict[str, str] = {}

    @property
    def ok(self) -> bool:
        return not self.errors

    def error(self, name: str, message: str) -> None:
        self.errors.setdefault(name, message)

    def raw(self, name: str) -> str:
        return (self.data.get(name) or "").strip()

    def text(self, name: str, label: str, *, required: bool = False, max_len: int = 200) -> str | None:
        value = self.raw(name)
        if not value:
            if required:
                self.error(name, f"{label} is required.")
            return None
        if len(value) > max_len:
            self.error(name, f"{label} must be at most {max_len} characters.")
            return None
        return value

    def number(self, name: str, label: str, *, lo: float, hi: float, required: bool = False,
               integer: bool = False) -> float | int | None:
        value = self.raw(name).replace(",", ".")
        if not value:
            if required:
                self.error(name, f"{label} is required.")
            return None
        num = parse_number(value)
        if num is None:
            self.error(name, f"{label} must be a number.")
            return None
        if num != num or num in (float("inf"), float("-inf")):
            self.error(name, f"{label} must be a number.")
            return None
        if integer and num != int(num):
            self.error(name, f"{label} must be a whole number.")
            return None
        if not lo <= num <= hi:
            self.error(name, f"{label} must be between {fmt_num(lo)} and {fmt_num(hi)}.")
            return None
        return int(num) if integer else num

    def choice(self, name: str, label: str, choices, *, required: bool = False) -> str | None:
        value = self.raw(name)
        if not value:
            if required:
                self.error(name, f"Choose a value for {label.lower()}.")
            return None
        if value not in choices:
            self.error(name, f"{label} has an unknown value.")
            return None
        return value

    def date(self, name: str, label: str, *, required: bool = False, allow_future: bool = False,
             earliest: str = "1900-01-01") -> str | None:
        value = self.raw(name)
        if not value:
            if required:
                self.error(name, f"{label} is required.")
            return None
        d = parse_date(value)
        if not d:
            self.error(name, f"{label} must be a valid date.")
            return None
        if not allow_future and d > date.today():
            self.error(name, f"{label} cannot be in the future.")
            return None
        if d.isoformat() < earliest:
            self.error(name, f"{label} is too far in the past.")
            return None
        return d.isoformat()

    def checkbox(self, name: str) -> int:
        return 1 if self.data.get(name) else 0
