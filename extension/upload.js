(() => {
  const dropZone = document.getElementById("drop-zone");
  const browseBtn = document.getElementById("browse-btn");
  const fileInput = document.getElementById("file-input");
  const statusEl = document.getElementById("upload-status");
  const errorEl = document.getElementById("upload-error");
  const uploadedCard = document.getElementById("uploaded-card");
  const uploadedNameEl = document.getElementById("uploaded-name");
  const uploadedMetaEl = document.getElementById("uploaded-meta");
  const replaceBtn = document.getElementById("replace-btn");
  const doneBtn = document.getElementById("done-btn");

  const UPLOAD_URL = "http://127.0.0.1:8000/api/documents/upload";
  const ACTIVE_DOC_KEY = "activeUploadedDocument";

  function showStatus(msg) {
    if (!msg) {
      statusEl.textContent = "";
      statusEl.hidden = true;
      return;
    }
    statusEl.textContent = msg;
    statusEl.hidden = false;
  }

  function showError(msg) {
    if (!msg) {
      errorEl.textContent = "";
      errorEl.hidden = true;
      return;
    }
    errorEl.textContent = msg;
    errorEl.hidden = false;
  }

  function showUploaded(doc) {
    const pages = doc.page_count === 1 ? "1 page" : `${doc.page_count} pages`;
    const details = doc.total_entries === 1 ? "1 detail found" : `${doc.total_entries} details found`;
    uploadedNameEl.textContent = doc.filename || "document.pdf";
    uploadedNameEl.title = doc.filename || "document.pdf";
    uploadedMetaEl.textContent = `${pages} \u00b7 ${details}`;
    dropZone.hidden = true;
    uploadedCard.hidden = false;
  }

  async function saveActiveDocument(summary) {
    await chrome.storage.local.set({ [ACTIVE_DOC_KEY]: summary });
    chrome.runtime.sendMessage({ action: "DOCUMENT_UPDATED", document: summary }, () => {
      void chrome.runtime.lastError;
    });
  }

  async function uploadFile(file) {
    showError("");
    if (!file) {
      return;
    }
    if (!file.name.toLowerCase().endsWith(".pdf")) {
      showError("Please choose a valid PDF file (.pdf).");
      return;
    }

    browseBtn.disabled = true;
    showStatus(`Reading "${file.name}"...`);

    const formData = new FormData();
    formData.append("file", file, file.name);

    try {
      const response = await fetch(UPLOAD_URL, {
        method: "POST",
        body: formData,
      });

      let payload = null;
      try {
        payload = await response.json();
      } catch {
        payload = null;
      }

      if (!response.ok) {
        const message =
          (payload && (payload.detail || payload.error)) ||
          "Could not read this PDF. Please check the file and try again.";
        throw new Error(message);
      }

      const summary = {
        document_id: payload.document_id,
        filename: payload.filename,
        page_count: payload.page_count ?? 0,
        total_entries: payload.total_entries ?? 0,
        total_tables: payload.total_tables ?? 0,
        extracted_at: payload.extracted_at || new Date().toISOString(),
      };
      await saveActiveDocument(summary);
      showStatus("");
      showUploaded(summary);
    } catch (err) {
      showStatus("");
      if (err instanceof TypeError) {
        showError("Cannot connect to the local helper right now. Please make sure it is running.");
      } else {
        showError(err.message || "Upload failed. Please try again.");
      }
    } finally {
      browseBtn.disabled = false;
      fileInput.value = "";
    }
  }

  browseBtn.addEventListener("click", (event) => {
    event.stopPropagation();
    fileInput.click();
  });

  dropZone.addEventListener("click", () => {
    fileInput.click();
  });

  dropZone.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      fileInput.click();
    }
  });

  fileInput.addEventListener("change", () => {
    const file = fileInput.files && fileInput.files[0];
    if (file) {
      void uploadFile(file);
    }
  });

  ["dragenter", "dragover"].forEach((evt) => {
    dropZone.addEventListener(evt, (event) => {
      event.preventDefault();
      dropZone.classList.add("drop-zone-active");
    });
  });

  ["dragleave", "drop"].forEach((evt) => {
    dropZone.addEventListener(evt, (event) => {
      event.preventDefault();
      dropZone.classList.remove("drop-zone-active");
    });
  });

  dropZone.addEventListener("drop", (event) => {
    const file = event.dataTransfer && event.dataTransfer.files && event.dataTransfer.files[0];
    if (file) {
      void uploadFile(file);
    }
  });

  replaceBtn.addEventListener("click", () => {
    uploadedCard.hidden = true;
    dropZone.hidden = false;
    showError("");
    showStatus("");
  });

  doneBtn.addEventListener("click", () => {
    window.close();
  });
})();
