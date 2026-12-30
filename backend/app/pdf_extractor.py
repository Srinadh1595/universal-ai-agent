from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import unicodedata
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
KV_LINE_PATTERN = re.compile(
    r"^\s*([A-Za-z\u0600-\u06FF][A-Za-z0-9\u0600-\u06FF\s./#()&'\-]{1,59}?)\s*:\s+(.+?)\s*$"
)
KEY_ONLY_LINE_PATTERN = re.compile(
    r"^\s*([A-Za-z\u0600-\u06FF][A-Za-z0-9\u0600-\u06FF\s./#()&'\-]{1,59}?)\s*:\s*$"
)
STANDALONE_URL_PATTERN = re.compile(r"\b((?:https?://|www\.)[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?:/\S*)?)\b", re.IGNORECASE)
STANDALONE_EMAIL_PATTERN = re.compile(r"\b([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")
STANDALONE_PHONE_PATTERN = re.compile(r"(?<!\w)(\+?\d{1,3}[\s\-]?(?:\(?\d{2,5}\)?[\s\-]?){2,4}\d{2,5})(?!\w)")
LINKEDIN_PATTERN = re.compile(r"\b((?:https?://)?(?:www\.)?linkedin\.com/in/[A-Za-z0-9_\-%]+/?)", re.IGNORECASE)
GITHUB_PATTERN = re.compile(r"\b((?:https?://)?(?:www\.)?github\.com/[A-Za-z0-9_\-]+/?)", re.IGNORECASE)
INLINE_KV_PATTERN = re.compile(
    r"\b(Place|City|State|Country|Location|Phone|Mobile|Tel|Email|DOB|Date of Birth|CGPA|GPA|Percentage|Address|ZIP|PIN|Pincode|LinkedIn|GitHub|Website)\s*:\s*([^|;\n]{2,80})",
    re.IGNORECASE,
)
BULLET_PREFIX_PATTERN = re.compile(r"^[\u2022\u25aa\u25cf\u25e6\uf096\uf0b7\uf0d8\-\*]\s*")
TIME_ONLY_KEY_PATTERN = re.compile(r"^\d{1,2}$")
URL_SCHEME_PREFIX_PATTERN = re.compile(r"^(?:https?|ftp|mailto|file)$", re.IGNORECASE)
SAFE_FILENAME_PATTERN = re.compile(r"[^A-Za-z0-9._\- ]+")
RESUME_SIGNAL_WORDS = frozenset(
    {
        "education",
        "experience",
        "internship",
        "skills",
        "technical skills",
        "career objective",
        "objective",
        "professional summary",
        "summary",
        "projects",
        "declaration",
        "curriculum vitae",
        "resume",
    }
)
PARAGRAPH_HEADINGS = frozenset(
    {
        "career objective",
        "objective",
        "professional summary",
        "summary",
        "profile",
        "about",
        "about me",
    }
)
SKILLS_HEADINGS = frozenset({"technical skills", "skills", "core competencies", "key skills"})
EXPERIENCE_HEADINGS = frozenset(
    {"experience", "work experience", "professional experience", "internship experience", "internships", "employment history"}
)
EDUCATION_HEADINGS = frozenset({"education", "academic background", "qualifications"})
SECTION_BREAK_HEADINGS = (
    PARAGRAPH_HEADINGS
    | SKILLS_HEADINGS
    | EXPERIENCE_HEADINGS
    | EDUCATION_HEADINGS
    | frozenset(
        {
            "projects",
            "certifications",
            "achievements",
            "awards",
            "languages",
            "hobbies",
            "interests",
            "references",
            "key strengths",
            "strengths",
            "declaration",
            "contact",
            "personal details",
        }
    )
)
NAME_LINE_PATTERN = re.compile(r"^[A-Za-z][A-Za-z .'\-]{2,48}$")
LOCATION_TRIPLE_PATTERN = re.compile(
    r"^([A-Za-z][A-Za-z .'\-]{1,35}),\s*([A-Za-z][A-Za-z .'\-]{1,35})(?:,\s*([A-Za-z][A-Za-z .'\-]{1,35}))?$"
)
DEGREE_KEYWORDS = ("bachelor", "master", "b.tech", "b.e", "m.tech", "m.sc", "b.sc", "b.com", "mba", "ph.d", "diploma", "b.a", "m.a")
DATE_RANGE_PATTERN = re.compile(r"\b((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\s+\d{4}|\d{4}\s*[\u2013\u2014\-]\s*(?:Present|\d{4}))\b", re.IGNORECASE)
DIMENSIONS_TRIPLE_PATTERN = re.compile(
    r"(\d+(?:\.\d+)?)\s*[x×X]\s*(\d+(?:\.\d+)?)\s*[x×X]\s*(\d+(?:\.\d+)?)(?:\s*(mm|cm|m|in))?",
    re.IGNORECASE,
)
VALUE_UNIT_PATTERN = re.compile(r"^(\d+(?:[.,]\d+)?\s*(?:[LlKkMmGg][Mm]?)?)\s+(.+)$")
NUMERIC_UNIT_SIMPLE_PATTERN = re.compile(r"^(\d+(?:[.,]\d+)?)\s*([A-Za-z%]+.*)$")
COLOR_WORDS = frozenset(
    {
        "black", "white", "gray", "grey", "dark gray", "dark grey", "light gray", "golden gray",
        "silver", "red", "blue", "dark blue", "green", "dark green", "purple", "violet",
        "yellow", "orange", "brown", "beige", "gold", "bronze", "pearl white", "metallic",
    }
)
ARABIC_DIGITS_MAP = str.maketrans("0123456789.", "٠١٢٣٤٥٦٧٨٩٫")
ARABIC_SECTION_HEADINGS: dict[str, str] = {
    "التجهيزات الخارجية": "Exterior AR",
    "التجهيزات الداخلية": "Interior AR",
    "نواحي السلامة": "Safety AR",
    "نظام الترفية والمعلومات": "Infotainment AR",
    "نظام الترفيه والمعلومات": "Infotainment AR",
}
PURE_BULLET_PATTERN = re.compile(r"^[\u2022\u25aa\u25cf\u25e6\uf096\uf0b7\uf0d8\-\*\s]+$")
SPEC_PRIORITY_ROLES = ("engine", "power", "torque")
KNOWN_SECTION_HEADINGS = frozenset(
    {
        "exterior",
        "interior",
        "safety",
        "infotainment",
        "features",
        "summary",
        "overview",
        "specifications",
        "technical specifications",
        "warranty",
        "showrooms",
        "contact",
    }
)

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


