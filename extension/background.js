const BACKEND_BASE_URL = "http://127.0.0.1:8000";
const BACKEND_OBSERVE_URL = `${BACKEND_BASE_URL}/api/observe`;
const BACKEND_DOCUMENTS_URL = `${BACKEND_BASE_URL}/api/documents`;
const BACKEND_MATCH_URL = `${BACKEND_BASE_URL}/api/intelligence/match`;
const BACKEND_VERIFY_URL = `${BACKEND_BASE_URL}/api/verify`;
const REQUEST_TIMEOUT_MS = 15000;
const STORAGE_KEY = "tabObservationStates";
const ACTIVE_DOC_KEY = "activeUploadedDocument";

const RESTRICTED_PREFIXES = [
  "chrome://",
  "chrome-extension://",
  "edge://",
  "brave://",
  "about:",
  "devtools://",
  "view-source:",
  "https://chromewebstore.google.com",
  "https://chrome.google.com/webstore",
];

let memoryStateFallback = {};

function defaultTabState(pageDomain = "") {
  return {
    observing: false,
    status: "idle",
    pageDomain,
    fieldCount: 0,
    editableCount: 0,
    fields: [],
    lastObservation: null,
    matchResult: null,
    verifyResult: null,
    lastObservedAt: null,
    lastError: null,
  };
}

function getDomainFromUrl(url) {
  if (!url) {
    return "";
  }
  try {
    const parsed = new URL(url);
    if (parsed.protocol === "file:") {
      return "local-file";
    }
    return parsed.hostname || parsed.protocol.replace(":", "");
  } catch {
    return "";
  }
}

function isRestrictedUrl(url) {
  if (!url || typeof url !== "string") {
    return true;
  }
  const lower = url.toLowerCase();
  return RESTRICTED_PREFIXES.some((prefix) => lower.startsWith(prefix));
}

async function readAllStates() {
  try {
    if (chrome.storage && chrome.storage.session) {
      const result = await chrome.storage.session.get(STORAGE_KEY);
      return result[STORAGE_KEY] || {};
    }
  } catch {
    // Fall back to in-memory store if session storage is unavailable.
  }
  return memoryStateFallback;
}

async function writeAllStates(states) {
  memoryStateFallback = states;
  try {
    if (chrome.storage && chrome.storage.session) {
      await chrome.storage.session.set({ [STORAGE_KEY]: states });
    }
  } catch {
    // Keep memory fallback synchronized.
  }
}

async function getTabState(tabId, fallbackDomain = "") {
  const states = await readAllStates();
  return states[String(tabId)] || defaultTabState(fallbackDomain);
}

async function setTabState(tabId, partialState) {
  const states = await readAllStates();
  const key = String(tabId);
  const nextState = {
    ...(states[key] || defaultTabState()),
    ...partialState,
  };
  states[key] = nextState;
  await writeAllStates(states);
  broadcastState(tabId, nextState);
  return nextState;
}

async function deleteTabState(tabId) {
  const states = await readAllStates();
  const key = String(tabId);
  if (key in states) {
    delete states[key];
    await writeAllStates(states);
  }
}

function broadcastState(tabId, state) {
  chrome.runtime.sendMessage({ action: "STATE_UPDATED", tabId, state }, () => {
    // Ignore error when popup is closed and no listener exists.
    void chrome.runtime.lastError;
  });
}

async function getActiveTab() {
  const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
  return tabs && tabs.length > 0 ? tabs[0] : null;
}

function sendTabMessage(tabId, payload) {
  return new Promise((resolve, reject) => {
    chrome.tabs.sendMessage(tabId, payload, (response) => {
      if (chrome.runtime.lastError) {
        reject(new Error(chrome.runtime.lastError.message || "Could not reach page script."));
        return;
      }
      resolve(response);
    });
  });
}

async function postObservationToBackend(observation) {
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);

  try {
    const response = await fetch(BACKEND_OBSERVE_URL, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify(observation),
      signal: controller.signal,
    });

    if (!response.ok) {
      let detail = `Backend returned HTTP ${response.status}.`;
      try {
        const body = await response.json();
        if (body && body.error) {
          detail = `${body.error} (HTTP ${response.status})`;
        }
      } catch {
        // Ignore JSON parsing failure on error body.
      }
      throw new Error(detail);
    }

    return await response.json();
  } catch (error) {
    if (error && error.name === "AbortError") {
      throw new Error("Timed out connecting to the FastAPI backend at http://127.0.0.1:8000.");
    }
    if (error instanceof TypeError) {
      throw new Error(
        "Unable to reach FastAPI backend at http://127.0.0.1:8000. Verify the server is running."
      );
    }
    throw error;
  } finally {
    clearTimeout(timeoutId);
  }
}

