from contextlib import contextmanager
import os
from typing import Any

from dotenv import load_dotenv
from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.client_session import ClientSession
from pymongo.database import Database

load_dotenv()

MONGODB_URI = os.getenv("MONGODB_URI") or "mongodb://localhost:27017"
MONGODB_DATABASE = os.getenv("MONGODB_DATABASE", "fintrack")
_client = MongoClient(MONGODB_URI, serverSelectionTimeoutMS=5000)
_test_database: Database[Any] | None = None

_VALIDATORS: dict[str, dict[str, Any]] = {
    "transactions": {
        "$jsonSchema": {
            "bsonType": "object",
            "required": ["businessId", "business_id", "type", "amountPaise", "category", "transactionDate", "history"],
            "properties": {
                "business_id": {"bsonType": "objectId"},
                "businessId": {"bsonType": "string", "minLength": 1},
                "type": {"enum": ["income", "expense", "sale", "purchase", "customer_payment", "supplier_payment"]},
                "amountPaise": {"bsonType": ["int", "long"], "minimum": 1},
                "category": {"bsonType": "string", "minLength": 1, "maxLength": 100},
                "transactionDate": {"bsonType": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}$"},
                "is_credit": {"bsonType": "bool"},
                "history": {"bsonType": "array"},
            },
        }
    },
    "invoices": {
        "$jsonSchema": {
            "bsonType": "object",
            "required": ["business_id", "businessId", "customer_id", "amount_due", "due_date"],
            "properties": {
                "business_id": {"bsonType": "objectId"},
                "businessId": {"bsonType": "string", "minLength": 1},
                "customer_id": {"bsonType": "objectId"},
                "amount_due": {"bsonType": "decimal", "minimum": 0},
                "due_date": {"bsonType": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}$"},
            },
        }
    },
}


def get_database() -> Database[Any]:
    if _test_database is not None:
        return _test_database
    return _client[MONGODB_DATABASE]


def get_db() -> Database[Any]:
    return get_database()


def set_test_database(database: Database[Any] | None) -> None:
    global _test_database
    _test_database = database


@contextmanager
def maybe_transaction(database: Database[Any]):
    if database.client.__class__.__module__.startswith("mongomock"):
        yield None
        return
    hello = database.client.admin.command("hello")
    if "setName" not in hello and hello.get("msg") != "isdbgrid":
        yield None
        return
    with database.client.start_session() as session:
        with session.start_transaction():
            yield session


def session_kwargs(session: ClientSession | None) -> dict[str, ClientSession]:
    return {"session": session} if session is not None else {}


def ensure_database() -> None:
    database = get_database()
    is_mock = database.client.__class__.__module__.startswith("mongomock")
    if not is_mock:
        _client.admin.command("ping")

    for collection_name, validator in _VALIDATORS.items():
        if is_mock:
            if collection_name not in database.list_collection_names():
                database.create_collection(collection_name)
        elif collection_name not in database.list_collection_names():
            database.create_collection(collection_name, validator=validator, validationLevel="strict")
        else:
            database.command(
                "collMod",
                collection_name,
                validator=validator,
                validationLevel="strict",
            )

    database.businesses.create_index([("businessId", ASCENDING)], unique=True)
    database.businesses.create_index([("name", ASCENDING)])
    database.users.create_index([("email", ASCENDING)], unique=True)
    database.users.create_index([("business_id", ASCENDING)])
    database.users.create_index([("businessId", ASCENDING)])
    database.transactions.create_index([("business_id", ASCENDING), ("type", ASCENDING)])
    database.transactions.create_index([("businessId", ASCENDING)])
    database.transactions.create_index([("transactionDate", DESCENDING)])
    database.transactions.create_index([("type", ASCENDING)])
    database.transactions.create_index([("category", ASCENDING)])
    database.transactions.create_index([("businessId", ASCENDING), ("transactionDate", DESCENDING)])
    database.transactions.create_index(
        [("business_id", ASCENDING), ("transactionDate", DESCENDING)]
    )
    database.transactions.create_index(
        [("businessId", ASCENDING), ("idempotencyKey", ASCENDING)],
        unique=True,
        partialFilterExpression={"idempotencyKey": {"$type": "string"}},
    )
    database.customers.create_index([("business_id", ASCENDING), ("name", ASCENDING)])
    database.customers.create_index([("businessId", ASCENDING)])
    database.suppliers.create_index([("business_id", ASCENDING), ("name", ASCENDING)])
    database.suppliers.create_index([("businessId", ASCENDING)])
    database.invoices.create_index([("business_id", ASCENDING), ("due_date", ASCENDING)])
    database.invoices.create_index([("businessId", ASCENDING)])
    database.invoices.create_index([("customer_id", ASCENDING)])
    database.payments.create_index([("businessId", ASCENDING)])
    database.integration_events.create_index([("idempotency_key", ASCENDING)], unique=True)
    database.integration_events.create_index([("business_id", ASCENDING), ("created_at", DESCENDING)])
    database.integration_events.create_index([("status", ASCENDING)])
    database.audit_logs.create_index([("business_id", ASCENDING), ("created_at", DESCENDING)])
    database.financial_reports.create_index(
        [("business_id", ASCENDING), ("year", ASCENDING), ("month", ASCENDING)],
        unique=True,
    )
    database.financial_reports.create_index([("business_id", ASCENDING), ("period_start", DESCENDING)])
    database.accounts.create_index([("business_id", ASCENDING), ("name", ASCENDING)], unique=True)
    database.categories.create_index(
        [("business_id", ASCENDING), ("type", ASCENDING), ("name", ASCENDING)],
        unique=True,
    )
    database.categories.create_index([("businessId", ASCENDING)])


def close_database() -> None:
    _client.close()
