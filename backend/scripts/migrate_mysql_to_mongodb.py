import json
import os
from datetime import date, datetime, timezone
from decimal import Decimal

import pymysql
from bson import ObjectId
from bson.decimal128 import Decimal128
from pymongo import MongoClient

from app.database import MONGODB_DATABASE, MONGODB_URI, ensure_database


def _read_table(cursor, table: str) -> list[dict]:
    cursor.execute(f"SELECT * FROM `{table}`")
    return list(cursor.fetchall())


def _date(value) -> str:
    return value.isoformat() if isinstance(value, (date, datetime)) else str(value)


def _datetime(value) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _amount_paise(value) -> int:
    paise = Decimal(str(value)) * 100
    if paise != paise.to_integral_value():
        raise ValueError(f"Legacy amount has fractional paise: {value}")
    result = int(paise)
    if result <= 0:
        raise ValueError(f"Legacy transaction amount must be positive: {value}")
    return result


def _insert_many(collection, documents: list[dict], session) -> None:
    if documents:
        collection.insert_many(documents, ordered=True, session=session)


def main() -> None:
    required = ("LEGACY_MYSQL_HOST", "LEGACY_MYSQL_USER", "LEGACY_MYSQL_PASSWORD", "LEGACY_MYSQL_DATABASE")
    missing = [key for key in required if not os.getenv(key)]
    if missing:
        raise RuntimeError(f"Set the legacy MySQL connection variables: {', '.join(missing)}")

    source = pymysql.connect(
        host=os.environ["LEGACY_MYSQL_HOST"],
        port=int(os.getenv("LEGACY_MYSQL_PORT", "3306")),
        user=os.environ["LEGACY_MYSQL_USER"],
        password=os.environ["LEGACY_MYSQL_PASSWORD"],
        database=os.environ["LEGACY_MYSQL_DATABASE"],
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
        autocommit=False,
    )
    mongo_client = MongoClient(MONGODB_URI, serverSelectionTimeoutMS=5000)
    target = mongo_client[MONGODB_DATABASE]
    try:
        mongo_client.admin.command("ping")
        ensure_database()
        occupied = [
            name for name in (
                "businesses", "users", "transactions", "customers", "suppliers",
                "invoices", "integration_events",
            )
            if target[name].estimated_document_count() > 0
        ]
        if occupied:
            raise RuntimeError(
                "Refusing to merge legacy rows into a non-empty target. "
                f"Collections already contain data: {', '.join(occupied)}"
            )

        with source.cursor() as cursor:
            source.begin()
            businesses = _read_table(cursor, "businesses")
            users = _read_table(cursor, "users")
            transactions = _read_table(cursor, "transactions")
            customers = _read_table(cursor, "customers")
            suppliers = _read_table(cursor, "suppliers")
            invoices = _read_table(cursor, "invoices")
            expense_categories = _read_table(cursor, "expense_categories")
            income_categories = _read_table(cursor, "income_categories")
            cursor.execute("SHOW TABLES")
            table_names = {next(iter(row.values())) for row in cursor.fetchall()}
            legacy_events = _read_table(cursor, "integration_events") if "integration_events" in table_names else []
            audit_logs = _read_table(cursor, "audit_logs") if "audit_logs" in table_names else []
            source.commit()

        business_ids = {row["id"]: ObjectId() for row in businesses}
        business_keys = {row["id"]: f"BUS{row['id']:06d}" for row in businesses}
        user_ids = {row["id"]: ObjectId() for row in users}
        customer_ids = {row["id"]: ObjectId() for row in customers}
        transaction_ids = {row["id"]: ObjectId() for row in transactions}
        invoice_ids = {row["id"]: ObjectId() for row in invoices}
        event_ids = {row["id"]: ObjectId() for row in legacy_events}

        with mongo_client.start_session() as session:
            with session.start_transaction():
                _insert_many(target.businesses, [{
                    "_id": business_ids[row["id"]],
                    "businessId": business_keys[row["id"]],
                    "legacy_mysql_id": row["id"],
                    "name": row["name"],
                    "owner_name": row["owner_name"],
                    "category": row["category"],
                    "currency": row["currency"],
                    "created_at": _datetime(row["created_at"]),
                } for row in businesses], session)

                _insert_many(target.users, [{
                    "_id": user_ids[row["id"]],
                    "business_id": business_ids[row["business_id"]],
                    "businessId": business_keys[row["business_id"]],
                    "legacy_mysql_id": row["id"],
                    "email": row["email"].lower(),
                    "password_hash": row["password_hash"],
                    "created_at": _datetime(row["created_at"]),
                } for row in users], session)

                def migrate_contact(row: dict, *, is_customer: bool) -> dict:
                    return {
                        "_id": customer_ids[row["id"]] if is_customer else ObjectId(),
                        "business_id": business_ids[row["business_id"]],
                        "businessId": business_keys[row["business_id"]],
                        "legacy_mysql_id": row["id"],
                        "name": row["name"],
                        "email": row["email"],
                        "phone": row["phone"],
                        "address": row["address"],
                        "created_at": _datetime(row["created_at"]),
                    }

                _insert_many(
                    target.customers,
                    [migrate_contact(row, is_customer=True) for row in customers],
                    session,
                )
                _insert_many(
                    target.suppliers,
                    [migrate_contact(row, is_customer=False) for row in suppliers],
                    session,
                )

                _insert_many(target.transactions, [{
                    "_id": transaction_ids[row["id"]],
                    "business_id": business_ids[row["business_id"]],
                    "businessId": business_keys[row["business_id"]],
                    "legacy_mysql_id": row["id"],
                    "type": row["type"],
                    "amountPaise": _amount_paise(row["amount"]),
                    "category": row["category"],
                    "description": row["description"],
                    "transactionDate": _date(row["transaction_date"]),
                    "paymentMethod": row["payment_method"],
                    "contact_name": row["contact_name"],
                    "notes": row["notes"],
                    "is_credit": bool(row["is_credit"]),
                    "createdAt": _datetime(row["created_at"]),
                    "updatedAt": _datetime(row["created_at"]),
                    "history": [{
                        "action": "legacy.mysql_import",
                        "at": _datetime(row["created_at"]),
                        "snapshot": {
                            "type": row["type"],
                            "amountPaise": _amount_paise(row["amount"]),
                            "category": row["category"],
                            "description": row["description"],
                            "transactionDate": _date(row["transaction_date"]),
                            "paymentMethod": row["payment_method"],
                        },
                    }],
                } for row in transactions], session)

                _insert_many(target.invoices, [{
                    "_id": invoice_ids[row["id"]],
                    "business_id": business_ids[row["business_id"]],
                    "businessId": business_keys[row["business_id"]],
                    "legacy_mysql_id": row["id"],
                    "customer_id": customer_ids[row["customer_id"]],
                    "amount_due": Decimal128(Decimal(str(row["amount_due"]))),
                    "due_date": _date(row["due_date"]),
                    "created_at": _datetime(row["created_at"]),
                } for row in invoices], session)

                category_documents = [
                    {
                        "business_id": business_ids[row["business_id"]],
                        "businessId": business_keys[row["business_id"]],
                        "name": row["name"],
                        "type": category_type,
                    }
                    for category_type, rows in (
                        ("expense", expense_categories),
                        ("income", income_categories),
                    )
                    for row in rows
                ]
                _insert_many(target.categories, category_documents, session)

                if legacy_events:
                    event_documents = []
                    for row in legacy_events:
                        legacy_status = row.get("status", "failed")
                        if legacy_status not in {"pending", "triggered", "completed", "failed"}:
                            legacy_status = "failed"
                        event_documents.append({
                            "_id": event_ids[row["id"]],
                            "business_id": business_ids[row["business_id"]],
                            "businessId": business_keys[row["business_id"]],
                            "workflow_name": row.get("workflow_name", "manual"),
                            "event_type": row["event_type"],
                            "payload": (
                                json.loads(row["payload"])
                                if isinstance(row.get("payload"), str)
                                else row.get("payload") or {}
                            ),
                            "status": legacy_status,
                            "execution_reference": row.get("execution_reference"),
                            "result_summary": row.get("result_summary"),
                            "error_message": row.get("error_message"),
                            "idempotency_key": f"legacy-mysql:{row['id']}",
                            "attempt_count": row.get("attempt_count", 0),
                            "created_at": _datetime(row["created_at"]),
                            "completed_at": (
                                _datetime(row.get("completed_at") or row.get("processed_at"))
                                if row.get("completed_at") or row.get("processed_at")
                                else None
                            ),
                        })
                    _insert_many(target.integration_events, event_documents, session)

                _insert_many(target.audit_logs, [{
                    "_id": ObjectId(),
                    "business_id": business_ids[row["business_id"]],
                    "businessId": business_keys[row["business_id"]],
                    "user_id": user_ids.get(row["user_id"]),
                    "legacy_mysql_id": row["id"],
                    "action": row["action"],
                    "entity_type": row["entity_type"],
                    "entity_id": (
                        transaction_ids.get(row["entity_id"])
                        if row["entity_type"] == "transaction"
                        else None
                    ),
                    "created_at": _datetime(row["created_at"]),
                } for row in audit_logs], session)

        print(
            "MongoDB migration committed. Imported "
            f"{len(businesses)} businesses, {len(users)} users, {len(transactions)} transactions, "
            f"{len(customers)} customers, {len(suppliers)} suppliers, {len(invoices)} invoices, "
            f"{len(legacy_events)} integration events, and {len(audit_logs)} audit records."
        )
    finally:
        source.close()
        mongo_client.close()


if __name__ == "__main__":
    main()
