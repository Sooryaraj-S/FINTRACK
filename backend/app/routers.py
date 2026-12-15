from datetime import date
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .database import get_db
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
    event_record,
    mark_event_pending_for_retry,
    process_event,
    process_transaction_created,
)
from .models import (AuditLog, Business, Customer, ExpenseCategory, IncomeCategory, IntegrationEvent,
                     Invoice, Supplier, Transaction, User)
from .schemas import (CustomerInput, CustomerOut, EventInput, EventOut, InvoiceInput, InvoiceOut,
                      LoginInput, RegisterInput, SupplierInput, SupplierOut, TokenOut,
                      TransactionInput, TransactionOut)
from .security import create_access_token, get_current_user, hash_password, verify_password
from .services.financials import build_summary
from .services.insights import insight_status

auth_router = APIRouter(prefix="/api/v1/auth", tags=["authentication"])
transactions_router = APIRouter(prefix="/api/v1/transactions", tags=["transactions"])
dashboard_router = APIRouter(prefix="/api/v1/dashboard", tags=["dashboard"])
customers_router = APIRouter(prefix="/api/v1/customers", tags=["customers"])
suppliers_router = APIRouter(prefix="/api/v1/suppliers", tags=["suppliers"])
integrations_router = APIRouter(prefix="/api/v1/integrations", tags=["integrations"])
insights_router = APIRouter(prefix="/api/v1/insights", tags=["insights"])
invoices_router = APIRouter(prefix="/api/v1/invoices", tags=["invoices"])


def record_audit(database: Session, user: User, action: str, entity_id: int) -> None:
    database.add(AuditLog(business_id=user.business_id, user_id=user.id, action=action,
                          entity_type="transaction", entity_id=entity_id))


@auth_router.post("/register", response_model=TokenOut, status_code=status.HTTP_201_CREATED)
def register(data: RegisterInput, database: Session = Depends(get_db)):
    if database.scalar(select(User).where(User.email == data.email)):
        raise HTTPException(status_code=409, detail="An account with this email already exists")
    business = Business(name=data.business_name, owner_name=data.owner_name, category=data.category,
                        currency=data.currency.upper())
    database.add(business)
    database.flush()
    user = User(business_id=business.id, email=data.email, password_hash=hash_password(data.password))
    database.add(user)
    database.add_all([ExpenseCategory(business_id=business.id, name=name) for name in
                      ("Rent", "Electricity", "Salaries", "Transportation", "Inventory", "Maintenance", "Marketing", "Other")])
    database.add_all([IncomeCategory(business_id=business.id, name=name) for name in
                      ("Sales", "Services", "Other")])
    database.commit()
    database.refresh(user)
    return TokenOut(access_token=create_access_token(user.id), user=user)


