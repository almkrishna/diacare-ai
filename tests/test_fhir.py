"""FHIR import: Bundle parsing with the network call replaced. Nothing here touches the internet."""
import io
import json
import unittest
import urllib.error
from unittest import mock

from diacare import config
from diacare.services import fhir
from diacare.services.fhir import FhirError, fetch_observations, search_patients

PID = "87a339d0-8cae-418e-89c7-8651e6aab3c6"


def obs(loinc, value, unit, when="2026-11-03T08:15:00+00:00", display=None, system_code=None):
    quantity = {"value": value, "unit": unit, "system": "http://unitsofmeasure.org"}
    if system_code:
        quantity["code"] = system_code
    return {"resource": {
        "resourceType": "Observation", "status": "final",
        "code": {"coding": [{"system": "http://loinc.org", "code": loinc, "display": display or f"LOINC {loinc}"}]},
        "effectiveDateTime": when, "valueQuantity": quantity,
    }}


def bp_panel(systolic, diastolic, when="2026-11-03T08:15:00+00:00", panel="85354-9"):
    def part(code, name, value):
        return {"code": {"coding": [{"system": "http://loinc.org", "code": code, "display": name}]},
                "valueQuantity": {"value": value, "unit": "mm[Hg]", "code": "mm[Hg]"}}
    return {"resource": {
        "resourceType": "Observation", "status": "final",
        "code": {"coding": [{"system": "http://loinc.org", "code": panel, "display": "Blood pressure panel"}]},
        "effectiveDateTime": when,
        "component": [part("8480-6", "Systolic blood pressure", systolic), part("8462-4", "Diastolic blood pressure", diastolic)],
    }}


def bundle(*entries):
    return {"resourceType": "Bundle", "type": "searchset", "entry": list(entries)}


class FhirCase(unittest.TestCase):
    def serve(self, reply):
        """Replace the network call; returns the mock so the request can be inspected."""
        patcher = mock.patch.object(fhir, "_get", return_value=reply)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def fetch(self, *entries, **kwargs):
        self.serve(bundle(*entries))
        return fetch_observations(PID, **kwargs)


