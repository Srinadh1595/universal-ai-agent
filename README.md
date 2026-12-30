# Universal AI Browser Data Entry Agent — Phases 1–5

Phase 1 provides the **Chrome Manifest V3 extension** (Chrome, Brave, Edge) and **FastAPI backend** for observing visible, non-sensitive web form fields.  
Phase 2 adds **PDF Intelligence** to the FastAPI backend: PDF upload, multi-page text extraction, table extraction, offline Windows OCR (`winocr`), exact key-value extraction, and source-page/bounding-box evidence tracking.  
Phase 3 adds **AI Intelligence** to the FastAPI backend: document classification, dynamic field interpretation, semantic PDF-to-form matching, structured JSON output, and confidence/ambiguity handling (works offline deterministically, with optional Gemini API enhancement when `GEMINI_API_KEY` is configured).  
Phase 4 adds **Safe Auto-Fill** and a frontend PDF upload window inside the extension.  
Phase 5 adds **Verification & Safe Retry**: compares live entered webpage values against expected PDF matches, flags mismatches and missing fields (highlighting them on the page), and runs a single bounded retry pass for actionable high-confidence mismatches/missing fields.

> **Scope:** Phases 1–5 only. Final form submission and approval workflows remain reserved for Phase 6.

## Project Structure

```text
universal-ai-agent/
├── backend/
│   ├── app/
│   │   ├── __init__.py
│   │   ├── main.py
│   │   ├── schemas.py
│   │   └── observer.py
│   ├── requirements.txt
│   ├── .env
│   └── .env.example
├── extension/
│   ├── manifest.json
│   ├── background.js
│   ├── content.js
│   ├── popup.html
│   ├── popup.js
│   └── style.css
├── frontend/
│   └── README.md
├── documents/
│   └── .gitkeep
├── tests/
│   ├── test_api.py
│   └── test_form.html
├── .gitignore
└── README.md
```

## Prerequisites

- Python 3.11 or newer
- Google Chrome, Brave, or Microsoft Edge
- Node.js LTS (for future Phase 7 React dashboard)
- Visual Studio Code (recommended)

## Backend Setup & Run

```powershell
cd backend
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Verify endpoints:

- Home: `http://127.0.0.1:8000/`
- Health: `http://127.0.0.1:8000/health`
- Swagger Docs: `http://127.0.0.1:8000/docs`

### API Endpoints

| Method | Endpoint | Description |
| --- | --- | --- |
| `GET` | `/` | Backend status banner |
| `GET` | `/health` | Health check |
| `POST` | `/api/observe` | Validates `PageObservation` and returns counts + UTC timestamp |
| `GET` | `/api/documents/ocr-status` | Reports offline Windows OCR (`winocr`) availability and installed languages |
| `POST` | `/api/documents/upload` | Uploads a PDF and extracts text, tables, OCR, exact key-value entries, and source evidence (`?enable_ocr=true&force_ocr=false`) |
| `GET` | `/api/documents` | Lists uploaded and extracted PDFs |
| `GET` | `/api/documents/{document_id}` | Retrieves stored extraction JSON with page/bbox evidence |
| `DELETE` | `/api/documents/{document_id}` | Deletes stored PDF and extraction JSON |
| `GET` | `/api/intelligence/status` | Reports Phase 3 matcher and optional Gemini LLM configuration status |
| `POST` | `/api/intelligence/interpret-fields` | Dynamically interprets semantic roles, formats, and actionability for observed form fields |
| `POST` | `/api/intelligence/match` | Semantically matches a Phase 2 PDF (`document_id` or inline `document`) to a Phase 1 `PageObservation` with confidence, source evidence, and ambiguity flags |
| `POST` | `/api/verify` | Compares entered webpage field values against Phase 3 matches, flags mismatches/missing fields, and returns safe `retry_fills` for actionable high-confidence items |

## Browser Extension Installation

1. Open `chrome://extensions/` (or `brave://extensions/` / `edge://extensions/`).
2. Enable **Developer mode**.
3. Click **Load unpacked** and select `universal-ai-agent/extension`.
4. Pin **Universal AI Data Entry Agent - Observer** to the toolbar.
5. *(Optional for local HTML testing)* Open extension **Details** and enable **Allow access to file URLs**.

## Testing

### 1. Run Backend Automated Tests

From the `universal-ai-agent` project root:

```powershell
pytest -v
```

### 2. Test Extension Manually

1. Start the FastAPI backend (`uvicorn app.main:app --reload --host 127.0.0.1 --port 8000`).
2. Open `tests/test_form.html` or `https://www.w3schools.com/html/html_forms.asp`.
3. Click the extension icon and select **Start Observation**.
4. Confirm status changes to **Observing**, field counts appear, and the backend terminal logs the observation.
5. On `tests/test_form.html`, click **Add Dynamic Field** and **Toggle Conditional Field** to confirm `MutationObserver` updates counts automatically.
6. Confirm password and hidden inputs are **not** included.
7. Click **Stop Observation** and confirm status changes to **Stopped**.

## Privacy & Security Guarantees

- Explicit user activation is required before inspecting any page.
- Minimum Manifest V3 permissions (`activeTab`, `scripting`, `storage`, and localhost backend `host_permissions`).
- Existing input values, passwords, hidden fields, file inputs, sensitive `autocomplete` fields (e.g., credit cards, OTP), screenshots, and full page HTML are **never** collected.
- Backend Pydantic schemas use `extra="forbid"` and explicitly reject `password`, `hidden`, and `file` field types.
- Development CORS restricts web origins to localhost dev URLs plus Chromium extension origins.

## Troubleshooting

- **"Unable to reach FastAPI backend"**: Ensure `uvicorn app.main:app --host 127.0.0.1 --port 8000` is running.
- **"Cannot access this local file URL"**: Enable **Allow access to file URLs** on the extension Details page.
- **"Cannot observe restricted browser pages"**: Browser internal pages (`chrome://`, `edge://`, `brave://`, Web Store) block content script injection by design; switch to a standard website or local HTML file.
- **No dynamic updates**: Ensure you clicked **Start Observation** and check DevTools console for any unexpected errors.
