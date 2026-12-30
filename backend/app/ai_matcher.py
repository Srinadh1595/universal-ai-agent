from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime, timezone
from difflib import SequenceMatcher
from functools import lru_cache
from typing import Any, Optional

import httpx

from app.ai_schemas import (
    ConfidenceLevel,
    EngineUsed,
    FieldCandidate,
    FieldInterpretation,
    FieldMatch,
    MatchResponse,
    MatchStatus,
    MatchSummary,
)
from app.pdf_schemas import DocumentExtraction, ExtractedEntry
from app.schemas import FieldInfo, PageObservation

logger = logging.getLogger("universal-ai-agent.ai")

# Canonical semantic roles mapped to normalized synonyms / phrases.
SEMANTIC_SYNONYMS: dict[str, tuple[str, ...]] = {
    "full_name": (
        "full name",
        "fullname",
        "applicant name",
        "candidate name",
        "employee name",
        "customer name",
        "contact name",
        "your name",
        "name",
    ),
    "first_name": ("first name", "firstname", "fname", "given name", "forename"),
    "last_name": ("last name", "lastname", "lname", "surname", "family name"),
    "email": ("email", "e mail", "email address", "mail id", "work email", "contact email"),
    "phone": (
        "phone",
        "phone number",
        "telephone",
        "tel",
        "mobile",
        "mobile number",
        "cell",
        "contact number",
        "whatsapp",
    ),
    "date_of_birth": ("date of birth", "dob", "birth date", "birthdate", "birthday"),
    "address": (
        "address",
        "street address",
        "mailing address",
        "residential address",
        "home address",
        "address line",
        "address line 1",
    ),
    "city": ("city", "town", "locality", "place", "current city"),
    "state": ("state", "province", "region", "county"),
    "postal_code": ("postal code", "zip", "zip code", "zipcode", "pin code", "pincode", "postcode"),
    "country": ("country", "nation", "nationality"),
    "location": ("location", "current location"),
    "company": ("company", "company name", "organization", "organisation", "employer", "business name", "current company"),
    "job_title": ("job title", "position", "role", "designation", "occupation", "current role", "current title"),
    "linkedin": ("linkedin", "linkedin url", "linkedin profile"),
    "github": ("github", "github url", "github profile"),
    "skills": ("skills", "technical skills", "key skills", "core skills"),
    "education": ("education", "degree", "qualification", "highest qualification"),
    "university": ("university", "college", "school", "institution", "institute"),
    "cgpa": ("cgpa", "gpa", "grade", "percentage"),
    "department": ("department", "dept", "division", "team"),
    "experience_years": (
        "years of experience",
        "years experience",
        "total experience",
        "work experience",
        "experience",
    ),
    "age": ("age",),
    "start_date": ("available start date", "start date", "joining date", "date of joining"),
    "invoice_number": (
        "invoice number",
        "invoice no",
        "invoice id",
        "inv no",
        "bill number",
        "receipt number",
        "reference id",
        "reference number",
        "ref no",
        "po number",
    ),
    "invoice_date": ("invoice date", "bill date", "issue date", "issued date"),
    "due_date": ("due date", "payment due", "expiry date", "expiration date", "valid until"),
    "total_amount": (
        "total amount",
        "grand total",
        "amount due",
        "invoice total",
        "total",
        "payable amount",
        "subtotal",
        "amount",
    ),
    "tax_id": ("tax id", "vat", "vat number", "gst", "gstin", "tin", "ein", "pan"),
    "website": ("website", "web site", "url", "portfolio", "linkedin", "canonical", "homepage"),
    "date": ("date", "post date", "submitted date", "application date"),
    "notes": (
        "notes",
        "additional notes",
        "comments",
        "remarks",
        "description",
        "summary",
        "bio",
        "about",
        "about me",
        "rich summary",
        "cover letter",
        "objective",
        "career objective",
        "profile",
    ),
    "title": (
        "title",
        "title en",
        "vehicle name",
        "vehicle name en",
        "product name",
        "product name en",
        "model",
        "model name",
        "subject",
        "meta title",
        "og title",
    ),
    "title_ar": ("title ar", "arabic title", "vehicle name ar", "product name ar"),
    "heading_en": ("heading", "heading en", "details page heading en", "overview heading en", "page heading", "tagline"),
    "heading_ar": ("heading ar", "details page heading ar", "overview heading ar"),
    "exterior_interior_heading_en": ("exterior interior heading en",),
    "exterior_interior_heading_ar": ("exterior interior heading ar",),
    "exterior_interior_sub_en": ("exterior interior heading sub en",),
    "exterior_interior_sub_ar": ("exterior interior heading sub ar",),
    "exterior_interior_description_en": ("exterior interior description en",),
    "exterior_interior_description_ar": ("exterior interior description ar",),
    "exterior_heading_en": ("exterior heading en",),
    "exterior_heading_ar": ("exterior heading ar",),
    "exterior_sub_en": ("exterior heading sub en",),
    "exterior_sub_ar": ("exterior heading sub ar",),
    "interior_heading_en": ("interior heading en",),
    "interior_heading_ar": ("interior heading ar",),
    "interior_sub_en": ("interior heading sub en",),
    "interior_sub_ar": ("interior heading sub ar",),
    "safety_heading_en": ("safety heading en",),
    "safety_heading_ar": ("safety heading ar",),
    "safety_sub_en": ("safety heading sub en",),
    "safety_sub_ar": ("safety heading sub ar",),
    "infotainment_heading_en": ("infotainment heading en",),
    "infotainment_heading_ar": ("infotainment heading ar",),
    "infotainment_sub_en": ("infotainment heading sub en",),
    "infotainment_sub_ar": ("infotainment heading sub ar",),
    "overview_description_en": ("overview description en", "overview description", "product description"),
    "overview_description_ar": ("overview description ar",),
    "length_en": ("vehicle length en", "length en", "length"),
    "length_ar": ("vehicle length ar", "length ar"),
    "width_en": ("vehicle width en", "width en", "width"),
    "width_ar": ("vehicle width ar", "width ar"),
    "height_en": ("vehicle height en", "height en", "height"),
    "height_ar": ("vehicle height ar", "height ar"),
    "wheelbase_en": ("vehicle wheelbase en", "wheelbase en", "wheelbase"),
    "wheelbase_ar": ("vehicle wheelbase ar", "wheelbase ar"),
    "spec_1_text_en": ("specification text 1 en", "spec 1 text en"),
    "spec_1_value_en": ("specification value 1 en", "spec 1 value en"),
    "spec_1_unit_en": ("specification unit 1 en", "spec 1 unit en"),
    "spec_2_text_en": ("specification text 2 en", "spec 2 text en"),
    "spec_2_value_en": ("specification value 2 en", "spec 2 value en"),
    "spec_2_unit_en": ("specification unit 2 en", "spec 2 unit en"),
    "spec_3_text_en": ("specification text 3 en", "spec 3 text en"),
    "spec_3_value_en": ("specification value 3 en", "spec 3 value en"),
    "spec_3_unit_en": ("specification unit 3 en", "spec 3 unit en"),
    "spec_1_text_ar": ("specification text 1 ar", "spec 1 text ar"),
    "spec_1_value_ar": ("specification value 1 ar", "spec 1 value ar"),
    "spec_1_unit_ar": ("specification unit 1 ar", "spec 1 unit ar"),
    "spec_2_text_ar": ("specification text 2 ar", "spec 2 text ar"),
    "spec_2_value_ar": ("specification value 2 ar", "spec 2 value ar"),
    "spec_2_unit_ar": ("specification unit 2 ar", "spec 2 unit ar"),
    "spec_3_text_ar": ("specification text 3 ar", "spec 3 text ar"),
    "spec_3_value_ar": ("specification value 3 ar", "spec 3 value ar"),
    "spec_3_unit_ar": ("specification unit 3 ar", "spec 3 unit ar"),
    "color_name_en": ("color name en", "color name", "colour name"),
    "color_name_ar": ("color name ar", "colour name ar"),
    "color_code": ("color code", "colour code", "hex code"),
    "technology_heading": ("technology heading", "technology heading sub"),
    "exterior_en": ("exterior", "exterior en", "exterior features", "exterior features en"),
    "exterior_ar": ("exterior ar", "exterior features ar", "التجهيزات الخارجية"),
    "interior_en": ("interior", "interior en", "interior features", "interior features en"),
    "interior_ar": ("interior ar", "interior features ar", "التجهيزات الداخلية"),
    "safety_en": ("safety", "safety en", "safety features", "safety features en"),
    "safety_ar": ("safety ar", "safety features ar", "نواحي السلامة"),
    "infotainment_en": ("infotainment", "infotainment en", "infotainment features", "infotainment features en"),
    "infotainment_ar": ("infotainment ar", "infotainment features ar", "نظام الترفية والمعلومات", "نظام الترفيه والمعلومات"),
    "slug": ("slug", "url slug", "permalink"),
    "meta_description": ("meta description", "og description", "seo description", "short description"),
    "meta_keywords": ("meta keywords", "keywords", "tags"),
    "registration_number": ("c r no", "cr no", "registration number", "company registration", "license no"),
    "engine": ("engine", "محرك"),
    "power": ("power", "القوة"),
    "torque": ("torque", "العزم"),
    "transmission": ("transmission", "ناقل الحركة"),
    "drive_type": ("drive type", "نوع الدفع"),
    "dimensions": ("dimensions", "الأبعاد"),
    "wheelbase": ("wheelbase", "قاعدة العجلات"),
    "ground_clearance": ("ground clearance", "الإرتفاع الأدنى عن سطح الأرض"),
    "fuel_tank": ("fuel tank", "سعة خزان الوقود"),
    "fuel_economy": ("fuel economy", "mileage"),
    "gender": ("gender", "sex"),
    "id_number": ("id number", "id card number", "passport number", "license number", "national id"),
    "loyalty_number": ("loyalty card number", "membership number", "member id"),
    "status": ("status", "state of application"),
    "terms": ("terms", "accept terms", "agree", "agreement", "consent"),
    "contact_method": ("preferred contact method", "contact method", "contact preference"),
}