def _normalize_unicode_text(text: str) -> str:
    """Normalize Arabic Presentation Forms, ligatures, and tatweel stretch glyphs."""
    return unicodedata.normalize("NFKC", text).replace("\u0640", "").strip()


def _extract_digital_lines(page: Any) -> list[tuple[str, Optional[BoundingBox]]]:
    """Extract ordered text lines with bounding boxes from a PyMuPDF page."""
    lines_out: list[tuple[str, Optional[BoundingBox]]] = []
    page_dict = page.get_text("dict")
    for block in page_dict.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            spans = line.get("spans", [])
            text = _normalize_unicode_text("".join(span.get("text", "") for span in spans))
            if not text:
                continue
            lines_out.append((text, _make_bbox(line.get("bbox"))))
    return lines_out


def _has_arabic(text: str) -> bool:
    return any("\u0600" <= ch <= "\u06ff" for ch in text)


def _extract_next_line_kv(
    lines_with_bbox: list[tuple[str, Optional[BoundingBox]]],
    page_number: int,
    method: str,
) -> list[ExtractedEntry]:
    """Extract Key:/Value pairs across adjacent lines (LTR: next line; RTL Arabic: preceding line)."""
    entries: list[ExtractedEntry] = []
    idx = 0
    total = len(lines_with_bbox)
    while idx < total:
        raw_line, bbox = lines_with_bbox[idx]
        key_match = KEY_ONLY_LINE_PATTERN.match(raw_line)
        if not key_match:
            idx += 1
            continue

        key = key_match.group(1).strip()
        if URL_SCHEME_PREFIX_PATTERN.match(key) or TIME_ONLY_KEY_PATTERN.match(key):
            idx += 1
            continue

        is_rtl = _has_arabic(key)
        partner_idx = idx - 1 if is_rtl else idx + 1
        if partner_idx < 0 or partner_idx >= total:
            idx += 1
            continue

        val_line, val_bbox = lines_with_bbox[partner_idx]
        # For RTL keys, ensure the preceding value sits on roughly the same horizontal row.
        if is_rtl and bbox and val_bbox and abs(bbox.y0 - val_bbox.y0) > 16:
            idx += 1
            continue

        if (
            not val_line
            or KEY_ONLY_LINE_PATTERN.match(val_line)
            or val_line.lower() in KNOWN_SECTION_HEADINGS
        ):
            idx += 1
            continue

        merged_bbox = bbox
        if bbox and val_bbox:
            merged_bbox = BoundingBox(
                x0=min(bbox.x0, val_bbox.x0),
                y0=min(bbox.y0, val_bbox.y0),
                x1=max(bbox.x1, val_bbox.x1),
                y1=max(bbox.y1, val_bbox.y1),
            )

        cleaned_val = BULLET_PREFIX_PATTERN.sub("", val_line).strip()
        if cleaned_val and len(cleaned_val) <= 240:
            entries.append(
                ExtractedEntry(
                    key=key,
                    value=cleaned_val,
                    source=SourceEvidence(
                        page_number=page_number,
                        method=method,  # type: ignore[arg-type]
                        snippet=f"{raw_line} {cleaned_val}",
                        bbox=merged_bbox,
                        confidence=1.0 if method == "text" else None,
                    ),
                )
            )
            idx += 1 if is_rtl else 2
            continue
        idx += 1
    return entries


