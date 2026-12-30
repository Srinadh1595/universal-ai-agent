from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.ai_schemas import FieldMatch

VerificationStatus = Literal[
    "verified",
    "mismatch",
    "missing",
    "skipped_protected",
    "needs_manual_input",
]


class EnteredFieldValue(BaseModel):
    """Current non-sensitive DOM value read back strictly for verification."""

    model_config = ConfigDict(extra="forbid")

    field_id: str = Field(..., min_length=1, max_length=256)
    entered_value: Optional[str] = Field(default=None, max_length=20000)


class RetryFillItem(BaseModel):
    """Safe retry payload for a mismatched or missing high-confidence field."""

    model_config = ConfigDict(extra="forbid")

    field_id: str = Field(..., min_length=1, max_length=256)
    value: str = Field(..., max_length=20000)


class FieldVerification(BaseModel):
    """Verification outcome comparing a webpage's actual value with the source PDF match."""

    field_id: str
    label: str
    field_type: str
    required: bool
    status: VerificationStatus
    expected_value: Optional[str] = None
    actual_value: Optional[str] = None
    source_key: Optional[str] = None
    source_page: Optional[int] = None
    can_retry: bool = False
    reason: str


class VerificationSummary(BaseModel):
    """Aggregate counts summarizing a Phase 5 verification pass."""

    total_checked: int = Field(..., ge=0)
    verified_count: int = Field(..., ge=0)
    mismatch_count: int = Field(..., ge=0)
    missing_count: int = Field(..., ge=0)
    required_missing_count: int = Field(..., ge=0)
    needs_manual_count: int = Field(..., ge=0)
    skipped_count: int = Field(..., ge=0)
    retryable_count: int = Field(..., ge=0)
    all_verified: bool


class VerifyRequest(BaseModel):
    """Request comparing Phase 3 matched PDF expectations against actual form values."""

    model_config = ConfigDict(extra="forbid")

    matches: list[FieldMatch]
    entered_values: list[EnteredFieldValue]
    page_domain: str = Field(default="", max_length=256)

    @field_validator("entered_values", mode="after")
    @classmethod
    def reject_duplicate_entered_field_ids(
        cls, values: list[EnteredFieldValue]
    ) -> list[EnteredFieldValue]:
        seen: set[str] = set()
        for item in values:
            if item.field_id in seen:
                raise ValueError(f"Duplicate entered field_id '{item.field_id}' detected.")
            seen.add(item.field_id)
        return values


class VerifyResponse(BaseModel):
    """Structured Phase 5 verification result with safe retry instructions."""

    verified_at: str
    page_domain: str
    summary: VerificationSummary
    results: list[FieldVerification] = Field(default_factory=list)
    retry_fills: list[RetryFillItem] = Field(default_factory=list)
