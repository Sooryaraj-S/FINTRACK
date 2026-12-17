import hmac
import logging
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import ValidationError

from ...database import get_db
from ...models import parse_id
from .config import get_settings, redact_sensitive_text
from .schemas import CallbackBody, extract_path

logger = logging.getLogger(__name__)
router = APIRouter(tags=["SNS Workbench"])


def _normalize_callback(body: Any) -> CallbackBody:
    settings = get_settings()
    shaped_body = extract_path(body, settings.sns_callback_body_path)
    if not isinstance(shaped_body, dict):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Invalid callback body")
    raw_status = shaped_body.get(settings.sns_callback_status_field)
    if raw_status == settings.sns_callback_completed_value:
        normalized_status = "completed"
    elif raw_status == settings.sns_callback_failed_value:
        normalized_status = "failed"
    else:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Invalid callback status")
    normalized = {
        "event_id": shaped_body.get(settings.sns_callback_event_id_field),
        "status": normalized_status,
        "execution_reference": shaped_body.get(settings.sns_callback_execution_reference_field),
        "result_summary": shaped_body.get(settings.sns_callback_result_summary_field),
        "error": shaped_body.get(settings.sns_callback_error_field),
    }
    return CallbackBody.model_validate(normalized)


@router.post("/api/v1/integrations/sns/callback")
async def sns_callback(request: Request, database=Depends(get_db)):
    settings = get_settings()
    expected_secret = settings.sns_callback_secret
    received_secret = request.headers.get(settings.sns_callback_secret_header)
    if (
        not expected_secret
        or received_secret is None
        or not hmac.compare_digest(received_secret.encode("utf-8"), expected_secret.encode("utf-8"))
    ):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid callback secret")

    try:
        callback = _normalize_callback(await request.json())
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Invalid callback JSON",
        ) from exc
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Invalid callback body",
        ) from exc

    event_id = parse_id(callback.event_id)
    if event_id is None:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Invalid callback event ID")
    event = database.integration_events.find_one({"_id": event_id})
    if event is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Integration event not found")
    if event["status"] in {"completed", "failed"}:
        if event["status"] == callback.status:
            return {"accepted": True, "event_id": str(event_id), "status": event["status"]}
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Event already has a terminal status")

    database.integration_events.update_one(
        {"_id": event_id, "status": {"$in": ["pending", "triggered"]}},
        {"$set": {
            "status": callback.status,
            "execution_reference": redact_sensitive_text(callback.execution_reference, settings),
            "result_summary": redact_sensitive_text(callback.result_summary, settings),
            "error_message": redact_sensitive_text(callback.error, settings),
            "completed_at": datetime.now(timezone.utc),
        }},
    )
    updated = database.integration_events.find_one({"_id": event_id})
    if updated is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Integration event not found")
    if updated["status"] != callback.status:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Event already has a terminal status")
    logger.info("SNS callback recorded event_id=%s status=%s", event_id, updated["status"])
    return {"accepted": True, "event_id": str(event_id), "status": updated["status"]}