class Observations(FhirCase):
    def test_loinc_codes_map_to_tests(self):
        expected = {
            "4548-4": "hba1c", "17856-6": "hba1c", "1558-6": "fpg", "2339-0": "rbg", "2345-7": "rbg", "2093-3": "chol",
            "2085-9": "hdl", "18262-6": "ldl", "13457-7": "ldl", "2089-1": "ldl", "2571-8": "tg", "2160-0": "creat",
            "38483-4": "creat", "8480-6": "sbp", "8462-4": "dbp",
        }
        self.assertEqual(fhir.LOINC, expected)
        sample = {"hba1c": (6.1, "%"), "fpg": (112, "mg/dL"), "rbg": (140, "mg/dL"), "chol": (214, "mg/dL"), "hdl": (42, "mg/dL"),
                  "ldl": (138, "mg/dL"), "tg": (171, "mg/dL"), "creat": (0.9, "mg/dL"), "sbp": (132, "mm[Hg]"), "dbp": (84, "mm[Hg]")}
        for day, (loinc, code) in enumerate(expected.items(), start=1):
            value, unit = sample[code]
            found = self.fetch(obs(loinc, value, unit, when=f"2026-10-{day:02d}"))
            self.assertEqual([(v["test_code"], v["value"]) for v in found], [(code, float(value))], loinc)

    def test_value_fields(self):
        found = self.fetch(obs("4548-4", 6.13, "%", display="Hemoglobin A1c/Hemoglobin.total in Blood"))
        self.assertEqual(found, [{
            "test_code": "hba1c", "value": 6.1, "unit": "%", "original_value": 6.13, "original_unit": "%",
            "measured_on": "2026-11-03", "note": None, "raw": "Hemoglobin A1c/Hemoglobin.total in Blood",
        }])

    def test_request_asks_for_this_patient_and_known_codes_only(self):
        get = self.serve(bundle())
        self.assertEqual(fetch_observations(PID), [])
        path, params = get.call_args.args
        self.assertEqual(path, "Observation")
        self.assertEqual(params["patient"], PID)
        self.assertEqual(set(params["code"].split(",")), set(fhir.LOINC) | set(fhir.BP_PANELS))
        self.assertEqual(params["_sort"], "-date")

    def test_mmol_per_litre_is_converted(self):
        found = self.fetch(obs("1558-6", 7.2, "mmol/L"), obs("2093-3", 5.5, "mmol/L"), obs("2571-8", 1.9, "mmol/l"),
                           obs("2160-0", 80, "umol/L"), obs("4548-4", 48, "mmol/mol"))
        got = {v["test_code"]: (v["value"], v["unit"], v["original_value"], v["original_unit"]) for v in found}
        self.assertEqual(got, {
            "fpg": (129.7, "mg/dL", 7.2, "mmol/L"), "chol": (212.7, "mg/dL", 5.5, "mmol/L"),
            "tg": (168.3, "mg/dL", 1.9, "mmol/L"), "creat": (0.9, "mg/dL", 80.0, "µmol/L"),
            "hba1c": (6.5, "%", 48.0, "mmol/mol"),
        })

    def test_unit_can_come_from_the_ucum_code(self):
        entry = obs("2339-0", 6.0, None, system_code="mmol/L")
        del entry["resource"]["valueQuantity"]["unit"]
        self.assertEqual(self.fetch(entry)[0]["value"], 108.1)

    def test_missing_unit_means_the_canonical_unit(self):
        entry = obs("2339-0", 108, None)
        del entry["resource"]["valueQuantity"]["unit"]
        found = self.fetch(entry)
        self.assertEqual((found[0]["value"], found[0]["original_unit"]), (108.0, "mg/dL"))

    def test_unit_the_test_cannot_have_is_skipped(self):
        self.assertEqual(self.fetch(obs("2160-0", 0.08, "mmol/L"), obs("4548-4", 110, "mg/dL")), [])

    def test_blood_pressure_panel_components(self):
        for panel in fhir.BP_PANELS:
            found = self.fetch(bp_panel(132, 84, panel=panel))
            self.assertEqual([(v["test_code"], v["value"], v["unit"], v["measured_on"]) for v in found],
                             [("sbp", 132.0, "mmHg", "2026-11-03"), ("dbp", 84.0, "mmHg", "2026-11-03")], panel)
            self.assertEqual(found[0]["raw"], "Systolic blood pressure")

    def test_standalone_blood_pressure_observations(self):
        found = self.fetch(obs("8480-6", 128, "mmHg"), obs("8462-4", 79, "mmHg"))
        self.assertEqual({v["test_code"]: v["value"] for v in found}, {"sbp": 128.0, "dbp": 79.0})

    def test_one_value_per_test_and_day(self):
        found = self.fetch(
            obs("4548-4", 6.4, "%", when="2026-11-03T16:00:00Z"),      # newest first, as the server sorts
            obs("4548-4", 6.1, "%", when="2026-11-03T08:00:00Z"),
            obs("17856-6", 6.2, "%", when="2026-11-03T07:00:00Z"),     # another LOINC code for the same test
            obs("4548-4", 5.9, "%", when="2026-08-01T08:00:00Z"),
            bp_panel(132, 84, when="2026-11-03T09:00:00Z"), bp_panel(120, 80, when="2026-11-03T08:00:00Z"),
        )
        self.assertEqual([(v["test_code"], v["value"], v["measured_on"]) for v in found], [
            ("hba1c", 6.4, "2026-11-03"), ("hba1c", 5.9, "2026-08-01"), ("sbp", 132.0, "2026-11-03"), ("dbp", 84.0, "2026-11-03"),
        ])

    def test_implausible_values_are_skipped(self):
        found = self.fetch(obs("4548-4", 0.0, "%"), obs("1558-6", 5000, "mg/dL"), obs("2160-0", 950, "mg/dL"),
                           obs("2093-3", 214, "mg/dL"), bp_panel(900, 84))
        self.assertEqual([(v["test_code"], v["value"]) for v in found], [("chol", 214.0), ("dbp", 84.0)])

    def test_implausible_value_does_not_block_a_good_one_on_the_same_day(self):
        found = self.fetch(obs("4548-4", 99, "%"), obs("4548-4", 6.1, "%"))
        self.assertEqual([(v["test_code"], v["value"]) for v in found], [("hba1c", 6.1)])

    def test_unknown_codes_and_other_resources_are_ignored(self):
        other = {"resource": {"resourceType": "OperationOutcome", "issue": []}}
        weight = obs("29463-7", 80, "kg")
        self.assertEqual(self.fetch(other, weight, {"fullUrl": "x"}, obs("2093-3", 214, "mg/dL")),
                         self.fetch(obs("2093-3", 214, "mg/dL")))

    def test_observations_without_a_usable_value_or_date_are_ignored(self):
        no_value = obs("4548-4", 6.1, "%")
        del no_value["resource"]["valueQuantity"]
        text_value = obs("4548-4", "6.1", "%")
        no_date = obs("4548-4", 6.1, "%")
        del no_date["resource"]["effectiveDateTime"]
        year_only = obs("4548-4", 6.1, "%", when="2026")
        not_a_date = obs("4548-4", 6.1, "%", when="2026-13-45T00:00:00Z")
        true_value = obs("4548-4", True, "%")
        self.assertEqual(self.fetch(no_value, text_value, no_date, year_only, not_a_date, true_value), [])

    def test_malformed_bundles_do_not_crash(self):
        good = obs("2093-3", 214, "mg/dL")
        odd_unit = obs("2571-8", 171, 5)                       # unit is not text: the canonical unit is assumed
        odd_parts = obs("4548-4", 6.1, "%")
        odd_parts["resource"].update({"component": [None, "x", {"code": None}, {"code": {"coding": [None, {"code": 7}]}}],
                                      "effectivePeriod": "soon"})
        junk = ["text", None, 5, {"resource": None}, {"resource": "Observation"}, {"resource": {"resourceType": "Observation"}},
                {"resource": {"resourceType": "Observation", "effectiveDateTime": 20261103, "code": "x"}},
                {"resource": {"resourceType": "Observation", "effectiveDateTime": "2026-11-03", "code": {"coding": "4548-4"},
                              "valueQuantity": [6.1]}}]
        found = self.fetch(*junk, good, odd_unit, odd_parts)
        self.assertEqual([(v["test_code"], v["value"]) for v in found], [("chol", 214.0), ("tg", 171.0), ("hba1c", 6.1)])
        self.serve({"resourceType": "Bundle", "entry": None})
        self.assertEqual(fetch_observations(PID), [])
        self.serve({"resourceType": "Bundle", "entry": {"resource": "x"}})
        self.assertEqual(fetch_observations(PID), [])
        self.assertEqual(search_patients("x"), [])

    def test_date_falls_back_to_period_start_then_issued(self):
        period = obs("4548-4", 6.1, "%")
        del period["resource"]["effectiveDateTime"]
        period["resource"]["effectivePeriod"] = {"start": "2026-09-09T10:00:00Z"}
        issued = obs("2093-3", 214, "mg/dL")
        del issued["resource"]["effectiveDateTime"]
        issued["resource"]["issued"] = "2026-09-10T10:00:00.000Z"
        self.assertEqual([v["measured_on"] for v in self.fetch(period, issued)], ["2026-09-09", "2026-09-10"])

    def test_limit(self):
        entries = [obs("4548-4", 6.1, "%", when=f"2026-{month:02d}-{day:02d}") for month in (10, 9, 8) for day in range(28, 0, -1)]
        self.assertEqual(len(self.fetch(*entries)), 40)
        self.assertEqual(len(self.fetch(*entries, limit=5)), 5)
        self.assertEqual(len(self.fetch(*entries, limit=200)), 84)

    def test_empty_bundle(self):
        self.serve({"resourceType": "Bundle", "type": "searchset", "total": 0})
        self.assertEqual(fetch_observations(PID), [])

    def test_long_display_is_capped(self):
        self.assertEqual(len(self.fetch(obs("4548-4", 6.1, "%", display="x" * 500))[0]["raw"]), 160)


