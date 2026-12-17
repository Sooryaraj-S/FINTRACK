import re
from datetime import date
from decimal import Decimal

from bson import ObjectId
from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query, Response, status
from pymongo import DESCENDING, ReturnDocument
from pymongo.errors import DuplicateKeyError

from .database import get_db, maybe_transaction, session_kwargs
from .integrations.sns_workbench.config import get_settings
from .integrations.sns_workbench.schemas import (
    IntegrationEventRecord,
    PaginatedEvents,
    SNSStatus,
    SNSWorkflowStatus,
)
from .integrations.sns_workbench.service import (
    WORKFLOW_EVENT_TYPES,
    create_legacy_event,
    enqueue_daily_summary,
    enqueue_invoice_reminder,
    enqueue_monthly_report,
    enqueue_weekly_summary,
    event_record,
    mark_event_pending_for_retry,
    process_event,
    process_transaction_created,
    process_transaction_updated,
)
from .models import as_decimal, parse_id, public_document, to_mongo, transaction_date, utc_now
from .schemas import (
    CustomerInput,
    CustomerOut,
    EventInput,
    EventOut,
    InvoiceInput,
    InvoiceOut,
    LoginInput,
    RegisterInput,
    SupplierInput,
    SupplierOut,
    TokenOut,
    TransactionInput,
    TransactionOut,
)
from .security import create_access_token, get_current_user, hash_password, verify_password
from .services.financials import build_summary

auth_router = APIRouter(prefix="/api/v1/auth", tags=["authentication"])
transactions_router = APIRouter(prefix="/api/v1/transactions", tags=["transactions"])
dashboard_router = APIRouter(prefix="/api/v1/dashboard", tags=["dashboard"])
customers_router = APIRouter(prefix="/api/v1/customers", tags=["customers"])
suppliers_router = APIRouter(prefix="/api/v1/suppliers", tags=["suppliers"])
integrations_router = APIRouter(prefix="/api/v1/integrations", tags=["integrations"])
insights_router = APIRouter(prefix="/api/v1/insights", tags=["insights"])
invoices_router = APIRouter(prefix="/api/v1/invoices", tags=["invoices"])

_IDEMPOTENT_TRANSACTION_FIELDS = (
    "type",
    "amountPaise",
    "category",
    "description",
    "paymentMethod",
    "transactionDate",
    "contact_name",
    "notes",
    "is_credit",
)


def _business_id(user: dict) -> ObjectId:
    return user["business_id"]


def _business_key(database, user: dict) -> str:
    business = database.businesses.find_one({"_id": _business_id(user)}, {"businessId": 1})
    if business is None:
        raise HTTPException(status_code=401, detail="Business workspace is unavailable")
    return business["businessId"]


def _audit(
    database,
    user: dict,
    action: str,
    entity_type: str,
    entity_id: ObjectId,
    *,
    session=None,
    **details,
) -> None:
    database.audit_logs.insert_one({
        "business_id": _business_id(user),
        "businessId": _business_key(database, user),
        "user_id": user["_id"],
        "action": action,
        "entity_type": entity_type,
        "entity_id": entity_id,
        "details": to_mongo(details),
        "created_at": utc_now(),
    }, **session_kwargs(session))


def _create_token_response(database, user: dict) -> TokenOut:
    business = database.businesses.find_one({"_id": user["business_id"]})
    user_output = {
        "id": str(user["_id"]),
        "email": user["email"],
        "business": public_document(business),
    }
    return TokenOut(access_token=create_access_token(str(user["_id"])), user=user_output)


