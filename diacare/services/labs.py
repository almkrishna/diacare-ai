"""Lab-test catalogue, unit conversion and the parser that reads values out of report text.

Each test is stored in one canonical unit. Reports from different labs print different units
(mg/dL or mmol/L, % or mmol/mol), so values are converted on the way in and the original is kept.
The parser only proposes values: the patient confirms or corrects them before they are used.
"""
from __future__ import annotations

import re
from datetime import date

PCT, MMOL_MOL, MG_DL, MMOL_L, UMOL_L, MMHG = "%", "mmol/mol", "mg/dL", "mmol/L", "µmol/L", "mmHg"


def _glucose(name, short):
    return {"name": name, "short": short, "unit": MG_DL, "units": {MG_DL: 1.0, MMOL_L: 18.016},
            "lo": 20, "hi": 800, "group": "Glucose"}


def _lipid(name, short, factor, lo, hi):
    return {"name": name, "short": short, "unit": MG_DL, "units": {MG_DL: 1.0, MMOL_L: factor},
            "lo": lo, "hi": hi, "group": "Lipids"}


# code -> definition. "units" maps an accepted unit to the factor that converts it to the canonical unit.
TESTS = {
    "hba1c": {"name": "HbA1c (glycated haemoglobin)", "short": "HbA1c", "unit": PCT,
              "units": {PCT: 1.0, MMOL_MOL: None}, "lo": 3.0, "hi": 20.0, "group": "Glucose"},
    "fpg": _glucose("Fasting plasma glucose", "Fasting glucose"),
    "ogtt2h": _glucose("2-hour glucose in an oral glucose tolerance test", "OGTT 2-hour glucose"),
    "ppg": _glucose("Post-meal (post-prandial) glucose", "Post-meal glucose"),
    "rbg": _glucose("Random glucose", "Random glucose"),
    "chol": _lipid("Total cholesterol", "Total cholesterol", 38.67, 50, 600),
    "ldl": _lipid("LDL cholesterol", "LDL", 38.67, 10, 400),
    "hdl": _lipid("HDL cholesterol", "HDL", 38.67, 5, 150),
    "tg": _lipid("Triglycerides", "Triglycerides", 88.57, 20, 3000),
    "creat": {"name": "Serum creatinine", "short": "Creatinine", "unit": MG_DL,
              "units": {MG_DL: 1.0, UMOL_L: 1 / 88.4}, "lo": 0.1, "hi": 20.0, "group": "Kidney"},
    "sbp": {"name": "Systolic blood pressure", "short": "Systolic BP", "unit": MMHG, "units": {MMHG: 1.0},
            "lo": 60, "hi": 260, "group": "Blood pressure"},
    "dbp": {"name": "Diastolic blood pressure", "short": "Diastolic BP", "unit": MMHG, "units": {MMHG: 1.0},
            "lo": 30, "hi": 160, "group": "Blood pressure"},
}
ALL_UNITS = [PCT, MMOL_MOL, MG_DL, MMOL_L, UMOL_L, MMHG]
GLUCOSE_CODES = ("fpg", "ogtt2h", "ppg", "rbg")

_UNIT_ALIASES = [
    (re.compile(r"mmol\s*/\s*mol", re.I), MMOL_MOL),
    (re.compile(r"m\s*mol\s*/\s*l", re.I), MMOL_L),
    (re.compile(r"(?:µ|μ|u|mc)\s*mol\s*/\s*l", re.I), UMOL_L),
    (re.compile(r"mgs?\s*/\s*d\s*l|mg\s*%", re.I), MG_DL),
    (re.compile(r"mm\s*\[?\s*hg\s*\]?", re.I), MMHG),
    (re.compile(r"%"), PCT),
]


def normalise_unit(text: str | None) -> str | None:
    """Map a unit as printed ('MG/DL', 'mmol / L', 'mm[Hg]') to the catalogue spelling."""
    text = (text or "").strip()
    for pattern, unit in _UNIT_ALIASES:
        if pattern.search(text):
            return unit
    return None


