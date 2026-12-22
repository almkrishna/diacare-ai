"""The downloadable PDF screening summary (fpdf2, pure Python)."""
from __future__ import annotations

import json
import os
from pathlib import Path

from fpdf import FPDF
from fpdf.enums import XPos, YPos

from .. import config, repo
from ..db import q1
from ..utils import fmt_date, fmt_datetime, fmt_num, now_str
from . import plan
from .ml_model import RISK_LABELS

DISCLAIMER = ("This summary comes from DiaCare AI, an academic decision-support prototype. It is a screening aid and "
              "not a diagnosis. Results must be confirmed by a qualified clinician, and no treatment should be started, "
              "stopped or changed on the basis of this document.")
_REPLACEMENTS = {"–": "-", "—": "-", "‘": "'", "’": "'", "“": '"', "”": '"', "≥": ">=", "≤": "<=", "•": "-", "…": "..."}
INK, MUTED, RULE, PANEL = (18, 48, 58), (75, 100, 112), (217, 228, 232), (240, 247, 249)


def _unicode_fonts() -> dict | None:
    """Arial from Windows, if present, so names with accents print correctly."""
    folder = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    files = {"": folder / "arial.ttf", "B": folder / "arialbd.ttf", "I": folder / "ariali.ttf"}
    return files if all(p.exists() for p in files.values()) else None


