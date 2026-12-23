from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from fastapi.concurrency import run_in_threadpool

from app.pdf_extractor import (
    PdfProcessingError,
    delete_document,
    extract_pdf_bytes,
    get_max_pdf_bytes,
    get_ocr_status,
    list_documents,
    load_extraction,
    save_document_and_extraction,
)
from app.pdf_schemas import DocumentExtraction, DocumentSummary

logger = logging.getLogger("universal-ai-agent.pdf")

router = APIRouter(prefix="/api/documents", tags=["PDF Intelligence"])


@router.get("/ocr-status")
async def ocr_status() -> dict[str, Any]:
    """Report OCR engine availability without loading models."""
    return get_ocr_status()


@router.post("/upload", response_model=DocumentExtraction)
async def upload_pdf(
    file: UploadFile = File(...),
    enable_ocr: bool = Query(default=True, description="Run OCR fallback on sparse/scanned pages."),
    force_ocr: bool = Query(default=False, description="Force OCR on every page even if text exists."),
) -> DocumentExtraction:
    """Upload a PDF and extract multi-page text, tables, OCR, and exact key-value entries."""
    filename = file.filename or ""
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only .pdf files are supported.")

    max_bytes = get_max_pdf_bytes()
    pdf_bytes = await file.read(max_bytes + 1)
    if len(pdf_bytes) > max_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"PDF exceeds maximum allowed size of {max_bytes // (1024 * 1024)} MB.",
        )

    try:
        extraction = await run_in_threadpool(
            extract_pdf_bytes,
            pdf_bytes=pdf_bytes,
            filename=filename,
            enable_ocr=enable_ocr,
            force_ocr=force_ocr,
        )
        await run_in_threadpool(save_document_and_extraction, pdf_bytes, extraction)
    except PdfProcessingError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    logger.info(
        "PDF processed | id=%s | filename=%s | pages=%d | ocr_pages=%s | tables=%d | entries=%d",
        extraction.document_id,
        extraction.filename,
        extraction.page_count,
        extraction.ocr_pages,
        extraction.total_tables,
        extraction.total_entries,
    )
    return extraction


@router.get("", response_model=list[DocumentSummary])
async def get_documents() -> list[DocumentSummary]:
    """List previously uploaded and extracted PDF documents."""
    return list_documents()


@router.get("/{document_id}", response_model=DocumentExtraction)
async def get_document(document_id: str) -> DocumentExtraction:
    """Retrieve the complete extraction result and source evidence for a document."""
    try:
        return load_extraction(document_id)
    except PdfProcessingError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.delete("/{document_id}")
async def remove_document(document_id: str) -> dict[str, str]:
    """Delete an uploaded PDF and its stored extraction JSON."""
    try:
        delete_document(document_id)
    except PdfProcessingError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return {"status": "deleted", "document_id": document_id}
