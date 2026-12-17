import asyncio
import logging
from typing import Any

import httpx
from pydantic import ValidationError

from .config import SNSSettings, redact_sensitive_text
from .schemas import (
    DailySummaryPayload,
    ExpenseAnomalyPayload,
    FinancialAlertPayload,
    MonthlyReportPayload,
    PaymentOverduePayload,
    SNSAPIResult,
    TransactionCreatedPayload,
    WeeklySummaryPayload,
    extract_path,
)

logger = logging.getLogger(__name__)
_PAYLOAD_MODELS = {
    "transaction.created": TransactionCreatedPayload,
    "transaction.updated": TransactionCreatedPayload,
    "payment.overdue": PaymentOverduePayload,
    "summary.daily": DailySummaryPayload,
    "summary.weekly": WeeklySummaryPayload,
    "report.monthly": MonthlyReportPayload,
    "expense.anomaly": ExpenseAnomalyPayload,
    "financial.alert": FinancialAlertPayload,
}


class SNSClient:
    def __init__(self, settings: SNSSettings, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self.transport = transport

    async def post(
        self,
        *,
        event_id: Any,
        workflow_name: str,
        url: str,
        payload: dict[str, Any],
        idempotency_key: str,
    ) -> SNSAPIResult:
        payload_model = _PAYLOAD_MODELS.get(payload.get("event_type"))
        if payload_model is None:
            return SNSAPIResult(success=False, error_message="SNS event type is not supported")
        try:
            validated_payload = payload_model.model_validate(payload).model_dump(mode="json")
        except ValidationError:
            return SNSAPIResult(success=False, error_message="SNS payload validation failed")
        headers = {"Content-Type": "application/json", "Idempotency-Key": idempotency_key}
        if self.settings.sns_api_key:
            scheme = self.settings.sns_auth_scheme.strip()
            try:
                headers[self.settings.sns_auth_header_name] = (
                    f"{scheme} {self.settings.sns_api_key}" if scheme else self.settings.sns_api_key
                )
            except (TypeError, ValueError):
                return SNSAPIResult(
                    success=False,
                    error_message="SNS authentication header configuration is invalid",
                )

        attempts = 0
        for attempt in range(self.settings.sns_max_retries + 1):
            attempts += 1
            logger.info("SNS request event_id=%s workflow=%s attempt=%s payload=redacted",
                        event_id, workflow_name, attempt + 1)
            try:
                async with httpx.AsyncClient(
                    timeout=self.settings.sns_timeout_seconds,
                    transport=self.transport,
                ) as client:
                    response = await client.post(url, json=validated_payload, headers=headers)
            except httpx.TimeoutException:
                logger.warning("SNS timeout event_id=%s workflow=%s attempt=%s",
                               event_id, workflow_name, attempt + 1)
                if attempt < self.settings.sns_max_retries:
                    await asyncio.sleep(0.25 * (2**attempt))
                    continue
                return SNSAPIResult(success=False, error_message="SNS request timed out", attempt_count=attempts)
            except (httpx.InvalidURL, httpx.UnsupportedProtocol):
                logger.warning("SNS invalid URL event_id=%s workflow=%s", event_id, workflow_name)
                return SNSAPIResult(
                    success=False, error_message="SNS workflow URL is invalid", attempt_count=attempts
                )
            except httpx.RequestError as exc:
                logger.warning("SNS network error event_id=%s workflow=%s error_type=%s attempt=%s",
                               event_id, workflow_name, type(exc).__name__, attempt + 1)
                if attempt < self.settings.sns_max_retries:
                    await asyncio.sleep(0.25 * (2**attempt))
                    continue
                return SNSAPIResult(success=False, error_message="SNS network request failed", attempt_count=attempts)

            logger.info("SNS response event_id=%s workflow=%s status_code=%s",
                        event_id, workflow_name, response.status_code)
            if response.is_success:
                response_data: Any = None
                try:
                    response_data = response.json()
                except ValueError:
                    pass
                if self.settings.sns_response_root_field:
                    response_data = extract_path(response_data, self.settings.sns_response_root_field)
                reference = extract_path(
                    response_data, self.settings.sns_response_execution_reference_field
                )
                if reference is not None:
                    reference = redact_sensitive_text(str(reference), self.settings)
                    reference = reference[:255] if reference else None
                logger.info("SNS accepted event_id=%s workflow=%s execution_reference=%s",
                            event_id, workflow_name, "present" if reference else "absent")
                return SNSAPIResult(
                    success=True,
                    execution_reference=reference,
                    status_code=response.status_code,
                    attempt_count=attempts,
                )
            if response.status_code >= 500 and attempt < self.settings.sns_max_retries:
                await asyncio.sleep(0.25 * (2**attempt))
                continue
            return SNSAPIResult(
                success=False,
                error_message=f"SNS returned HTTP {response.status_code}",
                status_code=response.status_code,
                attempt_count=attempts,
            )

        return SNSAPIResult(success=False, error_message="SNS request failed", attempt_count=attempts)
