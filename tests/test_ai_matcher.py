from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.ai_matcher import classify_document_type  # noqa: E402
from app.main import app  # noqa: E402
from app.pdf_schemas import (  # noqa: E402
    BoundingBox,
    DocumentExtraction,
    ExtractedEntry,
    SourceEvidence,
)

client = TestClient(app)


@pytest.fixture(autouse=True)
def clean_env_and_docs(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCUMENTS_DIR", str(tmp_path))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    yield


def _entry(key: str, value: str, page: int = 1, method: str = "text") -> ExtractedEntry:
    return ExtractedEntry(
        key=key,
        value=value,
        source=SourceEvidence(
            page_number=page,
            method=method,  # type: ignore[arg-type]
            snippet=f"{key}: {value}",
            bbox=BoundingBox(x0=50, y0=100, x1=250, y1=115),
            confidence=1.0 if method != "ocr" else None,
        ),
    )


def _doc(
    entries: list[ExtractedEntry],
    filename: str = "applicant.pdf",
    full_text: str = "",
) -> DocumentExtraction:
    return DocumentExtraction(
        document_id="a" * 32,
        filename=filename,
        file_size_bytes=1024,
        sha256="b" * 64,
        page_count=max((e.source.page_number for e in entries), default=1),
        ocr_pages=[],
        total_tables=0,
        total_entries=len(entries),
        extracted_at="2026-12-30T00:00:00+00:00",
        pages=[],
        all_entries=entries,
        full_text=full_text or "\n".join(e.source.snippet for e in entries),
    )


def _observation(fields: list[dict]) -> dict:
    return {
        "page_title": "Application Portal",
        "page_url": "https://portal.example.com/apply",
        "page_domain": "portal.example.com",
        "fields": fields,
    }


def test_intelligence_status_without_api_key():
    resp = client.get("/api/intelligence/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["deterministic_matcher"] == "ready"
    assert body["llm_configured"] is False
    assert body["llm_provider"] is None


def test_intelligence_status_hides_api_key(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-secret-never-return")
    resp = client.get("/api/intelligence/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["llm_configured"] is True
    assert body["llm_provider"] == "gemini"
    assert "test-secret-never-return" not in resp.text


def test_dynamic_field_interpretation():
    obs = _observation(
        [
            {"field_id": "applicantName", "label": "Full Name *", "tag": "input", "field_type": "text", "required": True},
            {"field_id": "user_email", "label": "E-mail", "tag": "input", "field_type": "email"},
            {"field_id": "dob", "label": "DOB", "tag": "input", "field_type": "date"},
            {"field_id": "mobile_no", "label": "Contact Number", "tag": "input", "field_type": "tel"},
            {"field_id": "dept", "label": "Department", "tag": "select", "field_type": "select", "options": ["Engineering", "Finance"]},
            {"field_id": "legacy", "label": "Legacy ID (Read-Only)", "tag": "input", "field_type": "text", "readonly": True},
        ]
    )
    resp = client.post("/api/intelligence/interpret-fields", json=obs)
    assert resp.status_code == 200
    by_id = {item["field_id"]: item for item in resp.json()}

    assert by_id["applicantName"]["semantic_role"] == "full_name"
    assert by_id["applicantName"]["actionable"] is True
    assert by_id["user_email"]["semantic_role"] == "email"
    assert by_id["user_email"]["expected_format"] == "email"
    assert by_id["dob"]["semantic_role"] == "date_of_birth"
    assert by_id["dob"]["expected_format"] == "date"
    assert by_id["mobile_no"]["semantic_role"] == "phone"
    assert by_id["dept"]["semantic_role"] == "department"
    assert by_id["dept"]["expected_format"] == "option"
    assert by_id["legacy"]["actionable"] is False


def test_document_classification():
    invoice = _doc(
        [_entry("Invoice Number", "INV-100"), _entry("Total Amount", "$450.00"), _entry("VAT", "$45.00")],
        filename="bill.pdf",
        full_text="Invoice Bill To Acme Corp Subtotal $405 VAT $45 Total Amount $450.00",
    )
    resume = _doc(
        [_entry("Full Name", "Jane Doe")],
        filename="cv.pdf",
        full_text="Curriculum Vitae Summary Experience Education Skills",
    )
    general = _doc([_entry("Color", "Blue")], filename="misc.pdf", full_text="Random note")

    assert classify_document_type(invoice) == "invoice"
    assert classify_document_type(resume) == "resume"
    assert classify_document_type(general) == "general_document"


def test_semantic_matching_and_dropdown_mapping():
    doc = _doc(
        [
            _entry("Applicant Name", "Jane Doe", page=1),
            _entry("Email Address", "jane.doe@example.com", page=1),
            _entry("Birth Date", "1994-05-12", page=1),
            _entry("Years Experience", "6", page=2),
            _entry("Department", "eng", page=2),
            _entry("Unused Key", "Extra Info", page=2),
        ],
        full_text="Applicant application candidate terms available start date",
    )
    obs = _observation(
        [
            {"field_id": "full_name", "label": "Full Name *", "tag": "input", "field_type": "text", "required": True},
            {"field_id": "email", "label": "E-mail", "tag": "input", "field_type": "email", "required": True},
            {"field_id": "dob", "label": "Date of Birth", "tag": "input", "field_type": "date"},
            {"field_id": "exp", "label": "Years of Experience", "tag": "input", "field_type": "number"},
            {"field_id": "dept", "label": "Department", "tag": "select", "field_type": "select", "options": ["Engineering", "Operations", "Finance"]},
            {"field_id": "disabled_f", "label": "Disabled Field", "tag": "input", "field_type": "text", "disabled": True},
            {"field_id": "ro_f", "label": "Readonly Field", "tag": "input", "field_type": "text", "readonly": True},
            {"field_id": "hid_f", "label": "Hidden Field", "tag": "input", "field_type": "text", "visible": False},
            {"field_id": "city", "label": "City", "tag": "input", "field_type": "text", "required": True},
        ]
    )

    resp = client.post(
        "/api/intelligence/match",
        json={"document": doc.model_dump(), "observation": obs},
    )
    assert resp.status_code == 200
    body = resp.json()

    assert body["engine_used"] == "semantic-hybrid"
    assert body["llm_fallback_reason"] is not None
    assert body["document_type"] == "application_form"

    by_id = {m["field_id"]: m for m in body["matches"]}

    assert by_id["full_name"]["status"] == "matched"
    assert by_id["full_name"]["selected_value"] == "Jane Doe"
    assert by_id["full_name"]["confidence_level"] == "high"
    assert by_id["full_name"]["needs_review"] is False
    assert by_id["full_name"]["source"]["page_number"] == 1

    assert by_id["email"]["status"] == "matched"
    assert by_id["email"]["selected_value"] == "jane.doe@example.com"
    assert by_id["dob"]["status"] == "matched"
    assert by_id["dob"]["selected_value"] == "1994-05-12"
    assert by_id["exp"]["status"] == "matched"
    assert by_id["exp"]["selected_value"] == "6"

    assert by_id["dept"]["status"] == "matched"
    assert by_id["dept"]["source_value"] == "eng"
    assert by_id["dept"]["selected_value"] == "Engineering"

    assert by_id["disabled_f"]["status"] == "skipped_disabled"
    assert by_id["ro_f"]["status"] == "skipped_readonly"
    assert by_id["hid_f"]["status"] == "skipped_hidden"

    assert by_id["city"]["status"] == "unmatched"
    assert by_id["city"]["needs_review"] is True

    assert body["summary"]["matched_count"] == 5
    assert body["summary"]["skipped_count"] == 3
    assert body["summary"]["unmatched_count"] == 1
    assert body["summary"]["required_unmatched_count"] == 1
    assert any(e["key"] == "Unused Key" for e in body["unmatched_pdf_entries"])


def test_ambiguity_detection_for_competing_values():
    doc = _doc(
        [
            _entry("Work Email", "jane.work@example.com", page=1),
            _entry("Contact Email", "jane.personal@example.com", page=2),
        ]
    )
    obs = _observation(
        [{"field_id": "email", "label": "Email", "tag": "input", "field_type": "email", "required": True}]
    )
    resp = client.post(
        "/api/intelligence/match",
        json={"document": doc.model_dump(), "observation": obs, "use_llm": False},
    )
    assert resp.status_code == 200
    body = resp.json()
    m = body["matches"][0]
    assert m["status"] == "ambiguous"
    assert m["selected_value"] is None
    assert m["needs_review"] is True
    assert len(m["candidates"]) == 2
    assert m["ambiguity_reason"] is not None
    assert body["llm_fallback_reason"] is None


def test_identical_duplicate_values_not_flagged_ambiguous():
    doc = _doc(
        [
            _entry("Full Name", "Jane Doe", page=1, method="text"),
            _entry("Applicant Name", "Jane Doe", page=2, method="ocr"),
        ]
    )
    obs = _observation(
        [{"field_id": "name", "label": "Full Name", "tag": "input", "field_type": "text"}]
    )
    resp = client.post(
        "/api/intelligence/match",
        json={"document": doc.model_dump(), "observation": obs, "use_llm": False},
    )
    assert resp.status_code == 200
    m = resp.json()["matches"][0]
    assert m["status"] == "matched"
    assert m["selected_value"] == "Jane Doe"
    assert m["source"]["page_number"] == 1
    assert m["source"]["method"] == "text"


def test_unmatched_dropdown_option_marks_ambiguous():
    doc = _doc([_entry("Department", "Legal", page=1)])
    obs = _observation(
        [
            {
                "field_id": "dept",
                "label": "Department",
                "tag": "select",
                "field_type": "select",
                "options": ["Engineering", "Operations", "Finance"],
            }
        ]
    )
    resp = client.post(
        "/api/intelligence/match",
        json={"document": doc.model_dump(), "observation": obs, "use_llm": False},
    )
    assert resp.status_code == 200
    m = resp.json()["matches"][0]
    assert m["status"] == "ambiguous"
    assert m["selected_value"] is None
    assert m["source_value"] == "Legal"
    assert m["needs_review"] is True


def test_end_to_end_pdf_upload_then_ai_match():
    import pymupdf

    pdf = pymupdf.open()
    page = pdf.new_page()  # type: ignore  # PyMuPDF attaches dynamically
    page.insert_text((50, 80), "Invoice Number: INV-2026-999")
    page.insert_text((50, 110), "Total Amount: $2,400.00")
    page.insert_text((50, 140), "Email: billing@acme.com")
    pdf_bytes = pdf.tobytes()
    pdf.close()

    up = client.post(
        "/api/documents/upload",
        files={"file": ("invoice.pdf", pdf_bytes, "application/pdf")},
    )
    assert up.status_code == 200
    doc_id = up.json()["document_id"]

    obs = _observation(
        [
            {"field_id": "inv_no", "label": "Invoice No", "tag": "input", "field_type": "text", "required": True},
            {"field_id": "amount", "label": "Total", "tag": "input", "field_type": "text", "required": True},
            {"field_id": "email", "label": "Email", "tag": "input", "field_type": "email"},
        ]
    )
    resp = client.post(
        "/api/intelligence/match",
        json={"document_id": doc_id, "observation": obs, "use_llm": False},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["document_id"] == doc_id
    assert body["document_type"] == "invoice"
    assert body["summary"]["matched_count"] == 3
    by_id = {m["field_id"]: m for m in body["matches"]}
    assert by_id["inv_no"]["selected_value"] == "INV-2026-999"
    assert by_id["amount"]["selected_value"] == "$2,400.00"
    assert by_id["email"]["selected_value"] == "billing@acme.com"


def test_match_request_validation_errors():
    obs = _observation([])
    # Neither document_id nor document
    assert client.post("/api/intelligence/match", json={"observation": obs}).status_code == 422
    # Both document_id and document
    assert (
        client.post(
            "/api/intelligence/match",
            json={"document_id": "a" * 32, "document": _doc([]).model_dump(), "observation": obs},
        ).status_code
        == 422
    )
    # Invalid document_id format
    assert (
        client.post(
            "/api/intelligence/match",
            json={"document_id": "bad-id", "observation": obs},
        ).status_code
        == 400
    )
    # Missing valid document_id
    assert (
        client.post(
            "/api/intelligence/match",
            json={"document_id": "c" * 32, "observation": obs},
        ).status_code
        == 404
    )


def test_age_not_matched_to_years_of_experience():
    doc = _doc([_entry("Age", "32", page=1)])
    obs = _observation(
        [{"field_id": "exp", "label": "Years of Experience", "tag": "input", "field_type": "number"}]
    )
    resp = client.post(
        "/api/intelligence/match",
        json={"document": doc.model_dump(), "observation": obs, "use_llm": False},
    )
    assert resp.status_code == 200
    assert resp.json()["matches"][0]["status"] == "unmatched"


def test_email_radio_button_not_matched_to_email_address():
    doc = _doc([_entry("Email Address", "jane.doe@example.com", page=1)])
    obs = _observation(
        [
            {"field_id": "email", "label": "Email Address", "tag": "input", "field_type": "email"},
            {"field_id": "contact_email", "label": "Email", "tag": "input", "field_type": "radio"},
        ]
    )
    resp = client.post(
        "/api/intelligence/match",
        json={"document": doc.model_dump(), "observation": obs, "use_llm": False},
    )
    assert resp.status_code == 200
    by_id = {m["field_id"]: m for m in resp.json()["matches"]}
    assert by_id["email"]["status"] == "matched"
    assert by_id["contact_email"]["status"] == "unmatched"


def test_gemini_hallucinated_index_ignored(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")

    class _FakeResp:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": '{"matches": {"note": {"entry_index": 999, "confidence": 0.99, "reason": "bad"}}}'
                                }
                            ]
                        }
                    }
                ]
            }

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, *args, **kwargs):
            return _FakeResp()

    monkeypatch.setattr("app.ai_matcher.httpx.Client", _FakeClient)

    doc = _doc([_entry("Company", "Acme", page=1)])
    obs = _observation(
        [{"field_id": "note", "label": "Favorite Color", "tag": "input", "field_type": "text"}]
    )
    resp = client.post(
        "/api/intelligence/match",
        json={"document": doc.model_dump(), "observation": obs, "use_llm": True},
    )
    assert resp.status_code == 200
    assert resp.json()["matches"][0]["status"] == "unmatched"


