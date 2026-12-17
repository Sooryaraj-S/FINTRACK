from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from bson import ObjectId
from bson.decimal128 import Decimal128
from pydantic import BaseModel, ConfigDict


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def new_id() -> ObjectId:
    return ObjectId()


def parse_id(value: str | ObjectId) -> ObjectId | None:
    if isinstance(value, ObjectId):
        return value
    return ObjectId(value) if ObjectId.is_valid(value) else None


def as_decimal(value: Decimal | Decimal128 | int | float | str) -> Decimal:
    if isinstance(value, Decimal128):
        return value.to_decimal()
    return Decimal(str(value))


def transaction_amount(document: dict[str, Any]) -> Decimal:
    if "amountPaise" in document:
        return (Decimal(document["amountPaise"]) / Decimal(100)).quantize(Decimal("0.01"))
    if "amount_paise" in document:
        return (Decimal(document["amount_paise"]) / Decimal(100)).quantize(Decimal("0.01"))
    return as_decimal(document["amount"])


def transaction_date(document: dict[str, Any]) -> str:
    return document.get("transactionDate", document.get("transaction_date", ""))


def to_mongo(value: Any) -> Any:
    if isinstance(value, Decimal):
        return Decimal128(value)
    if isinstance(value, BaseModel):
        return to_mongo(value.model_dump(mode="python"))
    if isinstance(value, dict):
        return {key: to_mongo(item) for key, item in value.items()}
    if isinstance(value, list):
        return [to_mongo(item) for item in value]
    return value


def public_document(document: dict[str, Any] | None) -> dict[str, Any] | None:
    if document is None:
        return None
    result: dict[str, Any] = {}
    for key, value in document.items():
        if key == "_id":
            result["id"] = str(value)
        elif isinstance(value, ObjectId):
            result[key] = str(value)
        elif isinstance(value, Decimal128):
            result[key] = value.to_decimal()
        elif isinstance(value, list):
            result[key] = [public_document(item) if isinstance(item, dict) else item for item in value]
        elif isinstance(value, dict):
            result[key] = public_document(value)
        else:
            result[key] = value
    if "amountPaise" in document:
        result["amount"] = float(Decimal(document["amountPaise"]) / Decimal(100))
    elif "amount_paise" in document:
        result["amount"] = float(Decimal(document["amount_paise"]) / Decimal(100))
    if "transactionDate" in document:
        result["transaction_date"] = document["transactionDate"]
    if "paymentMethod" in document:
        result["payment_method"] = document["paymentMethod"]
    if "createdAt" in document:
        result["created_at"] = document["createdAt"]
    if "updatedAt" in document:
        result["updated_at"] = document["updatedAt"]
    return result


class MongoDocument(BaseModel):
    model_config = ConfigDict(extra="allow", arbitrary_types_allowed=True)
