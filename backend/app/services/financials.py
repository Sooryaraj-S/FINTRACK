from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from ..models import public_document, transaction_amount, transaction_date

REVENUE_TYPES = {"income", "sale"}
EXPENSE_TYPES = {"expense", "purchase"}


def build_summary(
    rows: list[dict[str, Any]],
    all_rows: list[dict[str, Any]],
    currency: str,
    start: date,
    end: date,
) -> dict[str, Any]:
    revenue = sum(
        (transaction_amount(row) for row in rows if row["type"] in REVENUE_TYPES),
        Decimal("0.00"),
    )
    expenses = sum(
        (transaction_amount(row) for row in rows if row["type"] in EXPENSE_TYPES),
        Decimal("0.00"),
    )
    received = sum(
        (
            transaction_amount(row)
            for row in rows
            if row["type"] == "customer_payment"
            or (row["type"] in REVENUE_TYPES and not row.get("is_credit", False))
        ),
        Decimal("0.00"),
    )
    paid = sum(
        (
            transaction_amount(row)
            for row in rows
            if row["type"] == "supplier_payment"
            or (row["type"] in EXPENSE_TYPES and not row.get("is_credit", False))
        ),
        Decimal("0.00"),
    )
    receivables = sum(
        (
            transaction_amount(row)
            for row in all_rows
            if row["type"] == "sale" and row.get("is_credit", False)
        ),
        Decimal("0.00"),
    ) - sum(
        (
            transaction_amount(row)
            for row in all_rows
            if row["type"] == "customer_payment"
        ),
        Decimal("0.00"),
    )

    daily: dict[str, dict[str, Decimal]] = defaultdict(
        lambda: {"income": Decimal("0.00"), "expenses": Decimal("0.00")}
    )
    for row in rows:
        day = transaction_date(row)
        if row["type"] in REVENUE_TYPES:
            daily[day]["income"] += transaction_amount(row)
        elif row["type"] in EXPENSE_TYPES:
            daily[day]["expenses"] += transaction_amount(row)

    period_days = (end - start).days + 1
    previous_start = start - timedelta(days=period_days)
    previous_end = start - timedelta(days=1)
    previous_rows = [
        row for row in all_rows
        if previous_start.isoformat() <= transaction_date(row) <= previous_end.isoformat()
    ]
    previous_expenses = sum(
        (transaction_amount(row) for row in previous_rows if row["type"] in EXPENSE_TYPES),
        Decimal("0.00"),
    )

    insights: list[str] = []
    if previous_expenses > 0 and expenses > previous_expenses:
        increase = (expenses - previous_expenses) * 100 / previous_expenses
        insights.append(
            f"Expenses increased {increase.quantize(Decimal('0.1'))}% compared with the previous "
            f"{period_days}-day period."
        )
    elif previous_expenses > 0 and expenses < previous_expenses:
        decrease = (previous_expenses - expenses) * 100 / previous_expenses
        insights.append(
            f"Expenses decreased {decrease.quantize(Decimal('0.1'))}% compared with the previous "
            f"{period_days}-day period."
        )

    high_expenses = sorted(
        (row for row in rows if row["type"] in EXPENSE_TYPES),
        key=transaction_amount,
        reverse=True,
    )[:3]
    if high_expenses:
        top = high_expenses[0]
        insights.append(
            f"Your highest recorded expense was {top['category']} "
            f"({transaction_amount(top):.2f} {currency}) on {transaction_date(top)}."
        )

    cash_status = (
        "critical" if received - paid < 0
        else "warning" if expenses > 0 and received - paid < expenses * Decimal("0.1")
        else "healthy"
    )
    if receivables > 0:
        insights.append(f"Outstanding credit sales total {max(Decimal('0.00'), receivables):.2f} {currency}.")
    if not insights:
        insights.append("Not enough comparable transaction history for a trend insight.")

    recent = sorted(
        rows,
        key=lambda row: (transaction_date(row), row.get("createdAt", row.get("created_at"))),
        reverse=True,
    )[:8]
    recent_rows = [public_document(row) for row in recent]
    return {
        "currency": currency,
        "start": start,
        "end": end,
        "income": float(revenue),
        "expenses": float(expenses),
        "profit": float(revenue - expenses),
        "receivables": float(max(Decimal("0.00"), receivables)),
        "cash_balance": float(received - paid),
        "cash_flow_status": cash_status,
        "trend": [
            {"date": day, "income": float(values["income"]), "expenses": float(values["expenses"])}
            for day, values in sorted(daily.items())
        ],
        "insights": insights,
        "recent": recent_rows,
    }