@auth_router.post("/register", response_model=TokenOut, status_code=status.HTTP_201_CREATED)
def register(data: RegisterInput, database=Depends(get_db)):
    business_id = ObjectId()
    business_key = f"BUS{str(ObjectId()).upper()}"
    user_id = ObjectId()
    business = {
        "_id": business_id,
        "businessId": business_key,
        "name": data.business_name,
        "owner_name": data.owner_name,
        "category": data.category,
        "currency": data.currency.upper(),
        "created_at": utc_now(),
    }
    user = {
        "_id": user_id,
        "business_id": business_id,
        "businessId": business_key,
        "email": str(data.email).lower(),
        "password_hash": hash_password(data.password),
        "created_at": utc_now(),
    }
    expense_categories = ("Rent", "Electricity", "Salaries", "Transportation",
                          "Inventory", "Maintenance", "Marketing", "Other")
    income_categories = ("Sales", "Services", "Other")
    try:
        with maybe_transaction(database) as session:
            kwargs = session_kwargs(session)
            database.businesses.insert_one(business, **kwargs)
            database.users.insert_one(user, **kwargs)
            database.categories.insert_many(
                [{"business_id": business_id, "businessId": business_key, "name": name, "type": "expense"}
                 for name in expense_categories],
                ordered=True,
                **kwargs,
            )
            database.categories.insert_many(
                [{"business_id": business_id, "businessId": business_key, "name": name, "type": "income"}
                 for name in income_categories],
                ordered=True,
                **kwargs,
            )
    except DuplicateKeyError as exc:
        database.businesses.delete_one({"_id": business_id})
        raise HTTPException(status_code=409, detail="An account with this email already exists") from exc
    return _create_token_response(database, user)


