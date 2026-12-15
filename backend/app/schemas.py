from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_serializer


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
    id: int
    name: str
    owner_name: str
    category: str
    currency: str
    model_config = ConfigDict(from_attributes=True)


class UserOut(BaseModel):
    id: int
    email: EmailStr
    business: BusinessOut
    model_config = ConfigDict(from_attributes=True)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class TransactionInput(BaseModel):
    type: Literal["income", "expense", "sale", "purchase", "customer_payment", "supplier_payment"]
    amount: Decimal = Field(gt=0, le=100_000_000, max_digits=12, decimal_places=2)
    category: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=240)
    transaction_date: date
    payment_method: str = Field(default="Cash", max_length=40)
    contact_name: str | None = Field(default=None, max_length=160)
    notes: str = Field(default="", max_length=4000)
    is_credit: bool = False


class TransactionOut(TransactionInput):
    id: int
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)

    @field_serializer("amount", when_used="json")
    def serialize_amount(self, amount: Decimal) -> float:
        return float(amount)


class CustomerInput(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    email: str = Field(default="", max_length=255)
    phone: str = Field(default="", max_length=40)
    address: str = Field(default="", max_length=300)


class CustomerOut(CustomerInput):
    id: int
    model_config = ConfigDict(from_attributes=True)


class SupplierInput(CustomerInput):
    pass


class SupplierOut(CustomerOut):
    pass


class InvoiceInput(BaseModel):
    customer_id: int = Field(gt=0)
    amount_due: Decimal = Field(gt=0, le=100_000_000, max_digits=12, decimal_places=2)
    due_date: date


class InvoiceOut(BaseModel):
    id: int
    customer_id: int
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
    id: UUID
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
