from __future__ import annotations

import sys
from pathlib import Path

from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.main import app  # noqa: E402

client = TestClient(app)


def _match(
    field_id: str,
    label: str,
    field_type: str = "text",
    status: str = "matched",
    selected_value: str | None = "Jane Doe",
    required: bool = False,
    needs_review: bool = False,
    page: int = 1,
) -> dict:
    return {
        "field_id": field_id,
        "label": label,
        "field_type": field_type,
        "semantic_role": "unknown",
        "required": required,
        "status": status,
        "selected_value": selected_value,
        "source_value": selected_value,
        "source_key": label if status == "matched" else None,
        "source": (
            {"page_number": page, "method": "text", "snippet": f"{label}: {selected_value}", "confidence": 1.0}
            if status == "matched"
            else None
        ),
        "confidence": 0.95 if status == "matched" else 0.0,
        "confidence_level": "high" if status == "matched" else "none",
        "needs_review": needs_review,
        "ambiguity_reason": "Two competing PDF entries" if status == "ambiguous" else None,
        "reason": "test",
        "candidates": [],
    }


def test_verify_all_exact_values_pass():
    payload = {
        "page_domain": "example.com",
        "matches": [
            _match("full_name", "Full Name", "text", selected_value="Jane Doe", required=True),
            _match("notes", "Notes", "textarea", selected_value="Line 1\nLine 2"),
            _match("dept", "Department", "select", selected_value="Engineering"),
            _match("start_date", "Start Date", "date", selected_value="2027-01-15"),
            _match("exp", "Years", "number", selected_value="6"),
        ],
        "entered_values": [
            {"field_id": "full_name", "entered_value": "Jane Doe"},
            {"field_id": "notes", "entered_value": "Line 1\r\nLine 2"},
            {"field_id": "dept", "entered_value": "engineering"},
            {"field_id": "start_date", "entered_value": "15-01-2027"},
            {"field_id": "exp", "entered_value": "6.0"},
        ],
    }
    resp = client.post("/api/verify", json=payload)
    assert resp.status_code == 200
    body = resp.json()
    assert body["summary"]["all_verified"] is True
    assert body["summary"]["verified_count"] == 5
    assert body["summary"]["mismatch_count"] == 0
    assert body["summary"]["missing_count"] == 0
    assert body["retry_fills"] == []


def test_verify_detects_mismatch_and_missing_with_safe_retries():
    payload = {
        "page_domain": "example.com",
        "matches": [
            _match("full_name", "Full Name", "text", selected_value="Jane Doe", required=True),
            _match("email", "Email", "email", selected_value="jane@example.com", required=True),
            _match("phone", "Phone", "tel", selected_value="+1-555-0100", required=False),
            _match("terms", "Terms", "checkbox", status="unmatched", selected_value=None, required=True),
            _match("dept", "Department", "select", status="ambiguous", selected_value=None, needs_review=True),
            _match("legacy", "Legacy ID", "text", status="skipped_disabled", selected_value=None),
            _match("ref", "Reference ID", "text", status="skipped_readonly", selected_value=None),
        ],
        "entered_values": [
            {"field_id": "full_name", "entered_value": "Jane Doe"},
            {"field_id": "email", "entered_value": "wrong@example.com"},
            {"field_id": "phone", "entered_value": ""},
            {"field_id": "terms", "entered_value": ""},
            {"field_id": "dept", "entered_value": ""},
        ],
    }
    resp = client.post("/api/verify", json=payload)
    assert resp.status_code == 200
    body = resp.json()
    s = body["summary"]
    assert s["all_verified"] is False
    assert s["verified_count"] == 1
    assert s["mismatch_count"] == 1
    assert s["missing_count"] == 2
    assert s["required_missing_count"] == 1
    assert s["needs_manual_count"] == 1
    assert s["skipped_count"] == 2
    assert s["retryable_count"] == 2

    retry_map = {item["field_id"]: item["value"] for item in body["retry_fills"]}
    assert retry_map == {"email": "jane@example.com", "phone": "+1-555-0100"}


def test_verify_manual_value_on_unmatched_field_counts_verified():
    payload = {
        "page_domain": "example.com",
        "matches": [
            _match("city", "City", "text", status="unmatched", selected_value=None, required=True),
        ],
        "entered_values": [
            {"field_id": "city", "entered_value": "Hyderabad"},
        ],
    }
    resp = client.post("/api/verify", json=payload)
    assert resp.status_code == 200
    body = resp.json()
    assert body["summary"]["all_verified"] is True
    assert body["results"][0]["status"] == "verified"
    assert body["results"][0]["can_retry"] is False


def test_verify_optional_matched_missing_is_not_all_verified():
    payload = {
        "page_domain": "example.com",
        "matches": [
            _match("full_name", "Full Name", "text", selected_value="Jane Doe", required=True),
            _match("age", "Years of Experience", "number", selected_value="6", required=False),
        ],
        "entered_values": [
            {"field_id": "full_name", "entered_value": "Jane Doe"},
            {"field_id": "age", "entered_value": ""},
        ],
    }
    resp = client.post("/api/verify", json=payload)
    assert resp.status_code == 200
    body = resp.json()
    assert body["summary"]["verified_count"] == 1
    assert body["summary"]["missing_count"] == 1
    assert body["summary"]["required_missing_count"] == 0
    assert body["summary"]["retryable_count"] == 1
    assert body["summary"]["all_verified"] is False


def test_verify_checkbox_truthy_and_falsy_normalization():
    payload = {
        "page_domain": "example.com",
        "matches": [
            _match("agree", "Agree", "checkbox", selected_value="Yes", required=True),
            _match("opt_in", "Opt In", "checkbox", selected_value="No", required=False),
        ],
        "entered_values": [
            {"field_id": "agree", "entered_value": "true"},
            {"field_id": "opt_in", "entered_value": ""},
        ],
    }
    resp = client.post("/api/verify", json=payload)
    assert resp.status_code == 200
    body = resp.json()
    assert body["summary"]["all_verified"] is True
    assert body["summary"]["verified_count"] == 2
    assert body["summary"]["mismatch_count"] == 0
    assert body["summary"]["missing_count"] == 0
    assert body["retry_fills"] == []


def test_verify_rejects_extra_fields_and_duplicate_entered_ids():
    bad_extra = {
        "page_domain": "example.com",
        "matches": [],
        "entered_values": [{"field_id": "email", "entered_value": "a@b.com", "secret": "nope"}],
    }
    r1 = client.post("/api/verify", json=bad_extra)
    assert r1.status_code == 422
    assert r1.json()["error"] == "Invalid request payload"

    bad_dup = {
        "page_domain": "example.com",
        "matches": [],
        "entered_values": [
            {"field_id": "email", "entered_value": "a@b.com"},
            {"field_id": "email", "entered_value": "c@d.com"},
        ],
    }
    r2 = client.post("/api/verify", json=bad_dup)
    assert r2.status_code == 422
    assert r2.json()["error"] == "Invalid request payload"