def to_canonical(code: str, value: float, unit: str) -> float:
    """Convert ``value`` in ``unit`` to the test's canonical unit. Raises ValueError for a wrong unit."""
    test = TESTS[code]
    if unit not in test["units"]:
        raise ValueError(f"{test['short']} cannot be given in {unit}.")
    if code == "hba1c" and unit == MMOL_MOL:
        converted = 0.09148 * value + 2.152          # IFCC mmol/mol -> NGSP %
    else:
        converted = value * test["units"][unit]
    return round(converted, 2 if test["unit"] == MG_DL and code == "creat" else 1)


def is_plausible(code: str, canonical_value: float) -> bool:
    test = TESTS[code]
    return test["lo"] <= canonical_value <= test["hi"]


def guess_unit(code: str, value: float) -> str:
    """Pick the likelier unit when a report does not print one."""
    if code == "hba1c":
        return MMOL_MOL if value > 20 else PCT
    if code in GLUCOSE_CODES:
        return MMOL_L if value < 35 else MG_DL
    if code in ("chol", "ldl", "hdl"):
        return MMOL_L if value < 20 else MG_DL
    if code == "tg":
        return MMOL_L if value < 15 else MG_DL
    if code == "creat":
        return UMOL_L if value > 20 else MG_DL
    return TESTS[code]["unit"]


# ------------------------------------------------------------------ parser
_NUMBER = re.compile(r"(?<![\w.])(\d{1,4}(?:[.,]\d{1,3})?)(?![\w]*\d)")
_RANGE_AFTER = re.compile(r"^\s*(?:-|–|—|to)\s*\d")
# A number that follows one of these is a reference limit ('< 200', 'up to 5.6'), not a result.
_LIMIT_BEFORE = re.compile(r"(?:[<>≤≥]\s*=?|\bup\s*to|\bbelow|\babove|\b(?:less|more|greater)\s+than)\s*$")
_TIME = re.compile(r"(?<![\d.,])\d{1,2}:\d{2}(?::\d{2})?(?!\d)")        # '08:30' is a time, not a result
_HBA1C = re.compile(r"hb\s*a\s*1\s*c|\ba1c\b|glyc(?:at|osylat)ed\s+h(?:a?emoglobin|b)\b|glycoha?emoglobin")
_AVERAGE = re.compile(r"average|\beag\b|\bmean\b")
_GLUCOSE_WORD = re.compile(r"glucose|sugar|\bf[bp][sg]\b|\bpp[bp]?[sg]\b|\bpp2bs\b|\br[bp][sg]\b|\bogtt\b|\bgtt\b")
_GLUCOSE_SKIP = re.compile(r"urine|urinary|average|\beag\b|\bmean\b|\bcsf\b|\b1\s*-?\s*h(?:r|our)?\b|\b60\s*min"
                           r"|phosphate|\bg\s*-?\s*6\s*-?\s*pd\b")
_OGTT = re.compile(r"\bogtt\b|\bgtt\b|tolerance|75\s*g")
_TWO_HOUR = re.compile(r"\b2\s*-?\s*h(?:rs?|ours?)?\b|\b120\s*min|two\s*-?\s*hour")
_FASTING = re.compile(r"fasting|\bf[bp][sg]\b|\b0\s*min")
_POST_MEAL = re.compile(r"post\s*-?\s*prandial|post\s*-?\s*meal|\bpp[bp]?[sg]\b|\bpp2bs\b|\bpp\b|after\s+(?:meal|food|lunch|breakfast|dinner)")
_RANDOM = re.compile(r"random|casual|\br[bp][sg]\b")
_BP = re.compile(r"(?:\bb\.?\s?p\.?\b|blood\s+pressure)[^\d]{0,25}(\d{2,3})\s*/\s*(\d{2,3})")
_RATIO = re.compile(r"ratio|/\s*hdl|/\s*ldl")
_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
_DATE_PATTERNS = [
    re.compile(r"(?<!\d)(?P<y>(?:19|20)\d{2})-(?P<m>\d{1,2})-(?P<d>\d{1,2})(?!\d)"),
    re.compile(r"(?<!\d)(?P<d>\d{1,2})[/.\-](?P<m>\d{1,2})[/.\-](?P<y>(?:19|20)\d{2})(?!\d)"),
    re.compile(r"(?<!\d)(?P<d>\d{1,2})[\s/\-]*(?P<mon>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[\s,/\-]*(?P<y>(?:19|20)\d{2})"),
    re.compile(r"(?P<mon>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+(?P<d>\d{1,2}),?\s+(?P<y>(?:19|20)\d{2})"),
]