def _extract_sections_and_contacts(
    lines_with_bbox: list[tuple[str, Optional[BoundingBox]]],
    page_number: int,
    method: str,
    existing_keys_lower: set[str],
) -> list[ExtractedEntry]:
    """Extract bulleted section blocks and standalone contact URLs/emails verbatim."""
    extras: list[ExtractedEntry] = []
    seen_values: set[str] = set()

    # Standalone URLs and emails not already paired as Key: Value.
    for text, bbox in lines_with_bbox:
        for url_match in STANDALONE_URL_PATTERN.findall(text):
            low = url_match.lower()
            if "website" not in existing_keys_lower and low not in seen_values:
                seen_values.add(low)
                extras.append(
                    ExtractedEntry(
                        key="Website",
                        value=url_match,
                        source=SourceEvidence(
                            page_number=page_number,
                            method=method,  # type: ignore[arg-type]
                            snippet=text,
                            bbox=bbox,
                            confidence=1.0 if method == "text" else None,
                        ),
                    )
                )
        for email_match in STANDALONE_EMAIL_PATTERN.findall(text):
            low = email_match.lower()
            if "email" not in existing_keys_lower and low not in seen_values:
                seen_values.add(low)
                extras.append(
                    ExtractedEntry(
                        key="Email",
                        value=email_match,
                        source=SourceEvidence(
                            page_number=page_number,
                            method=method,  # type: ignore[arg-type]
                            snippet=text,
                            bbox=bbox,
                            confidence=1.0 if method == "text" else None,
                        ),
                    )
                )

    # Bulleted feature sections (e.g., Exterior, Interior, Safety, Infotainment).
    idx = 0
    while idx < len(lines_with_bbox):
        heading, h_bbox = lines_with_bbox[idx]
        if heading.lower().rstrip(":") in KNOWN_SECTION_HEADINGS:
            bullets: list[str] = []
            j = idx + 1
            while j < len(lines_with_bbox):
                item_text, _ = lines_with_bbox[j]
                if item_text.lower().rstrip(":") in KNOWN_SECTION_HEADINGS or KEY_ONLY_LINE_PATTERN.match(item_text):
                    break
                if BULLET_PREFIX_PATTERN.match(item_text):
                    clean_item = BULLET_PREFIX_PATTERN.sub("", item_text).strip()
                    if clean_item:
                        bullets.append(clean_item)
                    j += 1
                else:
                    break
            if bullets:
                key_name = heading.rstrip(":").strip()
                extras.append(
                    ExtractedEntry(
                        key=key_name,
                        value="\n".join(f"• {b}" for b in bullets),
                        source=SourceEvidence(
                            page_number=page_number,
                            method=method,  # type: ignore[arg-type]
                            snippet=f"{key_name}: {bullets[0]}...",
                            bbox=h_bbox,
                            confidence=1.0 if method == "text" else None,
                        ),
                    )
                )
                idx = j
                continue
        idx += 1

    extras.extend(_extract_arabic_bullet_sections(lines_with_bbox, page_number, method))
    return extras


def _ensure_https(url: str) -> str:
    clean = url.strip().rstrip(".,;)")
    return clean if clean.lower().startswith(("http://", "https://")) else f"https://{clean}"


def _clean_phone_candidate(raw: str) -> Optional[str]:
    digits = re.sub(r"\D", "", raw)
    # Reject year ranges (e.g., 2020-2022) and overly short/long numbers.
    if not (10 <= len(digits) <= 15):
        return None
    if re.match(r"^(?:19|20)\d{2}[\s\-]+(?:19|20)\d{2}$", raw.strip()):
        return None
    return raw.strip()


