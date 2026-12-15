import logging
from datetime import date, datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ...database import SessionLocal
from ...models import IntegrationEvent
from .client import SNSClient
from .config import SNSSettings, get_settings
from .schemas import IntegrationEventRecord
from .triggers import (
    daily_summary_payload,
    expense_anomaly_payload,
    monthly_report_payload,
    payment_reminder_payload,
    transaction_payload,
)

logger = logging.getLogger(__name__)
WORKFLOW_EVENT_TYPES = {
    "transaction": "transaction.created",
    "payment_reminder": "payment.overdue",
    "daily_summary": "summary.daily",
    "monthly_report": "report.monthly",
    "expense_alert": "expense.anomaly",
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def create_or_get_event(
    database: Session,
    *,
    business_id: int,
    workflow_name: str,
    event_type: str,
    payload: dict,
    idempotency_key: str,
) -> tuple[IntegrationEvent, bool]:
    existing = database.scalar(
        select(IntegrationEvent).where(IntegrationEvent.idempotency_key == idempotency_key)
    )
    if existing is not None:
        return existing, False
    event = IntegrationEvent(
        business_id=business_id,
        workflow_name=workflow_name,
        event_type=event_type,
        payload=payload,
        status="pending",
        idempotency_key=idempotency_key,
    )
    database.add(event)
    try:
        database.commit()
    except IntegrityError:
        database.rollback()
        existing = database.scalar(
            select(IntegrationEvent).where(IntegrationEvent.idempotency_key == idempotency_key)
        )
        if existing is None:
            raise
        return existing, False
    database.refresh(event)
    return event, True


def create_legacy_event(database: Session, business_id: int, event_type: str, payload: dict) -> IntegrationEvent:
    event, _ = create_or_get_event(
        database,
        business_id=business_id,
        workflow_name="manual",
        event_type=event_type,
        payload=payload,
        idempotency_key=f"manual:{uuid4()}",
    )
    return event


def event_record(event: IntegrationEvent) -> IntegrationEventRecord:
    return IntegrationEventRecord.model_validate(event)


def _workflow_url(settings: SNSSettings, workflow_name: str) -> str | None:
    configured_url = settings.workflow_urls().get(workflow_name)
    if not configured_url:
        return None
    if settings.sns_base_url and not configured_url.lower().startswith(("http://", "https://")):
        return f"{settings.sns_base_url.rstrip('/')}/{configured_url.lstrip('/')}"
    return configured_url


async def deliver_event(event_id: UUID, settings: SNSSettings | None = None) -> None:
    current_settings = settings or get_settings()
    with SessionLocal() as database:
        event = database.get(IntegrationEvent, event_id)
        if event is None or event.status != "pending":
            return
        workflow_name = event.workflow_name
        url = _workflow_url(current_settings, workflow_name)
        if not current_settings.sns_enabled:
            event.status = "failed"
            event.error_message = "SNS integration is disabled"
            event.completed_at = _now()
            database.commit()
            logger.warning("SNS event failed event_id=%s workflow=%s reason=disabled", event_id, workflow_name)
            return
        if not url:
            event.status = "failed"
            event.error_message = "Workflow URL is not configured"
            event.completed_at = _now()
            database.commit()
            logger.warning("SNS event failed event_id=%s workflow=%s reason=url_not_configured",
                           event_id, workflow_name)
            return

        payload = dict(event.payload)
        correlation_field = current_settings.sns_callback_event_id_outbound_field
        if correlation_field and correlation_field in payload:
            event.status = "failed"
            event.error_message = "Callback correlation field conflicts with workflow payload"
            event.completed_at = _now()
            database.commit()
            logger.warning("SNS event failed event_id=%s workflow=%s reason=correlation_field_conflict",
                           event_id, workflow_name)
            return
        if correlation_field:
            payload[correlation_field] = str(event.id)
        database.commit()
        result = await SNSClient(current_settings).post(
            event_id=event.id,
            workflow_name=workflow_name,
            url=url,
            payload=payload,
        )
        event = database.get(IntegrationEvent, event_id)
        if event is None:
            return
        database.refresh(event)
        event.attempt_count += result.attempt_count
        if event.status in {"completed", "failed"}:
            if event.execution_reference is None:
                event.execution_reference = result.execution_reference
            database.commit()
            return
        event.execution_reference = result.execution_reference
        if result.success:
            event.status = "triggered"
            event.error_message = None
            event.result_summary = f"Workflow trigger accepted (HTTP {result.status_code})"
            event.completed_at = None
        else:
            event.status = "failed"
            event.error_message = result.error_message or "SNS request failed"
            event.result_summary = None
            event.completed_at = _now()
        database.commit()


async def process_transaction_created(transaction_id: int, business_id: int) -> None:
    settings = get_settings()
    with SessionLocal() as database:
        payload = transaction_payload(database, transaction_id)
        if payload is None or payload.business_id != business_id:
            return
        event, created = create_or_get_event(
            database,
            business_id=business_id,
            workflow_name="transaction",
            event_type=payload.event_type,
            payload=payload.model_dump(mode="json"),
            idempotency_key=f"transaction.created:{transaction_id}",
        )
        event_id = event.id
        anomaly_payload = expense_anomaly_payload(database, transaction_id, settings)
        anomaly_event_id: UUID | None = None
        if anomaly_payload is not None:
            anomaly_event, anomaly_created = create_or_get_event(
                database,
                business_id=business_id,
                workflow_name="expense_alert",
                event_type=anomaly_payload.event_type,
                payload=anomaly_payload.model_dump(mode="json"),
                idempotency_key=f"expense.anomaly:{transaction_id}",
            )
            if anomaly_created:
                anomaly_event_id = anomaly_event.id
    if created:
        await deliver_event(event_id, settings)
    if anomaly_event_id is not None:
        await deliver_event(anomaly_event_id, settings)


async def process_event(event_id: UUID) -> None:
    await deliver_event(event_id)


def enqueue_invoice_reminder(
    database: Session, invoice_id: int, *, today: date | None = None
) -> tuple[IntegrationEvent | None, bool]:
    reminder_date = today or date.today()
    payload = payment_reminder_payload(database, invoice_id, reminder_date)
    if payload is None:
        return None, False
    return create_or_get_event(
        database,
        business_id=payload.business_id,
        workflow_name="payment_reminder",
        event_type=payload.event_type,
        payload=payload.model_dump(mode="json"),
        idempotency_key=f"payment.overdue:{invoice_id}:{reminder_date.isoformat()}",
    )


def enqueue_daily_summary(
    database: Session, business_id: int, summary_date: date
) -> tuple[IntegrationEvent | None, bool]:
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


def enqueue_monthly_report(
    database: Session, business_id: int, year: int, month: int
) -> tuple[IntegrationEvent | None, bool]:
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


def mark_event_pending_for_retry(database: Session, event_id: UUID, business_id: int) -> IntegrationEvent | None:
    result = database.execute(
        update(IntegrationEvent)
        .where(
            IntegrationEvent.id == event_id,
            IntegrationEvent.business_id == business_id,
            IntegrationEvent.status == "failed",
            IntegrationEvent.workflow_name.in_(WORKFLOW_EVENT_TYPES),
        )
        .values(status="pending", error_message=None, result_summary=None, completed_at=None)
    )
    database.commit()
    if result.rowcount != 1:
        return None
    return database.scalar(
        select(IntegrationEvent).where(
            IntegrationEvent.id == event_id,
            IntegrationEvent.business_id == business_id,
        )
    )