@auth_router.post("/login", response_model=TokenOut)
def login(data: LoginInput, database: Session = Depends(get_db)):
    user = database.scalar(select(User).where(User.email == data.email))
    if user is None or not verify_password(data.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Email or password is incorrect")
    return TokenOut(access_token=create_access_token(user.id), user=user)


@auth_router.get("/me")
def me(user: User = Depends(get_current_user)):
    return {"id": user.id, "email": user.email, "business": {"id": user.business.id,
            "name": user.business.name, "owner_name": user.business.owner_name,
            "category": user.business.category, "currency": user.business.currency}}


@transactions_router.get("", response_model=list[TransactionOut])
def list_transactions(database: Session = Depends(get_db), user: User = Depends(get_current_user),
                      search: str = "", type: str | None = None, limit: int = Query(50, ge=1, le=200),
                      offset: int = Query(0, ge=0)):
    query = select(Transaction).where(Transaction.business_id == user.business_id)
    if type:
        query = query.where(Transaction.type == type)
    if search:
        query = query.where(Transaction.description.ilike(f"%{search}%") | Transaction.category.ilike(f"%{search}%")
                            | Transaction.contact_name.ilike(f"%{search}%"))
    return list(database.scalars(query.order_by(Transaction.transaction_date.desc(), Transaction.id.desc())
                                 .limit(limit).offset(offset)))


@transactions_router.post("", response_model=TransactionOut, status_code=status.HTTP_201_CREATED)
def create_transaction(data: TransactionInput, background_tasks: BackgroundTasks,
                       database: Session = Depends(get_db), user: User = Depends(get_current_user)):
    transaction = Transaction(business_id=user.business_id, **data.model_dump())
    database.add(transaction)
    database.flush()
    record_audit(database, user, "transaction.created", transaction.id)
    database.commit()
    database.refresh(transaction)
    background_tasks.add_task(process_transaction_created, transaction.id, user.business_id)
    return transaction


@transactions_router.put("/{transaction_id}", response_model=TransactionOut)
def update_transaction(transaction_id: int, data: TransactionInput, database: Session = Depends(get_db),
                       user: User = Depends(get_current_user)):
    transaction = database.scalar(select(Transaction).where(Transaction.id == transaction_id,
                                                             Transaction.business_id == user.business_id))
    if transaction is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    for key, value in data.model_dump().items():
        setattr(transaction, key, value)
    record_audit(database, user, "transaction.updated", transaction.id)
    database.commit()
    database.refresh(transaction)
    return transaction


@transactions_router.delete("/{transaction_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_transaction(transaction_id: int, database: Session = Depends(get_db), user: User = Depends(get_current_user)):
    transaction = database.scalar(select(Transaction).where(Transaction.id == transaction_id,
                                                             Transaction.business_id == user.business_id))
    if transaction is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    record_audit(database, user, "transaction.deleted", transaction.id)
    database.delete(transaction)
    database.commit()


@dashboard_router.get("/summary")
def dashboard_summary(start: date | None = None, end: date | None = None,
                      database: Session = Depends(get_db), user: User = Depends(get_current_user)):
    start = start or date.today().replace(day=1)
    end = end or date.today()
    if start > end:
        raise HTTPException(status_code=422, detail="Start date must be on or before end date")
    rows = list(database.scalars(select(Transaction).where(Transaction.business_id == user.business_id,
                    Transaction.transaction_date >= start, Transaction.transaction_date <= end)))
    all_rows = list(database.scalars(select(Transaction).where(Transaction.business_id == user.business_id)))
    return build_summary(rows, all_rows, user.business.currency, start, end)


@customers_router.get("", response_model=list[CustomerOut])
def list_customers(database: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return list(database.scalars(select(Customer).where(Customer.business_id == user.business_id).order_by(Customer.name)))


@customers_router.post("", response_model=CustomerOut, status_code=201)
def create_customer(data: CustomerInput, database: Session = Depends(get_db), user: User = Depends(get_current_user)):
    customer = Customer(business_id=user.business_id, **data.model_dump())
    database.add(customer)
    database.commit()
    database.refresh(customer)
    return customer


@suppliers_router.get("", response_model=list[SupplierOut])
def list_suppliers(database: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return list(database.scalars(select(Supplier).where(Supplier.business_id == user.business_id).order_by(Supplier.name)))


@suppliers_router.post("", response_model=SupplierOut, status_code=201)
def create_supplier(data: SupplierInput, database: Session = Depends(get_db), user: User = Depends(get_current_user)):
    supplier = Supplier(business_id=user.business_id, **data.model_dump())
    database.add(supplier)
    database.commit()
    database.refresh(supplier)
    return supplier


@invoices_router.get("", response_model=list[InvoiceOut])
def list_invoices(database: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return list(database.scalars(
        select(Invoice).where(Invoice.business_id == user.business_id).order_by(Invoice.due_date, Invoice.id)
    ))


@invoices_router.post("", response_model=InvoiceOut, status_code=status.HTTP_201_CREATED)
def create_invoice(data: InvoiceInput, database: Session = Depends(get_db), user: User = Depends(get_current_user)):
    customer = database.scalar(select(Customer).where(
        Customer.id == data.customer_id,
        Customer.business_id == user.business_id,
    ))
    if customer is None:
        raise HTTPException(status_code=404, detail="Customer not found")
    invoice = Invoice(business_id=user.business_id, **data.model_dump())
    database.add(invoice)
    database.commit()
    database.refresh(invoice)
    return invoice


@integrations_router.get("/health")
def integration_health(user: User = Depends(get_current_user)):
    return {"status": "ready", "business_id": user.business_id, "automation": "external"}


@integrations_router.post("/events", response_model=EventOut, status_code=201)
def create_external_event(data: EventInput, database: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return create_legacy_event(database, user.business_id, data.event_type, data.payload)


@integrations_router.get("/events", response_model=list[EventOut])
def list_events(database: Session = Depends(get_db), user: User = Depends(get_current_user), limit: int = Query(50, ge=1, le=200)):
    return list(database.scalars(select(IntegrationEvent).where(IntegrationEvent.business_id == user.business_id)
                                 .order_by(IntegrationEvent.created_at.desc()).limit(limit)))


@integrations_router.get("/events/{event_id}", response_model=EventOut)
def get_event(event_id: UUID, database: Session = Depends(get_db), user: User = Depends(get_current_user)):
    event = database.scalar(select(IntegrationEvent).where(IntegrationEvent.id == event_id,
                                                           IntegrationEvent.business_id == user.business_id))
    if event is None:
        raise HTTPException(status_code=404, detail="Event not found")
    return event


@integrations_router.post("/webhooks/test", response_model=EventOut, status_code=201)
def test_webhook(data: EventInput, database: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return create_external_event(data, database, user)


@insights_router.get("")
def get_insights_status(user: User = Depends(get_current_user)):
    return {"business_id": user.business_id, **insight_status()}


@integrations_router.get(
    "/sns/workflows",
    response_model=list[SNSWorkflowStatus],
    dependencies=[Depends(get_current_user)],
)
def sns_workflows():
    settings = get_settings()
    event_names = {
        "transaction": "transaction.created",
        "payment_reminder": "payment.overdue",
        "daily_summary": "summary.daily",
        "monthly_report": "report.monthly",
        "expense_alert": "expense.anomaly",
    }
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
    database: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    workflow: str | None = None,
    event_status: str | None = Query(
        default=None, alias="status", pattern="^(pending|triggered|completed|failed)$"
    ),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    query = select(IntegrationEvent).where(IntegrationEvent.business_id == user.business_id)
    count_query = select(func.count(IntegrationEvent.id)).where(IntegrationEvent.business_id == user.business_id)
    if workflow:
        query = query.where(IntegrationEvent.workflow_name == workflow)
        count_query = count_query.where(IntegrationEvent.workflow_name == workflow)
    if event_status:
        query = query.where(IntegrationEvent.status == event_status)
        count_query = count_query.where(IntegrationEvent.status == event_status)
    items = list(database.scalars(
        query.order_by(IntegrationEvent.created_at.desc()).limit(limit).offset(offset)
    ))
    return PaginatedEvents(
        items=[event_record(event) for event in items],
        total=database.scalar(count_query) or 0,
        limit=limit,
        offset=offset,
    )


@integrations_router.get("/sns/activity", response_model=list[IntegrationEventRecord])
def sns_activity(
    database: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    limit: int = Query(10, ge=1, le=100),
):
    events = database.scalars(
        select(IntegrationEvent).where(IntegrationEvent.business_id == user.business_id)
        .order_by(IntegrationEvent.created_at.desc()).limit(limit)
    )
    return [event_record(event) for event in events]


@integrations_router.post("/sns/events/{event_id}/retry", response_model=IntegrationEventRecord)
def retry_sns_event(
    event_id: UUID,
    background_tasks: BackgroundTasks,
    database: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    event = database.scalar(select(IntegrationEvent).where(
        IntegrationEvent.id == event_id,
        IntegrationEvent.business_id == user.business_id,
    ))
    if event is None:
        raise HTTPException(status_code=404, detail="Integration event not found")
    if event.status != "failed" or event.workflow_name not in WORKFLOW_EVENT_TYPES:
        raise HTTPException(status_code=409, detail="Only failed SNS workflow events can be retried")
    retried_event = mark_event_pending_for_retry(database, event_id, user.business_id)
    if retried_event is None or retried_event.status != "pending":
        raise HTTPException(status_code=409, detail="Event is no longer available for retry")
    background_tasks.add_task(process_event, event_id)
    return event_record(retried_event)


@integrations_router.post("/sns/invoices/{invoice_id}/remind", response_model=IntegrationEventRecord)
def remind_invoice(
    invoice_id: int,
    background_tasks: BackgroundTasks,
    database: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    invoice = database.scalar(select(Invoice).where(
        Invoice.id == invoice_id,
        Invoice.business_id == user.business_id,
    ))
    if invoice is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    event, created = enqueue_invoice_reminder(database, invoice_id)
    if event is None:
        raise HTTPException(status_code=409, detail="Invoice is not overdue or has no amount due")
    if created:
        background_tasks.add_task(process_event, event.id)
    return event_record(event)


@integrations_router.post("/sns/payment-reminders/check")
def check_overdue_invoices(
    background_tasks: BackgroundTasks,
    check_date: date | None = None,
    database: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    selected_date = check_date or date.today()
    overdue_ids = list(database.scalars(select(Invoice.id).where(
        Invoice.business_id == user.business_id,
        Invoice.due_date < selected_date,
        Invoice.amount_due > 0,
    )))
    created_count = 0
    for invoice_id in overdue_ids:
        event, created = enqueue_invoice_reminder(database, invoice_id, today=selected_date)
        if event is not None and created:
            created_count += 1
            background_tasks.add_task(process_event, event.id)
    return {"checked": len(overdue_ids), "queued": created_count, "check_date": selected_date}


@integrations_router.post("/sns/daily-summary", response_model=IntegrationEventRecord)
def trigger_daily_summary(
    background_tasks: BackgroundTasks,
    summary_date: date | None = None,
    database: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    event, created = enqueue_daily_summary(database, user.business_id, summary_date or date.today())
    if event is None:
        raise HTTPException(status_code=404, detail="Business not found")
    if created:
        background_tasks.add_task(process_event, event.id)
    return event_record(event)


@integrations_router.post("/sns/monthly-report", response_model=IntegrationEventRecord)
def trigger_monthly_report(
    background_tasks: BackgroundTasks,
    year: int | None = Query(default=None, ge=2000, le=9999),
    month: int | None = Query(default=None, ge=1, le=12),
    database: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    today = date.today()
    event, created = enqueue_monthly_report(database, user.business_id, year or today.year, month or today.month)
    if event is None:
        raise HTTPException(status_code=404, detail="Business not found")
    if created:
        background_tasks.add_task(process_event, event.id)
    return event_record(event)
