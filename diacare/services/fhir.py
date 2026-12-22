"""Import lab results from a FHIR R4 server (by default the public SMART Health IT sandbox).

Uses only the standard library. The server address comes from configuration, never from the
user, so the app cannot be pointed at arbitrary hosts. Imported values are proposals: the
patient reviews and confirms them like values read from an uploaded report.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import date

from .. import config
from . import labs

# LOINC code -> DiaCare test code
LOINC = {
    "4548-4": "hba1c", "17856-6": "hba1c",
    "1558-6": "fpg",
    "2339-0": "rbg", "2345-7": "rbg",
    "2093-3": "chol", "2085-9": "hdl",
    "18262-6": "ldl", "13457-7": "ldl", "2089-1": "ldl",
    "2571-8": "tg",
    "2160-0": "creat", "38483-4": "creat",
    "8480-6": "sbp", "8462-4": "dbp",
}
BP_PANELS = ("85354-9", "55284-4")
FHIR_ID = re.compile(r"\A[A-Za-z0-9\-.]{1,64}\Z")      # \Z, not $: "$" would accept an id that ends in a line break
TIMEOUT = 20


class FhirError(Exception):
    pass


def _get(path: str, params: dict) -> dict:
    url = f"{config.fhir_base_url()}/{path}?{urllib.parse.urlencode(params)}"
    request = urllib.request.Request(url, headers={"Accept": "application/fhir+json", "User-Agent": "python-fhir-client"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            body = response.read(8_000_000)
    except urllib.error.HTTPError as exc:
        raise FhirError(f"The FHIR server answered with an error ({exc.code}).") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise FhirError("The FHIR server could not be reached. Check the internet connection and try again.") from exc
    try:
        data = json.loads(body)
    except ValueError as exc:
        raise FhirError("The FHIR server sent a reply that could not be read.") from exc
    if not isinstance(data, dict) or data.get("resourceType") != "Bundle":
        raise FhirError("The FHIR server sent an unexpected reply.")
    return data


def _resources(bundle: dict, kind: str) -> list[dict]:
    """The resources of one type in a Bundle; anything that is not shaped like an entry is left out."""
    found = []
    for entry in bundle.get("entry") or []:
        res = entry.get("resource") if isinstance(entry, dict) else None
        if isinstance(res, dict) and res.get("resourceType") == kind:
            found.append(res)
    return found


def search_patients(name: str) -> list[dict]:
    bundle = _get("Patient", {"name": name, "_count": 10})
    people = []
    for res in _resources(bundle, "Patient"):
        if not isinstance(res.get("id"), str) or not FHIR_ID.match(res["id"]):
            continue
        names = [n for n in (res.get("name") or []) if isinstance(n, dict)] or [{}]
        official = next((n for n in names if n.get("use") == "official"), names[0])
        parts = [str(p) for p in (official.get("given") or [])] + [str(official.get("family") or "")]
        label = " ".join(parts).strip() or str(official.get("text") or "").strip() or "(no name)"
        people.append({"id": res["id"], "name": label[:80], "birth_date": res.get("birthDate"), "gender": res.get("gender")})
    return people


def _quantity(code: str, quantity: dict | None, when: str, label: str) -> dict | None:
    if not isinstance(quantity, dict) or isinstance(quantity.get("value"), bool) \
            or not isinstance(quantity.get("value"), (int, float)):
        return None
    printed = next((u for u in (quantity.get("unit"), quantity.get("code")) if isinstance(u, str) and u.strip()), None)
    unit = labs.normalise_unit(printed) or labs.TESTS[code]["unit"]
    try:
        value = labs.to_canonical(code, float(quantity["value"]), unit)
    except ValueError:
        return None
    if not labs.is_plausible(code, value):
        return None
    return {"test_code": code, "value": value, "unit": labs.TESTS[code]["unit"],
            "original_value": round(float(quantity["value"]), 2), "original_unit": unit,
            "measured_on": when, "note": None, "raw": str(label)[:160]}


def fetch_observations(patient_id: str, limit: int = 40) -> list[dict]:
    """Newest lab values DiaCare understands for one FHIR patient, at most one per test and day."""
    if not isinstance(patient_id, str) or not FHIR_ID.match(patient_id):
        raise FhirError("That is not a valid FHIR patient id.")
    bundle = _get("Observation", {"patient": patient_id, "code": ",".join(list(LOINC) + list(BP_PANELS)),
                                  "_count": 200, "_sort": "-date"})
    seen, values = set(), []
    for obs in _resources(bundle, "Observation"):
        period = obs.get("effectivePeriod")
        stamp = obs.get("effectiveDateTime") or (period.get("start") if isinstance(period, dict) else None) or obs.get("issued")
        when = stamp[:10] if isinstance(stamp, str) else ""
        if not re.match(r"\d{4}-\d{2}-\d{2}\Z", when):
            continue
        try:
            date.fromisoformat(when)                # 2026-13-45 has the right shape but is not a date
        except ValueError:
            continue
        parts = [(obs.get("code"), obs.get("valueQuantity"))]
        parts += [(c.get("code"), c.get("valueQuantity")) for c in (obs.get("component") or []) if isinstance(c, dict)]
        for concept, quantity in parts:
            codings = concept.get("coding") if isinstance(concept, dict) else None
            for coding in codings or []:
                if not isinstance(coding, dict) or not isinstance(coding.get("code"), str):
                    continue
                code = LOINC.get(coding["code"])
                if not code or (code, when) in seen:
                    continue
                item = _quantity(code, quantity, when, coding.get("display") or coding.get("code") or "")
                if item:
                    seen.add((code, when))
                    values.append(item)
                break
        if len(values) >= limit:
            break
    return values