class PatientIds(FhirCase):
    def test_invalid_patient_id_raises_before_any_request(self):
        get = self.serve(bundle())
        for bad in ("", None, "abc/../Patient", "a b", "id?x=1", "id&_count=9", "x" * 65, "http://evil.example/Patient/1",
                    "1;drop", "é1", "id\n", "\nid", 12345, ["id"]):
            with self.assertRaises(FhirError, msg=repr(bad)):
                fetch_observations(bad)
        get.assert_not_called()

    def test_valid_patient_ids(self):
        self.serve(bundle())
        for good in ("1", PID, "smart-1288992", "eds-complex-care-patient", "A.b-9", "x" * 64):
            self.assertEqual(fetch_observations(good), [])


class PatientSearch(FhirCase):
    def test_patients_are_listed(self):
        get = self.serve(bundle(
            {"resource": {"resourceType": "Patient", "id": "p1", "birthDate": "1970-05-01", "gender": "female",
                          "name": [{"use": "maiden", "family": "Old", "given": ["Ann"]},
                                   {"use": "official", "family": "Smith", "given": ["Ann", "Marie"]}]}},
            {"resource": {"resourceType": "Patient", "id": "p2", "name": [{"family": "Smith"}]}},
            {"resource": {"resourceType": "Patient", "id": "p3"}},
            {"resource": {"resourceType": "Patient", "id": "bad id!", "name": [{"family": "Smith"}]}},
            {"resource": {"resourceType": "Practitioner", "id": "d1", "name": [{"family": "Smith"}]}},
        ))
        people = search_patients("smith")
        self.assertEqual(people, [
            {"id": "p1", "name": "Ann Marie Smith", "birth_date": "1970-05-01", "gender": "female"},
            {"id": "p2", "name": "Smith", "birth_date": None, "gender": None},
            {"id": "p3", "name": "(no name)", "birth_date": None, "gender": None},
        ])
        self.assertEqual(get.call_args.args, ("Patient", {"name": "smith", "_count": 10}))

    def test_no_matches(self):
        self.serve(bundle())
        self.assertEqual(search_patients("zzzz"), [])

    def test_odd_patient_records_do_not_crash(self):
        self.serve(bundle(
            None, "x", {"resource": None},
            {"resource": {"resourceType": "Patient", "id": 17, "name": [{"family": "Number"}]}},
            {"resource": {"resourceType": "Patient", "id": "p\n", "name": [{"family": "Newline"}]}},
            {"resource": {"resourceType": "Patient", "id": "p4", "name": ["x", None, {"text": "Dr Ann Smith"}]}},
            {"resource": {"resourceType": "Patient", "id": "p5", "name": [{"given": None, "family": None}]}},
            {"resource": {"resourceType": "Patient", "id": "p6", "name": "Smith"}},
        ))
        self.assertEqual([(p["id"], p["name"]) for p in search_patients("smith")],
                         [("p4", "Dr Ann Smith"), ("p5", "(no name)"), ("p6", "(no name)")])

    def test_long_names_are_capped(self):
        self.serve(bundle({"resource": {"resourceType": "Patient", "id": "p1", "name": [{"family": "S" * 300}]}}))
        self.assertEqual(len(search_patients("s")[0]["name"]), 80)


