from __future__ import annotations

from typing import Optional
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from pydantic import BaseModel, ConfigDict, Field, field_validator

DISALLOWED_FIELD_TYPES = frozenset({"password", "hidden", "file"})
ALLOWED_URL_SCHEMES = frozenset({"http", "https", "file"})
SENSITIVE_URL_PARAMS = frozenset(
    {
        "token",
        "access_token",
        "id_token",
        "refresh_token",
        "code",
        "api_key",
        "apikey",
        "key",
        "secret",
        "password",
        "passwd",
        "auth",
        "session",
        "session_id",
        "jwt",
    }
)


def _redact_param_pairs(raw: str) -> str:
    pairs = parse_qsl(raw, keep_blank_values=True)
    if not pairs:
        return raw
    redacted = [
        (k, "[REDACTED]" if k.lower() in SENSITIVE_URL_PARAMS else v)
        for k, v in pairs
    ]
    return urlencode(redacted, doseq=True)


class FieldInfo(BaseModel):
    """Metadata describing a single non-sensitive detected form field.

    Existing user-entered values are intentionally excluded.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    field_id: str = Field(..., min_length=1, max_length=256)
    label: str = Field(..., max_length=512)
    tag: str = Field(..., min_length=1, max_length=64)
    field_type: str = Field(..., min_length=1, max_length=64)
    placeholder: Optional[str] = Field(default=None, max_length=512)
    required: bool = False
    disabled: bool = False
    readonly: bool = False
    options: list[str] = Field(default_factory=list)
    visible: bool = True

    @field_validator("tag", "field_type", mode="after")
    @classmethod
    def normalize_lowercase(cls, value: str) -> str:
        normalized = value.strip().lower()
        if not normalized:
            raise ValueError("Value must not be empty.")
        return normalized

    @field_validator("field_type", mode="after")
    @classmethod
    def reject_sensitive_field_types(cls, value: str) -> str:
        if value in DISALLOWED_FIELD_TYPES:
            raise ValueError(
                f"Field type '{value}' is excluded for privacy and security reasons."
            )
        return value

    @field_validator("options", mode="after")
    @classmethod
    def clean_options(cls, values: list[str]) -> list[str]:
        return [item.strip() for item in values if isinstance(item, str) and item.strip()]


class PageObservation(BaseModel):
    """Structured observation payload sent from the browser extension."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    page_title: str = Field(..., max_length=512)
    page_url: str = Field(..., min_length=1, max_length=2048)
    page_domain: str = Field(..., min_length=1, max_length=256)
    fields: list[FieldInfo] = Field(default_factory=list)

    @field_validator("page_url", mode="after")
    @classmethod
    def validate_page_url(cls, value: str) -> str:
        parsed = urlparse(value)
        if parsed.scheme not in ALLOWED_URL_SCHEMES:
            raise ValueError(
                f"Unsupported URL scheme '{parsed.scheme}'. Allowed: http, https, file."
            )
        if parsed.scheme in {"http", "https"} and not parsed.netloc:
            raise ValueError("HTTP/HTTPS page_url must include a host.")
        if parsed.scheme in {"http", "https"}:
            query = _redact_param_pairs(parsed.query) if parsed.query else ""
            fragment = (
                _redact_param_pairs(parsed.fragment)
                if parsed.fragment and "=" in parsed.fragment
                else parsed.fragment
            )
            return urlunparse(parsed._replace(query=query, fragment=fragment))
        return value

    @field_validator("fields", mode="after")
    @classmethod
    def reject_duplicate_field_ids(cls, values: list[FieldInfo]) -> list[FieldInfo]:
        seen: set[str] = set()
        for field in values:
            if field.field_id in seen:
                raise ValueError(f"Duplicate field_id '{field.field_id}' detected.")
            seen.add(field.field_id)
        return values