class _Summary(FPDF):
    def __init__(self, demo: bool):
        super().__init__(format="A4", unit="mm")
        self.demo = demo
        self.body_font = "Helvetica"
        fonts = _unicode_fonts()
        if fonts:
            try:
                for style, path in fonts.items():
                    self.add_font("Body", style, str(path))
                self.body_font = "Body"
            except Exception:
                self.body_font = "Helvetica"
        self.set_margins(16, 16, 16)
        self.set_auto_page_break(True, margin=18)
        self.alias_nb_pages()

    def clean(self, text) -> str:
        text = "" if text is None else str(text)
        if self.body_font == "Body":
            return text
        for old, new in _REPLACEMENTS.items():
            text = text.replace(old, new)
        return text.encode("latin-1", "replace").decode("latin-1")

    def footer(self):
        self.set_y(-13)
        self.set_font(self.body_font, "", 8)
        self.set_text_color(*MUTED)
        note = "Synthetic demo data. " if self.demo else ""
        self.cell(0, 5, self.clean(f"{note}{config.APP_NAME} screening summary - not a diagnosis - page {self.page_no()} of {{nb}}"),
                  align="C")

    def heading(self, text: str):
        self.ln(3)
        self.set_font(self.body_font, "B", 12.5)
        self.set_text_color(14, 116, 144)
        self.cell(0, 7, self.clean(text), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_draw_color(*RULE)
        self.line(self.l_margin, self.get_y(), self.w - self.r_margin, self.get_y())
        self.ln(2)

    def para(self, text: str, *, style: str = "", size: float = 10, color=INK, gap: float = 1.5):
        self.set_font(self.body_font, style, size)
        self.set_text_color(*color)
        self.multi_cell(0, size * 0.48, self.clean(text), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.ln(gap)

    def pairs(self, items: list[tuple[str, str]]):
        """Two columns of 'label: value'."""
        width = (self.w - self.l_margin - self.r_margin) / 2
        for i in range(0, len(items), 2):
            for label, value in items[i:i + 2]:
                self.set_font(self.body_font, "", 9)
                self.set_text_color(*MUTED)
                self.cell(34, 5.5, self.clean(label))
                self.set_font(self.body_font, "", 10)
                self.set_text_color(*INK)
                self.cell(width - 34, 5.5, self.clean(value))
            self.ln(5.5)
        self.ln(1)

    def grid(self, head: list[str], rows: list[list[str]], widths: tuple):
        self.set_font(self.body_font, "", 9)
        self.set_text_color(*INK)
        self.set_draw_color(*RULE)
        with self.table(col_widths=widths, line_height=5, borders_layout="HORIZONTAL_LINES",
                        headings_style=None, first_row_as_headings=False, text_align="LEFT", padding=1) as table:
            row = table.row()
            self.set_font(self.body_font, "B", 9)
            for cell in head:
                row.cell(self.clean(cell))
            self.set_font(self.body_font, "", 9)
            for line in rows:
                row = table.row()
                for cell in line:
                    row.cell(self.clean(cell))
        self.ln(2)


def build_summary(patient_id: int) -> bytes:
    user = q1("SELECT * FROM users WHERE id = ?", patient_id)
    profile = repo.get_profile(patient_id)
    plan.refresh(patient_id)
    clinical = repo.assessment(patient_id, profile)
    ml = repo.latest_screening(patient_id, "ml")
    stats = repo.lifestyle_stats(patient_id, 7)
    bmi_value = repo.current_bmi(patient_id, profile)
    weight = repo.current_weight(patient_id, profile)
    age = repo.patient_age(profile)

    pdf = _Summary(bool(user["is_demo"]))
    pdf.add_page()
    pdf.set_font(pdf.body_font, "B", 19)
    pdf.set_text_color(*INK)
    pdf.cell(0, 10, pdf.clean("Diabetes screening summary"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.para(f"{config.APP_NAME}  |  generated {fmt_datetime(now_str())}", size=9.5, color=MUTED, gap=2)

    pdf.set_fill_color(*PANEL)
    pdf.set_font(pdf.body_font, "", 9)
    pdf.set_text_color(*INK)
    pdf.multi_cell(0, 4.6, pdf.clean(DISCLAIMER), fill=True, padding=2.5, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(1)

    pdf.heading("Patient")
    labels = {"female": "Female", "male": "Male", "other": "Other"}
    history = {"none": "None known", "parent_or_sibling": "Parent or sibling", "other_relative": "Other relative", "unknown": "Not known"}
    condition = {"none": "None", "prediabetes": "Prediabetes", "type1": "Type 1 diabetes", "type2": "Type 2 diabetes",
                 "gestational": "Gestational diabetes (past)", "unknown": "Not known"}
    pdf.pairs([
        ("Name", user["full_name"]),
        ("Age", f"{age} years" if age is not None else "not given"),
        ("Sex", labels.get(profile["sex"] or "", "not given")),
        ("Height", f"{fmt_num(profile['height_cm'])} cm" if profile["height_cm"] else "not given"),
        ("Weight", f"{fmt_num(weight)} kg" if weight else "not given"),
        ("BMI", f"{fmt_num(bmi_value)} kg/m²" if bmi_value else "not available"),
        ("Family history", history.get(profile["family_history"] or "", "not given")),
        ("Known condition", condition.get(profile["known_condition"] or "", "not given")),
    ])

    pdf.heading("Screening on confirmed lab values")
    pdf.para(clinical["label"], style="B", size=11, gap=0.5)
    pdf.para(clinical["summary"])
    if clinical["findings"]:
        pdf.grid(["Result", "Where it falls"],
                 [[f["display"], f["text"]] for f in clinical["findings"]], (38, 62))
    if clinical["other"]:
        pdf.para("Other risk factors", style="B", gap=0.5)
        pdf.grid(["Measurement", "Where it falls"],
                 [[f["display"], f["text"]] for f in clinical["other"]], (38, 62))
    for item in clinical["stale"]:
        pdf.para(f"{item['name']} from {fmt_date(item['measured_on'])} is more than a year old and was not used.",
                 size=9, color=MUTED, gap=0.5)

    pdf.heading("Screening model score")
    if ml:
        result = json.loads(ml["result_json"])
        pdf.para(f"{round(100 * ml['probability'])} %  -  {RISK_LABELS.get(ml['risk_level'], ml['risk_level'])}",
                 style="B", size=11, gap=0.5)
        pdf.para(f"Calculated {fmt_datetime(ml['created_at'])} with model {ml['model_version']}. Scores at or above "
                 f"{round(100 * result['threshold'])} % are flagged; this threshold was chosen so that about 8 in 10 "
                 "people with diabetes in the test data were flagged.")
        rows = []
        for f in result["factors"][:6]:
            value = f"{fmt_num(f['value'])} {f['unit']}".strip()
            if f["imputed"]:
                value = "not provided (typical value used)"
            effect = "raises the score" if f["contribution"] > 0.02 else "lowers the score" if f["contribution"] < -0.02 else "little effect"
            rows.append([f["label"], value, effect])
        pdf.grid(["Factor", "Value", "Effect"], rows, (50, 30, 20))
        pdf.para("The model was trained on 768 women aged 21 or older of Pima Indian heritage. It has not been validated "
                 "for other groups and gives a relative screening score, not a personal probability of disease.",
                 size=9, color=MUTED)
    else:
        pdf.para("No model screening has been run yet.")

    pdf.heading("Last 7 days")
    pdf.pairs([
        ("Active minutes", str(stats["active_minutes"])),
        ("Average sleep", f"{fmt_num(stats['sleep_avg'])} h over {stats['sleep_nights']} nights" if stats["sleep_nights"] else "not logged"),
        ("Meals logged", f"{stats['food_entries']} on {stats['food_days']} days"),
        ("Sugary items", str(stats["sugary"])),
        ("Tasks completed", f"{stats['tasks_done']} of {stats['tasks_total']}" if stats["tasks_total"] else "no tasks"),
        ("Weight change", f"{stats['weight_change']:+g} kg" if stats["weight_change"] is not None else "not available"),
    ])

    pdf.heading("Recommendations")
    recs = plan.active_recommendations(patient_id)
    if not recs:
        pdf.para("There are no active recommendations.")
    for number, rec in enumerate(recs, start=1):
        pdf.para(f"{number}. {rec['title']}", style="B", size=10.5, gap=0.3)
        pdf.para(rec["body"], gap=0.3)
        pdf.para(f"Why: {rec['rationale']}", size=9, color=MUTED, gap=0.3)
        if rec["review_status"] in ("approved", "edited"):
            status = f"Reviewed by {rec['reviewer_name'] or 'a doctor'} on {fmt_date(rec['reviewed_at'])}"
            if rec["doctor_note"]:
                status += f". Note: {rec['doctor_note']}"
        else:
            status = "Generated by rules; not yet reviewed by a doctor"
        pdf.para(status, style="I", size=9, color=MUTED, gap=2)

    return bytes(pdf.output())
