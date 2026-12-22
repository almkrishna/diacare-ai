"""Chart specifications.

Views describe a chart as a small dict; the ``chart`` macro in templates/_macros.html writes it
into the page together with an equivalent data table, and static/js/charts.js draws it.
Keeping the data table in the HTML means every chart is readable without JavaScript, by screen
readers and in print.
"""
from __future__ import annotations

from ..utils import fmt_date, fmt_num


def _table(head: list[str], rows: list[list]) -> dict:
    return {"head": head, "rows": rows}


def line(x: list, series: list[dict], *, x_kind: str = "date", unit: str = "", digits: int = 1,
         ref_lines: list[dict] | None = None, y_min: float | None = None, y_max: float | None = None,
         area: bool = False, end_label: bool = False, table: dict | None = None, x_title: str = "") -> dict:
    """``series`` = [{"name": ..., "values": [...]}] aligned with ``x``. x_kind: date, datetime or number."""
    if table is None:
        label = fmt_date if x_kind == "date" else (lambda v: str(v))
        head = [x_title or ("Date" if x_kind != "number" else "x")] + [s["name"] + (f" ({unit})" if unit else "") for s in series]
        rows = [[label(xv)] + [fmt_num(s["values"][i], digits) if s["values"][i] is not None else "–" for s in series]
                for i, xv in enumerate(x)]
        table = _table(head, rows)
    return {"type": "line", "x": x, "xKind": x_kind, "series": series, "unit": unit, "digits": digits,
            "refLines": ref_lines or [], "yMin": y_min, "yMax": y_max, "area": area, "endLabel": end_label,
            "table": table}


def columns(x: list[str], values: list, *, name: str, unit: str = "", digits: int = 0,
            ref_lines: list[dict] | None = None, y_max: float | None = None) -> dict:
    """One column per day in ``x`` (ISO dates)."""
    rows = [[fmt_date(d), fmt_num(v, digits) if v is not None else "–"] for d, v in zip(x, values)]
    return {"type": "columns", "x": x, "xKind": "date", "series": [{"name": name, "values": values}],
            "unit": unit, "digits": digits, "refLines": ref_lines or [], "yMax": y_max,
            "table": _table(["Date", name + (f" ({unit})" if unit else "")], rows)}


def bars(items: list[dict], *, name: str, unit: str = "", digits: int = 2, max_value: float | None = None,
         label_title: str = "Item") -> dict:
    """Ranked horizontal bars. ``items`` = [{"label", "value", "emphasis"?, "note"?}].

    ``label_title`` heads the first column of the data table (what the bars are: "Model family" ...).
    """
    rows = [[i["label"], fmt_num(i["value"], digits) + (f" {unit}" if unit else "")] for i in items]
    return {"type": "bars", "items": items, "unit": unit, "digits": digits, "max": max_value, "name": name,
            "table": _table([label_title, name], rows)}


def diverging(items: list[dict], *, positive: str, negative: str, digits: int = 2) -> dict:
    """Bars to the right (positive) or left (negative) of a centre line."""
    rows = [[i["label"], f"{i['value']:+.{digits}f}", positive if i["value"] > 0 else negative if i["value"] < 0 else "No effect"]
            for i in items]
    return {"type": "diverging", "items": items, "positive": positive, "negative": negative, "digits": digits,
            "table": _table(["Factor", "Effect on the score (log-odds)", "Direction"], rows)}


def segments(parts: list[dict], *, unit: str = "%", digits: int = 0) -> dict:
    """One whole split into parts. ``parts`` = [{"label", "value", "status"}] with status good/warning/critical."""
    shown = " %" if unit == "%" else unit        # written "96.9 %", as everywhere else in the app
    rows = [[p["label"], fmt_num(p["value"], digits) + shown] for p in parts]
    return {"type": "segments", "parts": parts, "unit": unit, "digits": digits,
            "table": _table(["Part", "Share"], rows)}
