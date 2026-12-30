from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response

from app.ai_router import router as ai_router
from app.observer import process_observation
from app.pdf_router import router as pdf_router
from app.schemas import PageObservation
from app.verify_router import router as verify_router

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()
logging.basicConfig(
    level=getattr(logging, LOG_LEVEL, logging.INFO),
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("universal-ai-agent")

DEFAULT_CORS_ORIGINS = [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]


def _load_cors_origins() -> list[str]:
    raw_origins = os.getenv("CORS_ORIGINS", "")
    if not raw_origins.strip():
        return DEFAULT_CORS_ORIGINS
    origins = [origin.strip() for origin in raw_origins.split(",") if origin.strip()]
    return [origin for origin in origins if origin != "*"] or DEFAULT_CORS_ORIGINS


app = FastAPI(
    title="Universal AI Data Entry Agent Backend",
    description="Phase 1 observation, Phase 2 PDF intelligence, Phase 3 AI matching & Phase 5 verification API.",
    version="5.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_load_cors_origins(),
    allow_origin_regex=r"^(chrome-extension|extension)://[a-p]{32}$",
    allow_credentials=False,
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type"],
)

app.include_router(pdf_router)
app.include_router(ai_router)
app.include_router(verify_router)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    logger.warning("Rejected invalid request to %s (%d validation error(s))", request.url.path, len(exc.errors()))
    return JSONResponse(
        status_code=422,
        content={
            "error": "Invalid request payload",
            "detail": jsonable_encoder(exc.errors()),
        },
    )


@app.exception_handler(Exception)
async def generic_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled error while handling %s: %s", request.url.path, type(exc).__name__)
    return JSONResponse(
        status_code=500,
        content={
            "error": "Internal server error",
            "detail": "An unexpected error occurred while processing the request.",
        },
    )


@app.get("/", tags=["System"])
async def root() -> dict[str, str]:
    return {
        "message": "Universal AI Agent Backend Running",
        "status": "active",
    }


@app.get("/health", tags=["System"])
async def health() -> dict[str, str]:
    return {
        "status": "healthy",
    }


@app.get("/favicon.ico", include_in_schema=False)
async def favicon() -> Response:
    return Response(status_code=204)


@app.post("/api/observe", tags=["Observation"])
async def observe_page(observation: PageObservation) -> dict[str, Any]:
    result = process_observation(observation)
    field_summary = ", ".join(
        f"{f['field_id']}:{f['field_type']}"
        + (
            "["
            + "".join(
                flag
                for cond, flag in (
                    (f["required"], "*"),
                    (f["disabled"], "D"),
                    (f["readonly"], "R"),
                    (not f["visible"], "H"),
                )
                if cond
            )
            + "]"
            if f["required"] or f["disabled"] or f["readonly"] or not f["visible"]
            else ""
        )
        for f in result["fields"]
    )
    logger.info(
        "Observation received | domain=%s | total=%d | editable=%d | disabled=%d | readonly=%d | required=%d | fields=[%s]",
        result["page_domain"],
        result["total_fields"],
        result["editable_fields"],
        result["disabled_fields"],
        result["readonly_fields"],
        result["required_fields"],
        field_summary,
    )
    return result


if __name__ == "__main__":
    import uvicorn

    host = os.getenv("APP_HOST", "127.0.0.1")
    port = int(os.getenv("APP_PORT", "8000"))
    uvicorn.run("app.main:app", host=host, port=port, reload=True)
