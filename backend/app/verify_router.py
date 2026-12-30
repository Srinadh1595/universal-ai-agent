from __future__ import annotations

import logging

from fastapi import APIRouter

from app.verify_engine import verify_entered_values
from app.verify_schemas import VerifyRequest, VerifyResponse

logger = logging.getLogger("universal-ai-agent.verify")

router = APIRouter(prefix="/api/verify", tags=["Verification"])


@router.post("", response_model=VerifyResponse)
async def verify_form_values(request: VerifyRequest) -> VerifyResponse:
    """Compare entered webpage values against matched PDF source values and return safe retry instructions."""
    result = verify_entered_values(
        matches=request.matches,
        entered_values=request.entered_values,
        page_domain=request.page_domain,
    )
    logger.info(
        "Verification complete | domain=%s | verified=%d | mismatch=%d | missing=%d | retryable=%d | all_verified=%s",
        result.page_domain,
        result.summary.verified_count,
        result.summary.mismatch_count,
        result.summary.missing_count,
        result.summary.retryable_count,
        result.summary.all_verified,
    )
    return result
