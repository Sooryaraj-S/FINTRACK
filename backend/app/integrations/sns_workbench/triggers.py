import calendar
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from math import sqrt

from bson import ObjectId

from ...models import as_decimal, transaction_amount, transaction_date
from ...services.financials import EXPENSE_TYPES, REVENUE_TYPES, build_summary
from .config import SNSSettings
from .schemas import (
    DailySummaryPayload,
    ExpenseAnomalyPayload,
    FinancialAlertPayload,
    MonthlyReportPayload,
    PaymentOverduePayload,
    TransactionCreatedPayload,
    WeeklySummaryPayload,
)


def transaction_payload(database, transaction_id: ObjectId, event_type: str = "transaction.created"):
    transaction = database.transactions.find_one({"_id": transaction_id})
    if transaction is None:
        return None
    business = database.businesses.find_one({"_id": transaction["business_id"]})
    if business is None:
        return None
    return TransactionCreatedPayload(
        event_type=event_type,
        business_id=business["businessId"],
        transaction_id=str(transaction["_id"]),
        transaction_type=transaction["type"],
        amount=transaction_amount(transaction),
        category=transaction["category"],
        transaction_date=date.fromisoformat(transaction_date(transaction)),
        currency=business["currency"],
    )


def payment_reminder_payload(database, invoice_id: ObjectId, today: date | None = None):
    invoice = database.invoices.find_one({"_id": invoice_id})
    if invoice is None or as_decimal(invoice["amount_due"]) <= 0:
        return None
    due_date = date.fromisoformat(invoice["due_date"])
    days_overdue = ((today or date.today()) - due_date).days
    if days_overdue < 1:
        return None
    customer = database.customers.find_one({
        "_id": invoice["customer_id"],
        "business_id": invoice["business_id"],
    })
    business = database.businesses.find_one({"_id": invoice["business_id"]})
    if customer is None or business is None:
        return None
    return PaymentOverduePayload(
        business_id=business["businessId"],
        customer_id=str(customer["_id"]),
        invoice_id=str(invoice["_id"]),
        amount_due=as_decimal(invoice["amount_due"]),
        due_date=due_date,
        days_overdue=days_overdue,
        currency=business["currency"],
    )


def daily_summary_payload(database, business_id: ObjectId, summary_date: date):
    business = database.businesses.find_one({"_id": business_id})
    if business is None:
        return None
    rows = list(database.transactions.find({"business_id": business_id}))
    daily_rows = [row for row in rows if transaction_date(row) == summary_date.isoformat()]
    summary = build_summary(daily_rows, rows, business["currency"], summary_date, summary_date)
    return DailySummaryPayload(
        business_id=business["businessId"],
        date=summary_date,
        revenue=Decimal(str(summary["income"])),
        expenses=Decimal(str(summary["expenses"])),
        profit=Decimal(str(summary["profit"])),
        outstanding_payments=Decimal(str(summary["receivables"])),
        currency=business["currency"],
    )


def weekly_summary_payload(database, business_id: ObjectId, week_end: date):
    business = database.businesses.find_one({"_id": business_id})
    if business is None:
        return None
    week_start = week_end - timedelta(days=6)
    rows = list(database.transactions.find({"business_id": business_id}))
    week_rows = [
        row for row in rows
        if week_start.isoformat() <= transaction_date(row) <= week_end.isoformat()
    ]
    summary = build_summary(week_rows, rows, business["currency"], week_start, week_end)
    return WeeklySummaryPayload(
        business_id=business["businessId"],
        week_start=week_start,
        week_end=week_end,
        revenue=Decimal(str(summary["income"])),
        expenses=Decimal(str(summary["expenses"])),
        profit=Decimal(str(summary["profit"])),
        outstanding_payments=Decimal(str(summary["receivables"])),
        cash_flow_status=summary["cash_flow_status"],
        currency=business["currency"],
    )


