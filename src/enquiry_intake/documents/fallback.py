"""Fallback readers, used only when Docling fails or returns no text (so a file is not marked unreadable for a library problem).
Top 3 per kind, tried in order; a library that is not installed is skipped, never a crash.
  PDF with a text layer : PyMuPDF  ->  pdfplumber  ->  pypdf
  Image (photo / scan)  : RapidOCR (onnxruntime)  ->  EasyOCR  ->  Tesseract (pytesseract, needs the Tesseract program)
Each reader returns [(page, text, ocr_confidence)] like Docling does. Text PDFs have no OCR confidence (None)."""
from typing import Optional

Result = list[tuple[Optional[int], str, Optional[float]]]


# ---------- PDF (text layer) ----------
def _pymupdf(path: str) -> Result:
    import fitz
    with fitz.open(path) as doc:
        return [(i + 1, p.get_text(), None) for i, p in enumerate(doc)]


def _pdfplumber(path: str) -> Result:
    import pdfplumber
    with pdfplumber.open(path) as pdf:
        return [(i + 1, p.extract_text() or "", None) for i, p in enumerate(pdf.pages)]


def _pypdf(path: str) -> Result:
    from pypdf import PdfReader
    return [(i + 1, p.extract_text() or "", None) for i, p in enumerate(PdfReader(path).pages)]


# ---------- Images (OCR) ----------
def _rapidocr(path: str) -> Result:
    from rapidocr_onnxruntime import RapidOCR
    out, _ = RapidOCR()(path)
    if not out:
        return []
    text = "\n".join(line[1] for line in out)
    conf = sum(float(line[2]) for line in out) / len(out)
    return [(None, text, conf)]


def _easyocr(path: str) -> Result:
    import easyocr
    out = easyocr.Reader(["en"], gpu=False, verbose=False).readtext(path)
    if not out:
        return []
    return [(None, "\n".join(o[1] for o in out), sum(float(o[2]) for o in out) / len(out))]


def _tesseract(path: str) -> Result:
    import pytesseract
    from PIL import Image
    d = pytesseract.image_to_data(Image.open(path), output_type=pytesseract.Output.DICT)
    words = [(w, float(c)) for w, c in zip(d["text"], d["conf"]) if w.strip() and float(c) >= 0]
    if not words:
        return []
    return [(None, pytesseract.image_to_string(Image.open(path)), sum(c for _, c in words) / len(words) / 100)]


PDF_CHAIN = [("pymupdf", _pymupdf), ("pdfplumber", _pdfplumber), ("pypdf", _pypdf)]
IMAGE_CHAIN = [("rapidocr", _rapidocr), ("easyocr", _easyocr), ("tesseract", _tesseract)]


def _has_text(res: Result) -> bool:
    return any(t and t.strip() for _, t, _ in res)


def read_with_fallback(path: str, is_image: bool, primary, chain=None) -> tuple[str, Result, list[str]]:
    """Try Docling (primary) then the fallbacks. Returns (engine_used, result, notes). Raises only if every engine failed or found no text."""
    chain = chain if chain is not None else (IMAGE_CHAIN if is_image else PDF_CHAIN)
    notes: list[str] = []
    try:
        res = primary(path)
        if _has_text(res):
            return "docling", res, notes
        notes.append("docling: no text")
    except Exception as e:                                       # noqa: BLE001
        notes.append(f"docling: {type(e).__name__}: {str(e)[:100]}")
    for name, fn in chain:
        try:
            res = fn(path)
            if _has_text(res):
                return name, res, notes
            notes.append(f"{name}: no text")
        except ImportError:
            notes.append(f"{name}: not installed")
        except Exception as e:                                   # noqa: BLE001
            notes.append(f"{name}: {type(e).__name__}: {str(e)[:100]}")
    raise RuntimeError("; ".join(notes))
