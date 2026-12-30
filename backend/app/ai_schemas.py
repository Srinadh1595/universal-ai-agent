from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field, model_validator

from app.pdf_schemas import DocumentExtraction, ExtractedEntry, SourceEvidence
from app.schemas import PageObservation

MatchStatus = Literal[
    "matched",
    "ambiguous",
    "unmatched",
    "skipped_readonly",
    "skipped_disabled",
    "skipped_hidden",
]
ConfidenceLevel = Literal["high", "medium", "low", "none"]
EngineUsed = Literal["semantic-hybrid", "gemini+semantic"]


class FieldCandidate(BaseModel):
    """Candidate PDF value considered for a target webpage field."""

    source_key: str
    value: str
    score: float = Field(..., ge=0.0, le=1.0)
    reason: str
    source: SourceEvidence


class FieldInterpretation(BaseModel):
    """Semantic interpretation of a single observed webpage form field."""

    field_id: str
    label: str
    field_type: str
    semantic_role: str
    required: bool
    actionable: bool
    expected_format: Optional[str] = None


class FieldMatch(BaseModel):
    """Structured match result for one webpage form field with confidence and ambiguity metadata."""

    field_id: str
    label: str
    field_type: str
    semantic_role: str
    required: bool
    status: MatchStatus
    selected_value: Optional[str] = None
    source_value: Optional[str] = None
    source_key: Optional[str] = None
    source: Optional[SourceEvidence] = None
    confidence: float = Field(..., ge=0.0, le=1.0)
    confidence_level: ConfidenceLevel
    needs_review: bool
    ambiguity_reason: Optional[str] = None
    reason: str
    candidates: list[FieldCandidate] = Field(default_factory=list)


class MatchSummary(BaseModel):
    """Aggregate metrics for a Phase 3 matching run."""

    total_fields: int = Field(..., ge=0)
    actionable_fields: int = Field(..., ge=0)
    matched_count: int = Field(..., ge=0)
    ambiguous_count: int = Field(..., ge=0)
    unmatched_count: int = Field(..., ge=0)
    skipped_count: int = Field(..., ge=0)
    required_unmatched_count: int = Field(..., ge=0)
    needs_review_count: int = Field(..., ge=0)


class MatchRequest(BaseModel):
    """Request payload matching a Phase 2 PDF extraction to a Phase 1 webpage observation."""

    document_id: Optional[str] = None
    document: Optional[DocumentExtraction] = None
    observation: PageObservation
    use_llm: bool = True
    min_confidence: float = Field(default=0.45, ge=0.0, le=1.0)
    ambiguity_margin: float = Field(default=0.10, ge=0.0, le=0.5)

    @model_validator(mode="after")
    def require_exactly_one_document_source(self) -> "MatchRequest":
        has_id = bool(self.document_id and self.document_id.strip())
        has_doc = self.document is not None
        if has_id == has_doc:
            raise ValueError("Provide exactly one of 'document_id' or 'document'.")
        return self


class MatchResponse(BaseModel):
    """Structured Phase 3 output ready for Phase 4 filling and Phase 6 user approval."""

    engine_used: EngineUsed
    llm_fallback_reason: Optional[str] = None
    document_id: Optional[str] = None
    filename: Optional[str] = None
    page_domain: str
    page_url: str
    document_type: str
    matched_at: str
    summary: MatchSummary
    interpretations: list[FieldInterpretation] = Field(default_factory=list)
    matches: list[FieldMatch] = Field(default_factory=list)
    unmatched_pdf_entries: list[ExtractedEntry] = Field(default_factory=list)
