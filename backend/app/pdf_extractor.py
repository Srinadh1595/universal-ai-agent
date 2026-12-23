from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from app.pdf_schemas import (
    BoundingBox,
    DocumentExtraction,
    DocumentSummary,
    ExtractedEntry,
    ExtractedTable,
    PageExtraction,
    PageMethod,
    SourceEvidence,
)

logger = logging.getLogger("universal-ai-agent.pdf")

BASE_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BASE_DIR.parent

PDF_MAGIC_BYTES = b"%PDF-"
DOCUMENT_ID_PATTERN = re.compile(r"^[0-9a-f]{32}$")
KV_LINE_PATTERN = re.compile(r"^\s*([A-Za-z][A-Za-z0-9\s./#()&'\-]{1,59}?)\s*:\s+(.+?)\s*$")
TIME_ONLY_KEY_PATTERN = re.compile(r"^\d{1,2}$")
URL_SCHEME_PREFIX_PATTERN = re.compile(r"^(?:https?|ftp|mailto|file)$", re.IGNORECASE)
SAFE_FILENAME_PATTERN = re.compile(r"[^A-Za-z0-9._\- ]+")

_ocr_language: Optional[str] = None
_ocr_load_attempted = False
_ocr_load_error: Optional[str] = None


class PdfProcessingError(Exception):
    """Domain error with an associated HTTP status code."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def get_documents_dir() -> Path:
    configured = os.getenv("DOCUMENTS_DIR", "").strip()
    target = Path(configured) if configured else (PROJECT_ROOT / "documents")
    target.mkdir(parents=True, exist_ok=True)
    return target


def get_max_pdf_bytes() -> int:
    mb = float(os.getenv("MAX_PDF_SIZE_MB", "20"))
    return max(1, int(mb * 1024 * 1024))


def get_max_pdf_pages() -> int:
    return max(1, int(os.getenv("MAX_PDF_PAGES", "50")))


def get_ocr_min_chars() -> int:
    return max(0, int(os.getenv("OCR_MIN_CHARS_PER_PAGE", "25")))


def get_ocr_dpi() -> int:
    return min(300, max(72, int(os.getenv("OCR_DPI", "180"))))


def sanitize_filename(raw_name: Optional[str]) -> str:
    if not raw_name:
        return "document.pdf"
    base = Path(raw_name).name.strip()
    cleaned = SAFE_FILENAME_PATTERN.sub("_", base).strip(" ._")
    if not cleaned:
        return "document.pdf"
    if not cleaned.lower().endswith(".pdf"):
        cleaned = f"{cleaned}.pdf"
    return cleaned[:160]


def validate_document_id(document_id: str) -> str:
    if not DOCUMENT_ID_PATTERN.match(document_id):
        raise PdfProcessingError("Invalid document_id format.", status_code=400)
    return document_id


def get_ocr_status() -> dict[str, Any]:
    """Report built-in Windows OCR availability."""
    try:
        import importlib.util

        installed = importlib.util.find_spec("winocr") is not None
    except Exception:
        installed = False
    languages: list[str] = []
    if installed:
        try:
            import winocr

            languages = [
                lang.language_tag
                for lang in winocr.OcrEngine.available_recognizer_languages
            ]
        except Exception:
            languages = []
    return {
        "engine": "windows-media-ocr",
        "installed": installed,
        "initialized": _ocr_language is not None,
        "languages": languages,
        "error": _ocr_load_error,
    }


def _resolve_ocr_language() -> str:
    global _ocr_language, _ocr_load_attempted, _ocr_load_error
    if _ocr_language is not None:
        return _ocr_language
    if _ocr_load_attempted and _ocr_load_error:
        raise RuntimeError(_ocr_load_error)

    _ocr_load_attempted = True
    try:
        import winocr

        langs = [
            lang.language_tag for lang in winocr.OcrEngine.available_recognizer_languages
        ]
        if not langs:
            raise RuntimeError("No Windows OCR language packs are installed.")
        preferred = next((l for l in langs if l.lower().startswith("en")), langs[0])
        _ocr_language = preferred
        _ocr_load_error = None
        logger.info("Windows OCR initialized with language=%s.", _ocr_language)
        return _ocr_language
    except Exception as exc:
        _ocr_load_error = f"OCR engine unavailable: {exc}"
        logger.warning(_ocr_load_error)
        raise RuntimeError(_ocr_load_error) from exc


def _normalize_cell(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def _make_bbox(raw: Any) -> Optional[BoundingBox]:
    if not raw or len(raw) != 4:
        return None
    try:
        x0, y0, x1, y1 = (round(float(v), 2) for v in raw)
        return BoundingBox(x0=x0, y0=y0, x1=x1, y1=y1)
    except (TypeError, ValueError):
        return None


def _extract_kv_from_line(
    line_text: str,
    page_number: int,
    method: str,
    bbox: Optional[BoundingBox],
    confidence: Optional[float],
) -> Optional[ExtractedEntry]:
    match = KV_LINE_PATTERN.match(line_text)
    if not match:
        return None

    key = match.group(1).strip()
    value = match.group(2).strip()
    if not key or not value:
        return None
    if URL_SCHEME_PREFIX_PATTERN.match(key) or TIME_ONLY_KEY_PATTERN.match(key):
        return None

    return ExtractedEntry(
        key=key,
        value=value,
        source=SourceEvidence(
            page_number=page_number,
            method=method,  # type: ignore[arg-type]
            snippet=line_text.strip(),
            bbox=bbox,
            confidence=confidence,
        ),
    )


def _extract_digital_lines(page: Any) -> list[tuple[str, Optional[BoundingBox]]]:
    """Extract ordered text lines with bounding boxes from a PyMuPDF page."""
    lines_out: list[tuple[str, Optional[BoundingBox]]] = []
    page_dict = page.get_text("dict")
    for block in page_dict.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            spans = line.get("spans", [])
            text = "".join(span.get("text", "") for span in spans).strip()
            if not text:
                continue
            lines_out.append((text, _make_bbox(line.get("bbox"))))
    return lines_out


def _extract_tables(page: Any, page_number: int) -> tuple[list[ExtractedTable], list[ExtractedEntry]]:
    tables_out: list[ExtractedTable] = []
    entries_out: list[ExtractedEntry] = []

    try:
        finder = page.find_tables()
    except Exception as exc:
        logger.debug("Table extraction skipped on page %d: %s", page_number, exc)
        return tables_out, entries_out

    if not finder or not getattr(finder, "tables", None):
        return tables_out, entries_out

    for idx, table in enumerate(finder.tables):
        raw_rows = table.extract() or []
        cleaned_rows = [
            [_normalize_cell(cell) for cell in row]
            for row in raw_rows
            if row and any(_normalize_cell(cell) for cell in row)
        ]
        if not cleaned_rows:
            continue

        bbox = _make_bbox(getattr(table, "bbox", None))
        if len(cleaned_rows) >= 2:
            headers = cleaned_rows[0]
            data_rows = cleaned_rows[1:]
        else:
            headers = []
            data_rows = cleaned_rows

        tables_out.append(
            ExtractedTable(
                table_index=idx,
                page_number=page_number,
                headers=headers,
                rows=data_rows,
                bbox=bbox,
            )
        )

        # Treat 2-column tables as exact key-value entries with source evidence.
        if all(len(r) == 2 for r in cleaned_rows):
            for row in cleaned_rows:
                k, v = row[0], row[1]
                if not k or not v:
                    continue
                if k.lower() in {"field", "key", "attribute", "label"} and v.lower() == "value":
                    continue
                if not re.search(r"[A-Za-z]", k):
                    continue
                entries_out.append(
                    ExtractedEntry(
                        key=k,
                        value=v,
                        source=SourceEvidence(
                            page_number=page_number,
                            method="table",
                            snippet=f"{k} | {v}",
                            bbox=bbox,
                            confidence=1.0,
                        ),
                    )
                )

    return tables_out, entries_out


def _run_ocr_on_page(
    page: Any, page_number: int, dpi: int
) -> tuple[list[tuple[str, Optional[BoundingBox], Optional[float]]], Optional[str]]:
    """Render page to image and extract lines + bounding boxes via Windows OCR (winocr)."""
    try:
        import winocr
        from PIL import Image
    except ImportError as exc:
        return [], f"OCR dependencies missing: {exc}"

    try:
        lang = _resolve_ocr_language()
    except RuntimeError as exc:
        return [], str(exc)

    pix = page.get_pixmap(dpi=dpi, alpha=False)
    img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)

    scale_x = float(page.rect.width) / max(1, pix.width)
    scale_y = float(page.rect.height) / max(1, pix.height)

    try:
        result = winocr.recognize_pil_sync(img, lang=lang)
    except Exception as exc:
        return [], f"OCR failed on page {page_number}: {exc}"

    lines = result.get("lines", []) if isinstance(result, dict) else []
    if not lines:
        return [], None

    ocr_lines: list[tuple[str, Optional[BoundingBox], Optional[float]]] = []
    for line in lines:
        text = str(line.get("text", "")).strip()
        if not text:
            continue

        words = line.get("words", [])
        bbox: Optional[BoundingBox] = None
        if words:
            xs0: list[float] = []
            ys0: list[float] = []
            xs1: list[float] = []
            ys1: list[float] = []
            for word in words:
                rect = word.get("bounding_rect") or {}
                if {"x", "y", "width", "height"} <= rect.keys():
                    x = float(rect["x"]) * scale_x
                    y = float(rect["y"]) * scale_y
                    w = float(rect["width"]) * scale_x
                    h = float(rect["height"]) * scale_y
                    xs0.append(x)
                    ys0.append(y)
                    xs1.append(x + w)
                    ys1.append(y + h)
            if xs0:
                bbox = BoundingBox(
                    x0=round(min(xs0), 2),
                    y0=round(min(ys0), 2),
                    x1=round(max(xs1), 2),
                    y1=round(max(ys1), 2),
                )

        # Windows.Media.Ocr does not expose per-line confidence probabilities.
        ocr_lines.append((text, bbox, None))

    return ocr_lines, None


def extract_pdf_bytes(
    pdf_bytes: bytes,
    filename: str,
    enable_ocr: bool = True,
    force_ocr: bool = False,
    document_id: Optional[str] = None,
) -> DocumentExtraction:
    """Validate and extract text, tables, OCR, and exact key-value entries from PDF bytes."""
    import pymupdf

    if not pdf_bytes:
        raise PdfProcessingError("Uploaded PDF file is empty.", status_code=400)

    max_bytes = get_max_pdf_bytes()
    if len(pdf_bytes) > max_bytes:
        raise PdfProcessingError(
            f"PDF exceeds maximum allowed size of {max_bytes // (1024 * 1024)} MB.",
            status_code=413,
        )

    if not pdf_bytes.lstrip()[:5].startswith(PDF_MAGIC_BYTES):
        raise PdfProcessingError(
            "Invalid file content. Only genuine PDF documents are allowed.",
            status_code=400,
        )

    try:
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    except Exception as exc:
        raise PdfProcessingError(
            f"Unable to open PDF document (corrupted or unsupported): {exc}",
            status_code=400,
        ) from exc

    try:
        if doc.is_encrypted:
            raise PdfProcessingError(
                "Password-protected PDFs are not supported in Phase 2.",
                status_code=400,
            )

        max_pages = get_max_pdf_pages()
        if len(doc) == 0:
            raise PdfProcessingError("PDF document contains no pages.", status_code=400)
        if len(doc) > max_pages:
            raise PdfProcessingError(
                f"PDF has {len(doc)} pages, exceeding the limit of {max_pages}.",
                status_code=400,
            )

        min_chars = get_ocr_min_chars()
        dpi = get_ocr_dpi()

        pages: list[PageExtraction] = []
        ocr_pages: list[int] = []
        all_entries: list[ExtractedEntry] = []
        full_text_parts: list[str] = []
        total_tables = 0

        for page_index in range(len(doc)):
            page_number = page_index + 1
            page = doc[page_index]

            digital_lines = _extract_digital_lines(page)
            digital_text = "\n".join(text for text, _ in digital_lines).strip()
            digital_char_count = len(re.sub(r"\s+", "", digital_text))

            tables, table_entries = _extract_tables(page, page_number)
            total_tables += len(tables)

            page_entries: list[ExtractedEntry] = list(table_entries)
            for text, bbox in digital_lines:
                entry = _extract_kv_from_line(text, page_number, "text", bbox, 1.0)
                if entry:
                    page_entries.append(entry)

            ocr_applied = False
            ocr_error: Optional[str] = None
            ocr_text_lines: list[str] = []

            should_ocr = enable_ocr and (force_ocr or digital_char_count < min_chars)
            if should_ocr:
                ocr_results, ocr_error = _run_ocr_on_page(page, page_number, dpi)
                if ocr_results:
                    ocr_applied = True
                    ocr_pages.append(page_number)
                    for text, bbox, conf in ocr_results:
                        ocr_text_lines.append(text)
                        entry = _extract_kv_from_line(text, page_number, "ocr", bbox, conf)
                        if entry:
                            page_entries.append(entry)

            has_digital = bool(digital_text)
            has_ocr = bool(ocr_text_lines)

            if has_digital and has_ocr:
                method: PageMethod = "hybrid"
                combined_lines = [t for t, _ in digital_lines] + ocr_text_lines
            elif has_ocr:
                method = "ocr"
                combined_lines = ocr_text_lines
            elif has_digital:
                method = "text"
                combined_lines = [t for t, _ in digital_lines]
            else:
                method = "empty"
                combined_lines = []

            page_text = "\n".join(combined_lines).strip()
            if page_text:
                full_text_parts.append(f"--- Page {page_number} ---\n{page_text}")

            all_entries.extend(page_entries)
            pages.append(
                PageExtraction(
                    page_number=page_number,
                    width=round(float(page.rect.width), 2),
                    height=round(float(page.rect.height), 2),
                    extraction_method=method,
                    text=page_text,
                    lines=combined_lines,
                    tables=tables,
                    entries=page_entries,
                    ocr_applied=ocr_applied,
                    ocr_error=ocr_error,
                )
            )

        doc_id = validate_document_id(document_id) if document_id else uuid.uuid4().hex
        safe_name = sanitize_filename(filename)

        return DocumentExtraction(
            document_id=doc_id,
            filename=safe_name,
            file_size_bytes=len(pdf_bytes),
            sha256=hashlib.sha256(pdf_bytes).hexdigest(),
            page_count=len(pages),
            ocr_pages=ocr_pages,
            total_tables=total_tables,
            total_entries=len(all_entries),
            extracted_at=datetime.now(timezone.utc).isoformat(),
            pages=pages,
            all_entries=all_entries,
            full_text="\n\n".join(full_text_parts),
        )
    finally:
        doc.close()


def save_document_and_extraction(pdf_bytes: bytes, extraction: DocumentExtraction) -> None:
    docs_dir = get_documents_dir()
    pdf_path = docs_dir / f"{extraction.document_id}.pdf"
    json_path = docs_dir / f"{extraction.document_id}.json"
    pdf_path.write_bytes(pdf_bytes)
    json_path.write_text(extraction.model_dump_json(indent=2), encoding="utf-8")


def load_extraction(document_id: str) -> DocumentExtraction:
    validate_document_id(document_id)
    json_path = get_documents_dir() / f"{document_id}.json"
    if not json_path.exists():
        raise PdfProcessingError("Document not found.", status_code=404)
    data = json.loads(json_path.read_text(encoding="utf-8"))
    return DocumentExtraction.model_validate(data)


def list_documents() -> list[DocumentSummary]:
    docs_dir = get_documents_dir()
    summaries: list[DocumentSummary] = []
    for json_path in docs_dir.glob("*.json"):
        if not DOCUMENT_ID_PATTERN.match(json_path.stem):
            continue
        try:
            extraction = DocumentExtraction.model_validate_json(
                json_path.read_text(encoding="utf-8")
            )
            summaries.append(
                DocumentSummary(
                    document_id=extraction.document_id,
                    filename=extraction.filename,
                    file_size_bytes=extraction.file_size_bytes,
                    page_count=extraction.page_count,
                    ocr_pages=extraction.ocr_pages,
                    total_tables=extraction.total_tables,
                    total_entries=extraction.total_entries,
                    extracted_at=extraction.extracted_at,
                )
            )
        except Exception as exc:
            logger.warning("Skipping unreadable extraction file %s: %s", json_path.name, exc)
    summaries.sort(key=lambda item: item.extracted_at, reverse=True)
    return summaries


def delete_document(document_id: str) -> None:
    validate_document_id(document_id)
    docs_dir = get_documents_dir()
    pdf_path = docs_dir / f"{document_id}.pdf"
    json_path = docs_dir / f"{document_id}.json"
    if not pdf_path.exists() and not json_path.exists():
        raise PdfProcessingError("Document not found.", status_code=404)
    if pdf_path.exists():
        pdf_path.unlink()
    if json_path.exists():
        json_path.unlink()
