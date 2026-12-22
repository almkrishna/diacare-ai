"""Text extraction from uploads: PDF text layer, OCR of pictures and of scanned PDFs, and bad files.

The OCR tests run the real engine when the machine has one and are skipped when it has none.
"""
import logging
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from diacare import config
from diacare.services import extraction
from diacare.services.labs import find_report_date, parse_lab_text

SAMPLES = config.BASE_DIR / "samples"
SAMPLE_PDF = SAMPLES / "sample_lab_report_synthetic.pdf"
SAMPLE_PNG = SAMPLES / "sample_lab_report_synthetic.png"
EXPECTED = {"hba1c": 6.1, "fpg": 112.0, "ppg": 168.0, "chol": 214.0, "ldl": 138.0, "hdl": 42.0, "tg": 171.0,
            "creat": 0.9, "sbp": 132.0, "dbp": 84.0}


def setUpModule():
    logging.getLogger("pypdf").setLevel(logging.ERROR)      # damaged test files make pypdf print warnings


def tearDownModule():
    logging.getLogger("pypdf").setLevel(logging.NOTSET)


def values_in(text):
    return {c["test_code"]: c["value"] for c in parse_lab_text(text)}


def ocr_engine():
    status = extraction.ocr_status()
    return status["windows"] or status["tesseract"]


class TempDirCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="diacare_extract_test_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def file(self, name, data: bytes) -> Path:
        path = self.tmp / name
        path.write_bytes(data)
        return path

    def assert_nothing_read(self, result):
        self.assertEqual(set(result), {"text", "method", "note"})
        self.assertEqual(result["text"], "")
        self.assertEqual(result["method"], "none")
        self.assertTrue(result["note"])
        self.assertIn("by hand", result["note"])


class SamplePdf(unittest.TestCase):
    def test_sample_files_exist(self):
        self.assertTrue(SAMPLE_PDF.is_file())
        self.assertTrue(SAMPLE_PNG.is_file())

    def test_text_layer_is_read_and_all_values_are_found(self):
        result = extraction.extract_text(SAMPLE_PDF, "application/pdf")
        self.assertEqual(set(result), {"text", "method", "note"})
        self.assertEqual(result["method"], "PDF text")
        self.assertIsNone(result["note"])
        self.assertEqual(values_in(result["text"]), EXPECTED)
        self.assertTrue(all(c["plausible"] and c["note"] is None for c in parse_lab_text(result["text"])))
        self.assertEqual(find_report_date(result["text"]), "2026-12-14")

    def test_accepts_a_string_path(self):
        self.assertEqual(extraction.extract_text(str(SAMPLE_PDF), "application/pdf")["method"], "PDF text")