async function getActiveDocument() {
  try {
    const result = await chrome.storage.local.get(ACTIVE_DOC_KEY);
    return result[ACTIVE_DOC_KEY] || null;
  } catch {
    return null;
  }
}

async function clearAllTabMatchResults() {
  const states = await readAllStates();
  let changed = false;
  for (const key of Object.keys(states)) {
    if (states[key] && (states[key].matchResult || states[key].verifyResult)) {
      states[key] = { ...states[key], matchResult: null, verifyResult: null };
      changed = true;
    }
  }
  if (changed) {
    await writeAllStates(states);
  }
  return { ok: true };
}

async function clearActiveDocument() {
  const existing = await getActiveDocument();
  if (existing && existing.document_id) {
    try {
      await fetch(`${BACKEND_DOCUMENTS_URL}/${encodeURIComponent(existing.document_id)}`, {
        method: "DELETE",
      });
    } catch {
      // Best-effort cleanup; always remove local selection.
    }
  }
  await chrome.storage.local.remove(ACTIVE_DOC_KEY);
  await clearAllTabMatchResults();
  return { ok: true };
}

async function handleOpenUploadWindow() {
  const url = chrome.runtime.getURL("upload.html");
  await chrome.windows.create({
    url,
    type: "popup",
    width: 440,
    height: 500,
    focused: true,
  });
  return { ok: true };
}

async function handleMatchDocument() {
  const doc = await getActiveDocument();
  if (!doc || !doc.document_id) {
    return { ok: false, error: "Please upload a PDF document first." };
  }

  const tab = await getActiveTab();
  if (!tab || typeof tab.id !== "number") {
    return { ok: false, error: "No active browser tab found." };
  }

  const current = await getTabState(tab.id, getDomainFromUrl(tab.url));
  if (!current.lastObservation || !Array.isArray(current.fields) || current.fields.length === 0) {
    return { ok: false, error: "Please scan the webpage form first using Start Observation." };
  }

  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);

  try {
    const response = await fetch(BACKEND_MATCH_URL, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        document_id: doc.document_id,
        observation: current.lastObservation,
      }),
      signal: controller.signal,
    });

    const body = await response.json().catch(() => null);
    if (!response.ok) {
      const detail =
        (body && (body.detail || body.error)) ||
        "Could not match your document to this form. Please try again.";
      throw new Error(detail);
    }

    const state = await setTabState(tab.id, {
      ...current,
      matchResult: body,
      verifyResult: null,
      lastError: null,
    });
    return { ok: true, tabId: tab.id, state, matchResult: body };
  } catch (err) {
    let error = err.message || "Could not match your document right now.";
    if (err && err.name === "AbortError") {
      error = "Matching took too long. Please try again.";
    } else if (err instanceof TypeError) {
      error = "Cannot connect to the local helper right now. Please make sure it is running.";
    }
    const state = await setTabState(tab.id, { ...current, lastError: error });
    return { ok: false, tabId: tab.id, error, state };
  } finally {
    clearTimeout(timeoutId);
  }
}

async function handleFillMatchedFields() {
  const tab = await getActiveTab();
  if (!tab || typeof tab.id !== "number") {
    return { ok: false, error: "No active browser tab found." };
  }

  const current = await getTabState(tab.id, getDomainFromUrl(tab.url));
  const matches = current.matchResult && Array.isArray(current.matchResult.matches)
    ? current.matchResult.matches
    : [];

  const fills = matches
    .filter(
      (m) =>
        m.status === "matched" &&
        !m.needs_review &&
        m.selected_value !== null &&
        m.selected_value !== undefined &&
        String(m.selected_value).trim() !== ""
    )
    .map((m) => ({
      field_id: m.field_id,
      value: String(m.selected_value),
    }));

  if (fills.length === 0) {
    return { ok: false, error: "No confident matched fields are ready to fill yet." };
  }

  try {
    const response = await sendTabMessage(tab.id, { action: "FILL_FIELDS", fills });
    if (!response || !response.ok) {
      return { ok: false, error: (response && response.error) || "Could not fill fields on page." };
    }
    return { ok: true, tabId: tab.id, report: response.report };
  } catch (err) {
    return {
      ok: false,
      error: `Could not reach the page to fill fields (${err.message}). Re-run Start Observation and try again.`,
    };
  }
}