def _extract_unstructured_and_resume_entities(
    lines_with_bbox: list[tuple[str, Optional[BoundingBox]]],
    page_number: int,
    method: str,
    existing_entries: list[ExtractedEntry],
) -> list[ExtractedEntry]:
    """Extract contact info, names, locations, and structured sections from unstructured PDFs (e.g. resumes)."""
    extras: list[ExtractedEntry] = []
    existing_keys = {e.key.lower() for e in existing_entries}
    conf = 1.0 if method == "text" else None

    def _add(key: str, value: str, snippet: str, bbox: Optional[BoundingBox]) -> None:
        val = value.strip()
        if not val or key.lower() in existing_keys:
            return
        existing_keys.add(key.lower())
        extras.append(
            ExtractedEntry(
                key=key,
                value=val,
                source=SourceEvidence(
                    page_number=page_number,
                    method=method,  # type: ignore[arg-type]
                    snippet=snippet[:240],
                    bbox=bbox,
                    confidence=conf,
                ),
            )
        )

    # 1. Standalone phones, LinkedIn, GitHub, and mid-line Key: Value (e.g., "Place: Hyderabad", "CGPA: 7.0").
    for text, bbox in lines_with_bbox:
        if "phone" not in existing_keys and "mobile" not in existing_keys:
            for m in STANDALONE_PHONE_PATTERN.findall(text):
                phone = _clean_phone_candidate(m)
                if phone:
                    _add("Phone", phone, text, bbox)
                    break

        if "linkedin" not in existing_keys:
            lm = LINKEDIN_PATTERN.search(text)
            if lm:
                _add("LinkedIn", _ensure_https(lm.group(1)), text, bbox)

        if "github" not in existing_keys:
            gm = GITHUB_PATTERN.search(text)
            if gm:
                _add("GitHub", _ensure_https(gm.group(1)), text, bbox)

        for key_raw, val_raw in INLINE_KV_PATTERN.findall(text):
            key_norm = key_raw.strip().title()
            if key_norm.lower() in {"cgpa", "gpa", "dob", "zip", "pin"}:
                key_norm = key_raw.strip().upper()
            elif key_norm.lower() == "linkedin":
                key_norm = "LinkedIn"
                val_raw = _ensure_https(val_raw)
            elif key_norm.lower() == "github":
                key_norm = "GitHub"
                val_raw = _ensure_https(val_raw)
            elif key_norm.lower() == "date of birth":
                key_norm = "Date of Birth"
            clean_val = val_raw.strip().rstrip(".,")
            # Avoid capturing parenthesized tail labels like "7.0 (Pursuing)" cleanly preserved.
            if clean_val:
                _add(key_norm, clean_val, text, bbox)

    # Detect whether this document looks like a resume/CV.
    lower_lines = [t.lower().rstrip(":").strip() for t, _ in lines_with_bbox]
    resume_hits = sum(1 for h in RESUME_SIGNAL_WORDS if h in lower_lines)
    is_resume = page_number == 1 and resume_hits >= 2

    # 2. Parse top header lines on page 1 for Location (City, State, Country) and Full Name.
    if is_resume:
        signature_name = next(
            (e.value for e in existing_entries if e.key.lower() == "signature" and 2 <= len(e.value.split()) <= 4),
            None,
        )
        for text, bbox in lines_with_bbox[:5]:
            # Check pipe-separated header segments for location (e.g., "Hyderabad, Telangana, India | +91-...")
            for segment in [s.strip() for s in text.split("|")]:
                if "@" in segment or "linkedin" in segment.lower() or "github" in segment.lower() or re.search(r"\d{5,}", segment):
                    continue
                loc_m = LOCATION_TRIPLE_PATTERN.match(segment)
                if loc_m:
                    city, state, country = loc_m.group(1).strip(), loc_m.group(2).strip(), (loc_m.group(3) or "").strip()
                    if len(city.split()) <= 3 and len(state.split()) <= 3:
                        _add("Location", segment, text, bbox)
                        _add("City", city, text, bbox)
                        _add("State", state, text, bbox)
                        if country and len(country.split()) <= 3:
                            _add("Country", country, text, bbox)

            if "full name" not in existing_keys:
                clean_line = text.strip()
                words = clean_line.split()
                if (
                    2 <= len(words) <= 4
                    and NAME_LINE_PATTERN.match(clean_line)
                    and clean_line.lower() not in SECTION_BREAK_HEADINGS
                    and "@" not in clean_line
                    and not any(ch.isdigit() for ch in clean_line)
                ):
                    display_name = signature_name if signature_name and signature_name.lower() == clean_line.lower() else (
                        clean_line.title() if clean_line.isupper() else clean_line
                    )
                    _add("Full Name", display_name, text, bbox)
                    name_parts = display_name.split()
                    if len(name_parts) >= 2:
                        _add("First Name", name_parts[0], text, bbox)
                        _add("Last Name", name_parts[-1], text, bbox)

        # 3. Extract structured resume section blocks (Summary/Objective, Skills, Experience, Education).
        idx = 0
        total = len(lines_with_bbox)
        while idx < total:
            head_raw, h_bbox = lines_with_bbox[idx]
            head_norm = head_raw.lower().rstrip(":").strip()

            if head_norm in SECTION_BREAK_HEADINGS:
                j = idx + 1
                block_lines: list[tuple[str, Optional[BoundingBox]]] = []
                while j < total:
                    cur_raw, cur_bbox = lines_with_bbox[j]
                    cur_norm = cur_raw.lower().rstrip(":").strip()
                    if cur_norm in SECTION_BREAK_HEADINGS:
                        break
                    block_lines.append((cur_raw, cur_bbox))
                    j += 1

                if block_lines:
                    if head_norm in PARAGRAPH_HEADINGS:
                        paragraph = " ".join(t for t, _ in block_lines).strip()
                        _add("Summary", paragraph, paragraph[:200], h_bbox)
                    elif head_norm in SKILLS_HEADINGS:
                        cleaned = [re.sub(r"\s*,\)$", ")", t).strip() for t, _ in block_lines]
                        skills_text = " ".join(cleaned).replace(": ", ": ")
                        _add("Skills", skills_text[:600], skills_text[:200], h_bbox)
                    elif head_norm in EXPERIENCE_HEADINGS:
                        first_title, ft_bbox = block_lines[0]
                        if len(first_title) <= 80 and not BULLET_PREFIX_PATTERN.match(first_title):
                            _add("Job Title", first_title, first_title, ft_bbox)
                        if len(block_lines) >= 2:
                            org_line, org_bbox = block_lines[1]
                            if not BULLET_PREFIX_PATTERN.match(org_line):
                                org_parts = [p.strip() for p in org_line.split("|")]
                                if org_parts[0]:
                                    _add("Company", org_parts[0], org_line, org_bbox)
                                dm = DATE_RANGE_PATTERN.search(org_line)
                                if dm:
                                    _add("Experience Period", dm.group(1), org_line, org_bbox)
                    elif head_norm in EDUCATION_HEADINGS:
                        first_edu, fe_bbox = block_lines[0]
                        if any(kw in first_edu.lower() for kw in DEGREE_KEYWORDS) or len(first_edu) <= 100:
                            _add("Education", first_edu, first_edu, fe_bbox)
                        if len(block_lines) >= 2:
                            inst_line, inst_bbox = block_lines[1]
                            inst_parts = [p.strip() for p in inst_line.split("|")]
                            if inst_parts[0]:
                                _add("University", inst_parts[0], inst_line, inst_bbox)
                idx = j
                continue
            idx += 1

    return extras


