from __future__ import annotations

import io
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.main import app  # noqa: E402

client = TestClient(app)


@pytest.fixture(autouse=True)
def isolate_documents_dir(tmp_path, monkeypatch):
    """Store uploaded PDFs in a temporary directory during tests."""
    monkeypatch.setenv("DOCUMENTS_DIR", str(tmp_path))
    yield


def _build_multipage_digital_pdf() -> bytes:
    import pymupdf

    doc = pymupdf.open()

    # Page 1: key-value text + URL (must NOT be misread as key 'https') + time (must NOT be key '10')
    p1 = doc.new_page(width=595, height=842)  # type: ignore  # PyMuPDF attaches dynamically
    p1.insert_text((50, 70), "Applicant Details", fontsize=16)
    p1.insert_text((50, 110), "Full Name: Jane Doe", fontsize=12)
    p1.insert_text((50, 135), "Email Address: jane.doe@example.com", fontsize=12)
    p1.insert_text((50, 160), "Date of Birth: 1994-05-12", fontsize=12)
    p1.insert_text((50, 185), "Website: https://example.com/profile", fontsize=12)
    p1.insert_text((50, 210), "10:30 AM appointment", fontsize=12)

    # Page 2: bordered 2-column key-value table
    p2 = doc.new_page(width=595, height=842)  # type: ignore  # PyMuPDF attaches dynamically
    p2.insert_text((50, 60), "Employment Summary", fontsize=16)

    x0, x1, x2 = 50, 230, 480
    ys = [90, 120, 150, 180]
    shape = p2.new_shape()
    for y in ys:
        shape.draw_line((x0, y), (x2, y))
    for x in (x0, x1, x2):
        shape.draw_line((x, ys[0]), (x, ys[-1]))
    shape.finish(color=(0, 0, 0), width=1)
    shape.commit()

    rows = [
        ("Field", "Value"),
        ("Invoice Number", "INV-2026-042"),
        ("Total Amount", "$1,250.00"),
    ]
    for idx, (k, v) in enumerate(rows):
        y_text = ys[idx] + 20
        p2.insert_text((x0 + 8, y_text), k, fontsize=11)
        p2.insert_text((x1 + 8, y_text), v, fontsize=11)

    data = doc.tobytes()
    doc.close()
    return data


def _build_scanned_image_pdf(text_lines: list[str]) -> bytes:
    """Create a genuine image-only PDF page (zero embedded text) to exercise OCR."""
    import pymupdf
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", (1000, 400), color="white")
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("arial.ttf", 40)
    except OSError:
        font = ImageFont.load_default()

    y = 60
    for line in text_lines:
        draw.text((60, y), line, fill="black", font=font)
        y += 80

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    img_bytes = buf.getvalue()

    doc = pymupdf.open()
    page = doc.new_page(width=595, height=238)  # type: ignore  # PyMuPDF attaches dynamically
    page.insert_image(page.rect, stream=img_bytes)
    data = doc.tobytes()
    doc.close()
    return data


def _build_hybrid_pdf() -> bytes:
    """Page 1 digital text, Page 2 scanned image-only."""
    import pymupdf

    p1_bytes = _build_multipage_digital_pdf()
    scanned_bytes = _build_scanned_image_pdf(["Scanned Code: OCR-9988"])

    merged = pymupdf.open()
    d1 = pymupdf.open(stream=p1_bytes, filetype="pdf")
    d2 = pymupdf.open(stream=scanned_bytes, filetype="pdf")
    merged.insert_pdf(d1, from_page=0, to_page=0)
    merged.insert_pdf(d2, from_page=0, to_page=0)
    data = merged.tobytes()
    d1.close()
    d2.close()
    merged.close()
    return data


def _build_encrypted_pdf() -> bytes:
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()  # type: ignore  # PyMuPDF attaches dynamically
    page.insert_text((50, 50), "Secret content")
    data = doc.tobytes(
        encryption=pymupdf.PDF_ENCRYPT_AES_256,  # type: ignore  # PyMuPDF dynamic constant
        user_pw="secret123",
        owner_pw="owner123",
    )
    doc.close()
    return data


def test_ocr_status_endpoint():
    response = client.get("/api/documents/ocr-status")
    assert response.status_code == 200
    body = response.json()
    assert body["engine"] == "windows-media-ocr"
    assert body["installed"] is True
    assert len(body["languages"]) >= 1


def test_multipage_text_table_and_evidence_extraction():
    pdf_bytes = _build_multipage_digital_pdf()
    response = client.post(
        "/api/documents/upload",
        files={"file": ("applicant.pdf", pdf_bytes, "application/pdf")},
    )
    assert response.status_code == 200
    body = response.json()

    assert body["filename"] == "applicant.pdf"
    assert body["page_count"] == 2
    assert body["ocr_pages"] == []
    assert body["total_tables"] >= 1
    assert len(body["sha256"]) == 64

    entries = {(e["key"], e["value"]): e["source"] for e in body["all_entries"]}
    assert ("Full Name", "Jane Doe") in entries
    assert entries[("Full Name", "Jane Doe")]["page_number"] == 1
    assert entries[("Full Name", "Jane Doe")]["method"] == "text"
    assert entries[("Full Name", "Jane Doe")]["bbox"] is not None

    assert ("Email Address", "jane.doe@example.com") in entries
    assert ("Website", "https://example.com/profile") in entries
    assert not any(e["key"] == "10" for e in body["all_entries"])

    assert ("Invoice Number", "INV-2026-042") in entries
    assert entries[("Invoice Number", "INV-2026-042")]["page_number"] == 2
    assert entries[("Invoice Number", "INV-2026-042")]["method"] == "table"
    assert ("Total Amount", "$1,250.00") in entries


