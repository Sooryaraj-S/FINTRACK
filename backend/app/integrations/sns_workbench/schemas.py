from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class TransactionCreatedPayload(BaseModel):
    event_type: Literal["transaction.created", "transaction.updated"] = "transaction.created"
    business_id: str
    transaction_id: str
    transaction_type: str
    amount: Decimal
    category: str
    transaction_date: date
    currency: str


class PaymentOverduePayload(BaseModel):
    event_type: Literal["payment.overdue"] = "payment.overdue"
    business_id: str
    customer_id: str
    invoice_id: str
    amount_due: Decimal
    due_date: date
    days_overdue: int = Field(ge=1)
    currency: str


class DailySummaryPayload(BaseModel):
    event_type: Literal["summary.daily"] = "summary.daily"
    business_id: str
    date: date
    revenue: Decimal
    expenses: Decimal
    profit: Decimal
    outstanding_payments: Decimal
    currency: str


class WeeklySummaryPayload(BaseModel):
    event_type: Literal["summary.weekly"] = "summary.weekly"
    business_id: str
    week_start: date
    week_end: date
    revenue: Decimal
    expenses: Decimal
    profit: Decimal
    outstanding_payments: Decimal
    cash_flow_status: Literal["healthy", "warning", "critical"]
    currency: str


class FinancialAlertPayload(BaseModel):
    event_type: Literal["financial.alert"] = "financial.alert"
    business_id: str
    alert_type: Literal["cash_flow", "receivables", "expense_trend"]
    severity: Literal["warning", "critical"]
    period_start: date
    period_end: date
    message: str = Field(min_length=1, max_length=1000)
    amount: Decimal | None = None
    currency: str


class MonthlyReportPayload(BaseModel):
    event_type: Literal["report.monthly"] = "report.monthly"
    business_id: str
    year: int
    month: int = Field(ge=1, le=12)
    revenue: Decimal
    expenses: Decimal
    profit: Decimal
    category_breakdown: dict[str, Decimal]
    currency: str
    report_request: Literal["generate_or_distribute"] = "generate_or_distribute"


class ExpenseAnomalyPayload(BaseModel):
    event_type: Literal["expense.anomaly"] = "expense.anomaly"
    business_id: str
    transaction_id: str
    amount: Decimal
    category: str
    transaction_date: date
    currency: str
    rule_matched: list[Literal["threshold", "category_mean_plus_stddev"]]
    category_mean: Decimal | None = None
    category_stddev: Decimal | None = None
    category_limit: Decimal | None = None


class IntegrationEventRecord(BaseModel):
    id: str
    business_id: str
    workflow_name: str
    event_type: str
    payload: dict[str, Any]
    status: Literal["pending", "triggered", "completed", "failed"]
    execution_reference: str | None
    result_summary: str | None
    error_message: str | None
    idempotency_key: str
    attempt_count: int
    created_at: datetime
    completed_at: datetime | None

    model_config = ConfigDict(from_attributes=True)


class SNSAPIResult(BaseModel):
    success: bool
    execution_reference: str | None = None
    error_message: str | None = None
    status_code: int | None = None
    attempt_count: int = 0


class CallbackBody(BaseModel):
    event_id: str = Field(min_length=24, max_length=24)
    status: Literal["completed", "failed"]
    execution_reference: str | None = Field(default=None, max_length=255)
    result_summary: str | None = Field(default=None, max_length=4000)
    error: str | None = Field(default=None, max_length=4000)


class SNSWorkflowStatus(BaseModel):
    name: str
    event_type: str
    configured: bool
    enabled: bool


class SNSStatus(BaseModel):
    status: Literal["configuration_only", "disabled"]
    enabled: bool
    configured_workflows: int
    total_workflows: int
    health_check: Literal["configuration_only"]
    message: str


class PaginatedEvents(BaseModel):
    items: list[IntegrationEventRecord]
    total: int
    limit: int
    offset: int


def extract_path(value: Any, path: str | None) -> Any:
    if not path:
        return value
    current = value
    for part in path.split("."):
        if isinstance(current, dict):
            current = current.get(part)
        elif isinstance(current, list) and part.isdigit():
            index = int(part)
            current = current[index] if index < len(current) else None
        else:
            return None
    return current