def _extract_arabic_bullet_sections(
    lines_with_bbox: list[tuple[str, Optional[BoundingBox]]],
    page_number: int,
    method: str,
) -> list[ExtractedEntry]:
    """Extract RTL Arabic bulleted feature sections where bullet glyphs sit on the line after each point."""
    extras: list[ExtractedEntry] = []
    idx = 0
    total = len(lines_with_bbox)
    while idx < total:
        raw_head, h_bbox = lines_with_bbox[idx]
        norm_head = re.sub(r"\s+", " ", raw_head).strip().rstrip(":")
        mapped_key = ARABIC_SECTION_HEADINGS.get(norm_head)
        if not mapped_key:
            idx += 1
            continue

        points: list[str] = []
        current_parts: list[str] = []
        j = idx + 1
        while j < total:
            item_raw, _ = lines_with_bbox[j]
            item_clean = re.sub(r"\s+", " ", item_raw).strip()
            if not item_clean:
                j += 1
                continue
            item_no_colon = item_clean.rstrip(":")
            if (
                item_no_colon in ARABIC_SECTION_HEADINGS
                or item_no_colon.lower() in KNOWN_SECTION_HEADINGS
                or KEY_ONLY_LINE_PATTERN.match(item_clean)
                or re.search(r"Technical Specifications|المواصفات التقنية", item_clean, re.IGNORECASE)
            ):
                break
            # Stop at the Arabic model/subtitle block after the last feature section.
            if mapped_key == "Infotainment AR" and ("-" in item_clean or "لتر" in item_clean) and len(points) >= 1 and not PURE_BULLET_PATTERN.match(item_clean):
                if j + 1 < total and "لتر" in lines_with_bbox[j + 1][0]:
                    break
            if PURE_BULLET_PATTERN.match(item_clean):
                if current_parts:
                    points.append(" ".join(current_parts).strip())
                    current_parts = []
            elif BULLET_PREFIX_PATTERN.match(item_clean):
                if current_parts:
                    points.append(" ".join(current_parts).strip())
                    current_parts = []
                cleaned = BULLET_PREFIX_PATTERN.sub("", item_clean).strip()
                if cleaned:
                    current_parts.append(cleaned)
            else:
                # Some wrapped final bullets omit the trailing bullet symbol.
                current_parts.append(item_clean)
            j += 1

        if current_parts:
            points.append(" ".join(current_parts).strip())

        points = [pt for pt in points if pt]
        if points:
            value = "\n".join(f"• {pt}" for pt in points)
            extras.append(
                ExtractedEntry(
                    key=mapped_key,
                    value=value,
                    source=SourceEvidence(
                        page_number=page_number,
                        method=method,  # type: ignore[arg-type]
                        snippet=f"{norm_head}: {points[0]}...",
                        bbox=h_bbox,
                        confidence=1.0 if method == "text" else None,
                    ),
                )
            )
        idx = j
    return extras


def _to_arabic_digits(text: str) -> str:
    return text.translate(ARABIC_DIGITS_MAP)


def _slugify(text: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "-", text.lower()).strip("-")
    return slug[:80]