STOP_WORDS = frozenset({"the", "a", "an", "of", "for", "your", "please", "enter", "select", "required"})

DOC_TYPE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "invoice": ("invoice", "bill to", "subtotal", "total amount", "amount due", "vat", "gst", "tax"),
    "resume": ("experience", "education", "skills", "summary", "curriculum vitae", "resume", "employment"),
    "identity_document": ("passport", "date of birth", "national id", "license", "citizenship", "dob"),
    "application_form": ("applicant", "application", "candidate", "available start date", "terms"),
    "contract": ("agreement", "party", "effective date", "hereby", "signature", "terms and conditions"),
}

EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
URL_PATTERN = re.compile(r"^https?://\S+$", re.IGNORECASE)
NUMBER_PATTERN = re.compile(r"^[\$\€\£\s,+-]*\d+(?:[.,]\d+)?\s*%?$")
DATE_PATTERN = re.compile(
    r"^(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4}|[A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4})$"
)
PHONE_DIGITS_PATTERN = re.compile(r"\d")


def get_ai_status() -> dict[str, Any]:
    """Report Phase 3 AI matcher status without exposing any API secrets."""
    has_gemini_key = bool(os.getenv("GEMINI_API_KEY", "").strip())
    model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash"
    return {
        "deterministic_matcher": "ready",
        "llm_provider": "gemini" if has_gemini_key else None,
        "llm_configured": has_gemini_key,
        "llm_model": model if has_gemini_key else None,
    }


