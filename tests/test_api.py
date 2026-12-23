from __future__ import annotations

import copy
import sys
from datetime import datetime
from pathlib import Path

from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.main import app  # noqa: E402
from app.observer import process_observation  # noqa: E402
from app.schemas import FieldInfo, PageObservation  # noqa: E402

client = TestClient(app)


def sample_observation_payload(fields: list[dict] | None = None) -> dict:
    if fields is None:
        fields = [
            {
                "field_id": "full_name",
                "label": "Full Name",
                "tag": "input",
                "field_type": "text",
                "placeholder": "Enter full name",
                "required": True,
                "disabled": False,
                "readonly": False,
                "options": [],
                "visible": True,
            },
            {
                "field_id": "email",
                "label": "Email Address",
                "tag": "input",
                "field_type": "email",
                "placeholder": "name@example.com",
                "required": True,
                "disabled": False,
                "readonly": False,
                "options": [],
                "visible": True,
            },
            {
                "field_id": "country",
                "label": "Country",
                "tag": "select",
                "field_type": "select",
                "placeholder": None,
                "required": False,
                "disabled": False,
                "readonly": False,
                "options": ["India", "United States", "United Kingdom"],
                "visible": True,
            },
            {
                "field_id": "legacy_id",
                "label": "Legacy ID",
                "tag": "input",
                "field_type": "text",
                "placeholder": None,
                "required": False,
                "disabled": True,
                "readonly": False,
                "options": [],
                "visible": True,
            },
            {
                "field_id": "reference_code",
                "label": "Reference Code",
                "tag": "input",
                "field_type": "text",
                "placeholder": None,
                "required": False,
                "disabled": False,
                "readonly": True,
                "options": [],
                "visible": True,
            },
        ]
    return {
        "page_title": "Sample Application Form",
        "page_url": "https://example.com/application-form",
        "page_domain": "example.com",
        "fields": fields,
    }


def test_health_endpoint_returns_200():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "healthy"}


def test_home_endpoint_returns_200():
    response = client.get("/")
    assert response.status_code == 200
    assert response.json() == {
        "message": "Universal AI Agent Backend Running",
        "status": "active",
    }


def test_valid_observation_returns_200():
    payload = sample_observation_payload()
    response = client.post("/api/observe", json=payload)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "observed"
    assert body["page_title"] == payload["page_title"]
    assert body["page_url"] == payload["page_url"]
    assert body["page_domain"] == payload["page_domain"]
    assert len(body["fields"]) == len(payload["fields"])

    parsed_ts = datetime.fromisoformat(body["observed_at"])
    assert parsed_ts.tzinfo is not None


def test_field_count_calculated_correctly():
    payload = sample_observation_payload()
    response = client.post("/api/observe", json=payload)
    assert response.status_code == 200
    assert response.json()["total_fields"] == 5


def test_editable_field_count_calculated_correctly():
    payload = sample_observation_payload()
    response = client.post("/api/observe", json=payload)
    assert response.status_code == 200
    body = response.json()
    assert body["editable_fields"] == 3
    assert body["disabled_fields"] == 1
    assert body["readonly_fields"] == 1
    assert body["required_fields"] == 2


def test_missing_required_properties_rejected():
    payload = {
        "page_title": "Incomplete Form",
        "fields": [],
    }
    response = client.post("/api/observe", json=payload)
    assert response.status_code == 422


def test_invalid_field_data_rejected():
    payload = sample_observation_payload(
        fields=[
            {
                "field_id": "bad_field",
                "label": "Bad Field",
                "tag": "input",
                "field_type": "text",
                "required": "not-a-bool",
                "options": "should-be-a-list",
            }
        ]
    )
    response = client.post("/api/observe", json=payload)
    assert response.status_code == 422


def test_empty_field_array_handled():
    payload = sample_observation_payload(fields=[])
    response = client.post("/api/observe", json=payload)
    assert response.status_code == 200
    body = response.json()
    assert body["total_fields"] == 0
    assert body["editable_fields"] == 0
    assert body["fields"] == []


def test_disabled_fields_not_counted_as_editable():
    payload = sample_observation_payload(
        fields=[
            {
                "field_id": "disabled_input",
                "label": "Disabled Input",
                "tag": "input",
                "field_type": "text",
                "disabled": True,
                "readonly": False,
            },
            {
                "field_id": "enabled_input",
                "label": "Enabled Input",
                "tag": "input",
                "field_type": "text",
                "disabled": False,
                "readonly": False,
            },
        ]
    )
    response = client.post("/api/observe", json=payload)
    assert response.status_code == 200
    body = response.json()
    assert body["total_fields"] == 2
    assert body["editable_fields"] == 1
    assert body["disabled_fields"] == 1


