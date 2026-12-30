from __future__ import annotations

import re
from datetime import datetime, timezone

from app.ai_schemas import FieldMatch
from app.verify_schemas import (
    EnteredFieldValue,
    FieldVerification,
    RetryFillItem,
    VerificationSummary,
    VerifyResponse,
)

DATE_ISO_PATTERN = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")
DATE_DMY_PATTERN = re.compile(r"^(\d{1,2})[-/](\d{1,2})[-/](\d{4})$")
BOOLEAN_TRUE_VALUES = frozenset({"true", "yes", "1", "on", "checked", "agree", "accepted"})
BOOLEAN_FALSE_VALUES = frozenset({"false", "no", "0", "off", "unchecked", ""})


def _normalize_text_for_compare(value: str) -> str:
    """Normalize line endings and outer/repeated horizontal whitespace without altering content."""
    normalized = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    return "\n".join(re.sub(r"[ \t]+", " ", line).strip() for line in normalized.splitlines())


def _canonical_date_tuple(value: str) -> tuple[int, int, int] | None:
    s = value.strip()
    m_iso = DATE_ISO_PATTERN.match(s)
    if m_iso:
        return int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
    m_dmy = DATE_DMY_PATTERN.match(s)
    if m_dmy:
        a, b, year = int(m_dmy.group(1)), int(m_dmy.group(2)), int(m_dmy.group(3))
        if b > 12 and a <= 12:
            return year, a, b
        return year, b, a
    return None


def _values_match(expected: str, actual: str, field_type: str) -> bool:
    exp_norm = _normalize_text_for_compare(expected)
    act_norm = _normalize_text_for_compare(actual)
    if exp_norm == act_norm:
        return True

    ft = field_type.lower()
    if ft in {"select", "select-multiple"} and exp_norm.lower() == act_norm.lower():
        return True

    if ft == "date":
        exp_date = _canonical_date_tuple(exp_norm)
        act_date = _canonical_date_tuple(act_norm)
        if exp_date and act_date and exp_date == act_date:
            return True

    if ft == "number":
        try:
            return float(exp_norm.replace(",", "")) == float(act_norm.replace(",", ""))
        except ValueError:
            return False

    if ft in {"checkbox", "radio"}:
        exp_low = exp_norm.lower()
        act_low = act_norm.lower()
        if exp_low in BOOLEAN_TRUE_VALUES and act_low in BOOLEAN_TRUE_VALUES:
            return True
        if exp_low in BOOLEAN_FALSE_VALUES and act_low in BOOLEAN_FALSE_VALUES:
            return True

    return False


