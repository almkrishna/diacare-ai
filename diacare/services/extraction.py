"""Get text out of an uploaded report.

* PDF with a text layer  -> pypdf (pure Python).
* Photo or scan (PNG/JPG, or a scanned PDF) -> OCR. Two engines are tried, neither needs a pip package:
    1. the OCR engine built into Windows 10/11, driven through winocr.ps1 (nothing to install);
    2. Tesseract, if the user happens to have it installed.
  If neither is available the upload still succeeds and the patient types the values in.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import threading
import time
from functools import lru_cache
from pathlib import Path

from .labs import words_to_lines

WINOCR_SCRIPT = Path(__file__).resolve().parent / "winocr.ps1"
MAX_PDF_PAGES = 15
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _powershell() -> str | None:
    if os.name != "nt":
        return None
    found = shutil.which("powershell.exe")
    if found:
        return found
    candidate = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    return str(candidate) if candidate.exists() else None


def _run_winocr(*args: str, timeout: int = 90):
    ps = _powershell()
    if not ps or not WINOCR_SCRIPT.exists():
        return None
    try:
        return subprocess.run(
            [ps, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(WINOCR_SCRIPT), *args],
            capture_output=True, timeout=timeout, creationflags=_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return None


_OCR_RETRY_SECONDS = 180
_ocr_probe = {"value": None, "checked": None}      # checked: time.monotonic() of the last probe
_ocr_lock = threading.Lock()


def windows_ocr_language() -> str | None:
    """Language tag of the Windows OCR engine, or None if it cannot be used on this machine.

    A positive answer is remembered for as long as the app runs. A negative one is tried again
    after a few minutes: the first probe can time out on a busy computer, and that must not
    switch photo reading off until the next restart.
    """
    with _ocr_lock:
        checked = _ocr_probe["checked"]
        if _ocr_probe["value"] or (checked is not None and time.monotonic() - checked < _OCR_RETRY_SECONDS):
            return _ocr_probe["value"]
        value = None
        result = _run_winocr("-Probe", timeout=40)
        if result is not None and result.returncode == 0:
            out = result.stdout.decode("utf-8", "replace").strip()
            if out.startswith("OK"):
                value = out[3:].strip() or "default"
        _ocr_probe.update(value=value, checked=time.monotonic())
        return value


def _forget_ocr_probe() -> None:
    with _ocr_lock:
        _ocr_probe.update(value=None, checked=None)


windows_ocr_language.cache_clear = _forget_ocr_probe      # same name as functools.lru_cache offers


@lru_cache(maxsize=1)
def tesseract_path() -> str | None:
    found = shutil.which("tesseract")
    if found:
        return found
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), os.environ.get("LOCALAPPDATA")):
        if base:
            for sub in ("Tesseract-OCR", os.path.join("Programs", "Tesseract-OCR")):
                candidate = Path(base) / sub / "tesseract.exe"
                if candidate.exists():
                    return str(candidate)
    return None


def ocr_status() -> dict:
    return {"windows": windows_ocr_language(), "tesseract": tesseract_path()}


def _prepare_image(path: Path, workdir: Path) -> Path | None:
    """Turn the photo upright, cap its size and enlarge small scans. Skipped if Pillow is unavailable.

    Returns None when Pillow can tell that the file is not a picture at all (empty, missing or
    damaged), so that no OCR engine is started for it: that would only cost the user a long wait.
    """
    try:
        from PIL import Image, ImageOps
    except ImportError:
        return path
    try:
        opened = Image.open(path)
    except Exception:
        return None
    try:
        with opened as img:
            img = ImageOps.exif_transpose(img).convert("RGB")
            longest = max(img.size)
            if longest > 3600:
                scale = 3600 / longest
                img = img.resize((int(img.width * scale), int(img.height * scale)))
            elif img.width < 1000:
                img = img.resize((img.width * 2, img.height * 2))
            out = workdir / "prepared.png"
            img.save(out, "PNG")
            return out
    except Exception:
        return path


def _ocr_windows(image: Path) -> str | None:
    if not windows_ocr_language():
        return None
    result = _run_winocr("-Path", str(image))
    if result is None or result.returncode != 0:
        return None
    words = []
    for line in result.stdout.decode("utf-8", "replace").splitlines():
        parts = line.rstrip("\r").split("\t", 4)
        if len(parts) == 5:
            try:
                words.append((float(parts[0]), float(parts[1]), float(parts[2]), float(parts[3]), parts[4]))
            except ValueError:
                continue
    return "\n".join(words_to_lines(words))


def _ocr_tesseract(image: Path) -> str | None:
    exe = tesseract_path()
    if not exe:
        return None
    try:
        result = subprocess.run([exe, str(image), "stdout", "--psm", "6"], capture_output=True, timeout=90,
                                creationflags=_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.decode("utf-8", "replace") if result.returncode == 0 else None


def ocr_image(path: Path) -> tuple[str | None, str | None]:
    """Return (text, engine name). (None, None) when no OCR engine is available or it failed."""
    with tempfile.TemporaryDirectory(prefix="diacare_ocr_") as tmp:
        prepared = _prepare_image(Path(path), Path(tmp))
        if prepared is None:
            return None, None
        for name, engine in (("Windows OCR", _ocr_windows), ("Tesseract", _ocr_tesseract)):
            text = engine(prepared)
            if text and text.strip():
                return text, name
    return None, None


def _extract_pdf(path: Path) -> dict:
    try:
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        if reader.is_encrypted:
            try:
                unlocked = reader.decrypt("")       # 0 when the empty password does not open it
            except Exception:
                unlocked = 0
            if not unlocked:
                return {"text": "", "method": "none", "note": "The PDF is password-protected. Enter the values by hand."}
        pages = list(reader.pages)[:MAX_PDF_PAGES]
        text = "\n".join((page.extract_text() or "") for page in pages).strip()
    except Exception as exc:
        return {"text": "", "method": "none", "note": f"The PDF could not be read ({type(exc).__name__}). Enter the values by hand."}
    if len(text) >= 40:
        return {"text": text, "method": "PDF text", "note": None}

    # A scanned PDF: its pages are pictures. Pull them out and run OCR on them.
    chunks, engine_used = [], None
    with tempfile.TemporaryDirectory(prefix="diacare_pdf_") as tmp:
        for number, page in enumerate(pages[:5]):
            try:
                images = sorted(page.images, key=lambda im: len(im.data), reverse=True)[:1]
            except Exception:
                images = []
            for image in images:
                if len(image.data) < 15_000:
                    continue
                suffix = Path(image.name).suffix.lower() or ".png"
                target = Path(tmp) / f"page{number}{suffix if suffix in ('.png', '.jpg', '.jpeg') else '.png'}"
                target.write_bytes(image.data)
                page_text, engine = ocr_image(target)
                if page_text:
                    chunks.append(page_text)
                    engine_used = engine
    if chunks:
        return {"text": "\n".join(chunks), "method": f"OCR of scanned PDF ({engine_used})",
                "note": "Read by OCR: check every value against the report."}
    return {"text": text, "method": "none",
            "note": "No text could be read from this PDF (it may be a scan). Enter the values by hand."}


def extract_text(path: Path, mime: str) -> dict:
    """Return {'text', 'method', 'note'} for a stored upload. Never raises."""
    path = Path(path)
    if mime == "application/pdf":
        return _extract_pdf(path)
    text, engine = ocr_image(path)
    if text:
        return {"text": text, "method": engine, "note": "Read by OCR: check every value against the picture."}
    if windows_ocr_language() or tesseract_path():
        return {"text": "", "method": "none",
                "note": "No text could be read from this picture. Enter the values by hand."}
    return {"text": "", "method": "none",
            "note": "Text recognition is not available on this computer. Enter the values by hand."}