def _classify(line: str) -> tuple[str, int, str | None] | None:
    """Return (test code, position after which the value is expected, note) for one lower-cased line."""
    m = _HBA1C.search(line)
    if m:
        if _AVERAGE.search(line[:m.start()]):
            return None          # 'Estimated average glucose (from HbA1c) 140 mg/dL' is not an HbA1c result
        return "hba1c", m.end(), None

    if _GLUCOSE_WORD.search(line):
        if _GLUCOSE_SKIP.search(line):
            return None
        hits = [m.end() for m in _GLUCOSE_WORD.finditer(line)]
        note = None
        if _OGTT.search(line):
            if _TWO_HOUR.search(line):
                code, extra = "ogtt2h", [m.end() for m in _TWO_HOUR.finditer(line)] + [m.end() for m in _OGTT.finditer(line)]
            elif _FASTING.search(line):
                code, extra = "fpg", [m.end() for m in _FASTING.finditer(line)] + [m.end() for m in _OGTT.finditer(line)]
            else:
                return None
        elif _FASTING.search(line):
            code, extra = "fpg", [m.end() for m in _FASTING.finditer(line)]
        elif _POST_MEAL.search(line) or _TWO_HOUR.search(line):
            code = "ppg"
            extra = [m.end() for m in _POST_MEAL.finditer(line)] + [m.end() for m in _TWO_HOUR.finditer(line)]
        elif _RANDOM.search(line):
            code, extra = "rbg", [m.end() for m in _RANDOM.finditer(line)]
        else:
            code, extra, note = "rbg", [], "The report does not say when this sample was taken; treated as a random glucose."
        return code, max(hits + extra), note

    if _RATIO.search(line):
        return None
    m = re.search(r"(?<![a-z])ldl\b", line)
    if m:
        return "ldl", m.end(), None
    m = re.search(r"(?<![a-z])hdl\b", line)
    if m:
        if re.search(r"non[\s\-]*hdl", line):
            return None
        return "hdl", m.end(), None
    m = re.search(r"triglycerides?|\btgl?\b", line)
    if m:
        if re.search(r"antibod|thyroglobulin|\banti\b", line):
            return None          # 'Tg antibodies' is a thyroid test
        return "tg", m.end(), None
    m = re.search(r"cholesterol|\bt\.?\s?chol\b", line)
    if m:
        if "vldl" in line:
            return None
        ends = [x.end() for x in re.finditer(r"cholesterol|total|serum", line)]
        return "chol", max(ends + [m.end()]), None
    m = re.search(r"creatinine", line)
    if m:
        if re.search(r"urine|urinary|clearance|albumin|kinase|\be?gfr\b|filtration", line):
            return None
        return "creat", m.end(), None
    return None


def _first_value(text: str) -> tuple[float, int] | None:
    """First number that is a result.

    Skipped: reference limits ('< 200', 'up to 5.6'), times and dates. A number that starts a
    reference range such as '70 - 100' ends the search: the result would have come before it.
    """
    for pattern in (*_DATE_PATTERNS, _TIME):
        text = pattern.sub(lambda m: " " * len(m.group()), text)      # blanked, so positions stay valid
    for m in _NUMBER.finditer(text):
        if _LIMIT_BEFORE.search(text[:m.start()]):
            continue
        if _RANGE_AFTER.match(text[m.end():]):
            return None
        return float(m.group(1).replace(",", ".")), m.end()
    return None


def parse_lab_text(text: str) -> list[dict]:
    """Find lab values in report text. Returns one candidate per test (the first occurrence)."""
    found: dict[str, dict] = {}
    lines = [ln.strip() for ln in (text or "").replace("\r", "\n").split("\n")]
    lines = [ln for ln in lines if ln]
    for i, original in enumerate(lines):
        line = original.lower()

        bp = _BP.search(line)
        if bp and "sbp" not in found:
            systolic, diastolic = float(bp.group(1)), float(bp.group(2))
            if is_plausible("sbp", systolic) and is_plausible("dbp", diastolic) and systolic > diastolic:
                for code, value in (("sbp", systolic), ("dbp", diastolic)):
                    found[code] = _candidate(code, value, MMHG, False, original, None)
            continue

        hit = _classify(line)
        if not hit:
            continue
        code, pos, note = hit
        if code in found:
            continue
        rest = line[pos:]
        value = _first_value(rest)
        if value is None and i + 1 < len(lines) and re.match(r"^\W{0,3}\d", lines[i + 1]) \
                and not _NUMBER.search(rest):
            rest = lines[i + 1].lower()          # value printed on the next line (table cell)
            value = _first_value(rest)
        if value is None:
            continue
        number, end = value
        unit = normalise_unit(rest[end:end + 14])
        assumed = unit is None or unit not in TESTS[code]["units"]
        if assumed:
            unit = guess_unit(code, number)
        found[code] = _candidate(code, number, unit, assumed, original, note)
    order = list(TESTS)
    return sorted(found.values(), key=lambda c: order.index(c["test_code"]))