@lru_cache(maxsize=4096)
def _normalize_phrase(text: str) -> str:
    """Normalize snake_case, camelCase, kebab-case, and punctuation into lowercase tokens."""
    if not text:
        return ""
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    spaced = re.sub(r"\([^)]*\)", " ", spaced)  # Drop helper tags like (Read-Only)
    spaced = re.sub(r"[^A-Za-z0-9\u0600-\u06FF]+", " ", spaced).lower()
    return re.sub(r"\s+", " ", spaced).strip()


def _tokenize(text: str) -> frozenset[str]:
    norm = _normalize_phrase(text)
    return frozenset(tok for tok in norm.split() if tok and tok not in STOP_WORDS)


# Precompute normalized synonym strings & token sets once at import time.
_PRECOMPUTED_SYNONYMS: tuple[tuple[str, tuple[tuple[str, frozenset[str]], ...]], ...] = tuple(
    (
        role,
        tuple((_normalize_phrase(syn), _tokenize(syn)) for syn in synonyms if _normalize_phrase(syn)),
    )
    for role, synonyms in SEMANTIC_SYNONYMS.items()
)

# Fast O(1) exact lookup map for normalized synonyms -> role.
_EXACT_SYNONYM_ROLE: dict[str, str] = {}
for _role, _syn_list in _PRECOMPUTED_SYNONYMS:
    for _syn_norm, _ in _syn_list:
        _EXACT_SYNONYM_ROLE.setdefault(_syn_norm, _role)