def test_unstructured_resume_pdf_extraction_and_full_matching():
    import pymupdf

    pdf = pymupdf.open()
    page = pdf.new_page()  # type: ignore  # PyMuPDF attaches dynamically
    lines = [
        "ALEX MORGAN",
        "Austin, Texas, USA | +1-512-555-0199 | alex.morgan@example.com | linkedin.com/in/alex-morgan",
        "Career Objective",
        "Analytical computer science graduate seeking a Data Analyst position.",
        "Technical Skills",
        "Python, SQL, Excel, Power BI",
        "Soft Skills",
        "Teamwork, Communication",
        "Work Experience",
        "Data Analyst Intern",
        "Acme Analytics | May 2025",
        "Education",
        "Bachelor of Science in Computer Science",
        "State University | 2021 - 2025 | CGPA: 8.5",
    ]
    y = 60
    for line in lines:
        page.insert_text((50, y), line, fontsize=11)
        y += 22
    pdf_bytes = pdf.tobytes()
    pdf.close()

    up = client.post(
        "/api/documents/upload",
        files={"file": ("alex_resume.pdf", pdf_bytes, "application/pdf")},
    )
    assert up.status_code == 200
    doc_id = up.json()["document_id"]

    obs = _observation(
        [
            {"field_id": "full_name", "label": "Full Name *", "tag": "input", "field_type": "text", "required": True},
            {"field_id": "first_name", "label": "First Name", "tag": "input", "field_type": "text"},
            {"field_id": "last_name", "label": "Last Name", "tag": "input", "field_type": "text"},
            {"field_id": "email", "label": "Email *", "tag": "input", "field_type": "email", "required": True},
            {"field_id": "phone", "label": "Phone Number *", "tag": "input", "field_type": "tel", "required": True},
            {"field_id": "linkedin", "label": "LinkedIn URL", "tag": "input", "field_type": "url"},
            {"field_id": "city", "label": "City", "tag": "input", "field_type": "text"},
            {"field_id": "state", "label": "State", "tag": "input", "field_type": "text"},
            {"field_id": "country", "label": "Country", "tag": "select", "field_type": "select", "options": ["USA", "India", "UK"]},
            {"field_id": "role", "label": "Job Title", "tag": "input", "field_type": "text"},
            {"field_id": "company", "label": "Company", "tag": "input", "field_type": "text"},
            {"field_id": "skills", "label": "Skills", "tag": "textarea", "field_type": "textarea"},
            {"field_id": "summary", "label": "About Me", "tag": "textarea", "field_type": "textarea"},
        ]
    )

    resp = client.post(
        "/api/intelligence/match",
        json={"document_id": doc_id, "observation": obs, "use_llm": False},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["document_type"] == "resume"
    by_id = {m["field_id"]: m for m in body["matches"]}
    assert by_id["full_name"]["selected_value"] == "Alex Morgan"
    assert by_id["first_name"]["selected_value"] == "Alex"
    assert by_id["last_name"]["selected_value"] == "Morgan"
    assert by_id["email"]["selected_value"] == "alex.morgan@example.com"
    assert by_id["phone"]["selected_value"] == "+1-512-555-0199"
    assert by_id["linkedin"]["selected_value"] == "https://linkedin.com/in/alex-morgan"
    assert by_id["city"]["selected_value"] == "Austin"
    assert by_id["state"]["selected_value"] == "Texas"
    assert by_id["country"]["selected_value"] == "USA"
    assert by_id["role"]["selected_value"] == "Data Analyst Intern"
    assert by_id["company"]["selected_value"] == "Acme Analytics"
    assert by_id["skills"]["status"] == "matched"
    assert "Python" in by_id["skills"]["selected_value"]
    assert by_id["summary"]["status"] == "matched"


def test_title_heading_and_color_roles_do_not_collide():
    doc = _doc(
        [
            _entry("Title EN", "Model X Trend"),
            _entry("Title AR", "موديل إكس ترند"),
            _entry("Heading EN", "BEYOND EXPECTATIONS"),
            _entry("Heading AR", "تفوق التوقعات"),
            _entry("Exterior Heading EN", "Exterior"),
            _entry("Exterior Heading AR", "التجهيزات الخارجية"),
            _entry("Color Name EN", "Purple"),
        ]
    )
    obs = _observation(
        [
            {"field_id": "vehicle_name_en", "label": "vehicle_name_en", "tag": "input", "field_type": "text"},
            {"field_id": "vehicle_name_ar", "label": "vehicle_name_ar", "tag": "input", "field_type": "text"},
            {"field_id": "details_page_heading_en", "label": "details_page_heading_en", "tag": "textarea", "field_type": "textarea"},
            {"field_id": "details_page_heading_ar", "label": "details_page_heading_ar", "tag": "textarea", "field_type": "textarea"},
            {"field_id": "overview_heading_ar", "label": "overview_heading_ar", "tag": "input", "field_type": "text"},
            {"field_id": "color_name_en[]", "label": "color_name_en[]", "tag": "input", "field_type": "text"},
            {"field_id": "color_name_ar[]", "label": "color_name_ar[]", "tag": "input", "field_type": "text"},
        ]
    )
    resp = client.post(
        "/api/intelligence/match",
        json={"document": doc.model_dump(), "observation": obs, "use_llm": False},
    )
    assert resp.status_code == 200
    by_id = {m["field_id"]: m for m in resp.json()["matches"]}
    assert by_id["vehicle_name_en"]["status"] == "matched"
    assert by_id["vehicle_name_en"]["selected_value"] == "Model X Trend"
    assert by_id["vehicle_name_ar"]["status"] == "matched"
    assert by_id["vehicle_name_ar"]["selected_value"] == "موديل إكس ترند"
    assert by_id["details_page_heading_en"]["status"] == "matched"
    assert by_id["details_page_heading_en"]["selected_value"] == "BEYOND EXPECTATIONS"
    assert by_id["details_page_heading_ar"]["status"] == "matched"
    assert by_id["details_page_heading_ar"]["selected_value"] == "تفوق التوقعات"
    assert by_id["overview_heading_ar"]["status"] == "matched"
    assert by_id["overview_heading_ar"]["selected_value"] == "تفوق التوقعات"
    assert by_id["color_name_en[]"]["status"] == "matched"
    assert by_id["color_name_en[]"]["selected_value"] == "Purple"
    assert by_id["color_name_ar[]"]["semantic_role"] == "color_name_ar"
    assert by_id["color_name_ar[]"]["status"] == "unmatched"