def test_scanned_pdf_ocr_extraction():
    pdf_bytes = _build_scanned_image_pdf(
        ["Full Name: Alice Smith", "Invoice ID: SCN-2026-77"]
    )
    response = client.post(
        "/api/documents/upload",
        files={"file": ("scanned.pdf", pdf_bytes, "application/pdf")},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["page_count"] == 1
    assert body["ocr_pages"] == [1]
    page1 = body["pages"][0]
    assert page1["extraction_method"] == "ocr"
    assert page1["ocr_applied"] is True
    assert "Alice" in page1["text"]
    assert "SCN-2026-77" in page1["text"] or "2026" in page1["text"]
    assert any(
        e["source"]["method"] == "ocr" and e["source"]["bbox"] is not None
        for e in page1["entries"]
    )


def test_hybrid_pdf_runs_ocr_only_on_scanned_page():
    pdf_bytes = _build_hybrid_pdf()
    response = client.post(
        "/api/documents/upload",
        files={"file": ("hybrid.pdf", pdf_bytes, "application/pdf")},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["page_count"] == 2
    assert body["ocr_pages"] == [2]
    assert body["pages"][0]["extraction_method"] == "text"
    assert body["pages"][1]["extraction_method"] == "ocr"


def test_disable_ocr_flag_skips_ocr():
    pdf_bytes = _build_scanned_image_pdf(["No OCR Please: 12345"])
    response = client.post(
        "/api/documents/upload?enable_ocr=false",
        files={"file": ("scanned_skip.pdf", pdf_bytes, "application/pdf")},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["ocr_pages"] == []
    assert body["pages"][0]["extraction_method"] == "empty"
    assert body["pages"][0]["ocr_applied"] is False


def test_reject_non_pdf_extension():
    response = client.post(
        "/api/documents/upload",
        files={"file": ("notes.txt", b"hello world", "text/plain")},
    )
    assert response.status_code == 400


def test_reject_spoofed_pdf_without_magic_bytes():
    response = client.post(
        "/api/documents/upload",
        files={"file": ("fake.pdf", b"not really a pdf", "application/pdf")},
    )
    assert response.status_code == 400


def test_reject_corrupted_pdf():
    response = client.post(
        "/api/documents/upload",
        files={"file": ("broken.pdf", b"%PDF-1.7\nGARBAGE", "application/pdf")},
    )
    assert response.status_code == 400


def test_reject_encrypted_pdf():
    pdf_bytes = _build_encrypted_pdf()
    response = client.post(
        "/api/documents/upload",
        files={"file": ("locked.pdf", pdf_bytes, "application/pdf")},
    )
    assert response.status_code == 400
    assert "password" in response.json()["detail"].lower()


def test_reject_oversized_pdf(monkeypatch):
    monkeypatch.setenv("MAX_PDF_SIZE_MB", "0.0001")
    pdf_bytes = _build_multipage_digital_pdf()
    response = client.post(
        "/api/documents/upload",
        files={"file": ("big.pdf", pdf_bytes, "application/pdf")},
    )
    assert response.status_code == 413


def test_list_get_and_delete_document_lifecycle():
    pdf_bytes = _build_multipage_digital_pdf()
    up = client.post(
        "/api/documents/upload",
        files={"file": ("../../evil_path.pdf", pdf_bytes, "application/pdf")},
    )
    assert up.status_code == 200
    doc_id = up.json()["document_id"]
    assert up.json()["filename"] == "evil_path.pdf"

    listing = client.get("/api/documents")
    assert listing.status_code == 200
    assert any(item["document_id"] == doc_id for item in listing.json())

    fetched = client.get(f"/api/documents/{doc_id}")
    assert fetched.status_code == 200
    assert fetched.json()["document_id"] == doc_id

    deleted = client.delete(f"/api/documents/{doc_id}")
    assert deleted.status_code == 200
    assert deleted.json()["status"] == "deleted"

    assert client.get(f"/api/documents/{doc_id}").status_code == 404


def test_reject_invalid_document_id_format():
    assert client.get("/api/documents/not-a-valid-uuid").status_code == 400
    assert client.delete("/api/documents/not-a-valid-uuid").status_code == 400


def test_next_line_kv_brochure_extraction():
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()  # type: ignore  # PyMuPDF attaches dynamically
    page.insert_text((50, 80), "Technical Specifications", fontsize=14)
    page.insert_text((50, 110), "Engine:")
    page.insert_text((50, 128), "1.5L Turbo")
    page.insert_text((50, 155), "Power:")
    page.insert_text((50, 173), "178 hp")
    page.insert_text((50, 200), "www.example.com")
    data = doc.tobytes()
    doc.close()

    res = client.post(
        "/api/documents/upload",
        files={"file": ("brochure.pdf", data, "application/pdf")},
    )
    assert res.status_code == 200
    pairs = {(e["key"], e["value"]) for e in res.json()["all_entries"]}
    assert ("Engine", "1.5L Turbo") in pairs
    assert ("Power", "178 hp") in pairs
    assert ("Website", "www.example.com") in pairs