@lru_cache(maxsize=2048)
def _detect_semantic_role(*candidates: str) -> str:
    """Map one or more field names/labels to a canonical semantic role."""
    best_role = "unknown"
    best_score = 0.0

    for raw in candidates:
        norm = _normalize_phrase(raw)
        if not norm:
            continue
        exact_hit = _EXACT_SYNONYM_ROLE.get(norm)
        if exact_hit:
            return exact_hit

        tokens = _tokenize(norm)
        norm_len = len(norm)

        for role, syn_list in _PRECOMPUTED_SYNONYMS:
            for syn_norm, syn_tokens in syn_list:
                if syn_tokens and syn_tokens.issubset(tokens):
                    score = 0.85 + (len(syn_tokens) / max(1, len(tokens))) * 0.14
                    if score > best_score:
                        best_score = score
                        best_role = role
                elif norm_len >= 3 and len(syn_norm) >= 3 and abs(norm_len - len(syn_norm)) <= 3:
                    ratio = SequenceMatcher(None, norm, syn_norm).ratio()
                    if ratio >= 0.86 and ratio > best_score:
                        best_score = ratio
                        best_role = role

    return best_role


def _infer_expected_format(field: FieldInfo, role: str) -> str:
    ft = field.field_type.lower()
    if ft in {"email", "url", "number", "date", "time", "datetime-local"}:
        return ft if ft != "datetime-local" else "datetime"
    if ft == "tel":
        return "phone"
    if ft in {"select", "select-multiple"}:
        return "option"
    if ft in {"checkbox", "radio"}:
        return "boolean"
    if role == "email":
        return "email"
    if role == "website":
        return "url"
    if role in {"date_of_birth", "start_date", "invoice_date", "due_date", "date"}:
        return "date"
    if role == "phone":
        return "phone"
    if role in {"experience_years", "total_amount"}:
        return "number"
    return "text"


def interpret_field(field: FieldInfo) -> FieldInterpretation:
    """Dynamically interpret a webpage form field's role, format, and actionability."""
    # Prefer semantic label first, then field_id, then placeholder.
    role = _detect_semantic_role(field.label, field.field_id, field.placeholder or "")
    # Narrow generic "name" fallback when field_type gives stronger signal.
    if role == "unknown" and field.field_type == "email":
        role = "email"
    elif role == "unknown" and field.field_type == "tel":
        role = "phone"
    elif role == "unknown" and field.field_type == "url":
        role = "website"
    elif role == "unknown" and field.field_type == "date":
        role = "date"

    actionable = not field.disabled and not field.readonly and field.visible
    return FieldInterpretation(
        field_id=field.field_id,
        label=field.label,
        field_type=field.field_type,
        semantic_role=role,
        required=field.required,
        actionable=actionable,
        expected_format=_infer_expected_format(field, role),
    )


def classify_document_type(document: DocumentExtraction) -> str:
    """Classify the uploaded PDF type based on extracted text and key names."""
    haystack = " ".join(
        [
            document.filename,
            " ".join(entry.key for entry in document.all_entries),
            document.full_text[:4000],
        ]
    ).lower()

    best_type = "general_document"
    best_hits = 0
    for doc_type, keywords in DOC_TYPE_KEYWORDS.items():
        hits = sum(1 for kw in keywords if kw in haystack)
        if hits > best_hits:
            best_hits = hits
            best_type = doc_type
    return best_type if best_hits >= 2 else "general_document"


