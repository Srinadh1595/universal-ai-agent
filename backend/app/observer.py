from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.schemas import PageObservation


def process_observation(data: PageObservation) -> dict[str, Any]:
    """Process a validated webpage observation without mutating input data.

    Calculates summary counts (total, editable, disabled, readonly, required,
    and visible fields) and attaches a UTC ISO-8601 observation timestamp.
    """
    fields_snapshot = [field.model_dump() for field in data.fields]

    total_fields = len(data.fields)
    editable_fields = sum(
        1
        for field in data.fields
        if not field.disabled and not field.readonly and field.visible
    )
    disabled_fields = sum(1 for field in data.fields if field.disabled)
    readonly_fields = sum(1 for field in data.fields if field.readonly)
    required_fields = sum(1 for field in data.fields if field.required)
    visible_fields = sum(1 for field in data.fields if field.visible)

    return {
        "status": "observed",
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "page_title": data.page_title,
        "page_url": data.page_url,
        "page_domain": data.page_domain,
        "total_fields": total_fields,
        "editable_fields": editable_fields,
        "disabled_fields": disabled_fields,
        "readonly_fields": readonly_fields,
        "required_fields": required_fields,
        "visible_fields": visible_fields,
        "fields": fields_snapshot,
    }