def verify_entered_values(
    matches: list[FieldMatch],
    entered_values: list[EnteredFieldValue],
    page_domain: str = "",
) -> VerifyResponse:
    """Compare actual entered webpage values against Phase 3 source-PDF match expectations."""
    entered_map = {
        item.field_id: (item.entered_value if item.entered_value is not None else "")
        for item in entered_values
    }

    results: list[FieldVerification] = []
    retry_fills: list[RetryFillItem] = []

    for m in matches:
        actual_raw = entered_map.get(m.field_id, "")
        actual_clean = actual_raw.strip()
        src_page = m.source.page_number if m.source else None

        if m.status.startswith("skipped_"):
            results.append(
                FieldVerification(
                    field_id=m.field_id,
                    label=m.label,
                    field_type=m.field_type,
                    required=m.required,
                    status="skipped_protected",
                    expected_value=None,
                    actual_value=None,
                    source_key=m.source_key,
                    source_page=src_page,
                    can_retry=False,
                    reason=f"Protected field ({m.status.replace('skipped_', '')}) is not auto-filled.",
                )
            )
            continue

        if m.status == "ambiguous" or (m.status == "matched" and m.needs_review):
            results.append(
                FieldVerification(
                    field_id=m.field_id,
                    label=m.label,
                    field_type=m.field_type,
                    required=m.required,
                    status="needs_manual_input",
                    expected_value=m.selected_value,
                    actual_value=actual_clean or None,
                    source_key=m.source_key,
                    source_page=src_page,
                    can_retry=False,
                    reason=m.ambiguity_reason or "Match requires manual review before verification.",
                )
            )
            continue

        if m.status == "unmatched":
            if not actual_clean and m.required:
                results.append(
                    FieldVerification(
                        field_id=m.field_id,
                        label=m.label,
                        field_type=m.field_type,
                        required=m.required,
                        status="missing",
                        expected_value=None,
                        actual_value=None,
                        source_key=None,
                        source_page=None,
                        can_retry=False,
                        reason="Required field is empty and no PDF value matched.",
                    )
                )
            elif actual_clean:
                results.append(
                    FieldVerification(
                        field_id=m.field_id,
                        label=m.label,
                        field_type=m.field_type,
                        required=m.required,
                        status="verified",
                        expected_value=None,
                        actual_value=actual_clean,
                        source_key=None,
                        source_page=None,
                        can_retry=False,
                        reason="Value provided manually on webpage.",
                    )
                )
            else:
                results.append(
                    FieldVerification(
                        field_id=m.field_id,
                        label=m.label,
                        field_type=m.field_type,
                        required=m.required,
                        status="needs_manual_input",
                        expected_value=None,
                        actual_value=None,
                        source_key=None,
                        source_page=None,
                        can_retry=False,
                        reason="Optional field has no matching PDF entry.",
                    )
                )
            continue

        # High-confidence matched field with an expected PDF value.
        expected = m.selected_value or ""
        if not expected:
            results.append(
                FieldVerification(
                    field_id=m.field_id,
                    label=m.label,
                    field_type=m.field_type,
                    required=m.required,
                    status="needs_manual_input",
                    expected_value=None,
                    actual_value=actual_clean or None,
                    source_key=m.source_key,
                    source_page=src_page,
                    can_retry=False,
                    reason="Expected PDF value is empty.",
                )
            )
            continue

        if not actual_clean and not (
            m.field_type.lower() in {"checkbox", "radio"}
            and expected.strip().lower() in BOOLEAN_FALSE_VALUES
        ):
            retry_fills.append(RetryFillItem(field_id=m.field_id, value=expected))
            results.append(
                FieldVerification(
                    field_id=m.field_id,
                    label=m.label,
                    field_type=m.field_type,
                    required=m.required,
                    status="missing",
                    expected_value=expected,
                    actual_value=None,
                    source_key=m.source_key,
                    source_page=src_page,
                    can_retry=True,
                    reason="Matched field is empty on webpage; safe to retry fill.",
                )
            )
        elif _values_match(expected, actual_raw, m.field_type):
            results.append(
                FieldVerification(
                    field_id=m.field_id,
                    label=m.label,
                    field_type=m.field_type,
                    required=m.required,
                    status="verified",
                    expected_value=expected,
                    actual_value=actual_raw.strip(),
                    source_key=m.source_key,
                    source_page=src_page,
                    can_retry=False,
                    reason="Entered value matches source PDF exactly.",
                )
            )
        else:
            retry_fills.append(RetryFillItem(field_id=m.field_id, value=expected))
            results.append(
                FieldVerification(
                    field_id=m.field_id,
                    label=m.label,
                    field_type=m.field_type,
                    required=m.required,
                    status="mismatch",
                    expected_value=expected,
                    actual_value=actual_raw.strip(),
                    source_key=m.source_key,
                    source_page=src_page,
                    can_retry=True,
                    reason="Entered value does not match source PDF; safe to retry fill.",
                )
            )

    verified_count = sum(1 for r in results if r.status == "verified")
    mismatch_count = sum(1 for r in results if r.status == "mismatch")
    missing_count = sum(1 for r in results if r.status == "missing")
    required_missing_count = sum(1 for r in results if r.required and r.status == "missing")
    needs_manual_count = sum(1 for r in results if r.status == "needs_manual_input")
    skipped_count = sum(1 for r in results if r.status == "skipped_protected")

    summary = VerificationSummary(
        total_checked=len(results),
        verified_count=verified_count,
        mismatch_count=mismatch_count,
        missing_count=missing_count,
        required_missing_count=required_missing_count,
        needs_manual_count=needs_manual_count,
        skipped_count=skipped_count,
        retryable_count=len(retry_fills),
        all_verified=(mismatch_count == 0 and missing_count == 0),
    )

    return VerifyResponse(
        verified_at=datetime.now(timezone.utc).isoformat(),
        page_domain=page_domain,
        summary=summary,
        results=results,
        retry_fills=retry_fills,
    )
