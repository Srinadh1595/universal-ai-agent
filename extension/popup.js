(() => {
  const UPLOAD_URL = "http://127.0.0.1:8000/api/documents/upload";
  const ACTIVE_DOC_KEY = "activeUploadedDocument";

  const docEmpty = document.getElementById("doc-empty");
  const docLoaded = document.getElementById("doc-loaded");
  const docNameEl = document.getElementById("doc-name");
  const docMetaEl = document.getElementById("doc-meta");
  const docStatusEl = document.getElementById("doc-status");
  const uploadBtn = document.getElementById("upload-btn");
  const changeDocBtn = document.getElementById("change-doc-btn");
  const removeDocBtn = document.getElementById("remove-doc-btn");

  const statusBadge = document.getElementById("status-badge");
  const pageDomainEl = document.getElementById("page-domain");
  const fieldCountEl = document.getElementById("field-count");
  const editableCountEl = document.getElementById("editable-count");
  const lastUpdatedEl = document.getElementById("last-updated");
  const startBtn = document.getElementById("start-btn");
  const stopBtn = document.getElementById("stop-btn");
  const matchBtn = document.getElementById("match-btn");
  const fillBtn = document.getElementById("fill-btn");
  const verifyControls = document.getElementById("verify-controls");
  const verifyBtn = document.getElementById("verify-btn");
  const retryBtn = document.getElementById("retry-btn");
  const fillStatusEl = document.getElementById("fill-status");
  const errorBox = document.getElementById("error-box");
  const errorMessageEl = document.getElementById("error-message");

  const verifySection = document.getElementById("verify-section");
  const verifySummaryEl = document.getElementById("verify-summary");
  const verifyListEl = document.getElementById("verify-list");

  const matchesSection = document.getElementById("matches-section");
  const matchesSummaryEl = document.getElementById("matches-summary");
  const matchesListEl = document.getElementById("matches-list");

  const fieldsSection = document.getElementById("fields-section");
  const fieldsListCountEl = document.getElementById("fields-list-count");
  const fieldsListEl = document.getElementById("fields-list");

  let activeTabId = null;
  let currentDoc = null;
  let currentState = null;

  const STATUS_LABELS = {
    idle: "Idle",
    starting: "Starting...",
    observing: "Observing",
    stopped: "Stopped",
    error: "Error",
  };

  const FIELD_TYPE_LABELS = {
    text: "Text field",
    email: "Email field",
    number: "Number field",
    tel: "Phone field",
    url: "URL field",
    date: "Date field",
    time: "Time field",
    "datetime-local": "Date & time",
    month: "Month field",
    week: "Week field",
    search: "Search field",
    color: "Color picker",
    range: "Slider",
    textarea: "Text area",
    select: "Dropdown",
    "select-multiple": "Multi-select",
    checkbox: "Checkbox",
    radio: "Radio button",
    contenteditable: "Editable text",
  };

  function formatDisplayName(field) {
    const raw = String(field.label || field.field_id || "(unnamed field)").trim();
    // Humanize raw snake_case / kebab-case / array identifiers (e.g. "exterior_heading_en" -> "Exterior Heading EN").
    if (/^[a-z0-9_\-\[\]]+$/i.test(raw) && (raw.includes("_") || raw.includes("-"))) {
      return raw
        .replace(/\[\]/g, "")
        .split(/[_\-]+/)
        .filter(Boolean)
        .map((part) => {
          const low = part.toLowerCase();
          if (low === "en" || low === "ar" || low === "id" || low === "url") {
            return low.toUpperCase();
          }
          return part.charAt(0).toUpperCase() + part.slice(1);
        })
        .join(" ");
    }
    return raw;
  }

  function getFriendlyTypeLabel(field) {
    const rawType = String(field.field_type || field.tag || "field").toLowerCase();
    return FIELD_TYPE_LABELS[rawType] || `${rawType.charAt(0).toUpperCase()}${rawType.slice(1)} field`;
  }

  function showError(message) {
    if (!message) {
      errorMessageEl.textContent = "";
      errorBox.hidden = true;
      return;
    }
    errorMessageEl.textContent = message;
    errorBox.hidden = false;
  }

  function showDocStatus(message) {
    if (!message) {
      docStatusEl.textContent = "";
      docStatusEl.hidden = true;
      return;
    }
    docStatusEl.textContent = message;
    docStatusEl.hidden = false;
  }

  function formatTimestamp(isoString) {
    if (!isoString) {
      return "No observation recorded yet.";
    }
    const date = new Date(isoString);
    if (Number.isNaN(date.getTime())) {
      return "Last updated: recently";
    }
    return `Last updated: ${date.toLocaleTimeString()}`;
  }

  function showFillStatus(message) {
    if (!message) {
      fillStatusEl.textContent = "";
      fillStatusEl.hidden = true;
      return;
    }
    fillStatusEl.textContent = message;
    fillStatusEl.hidden = false;
  }

  function updateMatchButtonState(busy = false) {
    const hasDoc = Boolean(currentDoc && currentDoc.document_id);
    const hasFields = Boolean(currentState && Array.isArray(currentState.fields) && currentState.fields.length > 0);
    matchBtn.disabled = busy || !hasDoc || !hasFields;

    const readyMatches =
      currentState &&
      currentState.matchResult &&
      Array.isArray(currentState.matchResult.matches)
        ? currentState.matchResult.matches.filter(
            (m) =>
              m.status === "matched" &&
              !m.needs_review &&
              m.selected_value !== null &&
              m.selected_value !== undefined &&
              String(m.selected_value).trim() !== ""
          )
        : [];
    fillBtn.hidden = readyMatches.length === 0;
    fillBtn.disabled = busy || readyMatches.length === 0;
    fillBtn.textContent =
      readyMatches.length > 0
        ? `Fill ${readyMatches.length} Matched Field${readyMatches.length === 1 ? "" : "s"}`
        : "Fill Matched Fields";

    const hasMatches = Boolean(
      currentState &&
      currentState.matchResult &&
      Array.isArray(currentState.matchResult.matches) &&
      currentState.matchResult.matches.length > 0
    );
    verifyControls.hidden = !hasMatches;
    verifyBtn.disabled = busy || !hasMatches;

    const retryCount =
      currentState &&
      currentState.verifyResult &&
      currentState.verifyResult.summary
        ? currentState.verifyResult.summary.retryable_count || 0
        : 0;
    retryBtn.hidden = retryCount === 0;
    retryBtn.disabled = busy || retryCount === 0;
    retryBtn.textContent = retryCount > 0 ? `Retry ${retryCount}` : "Retry Issues";
    verifyControls.classList.toggle("controls-single", retryCount === 0);
  }

  function renderVerifyList(verifyResult) {
    verifyListEl.textContent = "";
    if (!verifyResult || !Array.isArray(verifyResult.results) || verifyResult.results.length === 0) {
      verifySection.hidden = true;
      verifySummaryEl.textContent = "0 verified";
      return;
    }

    const s = verifyResult.summary || {};
    const vCount = s.verified_count ?? 0;
    const issues = (s.mismatch_count ?? 0) + (s.missing_count ?? 0);
    verifySummaryEl.textContent =
      issues > 0 ? `${vCount} verified \u00b7 ${issues} issue${issues === 1 ? "" : "s"}` : `${vCount} verified`;
    verifySection.hidden = false;

    const statusOrder = {
      mismatch: 0,
      missing: 1,
      needs_manual_input: 2,
      verified: 3,
      skipped_protected: 4,
    };
    const orderedResults = [...verifyResult.results].sort(
      (a, b) => (statusOrder[a.status] ?? 9) - (statusOrder[b.status] ?? 9)
    );

    for (const item of orderedResults) {
      const li = document.createElement("li");
      li.className = "field-item";

      const topRow = document.createElement("div");
      topRow.className = "field-row-top";

      const nameEl = document.createElement("span");
      nameEl.className = "field-name";
      nameEl.textContent = formatDisplayName(item);
      nameEl.title = item.label || item.field_id;

      const badge = document.createElement("span");
      badge.className = "field-type-badge";
      if (item.status === "verified") {
        badge.classList.add("match-badge-ready");
        badge.textContent = "Verified";
      } else if (item.status === "mismatch") {
        badge.classList.add("match-badge-missing");
        badge.textContent = "Mismatch";
      } else if (item.status === "missing") {
        badge.classList.add("match-badge-review");
        badge.textContent = item.required ? "Required Missing" : "Missing";
      } else if (item.status === "skipped_protected") {
        badge.classList.add("match-badge-skip");
        badge.textContent = "Protected";
      } else {
        badge.classList.add("match-badge-skip");
        badge.textContent = "Manual";
      }

      topRow.appendChild(nameEl);
      topRow.appendChild(badge);
      li.appendChild(topRow);

      if (item.status === "mismatch") {
        const diffEl = document.createElement("span");
        diffEl.className = "field-options verify-detail";
        diffEl.textContent = `Expected: ${item.expected_value || ""}  |  Found: ${item.actual_value || "(empty)"}`;
        diffEl.title = diffEl.textContent;
        li.appendChild(diffEl);
      } else if (item.status === "missing" && item.expected_value) {
        const missEl = document.createElement("span");
        missEl.className = "field-options verify-detail";
        missEl.textContent = `Missing value: ${item.expected_value}`;
        li.appendChild(missEl);
      } else if (item.status === "verified" && item.actual_value) {
        const okEl = document.createElement("span");
        okEl.className = "field-options";
        okEl.textContent = item.source_page
          ? `${item.actual_value} (p.${item.source_page})`
          : item.actual_value;
        li.appendChild(okEl);
      }

      verifyListEl.appendChild(li);
    }
  }

  function renderDocument(doc) {
    currentDoc = doc || null;
    if (!currentDoc || !currentDoc.document_id) {
      docEmpty.hidden = false;
      docLoaded.hidden = true;
      docNameEl.textContent = "";
      docMetaEl.textContent = "";
      updateMatchButtonState(false);
      return;
    }

    const pages = currentDoc.page_count === 1 ? "1 page" : `${currentDoc.page_count} pages`;
    const details = currentDoc.total_entries === 1 ? "1 detail" : `${currentDoc.total_entries} details`;
    docNameEl.textContent = currentDoc.filename || "document.pdf";
    docNameEl.title = currentDoc.filename || "document.pdf";
    docMetaEl.textContent = `${pages} \u00b7 ${details} ready`;
    docEmpty.hidden = true;
    docLoaded.hidden = false;
    updateMatchButtonState(false);
  }

  function renderMatchesList(matchResult) {
    matchesListEl.textContent = "";
    if (!matchResult || !Array.isArray(matchResult.matches) || matchResult.matches.length === 0) {
      matchesSection.hidden = true;
      matchesSummaryEl.textContent = "0 ready";
      return;
    }

    const summary = matchResult.summary || {};
    const ready = summary.matched_count ?? 0;
    const review = summary.ambiguous_count ?? 0;
    matchesSummaryEl.textContent =
      review > 0 ? `${ready} ready \u00b7 ${review} review` : `${ready} ready`;
    matchesSection.hidden = false;

    for (const item of matchResult.matches) {
      const li = document.createElement("li");
      li.className = "field-item";

      const topRow = document.createElement("div");
      topRow.className = "field-row-top";

      const nameEl = document.createElement("span");
      nameEl.className = "field-name";
      const displayLabel = formatDisplayName(item);
      nameEl.textContent = displayLabel;
      nameEl.title = item.label || item.field_id;

      const statusEl = document.createElement("span");
      statusEl.className = "field-type-badge";
      if (item.status === "matched") {
        statusEl.classList.add("match-badge-ready");
        statusEl.textContent = item.needs_review ? "Check" : "Ready";
      } else if (item.status === "ambiguous") {
        statusEl.classList.add("match-badge-review");
        statusEl.textContent = "Choose";
      } else if (item.status && item.status.startsWith("skipped_")) {
        statusEl.classList.add("match-badge-skip");
        statusEl.textContent = item.status === "skipped_readonly" ? "Read-only" : "Disabled";
      } else {
        statusEl.classList.add("match-badge-missing");
        statusEl.textContent = item.required ? "Required" : "Not found";
      }

      topRow.appendChild(nameEl);
      topRow.appendChild(statusEl);
      li.appendChild(topRow);

      const detailRow = document.createElement("div");
      detailRow.className = "match-value-row";

      if (item.status === "matched" && item.selected_value !== null) {
        const valEl = document.createElement("span");
        valEl.className = "match-value";
        valEl.textContent = item.selected_value;
        valEl.title = item.selected_value;
        detailRow.appendChild(valEl);

        if (item.source && item.source.page_number) {
          const srcEl = document.createElement("span");
          srcEl.className = "field-flag";
          srcEl.textContent = `Page ${item.source.page_number}`;
          detailRow.appendChild(srcEl);
        }
        li.appendChild(detailRow);
      } else if (item.status === "ambiguous") {
        const hintEl = document.createElement("span");
        hintEl.className = "field-options";
        if (Array.isArray(item.candidates) && item.candidates.length > 0) {
          hintEl.textContent = item.candidates
            .slice(0, 2)
            .map((c) => `${c.value} (p.${c.source.page_number})`)
            .join("  |  ");
          hintEl.title = item.ambiguity_reason || "";
        } else {
          hintEl.textContent = item.ambiguity_reason || "Please pick the right value.";
        }
        li.appendChild(hintEl);
      } else if (item.status === "unmatched") {
        const missEl = document.createElement("span");
        missEl.className = "field-options";
        missEl.textContent = "No matching value found in PDF.";
        li.appendChild(missEl);
      }

      matchesListEl.appendChild(li);
    }
  }

  function renderFieldsList(fields) {
    fieldsListEl.textContent = "";
    const list = Array.isArray(fields) ? fields : [];
    if (list.length === 0) {
      fieldsSection.hidden = true;
      fieldsListCountEl.textContent = "0";
      return;
    }

    fieldsSection.hidden = false;
    fieldsListCountEl.textContent = String(list.length);

    for (const field of list) {
      const li = document.createElement("li");
      li.className = "field-item";

      const topRow = document.createElement("div");
      topRow.className = "field-row-top";

      const displayName = formatDisplayName(field);
      const nameEl = document.createElement("span");
      nameEl.className = "field-name";
      nameEl.textContent = displayName;
      nameEl.title = field.label || field.field_id || displayName;

      const rawType = String(field.field_type || "").toLowerCase();
      const typeEl = document.createElement("span");
      typeEl.className = "field-type-badge";
      if (rawType === "select" || rawType === "select-multiple") {
        typeEl.classList.add("field-type-dropdown");
      } else if (rawType === "checkbox" || rawType === "radio") {
        typeEl.classList.add("field-type-choice");
      }
      typeEl.textContent = getFriendlyTypeLabel(field);

      topRow.appendChild(nameEl);
      topRow.appendChild(typeEl);
      li.appendChild(topRow);

      const metaRow = document.createElement("div");
      metaRow.className = "field-meta";

      if (field.field_id && field.field_id !== field.label) {
        const idEl = document.createElement("span");
        idEl.className = "field-id";
        idEl.textContent = `#${field.field_id}`;
        idEl.title = field.field_id;
        metaRow.appendChild(idEl);
      }

      if (field.required) {
        const flag = document.createElement("span");
        flag.className = "field-flag field-flag-required";
        flag.textContent = "Required";
        metaRow.appendChild(flag);
      }
      if (field.disabled) {
        const flag = document.createElement("span");
        flag.className = "field-flag field-flag-disabled";
        flag.textContent = "Disabled";
        metaRow.appendChild(flag);
      }
      if (field.readonly) {
        const flag = document.createElement("span");
        flag.className = "field-flag field-flag-readonly";
        flag.textContent = "Read-only";
        metaRow.appendChild(flag);
      }

      if (metaRow.childNodes.length > 0) {
        li.appendChild(metaRow);
      }

      if (Array.isArray(field.options) && field.options.length > 0) {
        const optEl = document.createElement("div");
        optEl.className = "field-options";
        const preview = field.options.slice(0, 4).join(", ");
        const extra = field.options.length > 4 ? ` +${field.options.length - 4} more` : "";
        optEl.textContent = `Options (${field.options.length}): ${preview}${extra}`;
        optEl.title = field.options.join(", ");
        li.appendChild(optEl);
      }

      fieldsListEl.appendChild(li);
    }
  }

  function renderState(state, busy = false) {
    const safeState = state || {};
    currentState = safeState;
    const status = safeState.status || "idle";
    const observing = Boolean(safeState.observing);

    statusBadge.textContent = STATUS_LABELS[status] || "Idle";
    statusBadge.className = `badge badge-${STATUS_LABELS[status] ? status : "idle"}`;

    pageDomainEl.textContent = safeState.pageDomain || "\u2014";
    fieldCountEl.textContent = String(
      Number.isFinite(safeState.fieldCount) ? safeState.fieldCount : 0
    );
    editableCountEl.textContent = String(
      Number.isFinite(safeState.editableCount) ? safeState.editableCount : 0
    );
    lastUpdatedEl.textContent = formatTimestamp(safeState.lastObservedAt);

    startBtn.disabled = busy || observing;
    stopBtn.disabled = busy || !observing;
    updateMatchButtonState(busy);

    renderVerifyList(safeState.verifyResult);
    renderMatchesList(safeState.matchResult);
    renderFieldsList(safeState.fields);

    if (safeState.lastError) {
      showError(safeState.lastError);
    } else if (!busy) {
      showError("");
    }
  }

  function sendRuntimeMessage(message) {
    return new Promise((resolve) => {
      chrome.runtime.sendMessage(message, (response) => {
        if (chrome.runtime.lastError) {
          resolve({
            ok: false,
            error: chrome.runtime.lastError.message || "Extension messaging error.",
          });
          return;
        }
        resolve(response || { ok: false, error: "Empty response from background script." });
      });
    });
  }

  async function uploadPdfDirectly(file) {
    showError("");
    if (!file || !file.name.toLowerCase().endsWith(".pdf")) {
      showError("Please drop a valid PDF file (.pdf).");
      return;
    }

    showDocStatus(`Reading "${file.name}"...`);
    const formData = new FormData();
    formData.append("file", file, file.name);

    try {
      const response = await fetch(UPLOAD_URL, { method: "POST", body: formData });
      const payload = await response.json().catch(() => null);
      if (!response.ok) {
        throw new Error(
          (payload && (payload.detail || payload.error)) ||
            "Could not read this PDF. Please check the file."
        );
      }
      const summary = {
        document_id: payload.document_id,
        filename: payload.filename,
        page_count: payload.page_count ?? 0,
        total_entries: payload.total_entries ?? 0,
        total_tables: payload.total_tables ?? 0,
        extracted_at: payload.extracted_at || new Date().toISOString(),
      };
      await chrome.storage.local.set({ [ACTIVE_DOC_KEY]: summary });
      await sendRuntimeMessage({ action: "CLEAR_TAB_RESULTS" });
      if (currentState) {
        currentState.matchResult = null;
        currentState.verifyResult = null;
      }
      renderDocument(summary);
      renderMatchesList(null);
      renderVerifyList(null);
      showFillStatus("");
      showDocStatus("");
    } catch (err) {
      showDocStatus("");
      if (err instanceof TypeError) {
        showError("Cannot connect to the local helper right now. Please make sure it is running.");
      } else {
        showError(err.message || "Upload failed. Please try again.");
      }
    }
  }

  async function refreshState() {
    const response = await sendRuntimeMessage({ action: "GET_STATE" });
    if (!response.ok) {
      renderState({ status: "error", observing: false, lastError: response.error });
      return;
    }
    activeTabId = response.tabId ?? activeTabId;
    renderDocument(response.activeDocument || null);
    renderState(response.state);
  }

  // Open a dedicated small upload window so OS file picker doesn't auto-close the popup on Windows.
  async function openUploadPicker() {
    showError("");
    await sendRuntimeMessage({ action: "OPEN_UPLOAD_WINDOW" });
  }

  uploadBtn.addEventListener("click", (event) => {
    event.stopPropagation();
    void openUploadPicker();
  });
  changeDocBtn.addEventListener("click", () => {
    void openUploadPicker();
  });
  docEmpty.addEventListener("click", () => {
    void openUploadPicker();
  });
  docEmpty.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      void openUploadPicker();
    }
  });

  // Also support direct drag-and-drop right inside the popup.
  ["dragenter", "dragover"].forEach((evt) => {
    docEmpty.addEventListener(evt, (event) => {
      event.preventDefault();
      docEmpty.classList.add("drop-zone-active");
    });
  });
  ["dragleave", "drop"].forEach((evt) => {
    docEmpty.addEventListener(evt, (event) => {
      event.preventDefault();
      docEmpty.classList.remove("drop-zone-active");
    });
  });
  docEmpty.addEventListener("drop", (event) => {
    const file = event.dataTransfer && event.dataTransfer.files && event.dataTransfer.files[0];
    if (file) {
      void uploadPdfDirectly(file);
    }
  });

  removeDocBtn.addEventListener("click", async () => {
    showError("");
    showFillStatus("");
    removeDocBtn.disabled = true;
    await sendRuntimeMessage({ action: "REMOVE_DOCUMENT" });
    removeDocBtn.disabled = false;
    if (currentState) {
      currentState.matchResult = null;
      currentState.verifyResult = null;
    }
    renderDocument(null);
    renderMatchesList(null);
    renderVerifyList(null);
    updateMatchButtonState(false);
  });

  startBtn.addEventListener("click", async () => {
    showError("");
    const currentDomain = pageDomainEl.textContent === "\u2014" ? "" : pageDomainEl.textContent;
    renderState(
      {
        status: "starting",
        observing: false,
        pageDomain: currentDomain,
        fieldCount: Number(fieldCountEl.textContent) || 0,
        editableCount: Number(editableCountEl.textContent) || 0,
      },
      true
    );

    const response = await sendRuntimeMessage({ action: "START_OBSERVATION" });
    if (!response.ok) {
      renderState(
        response.state || {
          status: "error",
          observing: false,
          lastError: response.error || "Failed to start observation.",
        },
        false
      );
      showError(response.error || "Failed to start observation.");
      return;
    }

    activeTabId = response.tabId ?? activeTabId;
    renderState(response.state, false);
  });

  stopBtn.addEventListener("click", async () => {
    showError("");
    startBtn.disabled = true;
    stopBtn.disabled = true;

    const response = await sendRuntimeMessage({ action: "STOP_OBSERVATION" });
    if (!response.ok) {
      renderState(response.state, false);
      showError(response.error || "Failed to stop observation.");
      return;
    }

    renderState(response.state, false);
  });

  matchBtn.addEventListener("click", async () => {
    showError("");
    showFillStatus("");
    const prevLabel = matchBtn.textContent;
    matchBtn.textContent = "Matching...";
    updateMatchButtonState(true);

    const response = await sendRuntimeMessage({ action: "MATCH_DOCUMENT" });
    matchBtn.textContent = prevLabel;
    if (!response.ok) {
      updateMatchButtonState(false);
      showError(response.error || "Could not match document to form.");
      return;
    }

    renderState(response.state, false);
  });

  fillBtn.addEventListener("click", async () => {
    showError("");
    showFillStatus("");
    fillBtn.disabled = true;
    fillBtn.textContent = "Filling...";

    const response = await sendRuntimeMessage({ action: "FILL_MATCHED_FIELDS" });
    updateMatchButtonState(false);
    if (!response.ok) {
      showError(response.error || "Could not fill fields on the page.");
      return;
    }

    const r = response.report || {};
    const filled = r.filledCount ?? 0;
    const failed = r.failedCount ?? 0;
    showFillStatus(
      failed > 0
        ? `Filled ${filled} field${filled === 1 ? "" : "s"} (${failed} skipped). Click Verify Values to check.`
        : `Filled ${filled} field${filled === 1 ? "" : "s"}! Click Verify Values to check against the PDF.`
    );
  });

  verifyBtn.addEventListener("click", async () => {
    showError("");
    showFillStatus("");
    verifyBtn.disabled = true;
    verifyBtn.textContent = "Verifying...";

    const response = await sendRuntimeMessage({ action: "VERIFY_FIELDS" });
    verifyBtn.textContent = "Verify Values";
    if (!response.ok) {
      updateMatchButtonState(false);
      showError(response.error || "Could not verify form values.");
      return;
    }

    renderState(response.state, false);
    const s = response.verifyResult && response.verifyResult.summary ? response.verifyResult.summary : {};
    showFillStatus(
      s.all_verified
        ? `All ${s.verified_count ?? 0} verified! Ready for your review before submitting.`
        : `Found ${s.mismatch_count ?? 0} mismatch(es) and ${s.missing_count ?? 0} missing field(s).`
    );
  });

  retryBtn.addEventListener("click", async () => {
    showError("");
    showFillStatus("");
    retryBtn.disabled = true;
    retryBtn.textContent = "Retrying...";

    const response = await sendRuntimeMessage({ action: "RETRY_FAILED_FIELDS" });
    if (!response.ok) {
      updateMatchButtonState(false);
      showError(response.error || "Retry failed.");
      return;
    }

    renderState(response.state, false);
    const s = response.verifyResult && response.verifyResult.summary ? response.verifyResult.summary : {};
    showFillStatus(
      s.all_verified
        ? `Retry succeeded! All ${s.verified_count ?? 0} fields verified.`
        : `Retry completed: ${s.verified_count ?? 0} verified, ${s.mismatch_count ?? 0} mismatch(es), ${s.missing_count ?? 0} missing.`
    );
  });

  chrome.runtime.onMessage.addListener((message) => {
    if (!message) {
      return;
    }
    if (message.action === "STATE_UPDATED") {
      if (activeTabId === null || message.tabId === activeTabId) {
        renderState(message.state, false);
      }
    } else if (message.action === "DOCUMENT_UPDATED") {
      if (currentState) {
        currentState.matchResult = null;
        currentState.verifyResult = null;
      }
      showFillStatus("");
      renderDocument(message.document || null);
      renderMatchesList(null);
      renderVerifyList(null);
      updateMatchButtonState(false);
    }
  });

  document.addEventListener("DOMContentLoaded", refreshState);
})();