def monthly_report_payload(database, business_id: ObjectId, year: int, month: int):
    business = database.businesses.find_one({"_id": business_id})
    if business is None:
        return None
    month_start = date(year, month, 1)
    month_end = date(year, month, calendar.monthrange(year, month)[1])
    rows = list(database.transactions.find({"business_id": business_id}))
    month_rows = [
        row for row in rows
        if month_start.isoformat() <= transaction_date(row) <= month_end.isoformat()
    ]
    revenue = sum(
        (transaction_amount(row) for row in month_rows if row["type"] in REVENUE_TYPES),
        Decimal("0"),
    )
    expenses = sum(
        (transaction_amount(row) for row in month_rows if row["type"] in EXPENSE_TYPES),
        Decimal("0"),
    )
    breakdown: dict[str, Decimal] = {}
    for row in month_rows:
        category_type = "expense" if row["type"] in EXPENSE_TYPES else (
            "income" if row["type"] in REVENUE_TYPES else None
        )
        if category_type:
            key = f"{category_type}:{row['category']}"
            breakdown[key] = breakdown.get(key, Decimal("0")) + transaction_amount(row)

    report = MonthlyReportPayload(
        business_id=business["businessId"],
        year=year,
        month=month,
        revenue=revenue,
        expenses=expenses,
        profit=revenue - expenses,
        category_breakdown=breakdown,
        currency=business["currency"],
    )
    database.financial_reports.update_one(
        {"business_id": business_id, "year": year, "month": month},
        {"$set": {
            "business_id": business_id,
            "businessId": business["businessId"],
            "year": year,
            "month": month,
            "period_start": month_start.isoformat(),
            "period_end": month_end.isoformat(),
            "report": report.model_dump(mode="json"),
            "generated_at": datetime.now(timezone.utc),
        }, "$setOnInsert": {"_id": ObjectId()}},
        upsert=True,
    )
    return report


def expense_anomaly_payload(database, transaction_id: ObjectId, settings: SNSSettings):
    transaction = database.transactions.find_one({"_id": transaction_id})
    if transaction is None or transaction["type"] not in EXPENSE_TYPES:
        return None
    business = database.businesses.find_one({"_id": transaction["business_id"]})
    if business is None:
        return None
    history = database.transactions.find({
        "business_id": transaction["business_id"],
        "category": transaction["category"],
        "type": {"$in": list(EXPENSE_TYPES)},
        "transactionDate": {"$lte": transaction_date(transaction)},
        "createdAt": {"$lt": transaction["createdAt"]},
        "_id": {"$ne": transaction_id},
    })
    values = [transaction_amount(row) for row in history]
    mean = sum(values, Decimal("0")) / len(values) if values else None
    variance = (
        sum(((value - mean) ** 2 for value in values), Decimal("0")) / len(values)
        if mean is not None
        else None
    )
    stddev = Decimal(str(sqrt(float(variance)))) if variance is not None else None
    category_limit = (
        mean + Decimal(str(settings.sns_expense_stddev_multiplier)) * stddev
        if mean is not None and stddev is not None
        else None
    )
    amount = transaction_amount(transaction)
    matched: list[str] = []
    if amount > Decimal(str(settings.sns_expense_threshold_amount)):
        matched.append("threshold")
    if category_limit is not None and amount > category_limit:
        matched.append("category_mean_plus_stddev")
    if not matched:
        return None
    return ExpenseAnomalyPayload(
        business_id=business["businessId"],
        transaction_id=str(transaction["_id"]),
        amount=amount,
        category=transaction["category"],
        transaction_date=date.fromisoformat(transaction_date(transaction)),
        currency=business["currency"],
        rule_matched=matched,
        category_mean=mean,
        category_stddev=stddev,
        category_limit=category_limit,
    )


def financial_alert_payloads(database, business_id: ObjectId, settings: SNSSettings):
    business = database.businesses.find_one({"_id": business_id})
    if business is None:
        return []
    today = date.today()
    month_start = today.replace(day=1)
    all_rows = list(database.transactions.find({"business_id": business_id}))
    current_rows = [
        row for row in all_rows
        if month_start.isoformat() <= transaction_date(row) <= today.isoformat()
    ]
    summary = build_summary(current_rows, all_rows, business["currency"], month_start, today)
    alerts: list[FinancialAlertPayload] = []
    if summary["cash_flow_status"] in {"warning", "critical"}:
        alerts.append(FinancialAlertPayload(
            business_id=business["businessId"],
            alert_type="cash_flow",
            severity=summary["cash_flow_status"],
            period_start=month_start,
            period_end=today,
            message=f"Recorded net cash movement this month is {summary['cash_flow_status']}.",
            amount=Decimal(str(summary["cash_balance"])),
            currency=business["currency"],
        ))
    if Decimal(str(summary["receivables"])) >= Decimal(str(settings.sns_outstanding_threshold_amount)):
        alerts.append(FinancialAlertPayload(
            business_id=business["businessId"],
            alert_type="receivables",
            severity="warning",
            period_start=month_start,
            period_end=today,
            message="Outstanding credit sales have reached the configured alert threshold.",
            amount=Decimal(str(summary["receivables"])),
            currency=business["currency"],
        ))
    if any("Expenses increased" in item for item in summary["insights"]):
        alerts.append(FinancialAlertPayload(
            business_id=business["businessId"],
            alert_type="expense_trend",
            severity="warning",
            period_start=month_start,
            period_end=today,
            message=next(item for item in summary["insights"] if "Expenses increased" in item),
            amount=Decimal(str(summary["expenses"])),
            currency=business["currency"],
        ))
    return alerts