def _format_compatibility(value: str, expected_format: Optional[str]) -> tuple[float, str]:
    """Return a small score adjustment and explanation based on value format compatibility."""
    v = value.strip()
    if not expected_format or expected_format in {"text", "option", "boolean"}:
        return 0.0, ""

    if expected_format == "email":
        return (0.05, "valid email format") if EMAIL_PATTERN.match(v) else (-0.45, "not an email")
    if expected_format == "url":
        return (0.05, "valid URL format") if URL_PATTERN.match(v) else (-0.35, "not a URL")
    if expected_format == "date":
        return (0.05, "date format matches") if DATE_PATTERN.match(v) else (-0.30, "not a date")
    if expected_format == "number":
        return (0.04, "numeric format") if NUMBER_PATTERN.match(v) else (-0.35, "not numeric")
    if expected_format == "phone":
        digits = len(PHONE_DIGITS_PATTERN.findall(v))
        return (0.04, "phone format") if 7 <= digits <= 15 else (-0.30, "not a phone number")
    return 0.0, ""


def _match_select_option(value: str, options: list[str]) -> Optional[str]:
    """Match a verbatim PDF value to one of a dropdown's exact option labels."""
    if not options:
        return None
    norm_val = _normalize_phrase(value)
    if not norm_val:
        return None

    for opt in options:
        if _normalize_phrase(opt) == norm_val:
            return opt

    # Safe prefix/abbreviation match (e.g. "eng" -> "Engineering") when unambiguous.
    prefix_hits = [
        opt for opt in options
        if _normalize_phrase(opt).startswith(norm_val) or norm_val.startswith(_normalize_phrase(opt))
    ]
    if len(prefix_hits) == 1 and len(norm_val) >= 3:
        return prefix_hits[0]

    best_opt: Optional[str] = None
    best_ratio = 0.0
    second_ratio = 0.0
    for opt in options:
        ratio = SequenceMatcher(None, norm_val, _normalize_phrase(opt)).ratio()
        if ratio > best_ratio:
            second_ratio = best_ratio
            best_ratio = ratio
            best_opt = opt
        elif ratio > second_ratio:
            second_ratio = ratio

    if best_opt and best_ratio >= 0.80 and (best_ratio - second_ratio) >= 0.08:
        return best_opt
    return None


def _score_entry_for_field(
    field: FieldInfo,
    interp: FieldInterpretation,
    entry: ExtractedEntry,
) -> tuple[float, str]:
    """Compute a deterministic semantic match score [0..1] and human-readable reason."""
    field_norm = _normalize_phrase(field.label)
    id_norm = _normalize_phrase(field.field_id)
    key_norm = _normalize_phrase(entry.key)
    entry_role = _detect_semantic_role(entry.key)

    score = 0.0
    reasons: list[str] = []

    if field_norm and key_norm and field_norm == key_norm:
        score = 0.96
        reasons.append("exact label match")
    elif id_norm and key_norm and id_norm == key_norm:
        score = 0.93
        reasons.append("exact field_id match")
    elif (
        interp.semantic_role != "unknown"
        and entry_role != "unknown"
        and interp.semantic_role == entry_role
    ):
        score = 0.88
        reasons.append(f"semantic role match ({interp.semantic_role})")
    else:
        field_tokens = _tokenize(field.label) | _tokenize(field.field_id)
        key_tokens = _tokenize(entry.key)
        token_score = 0.0
        if field_tokens and key_tokens:
            overlap = field_tokens & key_tokens
            if overlap:
                union = field_tokens | key_tokens
                jaccard = len(overlap) / len(union)
                contain = len(overlap) / min(len(field_tokens), len(key_tokens))
                token_score = (0.55 * jaccard) + (0.45 * contain)

        fuzzy = max(
            SequenceMatcher(None, field_norm, key_norm).ratio() if field_norm and key_norm else 0.0,
            SequenceMatcher(None, id_norm, key_norm).ratio() if id_norm and key_norm else 0.0,
        )
        score = max(token_score * 0.85, fuzzy * 0.82)
        if score >= 0.45:
            reasons.append("lexical/fuzzy label similarity")

    # Safety: never map free-text values (e.g. an email address) onto a radio/checkbox choice.
    if field.field_type in {"radio", "checkbox"}:
        val_norm = _normalize_phrase(entry.value)
        label_norm = _normalize_phrase(field.label)
        if not val_norm or val_norm not in {label_norm, "yes", "true", "on", "checked", "agree", "accepted"}:
            if interp.semantic_role not in {"terms", "contact_method", "gender"} or EMAIL_PATTERN.match(entry.value):
                return 0.0, "radio/checkbox requires explicit matching option"

    # Language suffix affinity: keep _en fields with English values and _ar fields with Arabic values.
    field_tokens_all = _normalize_phrase(f"{field.field_id} {field.label}").split()
    wants_ar = "ar" in field_tokens_all or "arabic" in field_tokens_all
    wants_en = "en" in field_tokens_all or "english" in field_tokens_all
    val_has_ar = any("\u0600" <= ch <= "\u06ff" for ch in entry.value)
    if wants_ar and not val_has_ar and score > 0:
        score = max(0.0, score - 0.55)
        reasons.append("non-Arabic value for Arabic field")
    elif wants_en and val_has_ar and score > 0:
        score = max(0.0, score - 0.55)
        reasons.append("Arabic value for English field")

    # Guard against placing a full name blindly into first_name or last_name.
    if (
        interp.semantic_role in {"first_name", "last_name"}
        and entry_role == "full_name"
        and len(entry.value.split()) >= 2
    ):
        score = min(score, 0.48)
        reasons.append("PDF has full_name rather than split name")

    # Small bonus for digital text/table over OCR.
    if score >= 0.45 and entry.source.method in {"text", "table"}:
        score += 0.02

    fmt_delta, fmt_note = _format_compatibility(entry.value, interp.expected_format)
    if fmt_note and score >= 0.35:
        score += fmt_delta
        reasons.append(fmt_note)

    clamped = round(max(0.0, min(1.0, score)), 4)
    return clamped, "; ".join(reasons) or "low similarity"