def test_readonly_fields_not_counted_as_editable():
    payload = sample_observation_payload(
        fields=[
            {
                "field_id": "readonly_input",
                "label": "Readonly Input",
                "tag": "input",
                "field_type": "text",
                "disabled": False,
                "readonly": True,
            },
            {
                "field_id": "editable_textarea",
                "label": "Notes",
                "tag": "textarea",
                "field_type": "textarea",
                "disabled": False,
                "readonly": False,
            },
        ]
    )
    response = client.post("/api/observe", json=payload)
    assert response.status_code == 200
    body = response.json()
    assert body["total_fields"] == 2
    assert body["editable_fields"] == 1
    assert body["readonly_fields"] == 1


def test_extra_sensitive_value_property_rejected():
    payload = sample_observation_payload(
        fields=[
            {
                "field_id": "email",
                "label": "Email",
                "tag": "input",
                "field_type": "email",
                "value": "secret@example.com",
            }
        ]
    )
    response = client.post("/api/observe", json=payload)
    assert response.status_code == 422


def test_password_field_type_rejected():
    payload = sample_observation_payload(
        fields=[
            {
                "field_id": "user_pwd",
                "label": "Password",
                "tag": "input",
                "field_type": "password",
            }
        ]
    )
    response = client.post("/api/observe", json=payload)
    assert response.status_code == 422


def test_invalid_url_scheme_rejected():
    payload = sample_observation_payload(fields=[])
    payload["page_url"] = "javascript:alert(1)"
    response = client.post("/api/observe", json=payload)
    assert response.status_code == 422


def test_invalid_url_scheme_rejected():
    payload = sample_observation_payload(fields=[])
    payload["page_url"] = "javascript:alert(1)"
    response = client.post("/api/observe", json=payload)
    assert response.status_code == 422


def test_sensitive_url_params_and_hash_redacted():
    payload = sample_observation_payload(fields=[])
    payload["page_url"] = (
        "https://example.com/?token=secret123&page=1#access_token=jwt999&code=oauth1"
    )
    response = client.post("/api/observe", json=payload)
    assert response.status_code == 200
    sanitized = response.json()["page_url"]
    assert "secret123" not in sanitized
    assert "jwt999" not in sanitized
    assert "oauth1" not in sanitized
    assert "page=1" in sanitized


def test_invisible_fields_not_counted_as_editable():
    payload = sample_observation_payload(
        fields=[
            {
                "field_id": "hidden_visual",
                "label": "Hidden Visual",
                "tag": "input",
                "field_type": "text",
                "visible": False,
                "disabled": False,
                "readonly": False,
            },
            {
                "field_id": "shown",
                "label": "Shown",
                "tag": "input",
                "field_type": "text",
                "visible": True,
                "disabled": False,
                "readonly": False,
            },
        ]
    )
    response = client.post("/api/observe", json=payload)
    assert response.status_code == 200
    body = response.json()
    assert body["total_fields"] == 2
    assert body["visible_fields"] == 1
    assert body["editable_fields"] == 1


def test_duplicate_field_ids_rejected():
    payload = sample_observation_payload(
        fields=[
            {
                "field_id": "dup",
                "label": "First",
                "tag": "input",
                "field_type": "text",
            },
            {
                "field_id": "dup",
                "label": "Second",
                "tag": "input",
                "field_type": "text",
            },
        ]
    )
    response = client.post("/api/observe", json=payload)
    assert response.status_code == 422


def test_favicon_returns_204():
    response = client.get("/favicon.ico")
    assert response.status_code == 204


def test_process_observation_does_not_mutate_original_input():
    observation = PageObservation(
        page_title="Immutability Check",
        page_url="https://example.com/check",
        page_domain="example.com",
        fields=[
            FieldInfo(
                field_id="notes",
                label="Notes",
                tag="textarea",
                field_type="textarea",
                options=[],
            )
        ],
    )
    original_dump = copy.deepcopy(observation.model_dump())
    result = process_observation(observation)
    result["fields"][0]["label"] = "MUTATED"
    assert observation.model_dump() == original_dump