@auth_router.post("/login", response_model=TokenOut)
def login(data: LoginInput, database=Depends(get_db)):
    user = database.users.find_one({"email": data.email.lower()})
    if user is None or not verify_password(data.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Email or password is incorrect")
    return _create_token_response(database, user)


@auth_router.get("/me")
def me(user: dict = Depends(get_current_user), database=Depends(get_db)):
    return _create_token_response(database, user).user


@transactions_router.get("", response_model=list[TransactionOut])
def list_transactions(
    database=Depends(get_db),
    user: dict = Depends(get_current_user),
    search: str = "",
    type: str | None = None,
    businessId: str | None = None,
    category: str | None = None,
    startDate: date | None = None,
    endDate: date | None = None,
    start: date | None = None,
    end: date | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    query: dict = {"business_id": _business_id(user)}
    if businessId is not None and businessId != _business_key(database, user):
        raise HTTPException(status_code=403, detail="You are not authorized to access this business")
    if type:
        query["type"] = type
    if category:
        query["category"] = category
    start_date = startDate or start
    end_date = endDate or end
    if start_date and end_date and start_date > end_date:
        raise HTTPException(status_code=422, detail="Start date must be on or before end date")
    date_filter = {}
    if start_date:
        date_filter["$gte"] = start_date.isoformat()
    if end_date:
        date_filter["$lte"] = end_date.isoformat()
    if date_filter:
        query["transactionDate"] = date_filter
    if search:
        pattern = re.compile(re.escape(search), re.IGNORECASE)
        query["$or"] = [
            {"description": pattern},
            {"category": pattern},
            {"contact_name": pattern},
        ]
    documents = database.transactions.find(query).sort(
        [("transactionDate", DESCENDING), ("_id", DESCENDING)]
    ).skip(offset).limit(limit)
    return [public_document(document) for document in documents]


def _transaction_document(data: TransactionInput, user: dict, database, *, action: str) -> dict:
    values = data.model_dump()
    values.pop("business_id", None)
    values.pop("amount", None)
    values.pop("amount_paise", None)
    values["amountPaise"] = data.amount_paise or int(data.amount * 100)
    values["transactionDate"] = data.transaction_date.isoformat()
    values["paymentMethod"] = data.payment_method
    values.pop("transaction_date", None)
    values.pop("payment_method", None)
    business_id = _business_id(user)
    return {
        "_id": ObjectId(),
        "business_id": business_id,
        "businessId": _business_key(database, user),
        **to_mongo(values),
        "createdAt": utc_now(),
        "updatedAt": utc_now(),
        "history": [{
            "action": action,
            "user_id": user["_id"],
            "at": utc_now(),
            "snapshot": to_mongo(values),
        }],
    }


@transactions_router.post("", response_model=TransactionOut, status_code=status.HTTP_201_CREATED)
def create_transaction(
    data: TransactionInput,
    background_tasks: BackgroundTasks,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
    database=Depends(get_db),
    user: dict = Depends(get_current_user),
):
    if data.business_id is not None and data.business_id != _business_key(database, user):
        raise HTTPException(status_code=403, detail="You are not authorized to access this business")
    if idempotency_key is not None:
        idempotency_key = idempotency_key.strip()
        if not idempotency_key:
            raise HTTPException(status_code=422, detail="Idempotency-Key must not be empty")
        existing = database.transactions.find_one({
            "businessId": _business_key(database, user),
            "idempotencyKey": idempotency_key,
        })
        if existing is not None:
            candidate = _transaction_document(data, user, database, action="transaction.created")
            if any(
                existing.get(field) != candidate.get(field)
                for field in _IDEMPOTENT_TRANSACTION_FIELDS
            ):
                raise HTTPException(status_code=409, detail="Idempotency-Key was already used for another transaction")
            response.status_code = status.HTTP_200_OK
            return public_document(existing)
    transaction = _transaction_document(data, user, database, action="transaction.created")
    if idempotency_key is not None:
        transaction["idempotencyKey"] = idempotency_key
    try:
        with maybe_transaction(database) as session:
            kwargs = session_kwargs(session)
            database.transactions.insert_one(transaction, **kwargs)
            _audit(
                database, user, "transaction.created", "transaction", transaction["_id"],
                session=session, snapshot=transaction["history"][0]["snapshot"],
            )
    except DuplicateKeyError:
        if idempotency_key is None:
            raise
        existing = database.transactions.find_one({
            "businessId": _business_key(database, user),
            "idempotencyKey": idempotency_key,
        })
        if existing is None:
            raise
        if any(
            existing.get(field) != transaction.get(field)
            for field in _IDEMPOTENT_TRANSACTION_FIELDS
        ):
            raise HTTPException(
                status_code=409,
                detail="Idempotency-Key was already used for another transaction",
            )
        response.status_code = status.HTTP_200_OK
        return public_document(existing)
    background_tasks.add_task(process_transaction_created, str(transaction["_id"]), str(_business_id(user)))
    return public_document(transaction)


@transactions_router.put("/{transaction_id}", response_model=TransactionOut)
def update_transaction(
    transaction_id: str,
    data: TransactionInput,
    background_tasks: BackgroundTasks,
    database=Depends(get_db),
    user: dict = Depends(get_current_user),
):
    selected_id = parse_id(transaction_id)
    if selected_id is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    current = database.transactions.find_one({
        "_id": selected_id,
        "business_id": _business_id(user),
    })
    if current is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    if data.business_id is not None and data.business_id != _business_key(database, user):
        raise HTTPException(status_code=403, detail="You are not authorized to access this business")
    values = data.model_dump()
    values.pop("business_id", None)
    values.pop("amount", None)
    values.pop("amount_paise", None)
    values["amountPaise"] = data.amount_paise or int(data.amount * 100)
    values["transactionDate"] = data.transaction_date.isoformat()
    values["paymentMethod"] = data.payment_method
    values.pop("transaction_date", None)
    values.pop("payment_method", None)
    updated = database.transactions.find_one_and_update(
        {"_id": selected_id, "business_id": _business_id(user)},
        {
            "$set": {**to_mongo(values), "updatedAt": utc_now()},
            "$push": {
                "history": {
                    "action": "transaction.updated",
                    "user_id": user["_id"],
                    "at": utc_now(),
                    "before": {
                        "type": current.get("type"),
                        "amountPaise": current.get("amountPaise"),
                        "category": current.get("category"),
                        "description": current.get("description"),
                        "paymentMethod": current.get("paymentMethod"),
                        "transactionDate": current.get("transactionDate"),
                    },
                    "snapshot": to_mongo(values),
                }
            },
        },
        return_document=ReturnDocument.AFTER,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    _audit(database, user, "transaction.updated", "transaction", selected_id, before=current, after=values)
    background_tasks.add_task(process_transaction_updated, str(selected_id), str(_business_id(user)))
    return public_document(updated)


@transactions_router.delete("/{transaction_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_transaction(
    transaction_id: str,
    database=Depends(get_db),
    user: dict = Depends(get_current_user),
):
    selected_id = parse_id(transaction_id)
    if selected_id is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    transaction = database.transactions.find_one_and_delete({
        "_id": selected_id,
        "business_id": _business_id(user),
    })
    if transaction is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    _audit(database, user, "transaction.deleted", "transaction", selected_id, snapshot=transaction)


@dashboard_router.get("/summary")
def dashboard_summary(
    start: date | None = None,
    end: date | None = None,
    database=Depends(get_db),
    user: dict = Depends(get_current_user),
):
    start = start or date.today().replace(day=1)
    end = end or date.today()
    if start > end:
        raise HTTPException(status_code=422, detail="Start date must be on or before end date")
    business_id = _business_id(user)
    business = database.businesses.find_one({"_id": business_id})
    query = {"business_id": business_id}
    all_rows = list(database.transactions.find(query))
    rows = [row for row in all_rows if start.isoformat() <= transaction_date(row) <= end.isoformat()]
    summary = build_summary(rows, all_rows, business["currency"], start, end)
    summary["workflow_status"] = {
        "enabled": get_settings().sns_enabled,
        "configured_workflows": sum(bool(url) for url in get_settings().workflow_urls().values()),
    }
    return summary


def _create_contact(data, collection, database, user, entity_type: str):
    contact = {
        "_id": ObjectId(),
        "business_id": _business_id(user),
        "businessId": _business_key(database, user),
        **data.model_dump(),
        "created_at": utc_now(),
    }
    collection.insert_one(contact)
    _audit(database, user, f"{entity_type}.created", entity_type, contact["_id"], snapshot=contact)
    return public_document(contact)


@customers_router.get("", response_model=list[CustomerOut])
def list_customers(database=Depends(get_db), user: dict = Depends(get_current_user)):
    return [public_document(item) for item in database.customers.find(
        {"business_id": _business_id(user)}
    ).sort("name", 1)]


@customers_router.post("", response_model=CustomerOut, status_code=201)
def create_customer(data: CustomerInput, database=Depends(get_db), user: dict = Depends(get_current_user)):
    return _create_contact(data, database.customers, database, user, "customer")


@suppliers_router.get("", response_model=list[SupplierOut])
def list_suppliers(database=Depends(get_db), user: dict = Depends(get_current_user)):
    return [public_document(item) for item in database.suppliers.find(
        {"business_id": _business_id(user)}
    ).sort("name", 1)]


@suppliers_router.post("", response_model=SupplierOut, status_code=201)
def create_supplier(data: SupplierInput, database=Depends(get_db), user: dict = Depends(get_current_user)):
    return _create_contact(data, database.suppliers, database, user, "supplier")


@invoices_router.get("", response_model=list[InvoiceOut])
def list_invoices(database=Depends(get_db), user: dict = Depends(get_current_user)):
    return [public_document(item) for item in database.invoices.find(
        {"business_id": _business_id(user)}
    ).sort([("due_date", 1), ("_id", 1)])]


@invoices_router.post("", response_model=InvoiceOut, status_code=status.HTTP_201_CREATED)
def create_invoice(data: InvoiceInput, database=Depends(get_db), user: dict = Depends(get_current_user)):
    customer_id = parse_id(data.customer_id)
    if customer_id is None or database.customers.find_one({
        "_id": customer_id,
        "business_id": _business_id(user),
    }) is None:
        raise HTTPException(status_code=404, detail="Customer not found")
    invoice = {
        "_id": ObjectId(),
        "business_id": _business_id(user),
        "businessId": _business_key(database, user),
        "customer_id": customer_id,
        "amount_due": to_mongo(data.amount_due),
        "due_date": data.due_date.isoformat(),
        "created_at": utc_now(),
    }
    database.invoices.insert_one(invoice)
    _audit(database, user, "invoice.created", "invoice", invoice["_id"], snapshot=invoice)
    return public_document(invoice)


@integrations_router.get("/health")
def integration_health(user: dict = Depends(get_current_user)):
    return {"status": "ready", "business_id": str(_business_id(user)), "automation": "external"}


@integrations_router.post("/events", response_model=EventOut, status_code=201)
def create_external_event(data: EventInput, database=Depends(get_db), user: dict = Depends(get_current_user)):
    return public_document(create_legacy_event(database, _business_id(user), data.event_type, data.payload))


@integrations_router.get("/events", response_model=list[EventOut])
def list_events(
    database=Depends(get_db),
    user: dict = Depends(get_current_user),
    limit: int = Query(50, ge=1, le=200),
):
    events = database.integration_events.find({"business_id": _business_id(user)}).sort(
        "created_at", DESCENDING
    ).limit(limit)
    return [public_document(event) for event in events]


@integrations_router.get("/events/{event_id}", response_model=EventOut)
def get_event(event_id: str, database=Depends(get_db), user: dict = Depends(get_current_user)):
    selected_id = parse_id(event_id)
    event = database.integration_events.find_one({
        "_id": selected_id,
        "business_id": _business_id(user),
    }) if selected_id else None
    if event is None:
        raise HTTPException(status_code=404, detail="Event not found")
    return public_document(event)


@integrations_router.post("/webhooks/test", response_model=EventOut, status_code=201)
def test_webhook(data: EventInput, database=Depends(get_db), user: dict = Depends(get_current_user)):
    return create_external_event(data, database, user)


@insights_router.get("")
def get_insights_status(
    database=Depends(get_db),
    user: dict = Depends(get_current_user),
):
    summary = dashboard_summary(None, None, database, user)
    return {
        "configured": True,
        "provider": "rule-based",
        "insights": summary["insights"],
        "message": "Financial insights are derived from this business's recorded transactions.",
    }


@integrations_router.get(
    "/sns/workflows",
    response_model=list[SNSWorkflowStatus],
    dependencies=[Depends(get_current_user)],
)
def sns_workflows():
    settings = get_settings()
    event_names = {name: event_type for name, event_type in WORKFLOW_EVENT_TYPES.items()}
    return [
        SNSWorkflowStatus(
            name=name,
            event_type=event_names[name],
            configured=bool(url),
            enabled=settings.sns_enabled,
        )
        for name, url in settings.workflow_urls().items()
    ]


@integrations_router.get(
    "/sns/status",
    response_model=SNSStatus,
    dependencies=[Depends(get_current_user)],
)
def sns_status():
    settings = get_settings()
    configured_count = sum(bool(url) for url in settings.workflow_urls().values())
    status_value = "disabled" if not settings.sns_enabled else "configuration_only"
    return SNSStatus(
        status=status_value,
        enabled=settings.sns_enabled,
        configured_workflows=configured_count,
        total_workflows=len(WORKFLOW_EVENT_TYPES),
        health_check="configuration_only",
        message="No SNS health-check URL is configured; this reports configuration only.",
    )


@integrations_router.get("/sns/events", response_model=PaginatedEvents)
def sns_events(
    database=Depends(get_db),
    user: dict = Depends(get_current_user),
    workflow: str | None = None,
    event_status: str | None = Query(default=None, alias="status", pattern="^(pending|triggered|completed|failed)$"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    query: dict = {"business_id": _business_id(user)}
    if workflow:
        query["workflow_name"] = workflow
    if event_status:
        query["status"] = event_status
    events = database.integration_events.find(query).sort("created_at", DESCENDING).skip(offset).limit(limit)
    return PaginatedEvents(
        items=[event_record(event) for event in events],
        total=database.integration_events.count_documents(query),
        limit=limit,
        offset=offset,
    )


@integrations_router.get("/sns/activity", response_model=list[IntegrationEventRecord])
def sns_activity(
    database=Depends(get_db),
    user: dict = Depends(get_current_user),
    limit: int = Query(10, ge=1, le=100),
):
    events = database.integration_events.find({"business_id": _business_id(user)}).sort(
        "created_at", DESCENDING
    ).limit(limit)
    return [event_record(event) for event in events]


@integrations_router.post("/sns/events/{event_id}/retry", response_model=IntegrationEventRecord)
def retry_sns_event(
    event_id: str,
    background_tasks: BackgroundTasks,
    database=Depends(get_db),
    user: dict = Depends(get_current_user),
):
    selected_id = parse_id(event_id)
    event = database.integration_events.find_one({
        "_id": selected_id,
        "business_id": _business_id(user),
    }) if selected_id else None
    if event is None:
        raise HTTPException(status_code=404, detail="Integration event not found")
    if event["status"] != "failed" or event["workflow_name"] not in WORKFLOW_EVENT_TYPES:
        raise HTTPException(status_code=409, detail="Only failed SNS workflow events can be retried")
    retried_event = mark_event_pending_for_retry(database, selected_id, _business_id(user))
    if retried_event is None:
        raise HTTPException(status_code=409, detail="Event is no longer available for retry")
    background_tasks.add_task(process_event, str(selected_id))
    return event_record(retried_event)


@integrations_router.post("/sns/invoices/{invoice_id}/remind", response_model=IntegrationEventRecord)
def remind_invoice(
    invoice_id: str,
    background_tasks: BackgroundTasks,
    database=Depends(get_db),
    user: dict = Depends(get_current_user),
):
    selected_id = parse_id(invoice_id)
    invoice = database.invoices.find_one({
        "_id": selected_id,
        "business_id": _business_id(user),
    }) if selected_id else None
    if invoice is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    event, created = enqueue_invoice_reminder(database, selected_id)
    if event is None:
        raise HTTPException(status_code=409, detail="Invoice is not overdue or has no amount due")
    if created:
        background_tasks.add_task(process_event, str(event["_id"]))
    return event_record(event)


@integrations_router.post("/sns/payment-reminders/check")
def check_overdue_invoices(
    background_tasks: BackgroundTasks,
    check_date: date | None = None,
    database=Depends(get_db),
    user: dict = Depends(get_current_user),
):
    selected_date = check_date or date.today()
    overdue = [
        invoice for invoice in database.invoices.find({
        "business_id": _business_id(user),
        "due_date": {"$lt": selected_date.isoformat()},
        })
        if as_decimal(invoice["amount_due"]) > Decimal("0")
    ]
    overdue_ids = [invoice["_id"] for invoice in overdue]
    created_count = 0
    for invoice_id in overdue_ids:
        event, created = enqueue_invoice_reminder(database, invoice_id, today=selected_date)
        if event is not None and created:
            created_count += 1
            background_tasks.add_task(process_event, str(event["_id"]))
    return {"checked": len(overdue_ids), "queued": created_count, "check_date": selected_date}


@integrations_router.post("/sns/daily-summary", response_model=IntegrationEventRecord)
def trigger_daily_summary(
    background_tasks: BackgroundTasks,
    summary_date: date | None = None,
    database=Depends(get_db),
    user: dict = Depends(get_current_user),
):
    event, created = enqueue_daily_summary(database, _business_id(user), summary_date or date.today())
    if event is None:
        raise HTTPException(status_code=404, detail="Business not found")
    if created:
        background_tasks.add_task(process_event, str(event["_id"]))
    return event_record(event)


@integrations_router.post("/sns/weekly-summary", response_model=IntegrationEventRecord)
def trigger_weekly_summary(
    background_tasks: BackgroundTasks,
    week_end: date | None = None,
    database=Depends(get_db),
    user: dict = Depends(get_current_user),
):
    event, created = enqueue_weekly_summary(database, _business_id(user), week_end or date.today())
    if event is None:
        raise HTTPException(status_code=404, detail="Business not found")
    if created:
        background_tasks.add_task(process_event, str(event["_id"]))
    return event_record(event)


@integrations_router.post("/sns/monthly-report", response_model=IntegrationEventRecord)
def trigger_monthly_report(
    background_tasks: BackgroundTasks,
    year: int | None = Query(default=None, ge=2000, le=9999),
    month: int | None = Query(default=None, ge=1, le=12),
    database=Depends(get_db),
    user: dict = Depends(get_current_user),
):
    today = date.today()
    event, created = enqueue_monthly_report(database, _business_id(user), year or today.year, month or today.month)
    if event is None:
        raise HTTPException(status_code=404, detail="Business not found")
    if created:
        background_tasks.add_task(process_event, str(event["_id"]))
    return event_record(event)