def _confidence_level(score: float) -> ConfidenceLevel:
    if score >= 0.85:
        return "high"
    if score >= 0.60:
        return "medium"
    if score > 0.0:
        return "low"
    return "none"


def _dedupe_candidates(candidates: list[FieldCandidate]) -> list[FieldCandidate]:
    """Collapse duplicate identical values, keeping the highest-scored / digital evidence."""
    best_by_value: dict[str, FieldCandidate] = {}
    for cand in candidates:
        norm_val = re.sub(r"\s+", " ", cand.value).strip().lower()
        existing = best_by_value.get(norm_val)
        if existing is None:
            best_by_value[norm_val] = cand
            continue
        existing_digital = existing.source.method in {"text", "table"}
        cand_digital = cand.source.method in {"text", "table"}
        if cand.score > existing.score or (cand.score == existing.score and cand_digital and not existing_digital):
            best_by_value[norm_val] = cand
    return sorted(best_by_value.values(), key=lambda c: c.score, reverse=True)


def _try_gemini_matching(
    document: DocumentExtraction,
    fields: list[FieldInfo],
    interpretations: list[FieldInterpretation],
) -> tuple[Optional[dict[str, dict[str, Any]]], Optional[str]]:
    """Optionally ask Gemini API to pick matching entry indices without modifying PDF values."""
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None, "GEMINI_API_KEY not configured; used deterministic semantic matcher."

    if not document.all_entries or not fields:
        return None, None

    model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash"
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    field_payload = [
        {
            "field_id": f.field_id,
            "label": f.label,
            "field_type": f.field_type,
            "semantic_role": interp.semantic_role,
            "options": f.options[:30],
        }
        for f, interp in zip(fields, interpretations)
        if interp.actionable
    ]
    entry_payload = [
        {
            "index": idx,
            "key": entry.key,
            "value": entry.value,
            "page": entry.source.page_number,
        }
        for idx, entry in enumerate(document.all_entries[:150])
    ]

    prompt = (
        "Match each web form field to at most one PDF entry index.\n"
        "Rules: Return ONLY valid JSON with key 'matches' mapping field_id to "
        "{'entry_index': int or null, 'confidence': float 0..1, 'reason': string}. "
        "Do NOT invent values or return any text outside JSON.\n"
        f"FIELDS: {json.dumps(field_payload)}\n"
        f"PDF_ENTRIES: {json.dumps(entry_payload)}"
    )

    try:
        with httpx.Client(timeout=20.0) as client:
            resp = client.post(
                url,
                headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {"responseMimeType": "application/json", "temperature": 0.0},
                },
            )
            resp.raise_for_status()
            data = resp.json()
        raw_text = data["candidates"][0]["content"]["parts"][0]["text"]
        parsed = json.loads(raw_text)
        matches = parsed.get("matches")
        if not isinstance(matches, dict):
            return None, "Gemini response missing 'matches' object; fell back to semantic matcher."
        return matches, None
    except Exception as exc:
        logger.warning("Gemini matching fallback triggered: %s", type(exc).__name__)
        return None, f"Gemini request failed ({type(exc).__name__}); fell back to semantic matcher."


