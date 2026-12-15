from datetime import date
from decimal import Decimal
from math import sqrt

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import Business, Customer, Invoice, Transaction
from ...services.financials import build_summary
from .config import SNSSettings
from .schemas import (
    DailySummaryPayload,
    ExpenseAnomalyPayload,
    MonthlyReportPayload,
    PaymentOverduePayload,
    TransactionCreatedPayload,
)

REVENUE_TYPES = {"income", "sale"}
EXPENSE_TYPES = {"expense", "purchase"}


def transaction_payload(database: Session, transaction_id: int) -> TransactionCreatedPayload | None:
    transaction = database.get(Transaction, transaction_id)
    if transaction is None:
        return None
    business = database.get(Business, transaction.business_id)
    if business is None:
        return None
    return TransactionCreatedPayload(
        business_id=transaction.business_id,
        transaction_id=transaction.id,
        transaction_type=transaction.type,
        amount=transaction.amount,
        category=transaction.category,
        transaction_date=transaction.transaction_date,
        currency=business.currency,
    )


def payment_reminder_payload(
    database: Session, invoice_id: int, today: date | None = None
) -> PaymentOverduePayload | None:
    invoice = database.get(Invoice, invoice_id)
    if invoice is None or invoice.amount_due <= 0:
        return None
    due_today = today or date.today()
    days_overdue = (due_today - invoice.due_date).days
    if days_overdue < 1:
        return None
    customer = database.scalar(
        select(Customer).where(
            Customer.id == invoice.customer_id,
            Customer.business_id == invoice.business_id,
        )
    )
    business = database.get(Business, invoice.business_id)
    if customer is None or business is None:
        return None
    return PaymentOverduePayload(
        business_id=invoice.business_id,
        customer_id=customer.id,
        invoice_id=invoice.id,
        amount_due=invoice.amount_due,
        due_date=invoice.due_date,
        days_overdue=days_overdue,
        currency=business.currency,
    )


def daily_summary_payload(
    database: Session, business_id: int, summary_date: date
) -> DailySummaryPayload | None:
    business = database.get(Business, business_id)
    if business is None:
        return None
    all_rows = list(database.scalars(select(Transaction).where(Transaction.business_id == business_id)))
    rows = [row for row in all_rows if row.transaction_date == summary_date]
    summary = build_summary(rows, all_rows, business.currency, summary_date, summary_date)
    return DailySummaryPayload(
        business_id=business_id,
        date=summary_date,
        revenue=Decimal(str(summary["income"])),
        expenses=Decimal(str(summary["expenses"])),
        profit=Decimal(str(summary["profit"])),
        outstanding_payments=Decimal(str(summary["receivables"])),
        currency=business.currency,
    )


def monthly_report_payload(
    database: Session, business_id: int, year: int, month: int
) -> MonthlyReportPayload | None:
    business = database.get(Business, business_id)
    if business is None:
        return None
    rows = list(database.scalars(select(Transaction).where(Transaction.business_id == business_id)))
    month_rows = [
        row for row in rows
        if row.transaction_date.year == year and row.transaction_date.month == month
    ]
    revenue = sum((row.amount for row in month_rows if row.type in REVENUE_TYPES), Decimal("0"))
    expenses = sum((row.amount for row in month_rows if row.type in EXPENSE_TYPES), Decimal("0"))
    breakdown: dict[str, Decimal] = {}
    for row in month_rows:
        if row.type in EXPENSE_TYPES:
            category_key = f"expense:{row.category}"
        elif row.type in REVENUE_TYPES:
            category_key = f"income:{row.category}"
        else:
            continue
        breakdown[category_key] = breakdown.get(category_key, Decimal("0")) + row.amount
    return MonthlyReportPayload(
        business_id=business_id,
        year=year,
        month=month,
        revenue=revenue,
        expenses=expenses,
        profit=revenue - expenses,
        category_breakdown=breakdown,
        currency=business.currency,
    )


def expense_anomaly_payload(
    database: Session, transaction_id: int, settings: SNSSettings
) -> ExpenseAnomalyPayload | None:
    transaction = database.get(Transaction, transaction_id)
    if transaction is None or transaction.type not in EXPENSE_TYPES:
        return None
    business = database.get(Business, transaction.business_id)
    if business is None:
        return None
    history = list(database.scalars(
        select(Transaction).where(
            Transaction.business_id == transaction.business_id,
            Transaction.category == transaction.category,
            Transaction.type.in_(EXPENSE_TYPES),
            Transaction.transaction_date <= transaction.transaction_date,
            Transaction.id < transaction.id,
        )
    ))
    values = [row.amount for row in history]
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
    matched: list[str] = []
    if transaction.amount > Decimal(str(settings.sns_expense_threshold_amount)):
        matched.append("threshold")
    if category_limit is not None and transaction.amount > category_limit:
        matched.append("category_mean_plus_stddev")
    if not matched:
        return None
    return ExpenseAnomalyPayload(
        business_id=transaction.business_id,
        transaction_id=transaction.id,
        amount=transaction.amount,
        category=transaction.category,
        transaction_date=transaction.transaction_date,
        currency=business.currency,
        rule_matched=matched,
        category_mean=mean,
        category_stddev=stddev,
        category_limit=category_limit,
    )