async function handleVerifyFields() {
  const tab = await getActiveTab();
  if (!tab || typeof tab.id !== "number") {
    return { ok: false, error: "No active browser tab found." };
  }

  const current = await getTabState(tab.id, getDomainFromUrl(tab.url));
  const matches =
    current.matchResult && Array.isArray(current.matchResult.matches)
      ? current.matchResult.matches
      : [];

  if (matches.length === 0) {
    return { ok: false, error: "Please run Match PDF to Form before verifying." };
  }

  // Only read back non-skipped fields explicitly present in the match plan.
  const targetIds = matches
    .filter((m) => m && m.field_id && !String(m.status || "").startsWith("skipped_"))
    .map((m) => m.field_id);

  let readRes;
  try {
    readRes = await sendTabMessage(tab.id, { action: "READ_FILLED_VALUES", field_ids: targetIds });
  } catch (err) {
    return {
      ok: false,
      error: `Could not read page fields to verify (${err.message}). Re-run Start Observation and try again.`,
    };
  }

  if (!readRes || !readRes.ok || !Array.isArray(readRes.values)) {
    return { ok: false, error: (readRes && readRes.error) || "Could not read filled values." };
  }

  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);

  try {
    const response = await fetch(BACKEND_VERIFY_URL, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        matches,
        entered_values: readRes.values,
        page_domain: current.pageDomain || getDomainFromUrl(tab.url),
      }),
      signal: controller.signal,
    });

    const body = await response.json().catch(() => null);
    if (!response.ok) {
      throw new Error(
        (body && (body.detail || body.error)) || "Verification failed. Please try again."
      );
    }

    // Visual feedback on webpage (green=verified, red=mismatch, amber=missing).
    try {
      await sendTabMessage(tab.id, {
        action: "HIGHLIGHT_VERIFICATION",
        results: body.results || [],
      });
    } catch {
      // Non-fatal highlight failure.
    }

    const state = await setTabState(tab.id, {
      ...current,
      verifyResult: body,
      lastError: null,
    });
    return { ok: true, tabId: tab.id, state, verifyResult: body };
  } catch (err) {
    const error =
      err && err.name === "AbortError"
        ? "Verification timed out. Please try again."
        : err instanceof TypeError
        ? "Cannot connect to the local helper right now. Please make sure it is running."
        : err.message || "Verification failed.";
    const state = await setTabState(tab.id, { ...current, lastError: error });
    return { ok: false, tabId: tab.id, error, state };
  } finally {
    clearTimeout(timeoutId);
  }
}

async function handleRetryFailedFields() {
  const tab = await getActiveTab();
  if (!tab || typeof tab.id !== "number") {
    return { ok: false, error: "No active browser tab found." };
  }

  const current = await getTabState(tab.id, getDomainFromUrl(tab.url));
  const retryFills =
    current.verifyResult && Array.isArray(current.verifyResult.retry_fills)
      ? current.verifyResult.retry_fills
      : [];

  if (retryFills.length === 0) {
    return { ok: false, error: "No mismatched or missing fields can be safely retried." };
  }

  try {
    const fillRes = await sendTabMessage(tab.id, { action: "FILL_FIELDS", fills: retryFills });
    if (!fillRes || !fillRes.ok) {
      return { ok: false, error: (fillRes && fillRes.error) || "Retry fill failed." };
    }
  } catch (err) {
    return { ok: false, error: `Could not reach the page to retry (${err.message}).` };
  }

  // Re-verify automatically once after safe retry (bounded single pass).
  return await handleVerifyFields();
}