def match_document_to_form(
    document: DocumentExtraction,
    observation: PageObservation,
    use_llm: bool = True,
    min_confidence: float = 0.45,
    ambiguity_margin: float = 0.10,
) -> MatchResponse:
    """Match Phase 2 PDF entries to Phase 1 observed webpage fields with evidence & ambiguity checks."""
    interpretations = [interpret_field(field) for field in observation.fields]
    doc_type = classify_document_type(document)

    engine_used: EngineUsed = "semantic-hybrid"
    llm_fallback_reason: Optional[str] = None
    llm_suggestions: Optional[dict[str, dict[str, Any]]] = None

    if use_llm:
        llm_suggestions, llm_fallback_reason = _try_gemini_matching(
            document, observation.fields, interpretations
        )
        if llm_suggestions is not None:
            engine_used = "gemini+semantic"

    used_entry_keys: set[tuple[str, str, int]] = set()
    matches: list[FieldMatch] = []

    for field, interp in zip(observation.fields, interpretations):
        if field.disabled:
            matches.append(
                FieldMatch(
                    field_id=field.field_id,
                    label=field.label,
                    field_type=field.field_type,
                    semantic_role=interp.semantic_role,
                    required=field.required,
                    status="skipped_disabled",
                    confidence=0.0,
                    confidence_level="none",
                    needs_review=False,
                    reason="Field is disabled on webpage.",
                )
            )
            continue
        if field.readonly:
            matches.append(
                FieldMatch(
                    field_id=field.field_id,
                    label=field.label,
                    field_type=field.field_type,
                    semantic_role=interp.semantic_role,
                    required=field.required,
                    status="skipped_readonly",
                    confidence=0.0,
                    confidence_level="none",
                    needs_review=False,
                    reason="Field is read-only on webpage.",
                )
            )
            continue
        if not field.visible:
            matches.append(
                FieldMatch(
                    field_id=field.field_id,
                    label=field.label,
                    field_type=field.field_type,
                    semantic_role=interp.semantic_role,
                    required=field.required,
                    status="skipped_hidden",
                    confidence=0.0,
                    confidence_level="none",
                    needs_review=False,
                    reason="Field is hidden on webpage.",
                )
            )
            continue

        raw_candidates: list[FieldCandidate] = []
        for entry in document.all_entries:
            score, reason = _score_entry_for_field(field, interp, entry)
            if score >= max(0.25, min_confidence - 0.15):
                raw_candidates.append(
                    FieldCandidate(
                        source_key=entry.key,
                        value=entry.value,
                        score=score,
                        reason=reason,
                        source=entry.source,
                    )
                )

        # Blend optional verified LLM index pick without ever letting LLM invent a value.
        if llm_suggestions and field.field_id in llm_suggestions:
            suggestion = llm_suggestions[field.field_id]
            entry_idx = suggestion.get("entry_index") if isinstance(suggestion, dict) else None
            if isinstance(entry_idx, int) and 0 <= entry_idx < len(document.all_entries):
                chosen = document.all_entries[entry_idx]
                raw_conf = suggestion.get("confidence", 0.7)
                try:
                    llm_score = round(min(1.0, max(0.0, float(raw_conf))), 4)
                except (TypeError, ValueError):
                    llm_score = 0.7
                llm_reason = str(suggestion.get("reason") or "LLM semantic match")[:180]
                raw_candidates.append(
                    FieldCandidate(
                        source_key=chosen.key,
                        value=chosen.value,
                        score=llm_score,
                        reason=f"gemini: {llm_reason}",
                        source=chosen.source,
                    )
                )

        candidates = _dedupe_candidates(raw_candidates)[:5]

        if not candidates or candidates[0].score < min_confidence:
            matches.append(
                FieldMatch(
                    field_id=field.field_id,
                    label=field.label,
                    field_type=field.field_type,
                    semantic_role=interp.semantic_role,
                    required=field.required,
                    status="unmatched",
                    confidence=candidates[0].score if candidates else 0.0,
                    confidence_level="low" if candidates else "none",
                    needs_review=field.required,
                    reason=(
                        "No PDF entry met minimum confidence threshold."
                        if not candidates
                        else f"Top candidate '{candidates[0].source_key}' scored {candidates[0].score:.2f} (< {min_confidence:.2f})."
                    ),
                    candidates=candidates,
                )
            )
            continue

        top = candidates[0]
        # Ambiguity: two distinct values scored closely enough to require user choice.
        # An exact label match (e.g. "Skills" for "Skills") clearly beats a broader role match ("Soft Skills").
        top_is_exact = top.reason.startswith("exact label match")
        runner_is_exact = (
            len(candidates) >= 2 and candidates[1].reason.startswith("exact label match")
        )
        if (
            len(candidates) >= 2
            and not (top_is_exact and not runner_is_exact)
            and (top.score - candidates[1].score) <= ambiguity_margin
        ):
            runner = candidates[1]
            matches.append(
                FieldMatch(
                    field_id=field.field_id,
                    label=field.label,
                    field_type=field.field_type,
                    semantic_role=interp.semantic_role,
                    required=field.required,
                    status="ambiguous",
                    source_value=None,
                    selected_value=None,
                    source_key=None,
                    source=None,
                    confidence=top.score,
                    confidence_level=_confidence_level(top.score),
                    needs_review=True,
                    ambiguity_reason=(
                        f"Multiple competing PDF values: '{top.source_key}'={top.value!r} "
                        f"({top.score:.2f}) vs '{runner.source_key}'={runner.value!r} ({runner.score:.2f})."
                    ),
                    reason="Ambiguous match requires user selection.",
                    candidates=candidates,
                )
            )
            continue

        selected_value = top.value
        status: MatchStatus = "matched"
        ambiguity_reason: Optional[str] = None
        conf_level = _confidence_level(top.score)
        needs_review = conf_level != "high"
        reason = top.reason

        if field.field_type in {"select", "select-multiple"} and field.options:
            matched_opt = _match_select_option(top.value, field.options)
            if matched_opt is None:
                status = "ambiguous"
                selected_value = None
                needs_review = True
                ambiguity_reason = (
                    f"PDF value '{top.value}' did not match any dropdown option: {field.options[:8]}"
                )
                reason = "Dropdown option mapping requires user selection."
            else:
                selected_value = matched_opt
                reason = f"{reason}; mapped to dropdown option '{matched_opt}'"

        if status == "matched":
            used_entry_keys.add((top.source_key, top.value, top.source.page_number))

        matches.append(
            FieldMatch(
                field_id=field.field_id,
                label=field.label,
                field_type=field.field_type,
                semantic_role=interp.semantic_role,
                required=field.required,
                status=status,
                selected_value=selected_value,
                source_value=top.value,
                source_key=top.source_key,
                source=top.source,
                confidence=top.score,
                confidence_level=conf_level,
                needs_review=needs_review,
                ambiguity_reason=ambiguity_reason,
                reason=reason,
                candidates=candidates,
            )
        )

    unmatched_pdf_entries = [
        entry
        for entry in document.all_entries
        if (entry.key, entry.value, entry.source.page_number) not in used_entry_keys
    ]

    summary = MatchSummary(
        total_fields=len(matches),
        actionable_fields=sum(1 for i in interpretations if i.actionable),
        matched_count=sum(1 for m in matches if m.status == "matched"),
        ambiguous_count=sum(1 for m in matches if m.status == "ambiguous"),
        unmatched_count=sum(1 for m in matches if m.status == "unmatched"),
        skipped_count=sum(1 for m in matches if m.status.startswith("skipped_")),
        required_unmatched_count=sum(
            1 for m in matches if m.required and m.status in {"unmatched", "ambiguous"}
        ),
        needs_review_count=sum(1 for m in matches if m.needs_review),
    )

    return MatchResponse(
        engine_used=engine_used,
        llm_fallback_reason=llm_fallback_reason,
        document_id=document.document_id,
        filename=document.filename,
        page_domain=observation.page_domain,
        page_url=observation.page_url,
        document_type=doc_type,
        matched_at=datetime.now(timezone.utc).isoformat(),
        summary=summary,
        interpretations=interpretations,
        matches=matches,
        unmatched_pdf_entries=unmatched_pdf_entries,
    )
