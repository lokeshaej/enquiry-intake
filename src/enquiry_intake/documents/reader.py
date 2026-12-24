"""Stage 3: turn every attachment into text blocks. Document reading goes through Docling first (PDF, Word, Excel, PowerPoint, HTML, images with OCR); PDFs and images fall back to 3 other readers if Docling fails.
No language model is used here. Docling runs in a separate worker process (crash and hang protection, macros never run).
Anything unreadable (password-protected, corrupt, too large) is returned with status 'unreadable' and a reason: never silently skipped.
A block is {"file", "page", "kind", "text", "ocr_conf"}."""
import io
import re
import tempfile
import zipfile
from concurrent.futures import ProcessPoolExecutor, TimeoutError as FutTimeout
from pathlib import Path
from typing import Callable, Optional

from ..config import AppConfig
from ..mail.parser import parse_eml
from .fallback import read_with_fallback

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp"}
DOCLING_EXT = {".pdf", ".docx", ".xlsx", ".pptx", ".html", ".htm", ".md"} | IMAGE_EXT
SPEC_WORDS = re.compile(r"(?i)\b(gsm|mm|cm|qty|quantity|pcs|size|width|length|gusset|flap|colour|color|pantone|handle|carton)\b")

_worker_converter = None


def _docling_convert(path: str) -> list[tuple[Optional[int], str, Optional[float]]]:
    """Runs inside the worker process (or in-process if isolate is off). Returns [(page, markdown, ocr_confidence)]."""
    global _worker_converter
    if _worker_converter is None:
        from docling.document_converter import DocumentConverter
        _worker_converter = DocumentConverter()          # loads layout + table + OCR models once per worker
    res = _worker_converter.convert(path)
    doc = res.document
    ocr = None
    try:
        ocr = float(getattr(res.confidence, "ocr_score", None))
    except Exception:
        pass
    try:
        pages = sorted(doc.pages.keys())
        if len(pages) > 1:
            return [(p, doc.export_to_markdown(page_no=p), ocr) for p in pages]
    except Exception:
        pass
    return [(None, doc.export_to_markdown(), ocr)]


class DocumentReader:
    def __init__(self, cfg: AppConfig, convert: Optional[Callable[[str], list]] = None):
        self.cfg = cfg
        self._convert = convert                          # tests inject a stub here
        self._pool: Optional[ProcessPoolExecutor] = None

    def _docling(self, path: str):
        if self._convert:
            return self._convert(path)
        if not self.cfg.docling.isolate:
            return _docling_convert(path)
        if self._pool is None:
            self._pool = ProcessPoolExecutor(max_workers=1)
        try:
            return self._pool.submit(_docling_convert, path).result(timeout=self.cfg.docling.timeout_s)
        except FutTimeout:
            self._pool.shutdown(wait=False, cancel_futures=True); self._pool = None
            raise TimeoutError(f"Docling took longer than {self.cfg.docling.timeout_s}s")

    def read(self, name: str, ctype: str, data: bytes, depth: int = 0) -> dict:
        res = {"name": name, "status": "read", "reason": "", "blocks": [], "children": []}
        ext = Path(name).suffix.lower()
        if len(data) > self.cfg.security.max_attachment_mb * 1024 * 1024:
            return {**res, "status": "unreadable", "reason": "file too large"}
        try:
            if ext == ".pdf":
                from pypdf import PdfReader
                try:
                    encrypted = PdfReader(io.BytesIO(data)).is_encrypted
                except Exception:                      # pypdf cannot parse it: let Docling decide (it reports corrupt files itself)
                    encrypted = False
                if encrypted:
                    return {**res, "status": "unreadable", "reason": "password protected"}
            if ext == ".zip":
                if depth >= self.cfg.security.zip_depth:
                    return {**res, "status": "unreadable", "reason": "zip nested too deep"}
                with zipfile.ZipFile(io.BytesIO(data)) as z:
                    for n in z.namelist():
                        if not n.endswith("/"):
                            child = self.read(n, "", z.read(n), depth + 1)
                            res["blocks"] += child["blocks"]; res["children"].append(child)
                return res
            if ext == ".eml":
                pm = parse_eml(data)
                res["blocks"].append({"file": name, "page": None, "kind": "forwarded mail", "text": pm["body"], "ocr_conf": None})
                for n, c, d in pm["attachments"]:
                    child = self.read(n, c, d, depth + 1)
                    res["blocks"] += child["blocks"]; res["children"].append(child)
                return res
            if ext in (".txt", ".csv"):
                res["blocks"].append({"file": name, "page": None, "kind": "text", "text": data.decode("utf-8", "replace"), "ocr_conf": None})
                return res
            if ext not in DOCLING_EXT:
                return {**res, "status": "unreadable", "reason": f"unsupported type {ext or 'unknown'}"}
            with tempfile.TemporaryDirectory() as d:
                p = Path(d) / re.sub(r"[^\w.\- ]", "_", name)
                p.write_bytes(data)
                is_img = ext in IMAGE_EXT
                # Docling first; if it fails or finds no text, the top-3 fallback readers for this kind of file (PDF or image)
                engine, pages, notes = read_with_fallback(str(p), is_img, self._docling) if ext == ".pdf" or is_img else ("docling", self._docling(str(p)), [])
                res["engine"] = engine
                if notes:
                    res["reason"] = "; ".join(notes)           # why the earlier engines were skipped (shown in the audit log)
                for page, text, ocr in pages:
                    if text and text.strip():
                        res["blocks"].append({"file": name, "page": page, "kind": "image" if is_img else "document", "text": text, "ocr_conf": ocr, "engine": engine})
            if not res["blocks"]:
                return {**res, "status": "unreadable", "reason": "no text found"}
            return res
        except Exception as e:                           # noqa: BLE001  corrupt file, missing Docling, worker crash
            return {**res, "status": "unreadable", "reason": f"{type(e).__name__}: {str(e)[:120]}"}


def blocks_to_text(blocks: list[dict], max_chars: int, max_pages: int) -> str:
    """Join blocks for the model. Long documents are triaged: keep the first block and the blocks with most spec words."""
    if len(blocks) > max_pages:
        ranked = sorted(range(len(blocks)), key=lambda i: -len(SPEC_WORDS.findall(blocks[i]["text"])))
        keep = sorted({0} | set(ranked[:max_pages - 1]))
        blocks = [blocks[i] for i in keep]
    out = []
    for b in blocks:
        head = f"=== FILE: {b['file']}" + (f" (page {b['page']})" if b.get("page") else "") + " ==="
        out.append(head + "\n" + b["text"].strip())
    return "\n\n".join(out)[:max_chars]