async function handleStartObservation() {
  const tab = await getActiveTab();
  if (!tab || typeof tab.id !== "number") {
    return {
      ok: false,
      error: "No active browser tab found.",
      state: defaultTabState(),
    };
  }

  const pageDomain = getDomainFromUrl(tab.url);

  if (!tab.url) {
    const error =
      "Tab access is not granted yet. Click the extension toolbar icon on the webpage and try again.";
    const state = await setTabState(tab.id, {
      observing: false,
      status: "error",
      pageDomain: "",
      fieldCount: 0,
      editableCount: 0,
      fields: [],
      lastObservation: null,
      matchResult: null,
      verifyResult: null,
      lastObservedAt: null,
      lastError: error,
    });
    return { ok: false, tabId: tab.id, error, state };
  }

  if (isRestrictedUrl(tab.url)) {
    const error =
      "Cannot observe restricted browser pages (e.g., chrome://, edge://, or Web Store). Open a regular website or local HTML test page.";
    const state = await setTabState(tab.id, {
      observing: false,
      status: "error",
      pageDomain,
      fieldCount: 0,
      editableCount: 0,
      fields: [],
      lastObservation: null,
      matchResult: null,
      verifyResult: null,
      lastObservedAt: null,
      lastError: error,
    });
    return { ok: false, tabId: tab.id, error, state };
  }

  try {
    await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      files: ["content.js"],
    });
  } catch (err) {
    const isFileUrl = tab.url && tab.url.startsWith("file://");
    const error = isFileUrl
      ? "Cannot access this local file URL. Enable 'Allow access to file URLs' for this extension in chrome://extensions/ (or edge://extensions/, brave://extensions/)."
      : `Unable to inject observer script: ${err.message || "Permission denied."}`;
    const state = await setTabState(tab.id, {
      observing: false,
      status: "error",
      pageDomain,
      fieldCount: 0,
      editableCount: 0,
      fields: [],
      lastObservation: null,
      matchResult: null,
      verifyResult: null,
      lastObservedAt: null,
      lastError: error,
    });
    return { ok: false, tabId: tab.id, error, state };
  }

  let startResponse;
  try {
    startResponse = await sendTabMessage(tab.id, { action: "START_OBSERVER" });
  } catch (err) {
    const error = `Failed to start observer in tab: ${err.message}`;
    const state = await setTabState(tab.id, {
      observing: false,
      status: "error",
      pageDomain,
      fieldCount: 0,
      editableCount: 0,
      fields: [],
      lastObservation: null,
      matchResult: null,
      verifyResult: null,
      lastObservedAt: null,
      lastError: error,
    });
    return { ok: false, tabId: tab.id, error, state };
  }

  if (!startResponse || !startResponse.ok || !startResponse.observation) {
    const error =
      (startResponse && startResponse.error) || "Observer did not return valid page data.";
    const state = await setTabState(tab.id, {
      observing: false,
      status: "error",
      pageDomain,
      fieldCount: 0,
      editableCount: 0,
      fields: [],
      lastObservation: null,
      matchResult: null,
      verifyResult: null,
      lastObservedAt: null,
      lastError: error,
    });
    return { ok: false, tabId: tab.id, error, state };
  }

  try {
    const result = await postObservationToBackend(startResponse.observation);
    const state = await setTabState(tab.id, {
      observing: true,
      status: "observing",
      pageDomain: result.page_domain || pageDomain,
      fieldCount: result.total_fields ?? 0,
      editableCount: result.editable_fields ?? 0,
      fields: Array.isArray(result.fields) ? result.fields : [],
      lastObservation: startResponse.observation,
      matchResult: null,
      verifyResult: null,
      lastObservedAt: result.observed_at || new Date().toISOString(),
      lastError: null,
    });
    return { ok: true, tabId: tab.id, state, observationResult: result };
  } catch (err) {
    // Stop content observer cleanly so background state and content state stay aligned.
    try {
      await sendTabMessage(tab.id, { action: "STOP_OBSERVER" });
    } catch {
      // Ignore if tab closed or navigated away.
    }
    const error = err.message || "Failed to send observation to backend.";
    const state = await setTabState(tab.id, {
      observing: false,
      status: "error",
      pageDomain,
      fieldCount: 0,
      editableCount: 0,
      fields: [],
      lastObservation: null,
      matchResult: null,
      verifyResult: null,
      lastObservedAt: null,
      lastError: error,
    });
    return { ok: false, tabId: tab.id, error, state };
  }
}

async function handleStopObservation() {
  const tab = await getActiveTab();
  if (!tab || typeof tab.id !== "number") {
    return {
      ok: true,
      state: defaultTabState(),
    };
  }

  try {
    await sendTabMessage(tab.id, { action: "STOP_OBSERVER" });
  } catch {
    // Tab may already be closed, reloaded, or content script not injected.
  }

  const current = await getTabState(tab.id, getDomainFromUrl(tab.url));
  const state = await setTabState(tab.id, {
    ...current,
    observing: false,
    status: "stopped",
    lastError: null,
  });

  return { ok: true, tabId: tab.id, state };
}

