from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.concurrency import run_in_threadpool

from app.ai_matcher import get_ai_status, interpret_field, match_document_to_form
from app.ai_schemas import FieldInterpretation, MatchRequest, MatchResponse
from app.pdf_extractor import PdfProcessingError, load_extraction
from app.schemas import PageObservation

logger = logging.getLogger("universal-ai-agent.ai")

router = APIRouter(prefix="/api/intelligence", tags=["AI Intelligence"])


@router.get("/status")
async def intelligence_status() -> dict[str, Any]:
    """Report Phase 3 semantic matcher and optional LLM provider status."""
    return get_ai_status()


@router.post("/interpret-fields", response_model=list[FieldInterpretation])
async def interpret_observed_fields(
    observation: PageObservation,
) -> list[FieldInterpretation]:
    """Dynamically interpret semantic roles, expected formats, and actionability for observed fields."""
    return [interpret_field(field) for field in observation.fields]


@router.post("/match", response_model=MatchResponse)
async def match_pdf_to_webpage(request: MatchRequest) -> MatchResponse:
    """Match a Phase 2 extracted PDF document to Phase 1 observed form fields."""
    if request.document_id:
        try:
            document = await run_in_threadpool(load_extraction, request.document_id.strip())
        except PdfProcessingError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    else:
        assert request.document is not None
        document = request.document

    result = await run_in_threadpool(
        match_document_to_form,
        document=document,
        observation=request.observation,
        use_llm=request.use_llm,
        min_confidence=request.min_confidence,
        ambiguity_margin=request.ambiguity_margin,
    )

    logger.info(
        "AI match complete | engine=%s | doc_type=%s | domain=%s | matched=%d | ambiguous=%d | unmatched=%d | skipped=%d | needs_review=%d",
        result.engine_used,
        result.document_type,
        result.page_domain,
        result.summary.matched_count,
        result.summary.ambiguous_count,
        result.summary.unmatched_count,
        result.summary.skipped_count,
        result.summary.needs_review_count,
    )
    return result