class LiveOcr(TempDirCase):
    """Runs the OCR engine installed on this machine (Windows built-in OCR, or Tesseract)."""

    def setUp(self):
        super().setUp()
        if not ocr_engine():
            self.skipTest("no OCR engine on this machine (Windows OCR language pack or Tesseract)")

    def test_sample_picture(self):
        result = extraction.extract_text(SAMPLE_PNG, "image/png")
        self.assertIn(result["method"], ("Windows OCR", "Tesseract"))
        self.assertIn("OCR", result["note"])
        self.assertEqual(values_in(result["text"]), EXPECTED, result["text"])
        self.assertEqual(find_report_date(result["text"]), "2026-12-14")

    def test_scanned_pdf_falls_back_to_ocr(self):
        try:
            from fpdf import FPDF
        except ImportError:
            self.skipTest("fpdf2 is not installed")
        pdf = FPDF(unit="mm", format="A4")
        pdf.add_page()
        pdf.image(str(SAMPLE_PNG), x=10, y=10, w=190)
        scanned = self.tmp / "scanned.pdf"
        pdf.output(str(scanned))
        result = extraction.extract_text(scanned, "application/pdf")
        self.assertTrue(result["method"].startswith("OCR of scanned PDF"), result)
        self.assertIn("OCR", result["note"])
        self.assertEqual(values_in(result["text"]), EXPECTED, result["text"])

    def test_picture_without_text(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow is not installed")
        blank = self.tmp / "blank.png"
        Image.new("RGB", (1200, 800), "white").save(blank)
        result = extraction.extract_text(blank, "image/png")
        self.assert_nothing_read(result)
        self.assertNotIn("not available", result["note"])       # OCR is available; the picture just has no text

    def test_probe_reports_a_language(self):
        status = extraction.ocr_status()
        self.assertEqual(set(status), {"windows", "tesseract"})
        if status["windows"]:
            self.assertRegex(status["windows"], r"^[A-Za-z]{2,3}(-[A-Za-z0-9]+)*$|^default$")


class BadFiles(TempDirCase):
    def test_corrupt_pdf(self):
        result = extraction.extract_text(self.file("corrupt.pdf", b"%PDF-1.4\nnot really a pdf \x00\x01\x02" * 30), "application/pdf")
        self.assert_nothing_read(result)

    def test_truncated_pdf(self):
        result = extraction.extract_text(self.file("cut.pdf", SAMPLE_PDF.read_bytes()[:300]), "application/pdf")
        self.assert_nothing_read(result)

    def test_empty_pdf(self):
        self.assert_nothing_read(extraction.extract_text(self.file("empty.pdf", b""), "application/pdf"))

    def test_picture_sent_as_pdf(self):
        self.assert_nothing_read(extraction.extract_text(self.file("fake.pdf", SAMPLE_PNG.read_bytes()), "application/pdf"))

    def test_zero_byte_image(self):
        self.assert_nothing_read(extraction.extract_text(self.file("empty.png", b""), "image/png"))

    def test_garbage_image(self):
        self.assert_nothing_read(extraction.extract_text(self.file("garbage.jpg", b"\xff\xd8\xff\xe0 garbage " * 80), "image/jpeg"))
        self.assert_nothing_read(extraction.extract_text(self.file("garbage.png", bytes(range(256)) * 20), "image/png"))

    def test_pdf_sent_as_image(self):
        self.assert_nothing_read(extraction.extract_text(self.file("fake.png", SAMPLE_PDF.read_bytes()), "image/png"))

    def test_missing_files(self):
        self.assert_nothing_read(extraction.extract_text(self.tmp / "missing.pdf", "application/pdf"))
        self.assert_nothing_read(extraction.extract_text(self.tmp / "missing.png", "image/png"))

    def test_no_ocr_engine_is_started_for_a_file_that_is_not_a_picture(self):
        try:
            import PIL  # noqa: F401
        except ImportError:
            self.skipTest("Pillow is not installed")
        with mock.patch.object(extraction, "_ocr_windows") as windows, mock.patch.object(extraction, "_ocr_tesseract") as tesseract:
            for name, data in (("empty.png", b""), ("garbage.png", bytes(range(256)) * 20), ("fake.png", SAMPLE_PDF.read_bytes())):
                self.assertEqual(extraction.ocr_image(self.file(name, data)), (None, None), name)
            self.assertEqual(extraction.ocr_image(self.tmp / "missing.png"), (None, None))
        windows.assert_not_called()
        tesseract.assert_not_called()

    def test_password_protected_pdf(self):
        from pypdf import PdfReader, PdfWriter
        writer = PdfWriter()
        for page in PdfReader(str(SAMPLE_PDF)).pages:
            writer.add_page(page)
        try:
            writer.encrypt("secret")
            locked = self.tmp / "locked.pdf"
            with open(locked, "wb") as fh:
                writer.write(fh)
        except Exception as exc:            # encryption support depends on the pypdf build
            self.skipTest(f"cannot build an encrypted PDF here: {exc}")
        result = extraction.extract_text(locked, "application/pdf")
        self.assert_nothing_read(result)
        self.assertIn("password", result["note"])

    def test_pdf_without_text_or_pictures(self):
        from pypdf import PdfWriter
        writer = PdfWriter()
        writer.add_blank_page(width=595, height=842)
        blank = self.tmp / "blank.pdf"
        with open(blank, "wb") as fh:
            writer.write(fh)
        result = extraction.extract_text(blank, "application/pdf")
        self.assert_nothing_read(result)
        self.assertIn("scan", result["note"])


class WithoutOcr(TempDirCase):
    """What a machine with no OCR engine sees."""

    def setUp(self):
        super().setUp()
        for name in ("windows_ocr_language", "tesseract_path"):
            patcher = mock.patch.object(extraction, name, return_value=None)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_picture_upload_still_succeeds(self):
        result = extraction.extract_text(SAMPLE_PNG, "image/png")
        self.assert_nothing_read(result)
        self.assertIn("not available", result["note"])

    def test_text_pdf_needs_no_ocr(self):
        self.assertEqual(values_in(extraction.extract_text(SAMPLE_PDF, "application/pdf")["text"]), EXPECTED)

    def test_status(self):
        self.assertEqual(extraction.ocr_status(), {"windows": None, "tesseract": None})


class WindowsOcrPlumbing(TempDirCase):
    """The parsing of winocr.ps1 output, with the PowerShell call replaced by canned output."""

    def fake_run(self, stdout: bytes, returncode: int = 0):
        return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=b"")

    def test_words_are_rebuilt_into_rows(self):
        output = ("300.0\t101.0\t30.0\t12.0\t6.1\r\n50.0\t100.0\t60.0\t12.0\tHbA1c\r\n340.0\t102.0\t10.0\t12.0\t%\r\n"
                  "this line is not a word record\r\nx\ty\tw\th\tbad numbers\r\n"
                  "50.0\t130.0\t60.0\t12.0\tFBS\r\n300.0\t131.0\t30.0\t12.0\t112\r\n340.0\t129.0\t40.0\t12.0\tmg/dL\r\n").encode("utf-8")
        with mock.patch.object(extraction, "windows_ocr_language", return_value="en-US"), \
                mock.patch.object(extraction, "_run_winocr", return_value=self.fake_run(output)) as run:
            text = extraction._ocr_windows(SAMPLE_PNG)
        self.assertEqual(text, "HbA1c 6.1 %\nFBS 112 mg/dL")
        self.assertEqual(run.call_args.args, ("-Path", str(SAMPLE_PNG)))
        self.assertEqual(values_in(text), {"hba1c": 6.1, "fpg": 112.0})

    def test_engine_failure_gives_none(self):
        with mock.patch.object(extraction, "windows_ocr_language", return_value="en-US"):
            with mock.patch.object(extraction, "_run_winocr", return_value=self.fake_run(b"", returncode=2)):
                self.assertIsNone(extraction._ocr_windows(SAMPLE_PNG))
            with mock.patch.object(extraction, "_run_winocr", return_value=None):
                self.assertIsNone(extraction._ocr_windows(SAMPLE_PNG))

    def test_falls_back_to_the_second_engine(self):
        with mock.patch.object(extraction, "_ocr_windows", return_value=None), \
                mock.patch.object(extraction, "_ocr_tesseract", return_value="HbA1c 6.1 %"):
            self.assertEqual(extraction.ocr_image(SAMPLE_PNG), ("HbA1c 6.1 %", "Tesseract"))
        with mock.patch.object(extraction, "_ocr_windows", return_value="   "), \
                mock.patch.object(extraction, "_ocr_tesseract", return_value=None):
            self.assertEqual(extraction.ocr_image(SAMPLE_PNG), (None, None))

    def test_probe_parsing(self):
        cases = [(self.fake_run(b"OK en-GB\r\n"), "en-GB"), (self.fake_run(b"OK\r\n"), "default"),
                 (self.fake_run(b"", returncode=3), None), (self.fake_run(b"something else"), None), (None, None)]
        for completed, expected in cases:
            extraction.windows_ocr_language.cache_clear()
            self.addCleanup(extraction.windows_ocr_language.cache_clear)
            with mock.patch.object(extraction, "_run_winocr", return_value=completed):
                self.assertEqual(extraction.windows_ocr_language(), expected)
        extraction.windows_ocr_language.cache_clear()

    def test_failed_probe_is_retried_but_success_is_remembered(self):
        extraction.windows_ocr_language.cache_clear()
        self.addCleanup(extraction.windows_ocr_language.cache_clear)
        with mock.patch.object(extraction, "_run_winocr", return_value=None) as run:
            self.assertIsNone(extraction.windows_ocr_language())
            self.assertIsNone(extraction.windows_ocr_language())
            self.assertEqual(run.call_count, 1, "a failure is not probed again straight away")
        # Once the waiting time is over, a slow first probe no longer keeps OCR switched off.
        extraction._ocr_probe["checked"] -= extraction._OCR_RETRY_SECONDS + 1
        with mock.patch.object(extraction, "_run_winocr", return_value=self.fake_run(b"OK en-GB\r\n")) as run:
            self.assertEqual(extraction.windows_ocr_language(), "en-GB")
            self.assertEqual(extraction.windows_ocr_language(), "en-GB")
            self.assertEqual(run.call_count, 1, "a success is remembered")

    def test_script_is_shipped(self):
        self.assertTrue(extraction.WINOCR_SCRIPT.is_file())

    def test_scanned_pdf_uses_whatever_engine_answers(self):
        try:
            from fpdf import FPDF
        except ImportError:
            self.skipTest("fpdf2 is not installed")
        pdf = FPDF(unit="mm", format="A4")
        pdf.add_page()
        pdf.image(str(SAMPLE_PNG), x=10, y=10, w=190)
        scanned = self.tmp / "scanned.pdf"
        pdf.output(str(scanned))
        seen = []

        def fake_ocr(path):
            seen.append((Path(path).suffix, Path(path).stat().st_size))
            return "HbA1c 6.1 %\nFBS 112 mg/dL", "Fake OCR"

        with mock.patch.object(extraction, "ocr_image", side_effect=fake_ocr):
            result = extraction.extract_text(scanned, "application/pdf")
        self.assertEqual(result["method"], "OCR of scanned PDF (Fake OCR)")
        self.assertEqual(values_in(result["text"]), {"hba1c": 6.1, "fpg": 112.0})
        self.assertEqual(len(seen), 1)
        self.assertIn(seen[0][0], (".png", ".jpg", ".jpeg"))
        self.assertGreater(seen[0][1], 15_000)

        with mock.patch.object(extraction, "ocr_image", return_value=(None, None)):
            result = extraction.extract_text(scanned, "application/pdf")
        self.assert_nothing_read(result)


if __name__ == "__main__":
    unittest.main()