class Transport(unittest.TestCase):
    """fhir._get with urllib replaced: error handling and where requests are allowed to go."""

    def reply(self, body: bytes):
        response = mock.MagicMock()
        response.read.return_value = body
        response.__enter__.return_value = response
        return response

    def test_request_goes_to_the_configured_server_with_encoded_parameters(self):
        with mock.patch("urllib.request.urlopen", return_value=self.reply(json.dumps(bundle()).encode())) as urlopen:
            search_patients("smith&_count=5000 #x")
        request = urlopen.call_args.args[0]
        self.assertTrue(request.full_url.startswith(config.fhir_base_url() + "/Patient?"), request.full_url)
        self.assertIn("name=smith%26_count%3D5000+%23x", request.full_url)
        self.assertTrue(request.full_url.endswith("&_count=10"))
        self.assertEqual(request.get_header("Accept"), "application/fhir+json")
        self.assertEqual(urlopen.call_args.kwargs.get("timeout"), fhir.TIMEOUT)

    def test_base_url_comes_from_configuration(self):
        self.assertEqual(config.DEFAULT_FHIR_BASE_URL, "https://launch.smarthealthit.org/v/r4/fhir")
        with mock.patch.dict("os.environ", {"DIACARE_FHIR_BASE_URL": "https://fhir.example.org/r4/"}):
            with mock.patch("urllib.request.urlopen", return_value=self.reply(json.dumps(bundle()).encode())) as urlopen:
                fetch_observations(PID)
        self.assertTrue(urlopen.call_args.args[0].full_url.startswith("https://fhir.example.org/r4/Observation?patient="))

    def test_network_failures_become_fhir_errors(self):
        failures = [urllib.error.URLError("no route"), TimeoutError("timed out"), ConnectionResetError("reset"),
                    urllib.error.HTTPError("http://x", 503, "Service Unavailable", {}, io.BytesIO(b""))]
        for failure in failures:
            with mock.patch("urllib.request.urlopen", side_effect=failure):
                with self.assertRaises(FhirError, msg=repr(failure)) as caught:
                    search_patients("smith")
            self.assertTrue(str(caught.exception))
        self.assertIn("503", str(caught.exception))

    def test_unreadable_replies_become_fhir_errors(self):
        for body in (b"<html>gateway error</html>", b"", b'{"resourceType": "OperationOutcome"}', b"[1, 2]", b'"text"', b"null"):
            with mock.patch("urllib.request.urlopen", return_value=self.reply(body)):
                with self.assertRaises(FhirError, msg=body):
                    fetch_observations(PID)


if __name__ == "__main__":
    unittest.main()