async function handleObservationData(sender, observation) {
  const tabId = sender && sender.tab ? sender.tab.id : null;
  if (typeof tabId !== "number") {
    return { ok: false, error: "Missing sender tab information." };
  }

  const current = await getTabState(tabId);
  if (!current.observing) {
    return { ok: false, ignored: true };
  }

  try {
    const result = await postObservationToBackend(observation);
    const state = await setTabState(tabId, {
      observing: true,
      status: "observing",
      pageDomain: result.page_domain || current.pageDomain,
      fieldCount: result.total_fields ?? 0,
      editableCount: result.editable_fields ?? 0,
      fields: Array.isArray(result.fields) ? result.fields : [],
      lastObservation: observation,
      lastObservedAt: result.observed_at || new Date().toISOString(),
      lastError: null,
    });
    return { ok: true, state };
  } catch (err) {
    const error = err.message || "Failed to send updated observation to backend.";
    await setTabState(tabId, {
      ...current,
      lastError: error,
    });
    return { ok: false, error };
  }
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || !message.action) {
    sendResponse({ ok: false, error: "Invalid message." });
    return false;
  }

  if (message.action === "GET_STATE") {
    getActiveTab()
      .then(async (tab) => {
        const activeDocument = await getActiveDocument();
        if (!tab || typeof tab.id !== "number") {
          sendResponse({ ok: true, tabId: null, state: defaultTabState(), activeDocument });
          return;
        }
        const state = await getTabState(tab.id, getDomainFromUrl(tab.url));
        sendResponse({ ok: true, tabId: tab.id, state, activeDocument });
      })
      .catch((err) => {
        sendResponse({ ok: false, error: err.message || "Failed to read extension state." });
      });
    return true;
  }

  if (message.action === "OPEN_UPLOAD_WINDOW") {
    handleOpenUploadWindow()
      .then(sendResponse)
      .catch((err) => sendResponse({ ok: false, error: err.message || "Could not open upload window." }));
    return true;
  }

  if (message.action === "REMOVE_DOCUMENT") {
    clearActiveDocument()
      .then(sendResponse)
      .catch((err) => sendResponse({ ok: false, error: err.message || "Could not remove document." }));
    return true;
  }

  if (message.action === "CLEAR_TAB_RESULTS" || message.action === "DOCUMENT_UPDATED") {
    clearAllTabMatchResults()
      .then(sendResponse)
      .catch((err) => sendResponse({ ok: false, error: err.message || "Could not clear match state." }));
    return true;
  }

  if (message.action === "MATCH_DOCUMENT") {
    handleMatchDocument()
      .then(sendResponse)
      .catch((err) => sendResponse({ ok: false, error: err.message || "Could not match document." }));
    return true;
  }

  if (message.action === "FILL_MATCHED_FIELDS") {
    handleFillMatchedFields()
      .then(sendResponse)
      .catch((err) => sendResponse({ ok: false, error: err.message || "Could not fill matched fields." }));
    return true;
  }

  if (message.action === "VERIFY_FIELDS") {
    handleVerifyFields()
      .then(sendResponse)
      .catch((err) => sendResponse({ ok: false, error: err.message || "Could not verify fields." }));
    return true;
  }

  if (message.action === "RETRY_FAILED_FIELDS") {
    handleRetryFailedFields()
      .then(sendResponse)
      .catch((err) => sendResponse({ ok: false, error: err.message || "Could not retry failed fields." }));
    return true;
  }

  if (message.action === "START_OBSERVATION") {
    handleStartObservation()
      .then(sendResponse)
      .catch((err) => {
        sendResponse({ ok: false, error: err.message || "Unexpected error starting observation." });
      });
    return true;
  }

  if (message.action === "STOP_OBSERVATION") {
    handleStopObservation()
      .then(sendResponse)
      .catch((err) => {
        sendResponse({ ok: false, error: err.message || "Unexpected error stopping observation." });
      });
    return true;
  }

  if (message.action === "OBSERVATION_DATA") {
    handleObservationData(sender, message.observation)
      .then(sendResponse)
      .catch((err) => {
        sendResponse({ ok: false, error: err.message || "Failed to forward observation." });
      });
    return true;
  }

  return false;
});

chrome.tabs.onRemoved.addListener((tabId) => {
  void deleteTabState(tabId);
});

chrome.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
  if (changeInfo.status === "loading" || changeInfo.status === "complete") {
    getTabState(tabId).then((state) => {
      if (!state.observing) {
        return;
      }
      // Distinguish full reload/navigation (content script unloaded) from SPA pushState (still alive).
      sendTabMessage(tabId, { action: "PING" })
        .then((res) => {
          if (!res || !res.observing) {
            const nextDomain =
              getDomainFromUrl(changeInfo.url || (tab && tab.url) || "") || state.pageDomain;
            void setTabState(tabId, {
              ...defaultTabState(nextDomain),
              status: "stopped",
              lastError: null,
            });
          }
        })
        .catch(() => {
          const nextDomain =
            getDomainFromUrl(changeInfo.url || (tab && tab.url) || "") || state.pageDomain;
          void setTabState(tabId, {
            ...defaultTabState(nextDomain),
            status: "stopped",
            lastError: null,
          });
        });
    });
  }
});