def _extract_product_brochure_entities(
    all_pages_lines: list[tuple[int, list[tuple[str, Optional[BoundingBox]]]]],
    existing_entries: list[ExtractedEntry],
) -> list[ExtractedEntry]:
    """Derive generic structured product/spec fields (dimensions L/W/H, specs 1-3, bilingual titles, colors, slug) strictly from extracted PDF text."""
    extras: list[ExtractedEntry] = []
    existing_keys = {e.key.lower() for e in existing_entries}

    def _add(key: str, value: str, page_number: int, snippet: str, bbox: Optional[BoundingBox] = None) -> None:
        val = value.strip()
        if not val or key.lower() in existing_keys:
            return
        existing_keys.add(key.lower())
        extras.append(
            ExtractedEntry(
                key=key,
                value=val,
                source=SourceEvidence(
                    page_number=page_number,
                    method="text",
                    snippet=snippet[:240],
                    bbox=bbox,
                    confidence=1.0,
                ),
            )
        )

    entry_by_low = {e.key.lower(): e for e in existing_entries}
    # Require spec-sheet/brochure signal so normal resumes/invoices aren't altered.
    has_product_specs = any(
        k in entry_by_low for k in ("engine", "power", "torque", "dimensions (lxwxh)", "dimensions", "wheelbase (mm)", "wheelbase")
    )
    if not has_product_specs:
        return extras

    # 1. Split Dimensions (LxWxH) into Length, Width, Height (EN + exact Arabic-Indic digits).
    dim_entry = entry_by_low.get("dimensions (lxwxh)") or entry_by_low.get("dimensions")
    if dim_entry:
        dm = DIMENSIONS_TRIPLE_PATTERN.search(dim_entry.value)
        if dm:
            length, width, height = dm.group(1), dm.group(2), dm.group(3)
            pg, sn, bb = dim_entry.source.page_number, dim_entry.source.snippet, dim_entry.source.bbox
            _add("Length EN", length, pg, sn, bb)
            _add("Width EN", width, pg, sn, bb)
            _add("Height EN", height, pg, sn, bb)
            _add("Length AR", _to_arabic_digits(length), pg, sn, bb)
            _add("Width AR", _to_arabic_digits(width), pg, sn, bb)
            _add("Height AR", _to_arabic_digits(height), pg, sn, bb)

    # 2. Wheelbase clean EN + exact Arabic-Indic digits.
    wb_entry = entry_by_low.get("wheelbase (mm)") or entry_by_low.get("wheelbase")
    if wb_entry:
        num_m = re.search(r"(\d+(?:\.\d+)?)", wb_entry.value)
        if num_m:
            wb_num = num_m.group(1)
            pg, sn, bb = wb_entry.source.page_number, wb_entry.source.snippet, wb_entry.source.bbox
            _add("Wheelbase EN", wb_num, pg, sn, bb)
            _add("Wheelbase AR", _to_arabic_digits(wb_num), pg, sn, bb)
            # Update original entry value cleanly so EN matching doesn't flag "2765" vs "2765 mm" ambiguous.
            wb_entry.value = wb_num

    # 3. Map top 3 technical specs (Engine, Power, Torque) to generic numbered Name/Value/Unit slots (EN + AR).
    ar_key_map = {"engine": "محرك", "power": "القوة", "torque": "العزم"}
    for idx, spec_name in enumerate(SPEC_PRIORITY_ROLES, start=1):
        en_e = entry_by_low.get(spec_name)
        if en_e:
            pg, sn, bb = en_e.source.page_number, en_e.source.snippet, en_e.source.bbox
            _add(f"Spec {idx} Text EN", spec_name.title(), pg, sn, bb)
            if spec_name == "engine":
                vm = VALUE_UNIT_PATTERN.match(en_e.value)
            else:
                vm = NUMERIC_UNIT_SIMPLE_PATTERN.match(en_e.value)
            if vm:
                en_val, en_unit = vm.group(1).strip(), vm.group(2).strip()
            else:
                en_val, en_unit = en_e.value.strip(), ""
            _add(f"Spec {idx} Value EN", en_val, pg, sn, bb)
            if en_unit:
                _add(f"Spec {idx} Unit EN", en_unit, pg, sn, bb)

            # Arabic slot aligned from verified EN numbers + verbatim Arabic unit text.
            ar_e = entry_by_low.get(ar_key_map[spec_name])
            if ar_e:
                _add(f"Spec {idx} Text AR", ar_e.key, ar_e.source.page_number, ar_e.source.snippet, ar_e.source.bbox)
                ar_num_m = re.search(r"(\d+(?:\.\d+)?)", en_val)
                if ar_num_m:
                    _add(f"Spec {idx} Value AR", _to_arabic_digits(ar_num_m.group(1)), ar_e.source.page_number, ar_e.source.snippet, ar_e.source.bbox)
                # Strip reversed RTL Arabic digits while keeping punctuation between Arabic words (e.g. نيوتن.متر).
                unit_ar = re.sub(r"[\u0660-\u0669\u066B\u066C0-9,]+", "", ar_e.value).strip()
                unit_ar = re.sub(r"^[.\s]+|[.\s]+$", "", unit_ar)
                if unit_ar:
                    _add(f"Spec {idx} Unit AR", unit_ar, ar_e.source.page_number, ar_e.source.snippet, ar_e.source.bbox)

    # 4. Extract bilingual headline/title, slug, tagline, colors, and clean overview description.
    title_en: Optional[tuple[str, int, Optional[BoundingBox]]] = None
    title_ar: Optional[tuple[str, int, Optional[BoundingBox]]] = None
    heading_en: Optional[tuple[str, int, Optional[BoundingBox]]] = None
    heading_ar: Optional[tuple[str, int, Optional[BoundingBox]]] = None
    subtitle_en: Optional[str] = None
    subtitle_ar: Optional[str] = None
    colors: list[tuple[str, int, Optional[BoundingBox]]] = []

    for pg_num, lines in all_pages_lines:
        for i, (line, bbox) in enumerate(lines):
            clean = line.strip()
            low = clean.lower()

            # Page 1 English slogan (short all-caps tagline, not DRAFT/ALL NEW/disclaimer).
            if (
                pg_num == 1
                and not heading_en
                and clean.isupper()
                and 3 <= len(clean.split()) <= 6
                and not any(bad in low for bad in ("DRAFT", "ALL NEW", "VEHICLE"))
                and not _has_arabic(clean)
            ):
                heading_en = (clean, pg_num, bbox)
                if i + 1 < len(lines) and _has_arabic(lines[i + 1][0]):
                    heading_ar = (lines[i + 1][0].strip(), pg_num, lines[i + 1][1])

            # Product title line right above an engine/spec subtitle (e.g. "Brand MODEL - TRIM").
            if not title_en and not _has_arabic(clean) and 2 <= len(clean.split()) <= 7:
                if i + 1 < len(lines) and re.search(r"\b\d\.\d\s*[Ll]\b", lines[i + 1][0]):
                    if "DRAFT" not in low and "ALL NEW" not in low and "tur" not in low[:3]:
                        title_en = (clean, pg_num, bbox)
                        subtitle_en = lines[i + 1][0].strip()

            if not title_ar and _has_arabic(clean) and "-" in clean and len(clean) <= 60:
                if i + 1 < len(lines) and _has_arabic(lines[i + 1][0]) and "لتر" in lines[i + 1][0]:
                    # Normalize "ترند-شانجان إيدو بلس" style visual order cleanly when right-to-left token flips around '-'
                    title_ar = (clean, pg_num, bbox)
                    subtitle_ar = lines[i + 1][0].strip()

            # Standalone color swatch label lines.
            if low in COLOR_WORDS and clean not in {c[0] for c in colors}:
                colors.append((clean, pg_num, bbox))

    if title_en:
        t_val, t_pg, t_bb = title_en
        _add("Title EN", t_val, t_pg, t_val, t_bb)
        _add("Slug", _slugify(t_val), t_pg, t_val, t_bb)
    if title_ar:
        _add("Title AR", title_ar[0], title_ar[1], title_ar[0], title_ar[2])
    if heading_en:
        _add("Heading EN", heading_en[0], heading_en[1], heading_en[0], heading_en[2])
    if heading_ar:
        _add("Heading AR", heading_ar[0], heading_ar[1], heading_ar[0], heading_ar[2])
    if colors:
        _add("Color Name EN", colors[0][0], colors[0][1], ", ".join(c[0] for c in colors), colors[0][2])
        _add("Colors", ", ".join(c[0] for c in colors), colors[0][1], ", ".join(c[0] for c in colors), colors[0][2])

    # Build clean verbatim overview descriptions (EN & AR) including Exterior/Interior/Safety/Infotainment points.
    overview_en_parts = []
    if title_en:
        overview_en_parts.append(title_en[0])
    if subtitle_en:
        overview_en_parts.append(subtitle_en)
    fe = entry_by_low.get("fuel economy")
    if fe:
        overview_en_parts.append(f"Fuel Economy: {fe.value}")
    for sec_key in ("Exterior", "Interior", "Safety", "Infotainment"):
        sec_e = entry_by_low.get(sec_key.lower())
        if sec_e:
            overview_en_parts.append(f"\n{sec_key}:\n{sec_e.value}")
    if overview_en_parts:
        ov_en = "\n".join(overview_en_parts).strip()
        _add("Overview Description EN", ov_en, title_en[1] if title_en else 1, ov_en[:240])

    overview_ar_parts = []
    if title_ar:
        overview_ar_parts.append(title_ar[0])
    if subtitle_ar:
        overview_ar_parts.append(subtitle_ar)
    for ar_label, sec_key in (
        ("التجهيزات الخارجية", "exterior ar"),
        ("التجهيزات الداخلية", "interior ar"),
        ("نواحي السلامة", "safety ar"),
        ("نظام الترفية والمعلومات", "infotainment ar"),
    ):
        sec_e = entry_by_low.get(sec_key)
        if sec_e:
            overview_ar_parts.append(f"\n{ar_label}:\n{sec_e.value}")
    if overview_ar_parts:
        ov_ar = "\n".join(overview_ar_parts).strip()
        _add("Overview Description AR", ov_ar, title_ar[1] if title_ar else 1, ov_ar[:240])

    # Add dedicated section headings, concise sub-headings (real PDF bullet summaries),
    # and combined Exterior & Interior descriptions for CMS feature-section forms.
    def _first_points_line(raw_bullets: str, limit: int = 2) -> str:
        items = [ln.lstrip("• ").strip() for ln in raw_bullets.splitlines() if ln.strip()]
        return " | ".join(items[:limit])

    ext_en = entry_by_low.get("exterior")
    int_en = entry_by_low.get("interior")
    saf_en = entry_by_low.get("safety")
    inf_en = entry_by_low.get("infotainment")
    ext_ar = entry_by_low.get("exterior ar")
    int_ar = entry_by_low.get("interior ar")
    saf_ar = entry_by_low.get("safety ar")
    inf_ar = entry_by_low.get("infotainment ar")

    for entry_obj, h_key, h_val, sub_key in (
        (ext_en, "Exterior Heading EN", "Exterior", "Exterior Heading Sub EN"),
        (int_en, "Interior Heading EN", "Interior", "Interior Heading Sub EN"),
        (saf_en, "Safety Heading EN", "Safety", "Safety Heading Sub EN"),
        (inf_en, "Infotainment Heading EN", "Infotainment", "Infotainment Heading Sub EN"),
        (ext_ar, "Exterior Heading AR", "التجهيزات الخارجية", "Exterior Heading Sub AR"),
        (int_ar, "Interior Heading AR", "التجهيزات الداخلية", "Interior Heading Sub AR"),
        (saf_ar, "Safety Heading AR", "نواحي السلامة", "Safety Heading Sub AR"),
        (inf_ar, "Infotainment Heading AR", "نظام الترفية والمعلومات", "Infotainment Heading Sub AR"),
    ):
        if entry_obj:
            _add(h_key, h_val, entry_obj.source.page_number, h_val, entry_obj.source.bbox)
            sub_val = _first_points_line(entry_obj.value, limit=2)
            if sub_val:
                _add(sub_key, sub_val, entry_obj.source.page_number, sub_val, entry_obj.source.bbox)

    if ext_en or int_en:
        pg = (ext_en or int_en).source.page_number  # type: ignore[union-attr]
        bb = (ext_en or int_en).source.bbox  # type: ignore[union-attr]
        _add("Exterior Interior Heading EN", "Exterior & Interior", pg, "Exterior & Interior", bb)
        combo_sub_parts = [
            _first_points_line(sec.value, limit=1) for sec in (ext_en, int_en) if sec
        ]
        combo_sub = " | ".join(p for p in combo_sub_parts if p)
        if combo_sub:
            _add("Exterior Interior Heading Sub EN", combo_sub, pg, combo_sub, bb)
        combo_desc_parts = []
        if ext_en:
            combo_desc_parts.append(f"Exterior:\n{ext_en.value}")
        if int_en:
            combo_desc_parts.append(f"Interior:\n{int_en.value}")
        combo_desc = "\n\n".join(combo_desc_parts)
        _add("Exterior Interior Description EN", combo_desc, pg, combo_desc[:240], bb)

    if ext_ar or int_ar:
        pg = (ext_ar or int_ar).source.page_number  # type: ignore[union-attr]
        bb = (ext_ar or int_ar).source.bbox  # type: ignore[union-attr]
        _add("Exterior Interior Heading AR", "التجهيزات الخارجية والداخلية", pg, "التجهيزات الخارجية والداخلية", bb)
        combo_sub_ar_parts = [
            _first_points_line(sec.value, limit=1) for sec in (ext_ar, int_ar) if sec
        ]
        combo_sub_ar = " | ".join(p for p in combo_sub_ar_parts if p)
        if combo_sub_ar:
            _add("Exterior Interior Heading Sub AR", combo_sub_ar, pg, combo_sub_ar, bb)
        combo_desc_ar_parts = []
        if ext_ar:
            combo_desc_ar_parts.append(f"التجهيزات الخارجية:\n{ext_ar.value}")
        if int_ar:
            combo_desc_ar_parts.append(f"التجهيزات الداخلية:\n{int_ar.value}")
        combo_desc_ar = "\n\n".join(combo_desc_ar_parts)
        _add("Exterior Interior Description AR", combo_desc_ar, pg, combo_desc_ar[:240], bb)

    return extras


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
    img = Image.frombytes("RGB", (int(pix.width), int(pix.height)), pix.samples)

    scale_x = float(page.rect.width) / max(1, pix.width)
    scale_y = float(page.rect.height) / max(1, pix.height)

    try:
        result = winocr.recognize_pil_sync(img, lang=lang)
    except Exception as exc:
        return [], f"OCR failed on page {page_number}: {exc}"

    raw_lines = result.get("lines", []) if isinstance(result, dict) else []
    lines = raw_lines if isinstance(raw_lines, list) else []
    if not lines:
        return [], None

    ocr_lines: list[tuple[str, Optional[BoundingBox], Optional[float]]] = []
    for line in lines:
        if not isinstance(line, dict):
            continue
        text = str(line.get("text", "")).strip()
        if not text:
            continue

        raw_words = line.get("words", [])
        words = raw_words if isinstance(raw_words, list) else []
        bbox: Optional[BoundingBox] = None
        if words:
            xs0: list[float] = []
            ys0: list[float] = []
            xs1: list[float] = []
            ys1: list[float] = []
            for word in words:
                if not isinstance(word, dict):
                    continue
                rect = word.get("bounding_rect")
                if isinstance(rect, dict) and {"x", "y", "width", "height"} <= rect.keys():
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
        all_pages_lines: list[tuple[int, list[tuple[str, Optional[BoundingBox]]]]] = []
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

            # Extract next-line Key:\nValue pairs (common in designed brochures & spec sheets).
            page_entries.extend(_extract_next_line_kv(digital_lines, page_number, "text"))

            # Extract standalone contact URLs/emails and bulleted feature sections.
            existing_keys_lower = {e.key.lower() for e in page_entries}
            page_entries.extend(
                _extract_sections_and_contacts(
                    digital_lines, page_number, "text", existing_keys_lower
                )
            )

            # Capture exact "Excellent Fuel Economy <val>" style single-line metrics.
            for text, bbox in digital_lines:
                fe_match = re.search(
                    r"(Fuel Economy)\s+([0-9]+(?:[.,][0-9]+)?\s*[A-Za-z/]+\*?)",
                    text,
                    re.IGNORECASE,
                )
                if fe_match:
                    page_entries.append(
                        ExtractedEntry(
                            key="Fuel Economy",
                            value=fe_match.group(2).strip(),
                            source=SourceEvidence(
                                page_number=page_number,
                                method="text",
                                snippet=text,
                                bbox=bbox,
                                confidence=1.0,
                            ),
                        )
                    )

            # Extract contact details (phone, LinkedIn, GitHub), mid-line KV, and resume sections.
            page_entries.extend(
                _extract_unstructured_and_resume_entities(
                    digital_lines, page_number, "text", page_entries
                )
            )

            ocr_applied = False
            ocr_error: Optional[str] = None
            ocr_text_lines: list[str] = []

            should_ocr = enable_ocr and (force_ocr or digital_char_count < min_chars)
            if should_ocr:
                ocr_results, ocr_error = _run_ocr_on_page(page, page_number, dpi)
                if ocr_results:
                    ocr_applied = True
                    ocr_pages.append(page_number)
                    ocr_pairs: list[tuple[str, Optional[BoundingBox]]] = []
                    for text, bbox, conf in ocr_results:
                        ocr_text_lines.append(text)
                        ocr_pairs.append((text, bbox))
                        entry = _extract_kv_from_line(text, page_number, "ocr", bbox, conf)
                        if entry:
                            page_entries.append(entry)
                    page_entries.extend(_extract_next_line_kv(ocr_pairs, page_number, "ocr"))
                    page_entries.extend(
                        _extract_sections_and_contacts(
                            ocr_pairs, page_number, "ocr", {e.key.lower() for e in page_entries}
                        )
                    )
                    page_entries.extend(
                        _extract_unstructured_and_resume_entities(
                            ocr_pairs, page_number, "ocr", page_entries
                        )
                    )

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

            all_pages_lines.append((page_number, digital_lines))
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

        brochure_entries = _extract_product_brochure_entities(all_pages_lines, all_entries)
        if brochure_entries:
            all_entries.extend(brochure_entries)
            for be in brochure_entries:
                idx = be.source.page_number - 1
                if 0 <= idx < len(pages):
                    pages[idx].entries.append(be)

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
