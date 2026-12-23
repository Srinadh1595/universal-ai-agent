from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

ExtractionMethod = Literal["text", "table", "ocr"]
PageMethod = Literal["text", "ocr", "hybrid", "empty"]


class BoundingBox(BaseModel):
    """Axis-aligned bounding box in PDF page point coordinates."""

    x0: float
    y0: float
    x1: float
    y1: float


class SourceEvidence(BaseModel):
    """Tracks the exact page, method, snippet, and position for an extracted value."""

    page_number: int = Field(..., ge=1)
    method: ExtractionMethod
    snippet: str
    bbox: Optional[BoundingBox] = None
    confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)


class ExtractedTable(BaseModel):
    """Structured table extracted from a single PDF page."""

    table_index: int = Field(..., ge=0)
    page_number: int = Field(..., ge=1)
    headers: list[str] = Field(default_factory=list)
    rows: list[list[str]] = Field(default_factory=list)
    bbox: Optional[BoundingBox] = None


class ExtractedEntry(BaseModel):
    """Exact key-value pair extracted verbatim with source evidence."""

    key: str = Field(..., min_length=1)
    value: str
    source: SourceEvidence


class PageExtraction(BaseModel):
    """Extraction output for a single page of a PDF document."""

    page_number: int = Field(..., ge=1)
    width: float
    height: float
    extraction_method: PageMethod
    text: str
    lines: list[str] = Field(default_factory=list)
    tables: list[ExtractedTable] = Field(default_factory=list)
    entries: list[ExtractedEntry] = Field(default_factory=list)
    ocr_applied: bool = False
    ocr_error: Optional[str] = None


class DocumentExtraction(BaseModel):
    """Complete multi-page PDF intelligence payload."""

    document_id: str
    filename: str
    file_size_bytes: int = Field(..., ge=0)
    sha256: str
    page_count: int = Field(..., ge=0)
    ocr_pages: list[int] = Field(default_factory=list)
    total_tables: int = Field(..., ge=0)
    total_entries: int = Field(..., ge=0)
    extracted_at: str
    pages: list[PageExtraction] = Field(default_factory=list)
    all_entries: list[ExtractedEntry] = Field(default_factory=list)
    full_text: str = ""


class DocumentSummary(BaseModel):
    """Lightweight metadata entry returned when listing uploaded PDFs."""

    document_id: str
    filename: str
    file_size_bytes: int
    page_count: int
    ocr_pages: list[int] = Field(default_factory=list)
    total_tables: int
    total_entries: int
    extracted_at: str
