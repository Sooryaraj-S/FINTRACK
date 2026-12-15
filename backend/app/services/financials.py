from datetime import date
from decimal import Decimal
from typing import Any

from ..models import Transaction


def build_summary(rows: list[Transaction], all_rows: list[Transaction], currency: str,
				  start: date, end: date) -> dict[str, Any]:
	revenue_types = {"income", "sale"}
	expense_types = {"expense", "purchase"}
	revenue = sum((row.amount for row in rows if row.type in revenue_types), Decimal("0.00"))
	expenses = sum((row.amount for row in rows if row.type in expense_types), Decimal("0.00"))
	received = sum((row.amount for row in rows if row.type == "customer_payment" or
					(row.type in {"income", "sale"} and not row.is_credit)), Decimal("0.00"))
	paid = sum((row.amount for row in rows if row.type == "supplier_payment" or
				(row.type in {"expense", "purchase"} and not row.is_credit)), Decimal("0.00"))
	receivables = sum((row.amount for row in all_rows if row.type == "sale" and row.is_credit), Decimal("0.00"))
	receivables -= sum((row.amount for row in all_rows if row.type == "customer_payment"), Decimal("0.00"))

	daily: dict[str, dict[str, Decimal]] = {}
	for row in rows:
		day = row.transaction_date.isoformat()
		daily.setdefault(day, {"income": Decimal("0.00"), "expenses": Decimal("0.00")})
		if row.type in revenue_types:
			daily[day]["income"] += row.amount
		elif row.type in expense_types:
			daily[day]["expenses"] += row.amount

	recent = sorted(rows, key=lambda row: (row.transaction_date, row.id), reverse=True)[:8]
	return {
		"currency": currency,
		"start": start,
		"end": end,
		"income": round(float(revenue), 2),
		"expenses": round(float(expenses), 2),
		"profit": round(float(revenue - expenses), 2),
		"receivables": round(float(max(Decimal("0.00"), receivables)), 2),
		"cash_balance": round(float(received - paid), 2),
		"trend": [{"date": day, "income": float(values["income"]), "expenses": float(values["expenses"])}
				  for day, values in sorted(daily.items())],
		"recent": [{"id": row.id, "type": row.type, "amount": float(row.amount), "category": row.category,
					"description": row.description, "transaction_date": row.transaction_date,
					"payment_method": row.payment_method, "contact_name": row.contact_name,
					"is_credit": row.is_credit, "notes": row.notes} for row in recent],
	}
