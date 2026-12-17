from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StrictInt, field_serializer, model_validator


class RegisterInput(BaseModel):
    email: EmailStr
    password: str = Field(min_length=10, max_length=128)
    business_name: str = Field(min_length=2, max_length=160)
    owner_name: str = Field(min_length=2, max_length=120)
    category: str = Field(default="Other", max_length=80)
    currency: str = Field(default="USD", min_length=3, max_length=3)


class LoginInput(BaseModel):
    email: EmailStr
    password: str


class BusinessOut(BaseModel):
    id: str
    businessId: str
    name: str
    owner_name: str
    category: str
    currency: str
    model_config = ConfigDict(from_attributes=True)


class UserOut(BaseModel):
    id: str
    email: EmailStr
    business: BusinessOut
    model_config = ConfigDict(from_attributes=True)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class TransactionDetailsInput(BaseModel):
    amount_paise: StrictInt = Field(alias="amountPaise", gt=0)
    description: str = Field(min_length=1, max_length=240)
    payment_method: str = Field(alias="paymentMethod", min_length=1, max_length=40)
    type: Literal["income", "expense", "purchase"]
    transaction_date: date = Field(alias="transactionDate")
    category: str = Field(min_length=1, max_length=100)

    model_config = ConfigDict(populate_by_name=True)


class TransactionInput(BaseModel):
    business_id: str | None = None
    type: Literal["income", "expense", "sale", "purchase", "customer_payment", "supplier_payment"]
    amount: Decimal = Field(gt=0, le=100_000_000, max_digits=14, decimal_places=2)
    amount_paise: StrictInt | None = None
    category: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=240)
    transaction_date: date
    payment_method: str = Field(default="Cash", max_length=40)
    contact_name: str | None = Field(default=None, max_length=160)
    notes: str = Field(default="", max_length=4000)
    is_credit: bool = False

    @model_validator(mode="before")
    @classmethod
    def normalize_transaction_contract(cls, value):
        if not isinstance(value, dict):
            return value
        if "transaction" in value:
            business_id = value.get("businessId")
            if not isinstance(business_id, str) or not business_id.strip():
                raise ValueError("businessId is required")
            transaction = TransactionDetailsInput.model_validate(value["transaction"])
            return {
                "business_id": business_id.strip(),
                "type": transaction.type,
                "amount": (Decimal(transaction.amount_paise) / Decimal(100)).quantize(Decimal("0.01")),
                "amount_paise": transaction.amount_paise,
                "category": transaction.category.strip(),
                "description": transaction.description,
                "transaction_date": transaction.transaction_date,
                "payment_method": transaction.payment_method,
                "contact_name": None,
                "notes": "",
                "is_credit": False,
            }
        normalized = dict(value)
        if "businessId" in normalized and "business_id" not in normalized:
            normalized["business_id"] = normalized.pop("businessId")
        if "amountPaise" in normalized and "amount_paise" not in normalized:
            normalized["amount_paise"] = normalized.pop("amountPaise")
        if "amount" in normalized and "amount_paise" not in normalized:
            amount = Decimal(str(normalized["amount"]))
            normalized["amount_paise"] = int(amount * 100)
        if "category" in normalized and isinstance(normalized["category"], str):
            normalized["category"] = normalized["category"].strip()
        return normalized


class TransactionOut(TransactionInput):
    id: str
    business_id: str = Field(alias="businessId")
    amount_paise: int = Field(alias="amountPaise")
    created_at: datetime
    updated_at: datetime
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    @field_serializer("amount", when_used="json")
    def serialize_amount(self, amount: Decimal) -> float:
        return float(amount)


class CustomerInput(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    email: str = Field(default="", max_length=255)
    phone: str = Field(default="", max_length=40)
    address: str = Field(default="", max_length=300)


class CustomerOut(CustomerInput):
    id: str
    model_config = ConfigDict(from_attributes=True)


class SupplierInput(CustomerInput):
    pass


class SupplierOut(CustomerOut):
    pass


class InvoiceInput(BaseModel):
    customer_id: str = Field(min_length=24, max_length=24)
    amount_due: Decimal = Field(gt=0, le=100_000_000, max_digits=12, decimal_places=2)
    due_date: date


class InvoiceOut(BaseModel):
    id: str
    customer_id: str
    amount_due: Decimal
    due_date: date
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)

    @field_serializer("amount_due", when_used="json")
    def serialize_amount_due(self, amount: Decimal) -> float:
        return float(amount)


class EventInput(BaseModel):
    event_type: str = Field(min_length=1, max_length=100)
    payload: dict = Field(default_factory=dict)


class EventOut(BaseModel):
    id: str
    workflow_name: str
    event_type: str
    payload: dict
    status: str
    execution_reference: str | None
    result_summary: str | None
    error_message: str | None
    idempotency_key: str
    attempt_count: int
    created_at: datetime
    completed_at: datetime | None
    model_config = ConfigDict(from_attributes=True)
