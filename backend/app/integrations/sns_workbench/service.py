import logging
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

from bson import ObjectId
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from ...database import get_database
from ...models import parse_id, public_document
from .client import SNSClient
from .config import SNSSettings, get_settings
from .schemas import IntegrationEventRecord
from .triggers import (
    daily_summary_payload,
    expense_anomaly_payload,
    financial_alert_payloads,
    monthly_report_payload,
    payment_reminder_payload,
    transaction_payload,
    weekly_summary_payload,
)

logger = logging.getLogger(__name__)
WORKFLOW_EVENT_TYPES = {
    "transaction": "transaction.created",
    "payment_reminder": "payment.overdue",
    "daily_summary": "summary.daily",
    "weekly_summary": "summary.weekly",
    "monthly_report": "report.monthly",
    "expense_alert": "expense.anomaly",
    "financial_alert": "financial.alert",
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def create_or_get_event(
    database,
    *,
    business_id: ObjectId,
    workflow_name: str,
    event_type: str,
    payload: dict,
    idempotency_key: str,
) -> tuple[dict, bool]:
    existing = database.integration_events.find_one({"idempotency_key": idempotency_key})
    if existing is not None:
        return existing, False
    business = database.businesses.find_one({"_id": business_id}, {"businessId": 1})
    if business is None:
        raise ValueError(f"Business {business_id} does not exist")
    event = {
        "_id": ObjectId(),
        "business_id": business_id,
        "businessId": business["businessId"],
        "workflow_name": workflow_name,
        "event_type": event_type,
        "payload": payload,
        "status": "pending",
        "execution_reference": None,
        "result_summary": None,
        "error_message": None,
        "idempotency_key": idempotency_key,
        "attempt_count": 0,
        "created_at": _now(),
        "completed_at": None,
    }
    try:
        database.integration_events.insert_one(event)
    except DuplicateKeyError:
        existing = database.integration_events.find_one({"idempotency_key": idempotency_key})
        if existing is None:
            raise
        return existing, False
    return event, True


def create_legacy_event(database, business_id: ObjectId, event_type: str, payload: dict) -> dict:
    event, _ = create_or_get_event(
        database,
        business_id=business_id,
        workflow_name="manual",
        event_type=event_type,
        payload=payload,
        idempotency_key=f"manual:{uuid4()}",
    )
    return event


def event_record(event: dict) -> IntegrationEventRecord:
    return IntegrationEventRecord.model_validate(public_document(event))


def _workflow_url(settings: SNSSettings, workflow_name: str) -> str | None:
    configured_url = settings.workflow_urls().get(workflow_name)
    if not configured_url:
        return None
    if settings.sns_base_url and not configured_url.lower().startswith(("http://", "https://")):
        return f"{settings.sns_base_url.rstrip('/')}/{configured_url.lstrip('/')}"
    return configured_url


def _mark_failed(database, event_id: ObjectId, reason: str) -> None:
    database.integration_events.update_one(
        {"_id": event_id, "status": "pending"},
        {"$set": {"status": "failed", "error_message": reason, "completed_at": _now()},
         "$unset": {"dispatch_claim_until": ""}},
    )


async def deliver_event(event_id: str, settings: SNSSettings | None = None) -> None:
    selected_id = parse_id(event_id)
    if selected_id is None:
        return
    current_settings = settings or get_settings()
    database = get_database()
    now = _now()
    event = database.integration_events.find_one_and_update(
        {
            "_id": selected_id,
            "status": "pending",
            "$or": [
                {"dispatch_claim_until": {"$exists": False}},
                {"dispatch_claim_until": {"$lte": now}},
            ],
        },
        {"$set": {"dispatch_claim_until": now + timedelta(minutes=5)}},
        return_document=ReturnDocument.AFTER,
    )
    if event is None:
        return
    workflow_name = event["workflow_name"]
    url = _workflow_url(current_settings, workflow_name)
    if not current_settings.sns_enabled:
        _mark_failed(database, selected_id, "SNS integration is disabled")
        logger.warning("SNS event failed event_id=%s workflow=%s reason=disabled", event_id, workflow_name)
        return
    if not url:
        _mark_failed(database, selected_id, "Workflow URL is not configured")
        logger.warning("SNS event failed event_id=%s workflow=%s reason=url_not_configured", event_id, workflow_name)
        return

    payload = dict(event["payload"])
    correlation_field = current_settings.sns_callback_event_id_outbound_field
    if correlation_field and correlation_field in payload:
        _mark_failed(database, selected_id, "Callback correlation field conflicts with workflow payload")
        logger.warning("SNS event failed event_id=%s workflow=%s reason=correlation_field_conflict",
                       event_id, workflow_name)
        return
    if correlation_field:
        payload[correlation_field] = str(event["_id"])

    result = await SNSClient(current_settings).post(
        event_id=selected_id,
        workflow_name=workflow_name,
        url=url,
        payload=payload,
        idempotency_key=event["idempotency_key"],
    )
    database.integration_events.update_one(
        {"_id": selected_id},
        {"$inc": {"attempt_count": result.attempt_count}},
    )
    current = database.integration_events.find_one({"_id": selected_id})
    if current is None or current["status"] in {"completed", "failed"}:
        database.integration_events.update_one(
            {"_id": selected_id},
            {"$unset": {"dispatch_claim_until": ""}},
        )
        return
    updates = {
        "execution_reference": result.execution_reference,
        "status": "triggered" if result.success else "failed",
        "error_message": None if result.success else result.error_message or "SNS request failed",
        "result_summary": f"Workflow trigger accepted (HTTP {result.status_code})" if result.success else None,
        "completed_at": None if result.success else _now(),
    }
    database.integration_events.update_one(
        {"_id": selected_id, "status": "pending"},
        {"$set": updates, "$unset": {"dispatch_claim_until": ""}},
    )


def _enqueue_and_collect(database, *, business_id, workflow_name, payload, idempotency_key):
    event, created = create_or_get_event(
        database,
        business_id=business_id,
        workflow_name=workflow_name,
        event_type=payload.event_type,
        payload=payload.model_dump(mode="json"),
        idempotency_key=idempotency_key,
    )
    return str(event["_id"]) if created else None


async def _process_transaction(transaction_id: str, business_id: str, event_type: str) -> None:
    selected_transaction_id = parse_id(transaction_id)
    selected_business_id = parse_id(business_id)
    if selected_transaction_id is None or selected_business_id is None:
        return
    settings = get_settings()
    database = get_database()
    transaction = database.transactions.find_one({
        "_id": selected_transaction_id,
        "business_id": selected_business_id,
    })
    if transaction is None:
        return
    payload = transaction_payload(database, selected_transaction_id, event_type)
    if payload is None:
        return
    if event_type == "transaction.created":
        idempotency_key = f"transaction.created:{transaction_id}"
    else:
        revision = transaction["updatedAt"].isoformat()
        idempotency_key = f"transaction.updated:{transaction_id}:{revision}"
    queued: list[str] = []
    event_id = _enqueue_and_collect(
        database,
        business_id=selected_business_id,
        workflow_name="transaction",
        payload=payload,
        idempotency_key=idempotency_key,
    )
    if event_id:
        queued.append(event_id)

    anomaly = expense_anomaly_payload(database, selected_transaction_id, settings)
    if anomaly:
        event_id = _enqueue_and_collect(
            database,
            business_id=selected_business_id,
            workflow_name="expense_alert",
            payload=anomaly,
            idempotency_key=f"expense.anomaly:{transaction_id}",
        )
        if event_id:
            queued.append(event_id)

    for alert in financial_alert_payloads(database, selected_business_id, settings):
        event_id = _enqueue_and_collect(
            database,
            business_id=selected_business_id,
            workflow_name="financial_alert",
            payload=alert,
            idempotency_key=(
                f"financial.alert:{business_id}:{alert.alert_type}:{alert.period_end.isoformat()}"
            ),
        )
        if event_id:
            queued.append(event_id)

    for queued_id in queued:
        await deliver_event(queued_id, settings)


async def process_transaction_created(transaction_id: str, business_id: str) -> None:
    await _process_transaction(transaction_id, business_id, "transaction.created")


async def process_transaction_updated(transaction_id: str, business_id: str) -> None:
    await _process_transaction(transaction_id, business_id, "transaction.updated")


async def process_event(event_id: str) -> None:
    await deliver_event(event_id)


def enqueue_invoice_reminder(database, invoice_id: ObjectId, *, today: date | None = None):
    reminder_date = today or date.today()
    payload = payment_reminder_payload(database, invoice_id, reminder_date)
    if payload is None:
        return None, False
    invoice = database.invoices.find_one({"_id": invoice_id}, {"business_id": 1})
    if invoice is None:
        return None, False
    return create_or_get_event(
        database,
        business_id=invoice["business_id"],
        workflow_name="payment_reminder",
        event_type=payload.event_type,
        payload=payload.model_dump(mode="json"),
        idempotency_key=f"payment.overdue:{invoice_id}:{reminder_date.isoformat()}",
    )


def enqueue_daily_summary(database, business_id: ObjectId, summary_date: date):
    payload = daily_summary_payload(database, business_id, summary_date)
    if payload is None:
        return None, False
    return create_or_get_event(
        database,
        business_id=business_id,
        workflow_name="daily_summary",
        event_type=payload.event_type,
        payload=payload.model_dump(mode="json"),
        idempotency_key=f"summary.daily:{business_id}:{summary_date.isoformat()}",
    )


def enqueue_weekly_summary(database, business_id: ObjectId, week_end: date):
    payload = weekly_summary_payload(database, business_id, week_end)
    if payload is None:
        return None, False
    week_start = week_end - timedelta(days=6)
    return create_or_get_event(
        database,
        business_id=business_id,
        workflow_name="weekly_summary",
        event_type=payload.event_type,
        payload=payload.model_dump(mode="json"),
        idempotency_key=f"summary.weekly:{business_id}:{week_start.isoformat()}",
    )


def enqueue_monthly_report(database, business_id: ObjectId, year: int, month: int):
    payload = monthly_report_payload(database, business_id, year, month)
    if payload is None:
        return None, False
    return create_or_get_event(
        database,
        business_id=business_id,
        workflow_name="monthly_report",
        event_type=payload.event_type,
        payload=payload.model_dump(mode="json"),
        idempotency_key=f"report.monthly:{business_id}:{year:04d}-{month:02d}",
    )


def mark_event_pending_for_retry(database, event_id: ObjectId, business_id: ObjectId):
    return database.integration_events.find_one_and_update(
        {
            "_id": event_id,
            "business_id": business_id,
            "status": "failed",
            "workflow_name": {"$in": list(WORKFLOW_EVENT_TYPES)},
        },
        {
            "$set": {
                "status": "pending",
                "error_message": None,
                "result_summary": None,
                "completed_at": None,
            },
            "$unset": {"dispatch_claim_until": ""},
        },
        return_document=ReturnDocument.AFTER,
    )