def _candidate(code, number, unit, assumed, raw, note) -> dict:
    canonical = to_canonical(code, number, unit)
    notes = []
    if note:
        notes.append(note)
    if assumed:
        notes.append(f"No unit was printed; {unit} assumed.")
    if not is_plausible(code, canonical):
        notes.append("This value looks implausible. Check it against the report.")
    return {
        "test_code": code, "value": canonical, "unit": TESTS[code]["unit"],
        "original_value": number, "original_unit": unit,
        "plausible": is_plausible(code, canonical),
        "note": " ".join(notes) or None, "raw": raw[:160],
    }


def find_report_date(text: str, today: date | None = None) -> str | None:
    """Best guess at the sample date: prefers 'collected/sample' lines, ignores dates of birth."""
    today = today or date.today()
    best: tuple[int, str] | None = None
    for line in (text or "").replace("\r", "\n").split("\n"):
        low = line.lower()
        hits = []                                   # (start, end, date or None) for every date on the line
        for pattern in _DATE_PATTERNS:
            for m in pattern.finditer(low):
                parts = m.groupdict()
                month = _MONTHS.get(parts.get("mon") or "", None) or int(parts.get("m") or 0)
                try:
                    found = date(int(parts["y"]), month, int(parts["d"]))
                except ValueError:
                    found = None
                hits.append((m.start(), m.end(), found))
        if not hits:
            continue
        line_rank = _date_rank(low)
        if line_rank is None:
            line_rank = 2
        previous_end = 0
        for start, end, found in sorted(hits, key=lambda h: (h[0], -h[1])):
            if start < previous_end:
                continue                            # the same date matched by a second pattern
            # A header row can hold several dates ('DOB: ... Collected: ... Reported: ...'):
            # each date is judged by the words in front of it, then by the line as a whole.
            label = low[previous_end:start]
            previous_end = end
            rank = _date_rank(label)
            if rank is None:
                rank = line_rank
            if rank < 0 or found is None:
                continue
            if date(2000, 1, 1) <= found <= today and (best is None or rank < best[0]):
                best = (rank, found.isoformat())
    return best[1] if best else None


def _date_rank(label: str) -> int | None:
    """-1 date of birth, 0 sample date, 1 report date, 2 no hint; None if ``label`` has no words at all."""
    if re.search(r"birth|\bdob\b|d\.o\.b", label):
        return -1
    if re.search(r"collect|sample|drawn|specimen", label):
        return 0
    if re.search(r"report|date|received", label):
        return 1
    return 2 if re.search(r"[a-z]", label) else None


def words_to_lines(words: list[tuple[float, float, float, float, str]]) -> list[str]:
    """Rebuild text rows from OCR words (x, y, width, height, text).

    OCR engines report the cells of a table row as separate fragments. Words whose vertical
    centres are close are put back on one line, left to right, so 'HbA1c' and '6.1 %' meet again.
    """
    if not words:
        return []
    heights = sorted(w[3] for w in words)
    tolerance = max(4.0, 0.6 * heights[len(heights) // 2])
    rows: list[dict] = []
    for x, y, w, h, text in sorted(words, key=lambda item: item[1] + item[3] / 2):
        centre = y + h / 2
        if rows and abs(centre - rows[-1]["centre"]) <= tolerance:
            row = rows[-1]
            row["words"].append((x, text))
            row["centre"] += (centre - row["centre"]) / len(row["words"])
        else:
            rows.append({"centre": centre, "words": [(x, text)]})
    return [" ".join(text for _, text in sorted(row["words"])) for row in rows]
