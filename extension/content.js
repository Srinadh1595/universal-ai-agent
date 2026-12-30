(() => {
  if (window.__universalAiObserverInitialized) {
    return;
  }
  window.__universalAiObserverInitialized = true;

  const DEBOUNCE_MS = 350;
  const MAX_LABEL_LENGTH = 200;
  const MAX_OPTIONS = 200;

  const EXCLUDED_INPUT_TYPES = new Set([
    "password",
    "hidden",
    "file",
    "submit",
    "button",
    "reset",
    "image",
  ]);

  const SENSITIVE_AUTOCOMPLETE_TOKENS = new Set([
    "current-password",
    "new-password",
    "one-time-code",
    "cc-name",
    "cc-given-name",
    "cc-additional-name",
    "cc-family-name",
    "cc-number",
    "cc-exp",
    "cc-exp-month",
    "cc-exp-year",
    "cc-csc",
    "cc-type",
  ]);

  const SENSITIVE_IDENTIFIER_PATTERN =
    /(?:^|[\s_\-.])(password|passwd|pwd|cvv|cvc|csc|cc_?number|credit.?card|auth.?token|access.?token|refresh.?token|api.?key|secret.?key|private.?key)(?:$|[\s_\-.])/i;

  const NON_PAYMENT_CARD_PREFIX =
    /(?:loyalty|id|member|membership|library|gift|student|employee|health|insurance|sim|pan|aadhaar|voter|ration)[\s_\-.]+card[\s_\-.]*number/i;

  const SENSITIVE_URL_PARAMS = new Set([
    "token",
    "access_token",
    "id_token",
    "refresh_token",
    "code",
    "api_key",
    "apikey",
    "key",
    "secret",
    "password",
    "passwd",
    "auth",
    "session",
    "session_id",
    "jwt",
  ]);

  const CONTROL_SELECTOR = [
    "input",
    "textarea",
    "select",
    '[contenteditable="true" i]',
    '[contenteditable=""]',
    '[contenteditable="plaintext-only" i]',
  ].join(",");

  const OBSERVER_ATTRIBUTE_FILTER = [
    "style",
    "class",
    "hidden",
    "disabled",
    "readonly",
    "required",
    "aria-hidden",
    "aria-disabled",
    "aria-readonly",
    "aria-required",
    "aria-label",
    "aria-labelledby",
    "placeholder",
    "contenteditable",
    "type",
  ];

  let isObserving = false;
  let mutationObserver = null;
  let debounceTimer = null;
  let urlPollTimer = null;
  let lastHref = "";
  let lastFingerprint = "";

  function normalizeText(value, maxLength = MAX_LABEL_LENGTH) {
    if (typeof value !== "string") {
      return "";
    }
    const cleaned = value.replace(/\s+/g, " ").trim();
    return cleaned.length > maxLength ? cleaned.slice(0, maxLength).trim() : cleaned;
  }

  function sanitizeUrl(rawUrl) {
    try {
      const parsed = new URL(rawUrl);
      if (parsed.protocol === "file:") {
        return parsed.href;
      }
      const params = new URLSearchParams(parsed.search);
      let modified = false;
      for (const key of Array.from(params.keys())) {
        if (SENSITIVE_URL_PARAMS.has(key.toLowerCase())) {
          params.set(key, "[REDACTED]");
          modified = true;
        }
      }
      if (modified) {
        parsed.search = params.toString();
      }
      if (parsed.hash && parsed.hash.includes("=")) {
        const rawHash = parsed.hash.slice(1);
        const hashParams = new URLSearchParams(rawHash);
        let hashModified = false;
        for (const key of Array.from(hashParams.keys())) {
          if (SENSITIVE_URL_PARAMS.has(key.toLowerCase())) {
            hashParams.set(key, "[REDACTED]");
            hashModified = true;
          }
        }
        if (hashModified) {
          parsed.hash = `#${hashParams.toString()}`;
        }
      }
      return parsed.href;
    } catch {
      return rawUrl;
    }
  }

  function getPageDomain(rawUrl) {
    try {
      const parsed = new URL(rawUrl);
      if (parsed.protocol === "file:") {
        return "local-file";
      }
      return parsed.hostname || parsed.protocol.replace(":", "");
    } catch {
      return "unknown";
    }
  }

  function isElementVisible(element) {
    if (!element || !element.isConnected) {
      return false;
    }
    if (element.hasAttribute("hidden")) {
      return false;
    }
    if (element.getAttribute("aria-hidden") === "true") {
      return false;
    }

    const rect = element.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) {
      return false;
    }

    const style = window.getComputedStyle(element);
    if (
      style.display === "none" ||
      style.visibility === "hidden" ||
      style.visibility === "collapse" ||
      parseFloat(style.opacity) === 0
    ) {
      return false;
    }

    // Detect visually hidden (sr-only) elements using CSS clip / clip-path.
    const clip = (style.clip || "").replace(/\s+/g, "").toLowerCase();
    if (clip === "rect(0px,0px,0px,0px)" || clip === "rect(0,0,0,0)") {
      return false;
    }
    const clipPath = (style.clipPath || "").replace(/\s+/g, "").toLowerCase();
    if (clipPath.includes("inset(100%)") || clipPath.includes("inset(50%)")) {
      return false;
    }
    if (style.overflow === "hidden" && rect.width <= 1 && rect.height <= 1) {
      return false;
    }

    let parent = element.parentElement;
    while (parent) {
      if (parent.hasAttribute("hidden") || parent.getAttribute("aria-hidden") === "true") {
        return false;
      }
      const parentStyle = window.getComputedStyle(parent);
      if (parentStyle.display === "none" || parseFloat(parentStyle.opacity) === 0) {
        return false;
      }
      parent = parent.parentElement;
    }

    return true;
  }

  function isSensitiveField(element, fieldType) {
    if (EXCLUDED_INPUT_TYPES.has(fieldType)) {
      return true;
    }

    const autocompleteAttr = (element.getAttribute("autocomplete") || "").toLowerCase();
    if (autocompleteAttr) {
      const tokens = autocompleteAttr.split(/\s+/);
      if (tokens.some((token) => SENSITIVE_AUTOCOMPLETE_TOKENS.has(token))) {
        return true;
      }
    }

    const idAndName = `${element.id || ""} ${element.getAttribute("name") || ""}`;
    if (SENSITIVE_IDENTIFIER_PATTERN.test(idAndName)) {
      return true;
    }
    if (
      /(?:^|[\s_\-.])card.?number(?:$|[\s_\-.])/i.test(idAndName) &&
      !NON_PAYMENT_CARD_PREFIX.test(idAndName)
    ) {
      return true;
    }

    return false;
  }

  function extractCleanLabelText(node) {
    if (!node) {
      return "";
    }
    const clone = node.cloneNode(true);
    clone
      .querySelectorAll("input, select, textarea, option, script, style")
      .forEach((child) => child.remove());
    return normalizeText(clone.textContent || "");
  }

  function findAssociatedHtmlLabel(element) {
    if (element.labels && element.labels.length > 0) {
      for (const lbl of element.labels) {
        const text = extractCleanLabelText(lbl);
        if (text) {
          return text;
        }
      }
    }

    if (element.id) {
      try {
        const selector = `label[for="${CSS.escape(element.id)}"]`;
        const explicitLabel = document.querySelector(selector);
        if (explicitLabel) {
          const text = extractCleanLabelText(explicitLabel);
          if (text) {
            return text;
          }
        }
      } catch {
        // Ignore invalid selector edge cases.
      }
    }

    const wrappingLabel = element.closest("label");
    if (wrappingLabel) {
      return extractCleanLabelText(wrappingLabel);
    }

    return "";
  }

  function findAriaLabelledBy(element) {
    const labelledBy = element.getAttribute("aria-labelledby");
    if (!labelledBy) {
      return "";
    }
    const parts = [];
    for (const refId of labelledBy.split(/\s+/)) {
      if (!refId) {
        continue;
      }
      const refElement = document.getElementById(refId);
      if (refElement) {
        const text = extractCleanLabelText(refElement);
        if (text) {
          parts.push(text);
        }
      }
    }
    return normalizeText(parts.join(" "));
  }

  function findNearbyOrLegendLabel(element) {
    const prev = element.previousElementSibling;
    if (prev && !prev.matches(CONTROL_SELECTOR)) {
      const allowedTags = new Set(["LABEL", "SPAN", "DIV", "P", "STRONG", "B", "DT", "TH"]);
      if (allowedTags.has(prev.tagName) && !prev.querySelector(CONTROL_SELECTOR)) {
        const text = normalizeText(prev.textContent || "", 80);
        if (text) {
          return text;
        }
      }
    }

    const fieldset = element.closest("fieldset");
    if (fieldset) {
      const legend = fieldset.querySelector(":scope > legend");
      if (legend) {
        const legendText = normalizeText(legend.textContent || "");
        if (legendText) {
          return legendText;
        }
      }
    }

    const cell = element.closest("td");
    if (cell && cell.previousElementSibling && !cell.previousElementSibling.querySelector(CONTROL_SELECTOR)) {
      const cellText = normalizeText(cell.previousElementSibling.textContent || "", 80);
      if (cellText) {
        return cellText;
      }
    }

    // Fallback for legacy HTML such as "First name:<br><input>".
    let prevNode = element.previousSibling;
    while (prevNode) {
      if (prevNode.nodeType === Node.TEXT_NODE) {
        const rawText = normalizeText(prevNode.textContent || "", 80);
        if (rawText) {
          return rawText;
        }
      } else if (prevNode.nodeType === Node.ELEMENT_NODE) {
        const tag = prevNode.tagName.toUpperCase();
        if (tag !== "BR") {
          break;
        }
      }
      prevNode = prevNode.previousSibling;
    }

    return "";
  }

  function discoverLabel(element) {
    // 1. Associated HTML label
    const htmlLabel = findAssociatedHtmlLabel(element);
    if (htmlLabel) {
      return htmlLabel;
    }

    // 2. Accessible aria-label
    const ariaLabel = normalizeText(element.getAttribute("aria-label") || "");
    if (ariaLabel) {
      return ariaLabel;
    }

    // 3. aria-labelledby reference
    const labelledBy = findAriaLabelledBy(element);
    if (labelledBy) {
      return labelledBy;
    }

    // 4. Associated fieldset legend or nearby label
    const nearbyLabel = findNearbyOrLegendLabel(element);
    if (nearbyLabel) {
      return nearbyLabel;
    }

    // 5. Placeholder
    const placeholder = normalizeText(element.getAttribute("placeholder") || "");
    if (placeholder) {
      return placeholder;
    }

    // 6. Name or ID fallback
    return normalizeText(element.getAttribute("name") || element.id || "");
  }

  function isFieldDisabled(element) {
    if (element.disabled || element.getAttribute("aria-disabled") === "true") {
      return true;
    }
    const disabledFieldset = element.closest("fieldset[disabled]");
    if (!disabledFieldset) {
      return false;
    }
    const firstLegend = disabledFieldset.querySelector(":scope > legend");
    if (firstLegend && firstLegend.contains(element)) {
      return false;
    }
    return true;
  }

  function isFieldReadOnly(element, tag) {
    if (element.getAttribute("aria-readonly") === "true") {
      return true;
    }
    if (tag === "input" || tag === "textarea") {
      return Boolean(element.readOnly);
    }
    return false;
  }

  function extractSelectOptions(selectElement) {
    const options = [];
    for (const opt of selectElement.options) {
      if (options.length >= MAX_OPTIONS) {
        break;
      }
      const label = normalizeText(opt.textContent || opt.label || "");
      const hasValue = (opt.getAttribute("value") || "").trim() !== "";
      // Skip empty-value placeholder options (e.g., <option value="">Select...</option>).
      if (!label || (!hasValue && selectElement.options.length > 1)) {
        continue;
      }
      options.push(label);
    }
    return options;
  }

  function resolveFieldType(element, tag) {
    if (tag === "input") {
      return (element.getAttribute("type") || "text").trim().toLowerCase();
    }
    if (tag === "textarea") {
      return "textarea";
    }
    if (tag === "select") {
      return element.multiple ? "select-multiple" : "select";
    }
    return "contenteditable";
  }

  function buildUniqueFieldId(element, index, usedIds) {
    const base =
      normalizeText(element.id || "") ||
      normalizeText(element.getAttribute("name") || "") ||
      `field-${index + 1}`;

    let candidate = base;
    let suffix = 2;
    while (usedIds.has(candidate)) {
      candidate = `${base}-${suffix}`;
      suffix += 1;
    }
    usedIds.add(candidate);
    return candidate;
  }

  function collectObservation() {
    const elements = document.querySelectorAll(CONTROL_SELECTOR);
    const usedIds = new Set();
    const fields = [];

    elements.forEach((element, index) => {
      if (!(element instanceof HTMLElement)) {
        return;
      }

      const tag = element.tagName.toLowerCase();
      const fieldType = resolveFieldType(element, tag);

      // Privacy & scope guard: never inspect sensitive, hidden, or button-like inputs.
      if (isSensitiveField(element, fieldType)) {
        return;
      }

      if (!isElementVisible(element)) {
        return;
      }

      const fieldId = buildUniqueFieldId(element, index, usedIds);
      const label = discoverLabel(element);
      const placeholderRaw = element.getAttribute("placeholder");
      const placeholder = placeholderRaw ? normalizeText(placeholderRaw) || null : null;
      const required = Boolean(
        element.required || element.getAttribute("aria-required") === "true"
      );
      const disabled = isFieldDisabled(element);
      const readonly = isFieldReadOnly(element, tag);
      const options = tag === "select" ? extractSelectOptions(element) : [];

      fields.push({
        field_id: fieldId,
        label: label || fieldId,
        tag,
        field_type: fieldType,
        placeholder,
        required,
        disabled,
        readonly,
        options,
        visible: true,
      });
    });

    const sanitizedUrl = sanitizeUrl(window.location.href);

    return {
      page_title: normalizeText(document.title || "Untitled Page", 512),
      page_url: sanitizedUrl,
      page_domain: getPageDomain(sanitizedUrl),
      fields,
    };
  }

  function sendObservationUpdate() {
    if (!isObserving) {
      return;
    }

    const observation = collectObservation();
    const fingerprint = JSON.stringify(observation);
    if (fingerprint === lastFingerprint) {
      return;
    }
    lastFingerprint = fingerprint;

    chrome.runtime.sendMessage({ action: "OBSERVATION_DATA", observation }, () => {
      void chrome.runtime.lastError;
    });
  }

  function scheduleRescan() {
    if (!isObserving) {
      return;
    }
    if (debounceTimer !== null) {
      clearTimeout(debounceTimer);
    }
    debounceTimer = setTimeout(() => {
      debounceTimer = null;
      sendObservationUpdate();
    }, DEBOUNCE_MS);
  }

  function startObserver() {
    if (isObserving) {
      const observation = collectObservation();
      lastFingerprint = JSON.stringify(observation);
      return observation;
    }

    isObserving = true;
    lastHref = window.location.href;
    const initialObservation = collectObservation();
    lastFingerprint = JSON.stringify(initialObservation);

    const target = document.documentElement || document.body;
    if (target) {
      mutationObserver = new MutationObserver(scheduleRescan);
      mutationObserver.observe(target, {
        childList: true,
        subtree: true,
        attributes: true,
        attributeFilter: OBSERVER_ATTRIBUTE_FILTER,
      });
    }

    window.addEventListener("popstate", scheduleRescan);
    window.addEventListener("hashchange", scheduleRescan);
    urlPollTimer = setInterval(() => {
      if (isObserving && window.location.href !== lastHref) {
        lastHref = window.location.href;
        scheduleRescan();
      }
    }, 750);

    return initialObservation;
  }

  function stopObserver() {
    isObserving = false;

    if (debounceTimer !== null) {
      clearTimeout(debounceTimer);
      debounceTimer = null;
    }

    if (urlPollTimer !== null) {
      clearInterval(urlPollTimer);
      urlPollTimer = null;
    }

    if (mutationObserver) {
      mutationObserver.disconnect();
      mutationObserver = null;
    }

    window.removeEventListener("popstate", scheduleRescan);
    window.removeEventListener("hashchange", scheduleRescan);
    lastHref = "";
    lastFingerprint = "";
  }

  chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    if (!message || !message.action) {
      return false;
    }

    if (message.action === "START_OBSERVER") {
      try {
        const observation = startObserver();
        sendResponse({ ok: true, observation });
      } catch (err) {
        stopObserver();
        sendResponse({
          ok: false,
          error: err.message || "Failed to inspect page DOM.",
        });
      }
      return false;
    }

    if (message.action === "STOP_OBSERVER") {
      stopObserver();
      sendResponse({ ok: true });
      return false;
    }

    if (message.action === "PING") {
      sendResponse({ ok: true, observing: isObserving });
      return false;
    }

    if (message.action === "FILL_FIELDS") {
      try {
        const report = fillMatchedFields(Array.isArray(message.fills) ? message.fills : []);
        sendResponse({ ok: true, report });
      } catch (err) {
        sendResponse({ ok: false, error: err.message || "Failed to fill form fields." });
      }
      return false;
    }

    if (message.action === "READ_FILLED_VALUES") {
      try {
        const values = readFilledValues(Array.isArray(message.field_ids) ? message.field_ids : []);
        sendResponse({ ok: true, values });
      } catch (err) {
        sendResponse({ ok: false, error: err.message || "Failed to read field values for verification." });
      }
      return false;
    }

    if (message.action === "HIGHLIGHT_VERIFICATION") {
      try {
        highlightVerificationResults(Array.isArray(message.results) ? message.results : []);
        sendResponse({ ok: true });
      } catch {
        sendResponse({ ok: false });
      }
      return false;
    }

    return false;
  });

  function setNativeValue(element, tag, value) {
    const proto =
      tag === "textarea"
        ? window.HTMLTextAreaElement.prototype
        : tag === "select"
        ? window.HTMLSelectElement.prototype
        : window.HTMLInputElement.prototype;
    const descriptor = Object.getOwnPropertyDescriptor(proto, "value");
    if (descriptor && descriptor.set) {
      descriptor.set.call(element, value);
    } else {
      element.value = value;
    }
    element.dispatchEvent(new Event("input", { bubbles: true }));
    element.dispatchEvent(new Event("change", { bubbles: true }));
  }

  const activeOutlineState = new WeakMap();

  function applyTemporaryOutline(element, color, durationMs) {
    if (!element) {
      return;
    }
    const existing = activeOutlineState.get(element);
    let prevOutline;
    let prevOffset;
    if (existing) {
      clearTimeout(existing.timer);
      prevOutline = existing.prevOutline;
      prevOffset = existing.prevOffset;
    } else {
      prevOutline = element.style.outline;
      prevOffset = element.style.outlineOffset;
    }

    element.style.outline = `2px solid ${color}`;
    element.style.outlineOffset = "1px";

    const timer = setTimeout(() => {
      const latest = activeOutlineState.get(element);
      if (latest && latest.timer === timer) {
        element.style.outline = latest.prevOutline;
        element.style.outlineOffset = latest.prevOffset;
        activeOutlineState.delete(element);
      }
    }, durationMs);

    activeOutlineState.set(element, { timer, prevOutline, prevOffset });
  }

  function highlightFilled(element) {
    applyTemporaryOutline(element, "#16a34a", 3500);
  }

  function buildElementMap() {
    const map = new Map();
    const elements = document.querySelectorAll(CONTROL_SELECTOR);
    const usedIds = new Set();
    elements.forEach((element, index) => {
      if (!(element instanceof HTMLElement)) {
        return;
      }
      const tag = element.tagName.toLowerCase();
      const fieldType = resolveFieldType(element, tag);
      if (isSensitiveField(element, fieldType) || !isElementVisible(element)) {
        return;
      }
      const fieldId = buildUniqueFieldId(element, index, usedIds);
      map.set(fieldId, { element, tag, fieldType });
    });
    return map;
  }

  function fillMatchedFields(fills) {
    const elementMap = buildElementMap();
    const results = [];
    let filledCount = 0;
    let skippedCount = 0;
    let failedCount = 0;

    for (const item of fills) {
      const targetId = item && item.field_id;
      const value = item && item.value;
      if (!targetId || value === null || value === undefined || value === "") {
        skippedCount += 1;
        continue;
      }

      const found = elementMap.get(targetId);
      if (!found) {
        failedCount += 1;
        results.push({ field_id: targetId, status: "not_found" });
        continue;
      }

      const { element, tag, fieldType } = found;
      if (isFieldDisabled(element) || isFieldReadOnly(element, tag) || isSensitiveField(element, fieldType)) {
        skippedCount += 1;
        results.push({ field_id: targetId, status: "skipped_protected" });
        continue;
      }

      try {
        if (tag === "select") {
          const targetNorm = String(value).trim().toLowerCase();
          let matchedOption = null;
          for (const opt of element.options) {
            const label = normalizeText(opt.textContent || opt.label || "").toLowerCase();
            const optVal = (opt.getAttribute("value") || "").trim().toLowerCase();
            if (label === targetNorm || optVal === targetNorm) {
              matchedOption = opt;
              break;
            }
          }
          if (!matchedOption) {
            failedCount += 1;
            results.push({ field_id: targetId, status: "option_not_found" });
            continue;
          }
          setNativeValue(element, "select", matchedOption.value);
        } else if (fieldType === "checkbox") {
          const truthy = ["true", "yes", "1", "on", "checked", "agree", "accepted"].includes(
            String(value).trim().toLowerCase()
          );
          if (Boolean(element.checked) !== truthy) {
            element.click();
          }
        } else if (fieldType === "radio") {
          if (!element.checked) {
            element.click();
          }
        } else if (fieldType === "contenteditable") {
          element.focus();
          element.textContent = String(value);
          element.dispatchEvent(new Event("input", { bubbles: true }));
        } else {
          setNativeValue(element, tag, String(value));
        }

        highlightFilled(element);
        filledCount += 1;
        results.push({ field_id: targetId, status: "filled" });
      } catch (err) {
        failedCount += 1;
        results.push({ field_id: targetId, status: "error", reason: err.message || "Fill error" });
      }
    }

    return { filledCount, skippedCount, failedCount, results };
  }

  function readFilledValues(fieldIds) {
    // Strictly read back ONLY explicitly requested non-sensitive fields for verification.
    const elementMap = buildElementMap();
    const out = [];

    for (const fieldId of fieldIds) {
      if (typeof fieldId !== "string" || !fieldId) {
        continue;
      }
      const found = elementMap.get(fieldId);
      if (!found) {
        out.push({ field_id: fieldId, entered_value: null });
        continue;
      }
      const { element, tag, fieldType } = found;
      if (isSensitiveField(element, fieldType) || isFieldDisabled(element) || isFieldReadOnly(element, tag)) {
        out.push({ field_id: fieldId, entered_value: null });
        continue;
      }

      let val = "";
      if (tag === "select") {
        const opt = element.options[element.selectedIndex];
        const hasValue = opt && (opt.getAttribute("value") || "").trim() !== "";
        val = opt && hasValue ? normalizeText(opt.textContent || opt.label || "") : "";
      } else if (fieldType === "checkbox" || fieldType === "radio") {
        val = element.checked ? "true" : "";
      } else if (fieldType === "contenteditable") {
        val = element.textContent || "";
      } else {
        val = typeof element.value === "string" ? element.value : "";
      }

      out.push({ field_id: fieldId, entered_value: val });
    }

    return out;
  }

  function highlightVerificationResults(results) {
    const elementMap = buildElementMap();
    for (const item of results) {
      if (!item || !item.field_id) {
        continue;
      }
      const found = elementMap.get(item.field_id);
      if (!found) {
        continue;
      }
      const color =
        item.status === "verified"
          ? "#16a34a"
          : item.status === "mismatch"
          ? "#dc2626"
          : item.status === "missing"
          ? "#d97706"
          : null;
      if (!color) {
        continue;
      }
      applyTemporaryOutline(found.element, color, 4500);
    }
  }
})();
