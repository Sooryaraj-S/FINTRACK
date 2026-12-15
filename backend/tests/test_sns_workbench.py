import asyncio
from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID

import httpx
from sqlalchemy import func, select

from app.database import SessionLocal
from app.integrations.sns_workbench.client import SNSClient
from app.integrations.sns_workbench.config import SNSSettings
from app.integrations.sns_workbench.schemas import SNSAPIResult
from app.integrations.sns_workbench.service import create_or_get_event, process_transaction_created
from app.integrations.sns_workbench.triggers import expense_anomaly_payload
from app.models import Business, Customer, IntegrationEvent, Invoice, Transaction, User
from conftest import auth, register


def transaction(kind: str, amount: float, day: str = "2026-12-10"):
    return {
        "type": kind,
        "amount": amount,
        "category": "Inventory",
        "description": "SNS integration test",
        "transaction_date": day,
        "payment_method": "Cash",
        "is_credit": False,
    }


def test_transaction_trigger_payload_comes_from_committed_database(client):
    token = register(client, "sns-payload@example.test")
    response = client.post(
        "/api/v1/transactions",
        headers=auth(token),
        json=transaction("expense", 42.75),
    )
    assert response.status_code == 201
    transaction_id = response.json()["id"]
    with SessionLocal() as database:
        event = database.scalar(select(IntegrationEvent).where(
            IntegrationEvent.idempotency_key == f"transaction.created:{transaction_id}"
        ))
        row = database.get(Transaction, transaction_id)
        assert event is not None
        assert row is not None
        assert event.payload == {
            "event_type": "transaction.created",
            "business_id": row.business_id,
            "transaction_id": row.id,
            "transaction_type": "expense",
            "amount": "42.75",
            "category": row.category,
            "transaction_date": "2026-12-10",
            "currency": "USD",
        }


def test_duplicate_idempotency_key_returns_existing_event_without_second_row(client):
    token = register(client, "sns-idempotent@example.test")
    response = client.post("/api/v1/transactions", headers=auth(token), json=transaction("income", 20))
    transaction_id = response.json()["id"]
    with SessionLocal() as database:
        user = database.scalar(select(User).where(User.email == "sns-idempotent@example.test"))
        assert user is not None
        before = database.scalar(select(func.count(IntegrationEvent.id)))
        existing, created = create_or_get_event(
            database,
            business_id=user.business_id,
            workflow_name="transaction",
            event_type="transaction.created",
            payload={"amount": "999999"},
            idempotency_key=f"transaction.created:{transaction_id}",
        )
        after = database.scalar(select(func.count(IntegrationEvent.id)))
        assert created is False
        assert existing.payload["amount"] == "20.00"
        assert after == before


def test_duplicate_transaction_trigger_makes_only_one_sns_call(client, monkeypatch):
    register(client, "sns-call-once@example.test")
    with SessionLocal() as database:
        user = database.scalar(select(User).where(User.email == "sns-call-once@example.test"))
        assert user is not None
        row = Transaction(
            business_id=user.business_id,
            type="income",
            amount=Decimal("20.00"),
            category="Sales",
            transaction_date=date(2026, 12, 10),
        )
        database.add(row)
        database.commit()
        transaction_id = row.id
        business_id = user.business_id

    monkeypatch.setenv("SNS_ENABLED", "true")
    monkeypatch.setenv("SNS_WF_TRANSACTION_URL", "https://sns.example.test/transactions")
    calls = []

    async def fake_post(self, **kwargs):
        assert self.settings.sns_enabled
        calls.append(kwargs)
        return SNSAPIResult(success=True, status_code=202, attempt_count=1)

    monkeypatch.setattr(SNSClient, "post", fake_post)
    asyncio.run(process_transaction_created(transaction_id, business_id))
    asyncio.run(process_transaction_created(transaction_id, business_id))
    assert len(calls) == 1


def test_failed_event_retry_reuses_same_event_row(client, monkeypatch):
    token = register(client, "sns-retry@example.test")
    created = client.post(
        "/api/v1/transactions",
        headers=auth(token),
        json=transaction("income", 55),
    )
    transaction_id = created.json()["id"]
    with SessionLocal() as database:
        event = database.scalar(select(IntegrationEvent).where(
            IntegrationEvent.idempotency_key == f"transaction.created:{transaction_id}"
        ))
        assert event is not None and event.status == "failed"
        event_id = str(event.id)
        idempotency_key = event.idempotency_key

    monkeypatch.setenv("SNS_ENABLED", "true")
    monkeypatch.setenv("SNS_WF_TRANSACTION_URL", "https://sns.example.test/transactions")
    calls = []

    async def fake_post(self, **kwargs):
        assert self.settings.sns_enabled
        calls.append(kwargs)
        return SNSAPIResult(success=True, status_code=202, attempt_count=1)

    monkeypatch.setattr(SNSClient, "post", fake_post)
    retried = client.post(
        f"/api/v1/integrations/sns/events/{event_id}/retry",
        headers=auth(token),
    )
    assert retried.status_code == 200
    with SessionLocal() as database:
        event = database.get(IntegrationEvent, UUID(event_id))
        assert event is not None
        assert event.status == "triggered"
        assert event.attempt_count == 1
        assert event.idempotency_key == idempotency_key
    assert len(calls) == 1


def test_client_retries_server_errors_but_not_client_errors():
    event_id = UUID("a923ccdf-c5d0-451f-a933-a52d20d49d51")
    server_calls = []

    def server_error_then_success(request):
        server_calls.append(request)
        return httpx.Response(503 if len(server_calls) == 1 else 202, json={"ref": {"id": "run-1"}})

    server_settings = SNSSettings(
        sns_enabled=True,
        sns_max_retries=2,
        sns_response_root_field="ref",
        sns_response_execution_reference_field="id",
    )
    server_client = SNSClient(server_settings, httpx.MockTransport(server_error_then_success))
    server_result = asyncio.run(server_client.post(
        event_id=event_id,
        workflow_name="transaction",
        url="https://sns.example.test/hook",
        payload={"event_type": "transaction.created"},
    ))
    assert server_result.success
    assert server_result.execution_reference == "run-1"
    assert server_result.attempt_count == 2
    assert len(server_calls) == 2

    client_calls = []

    def client_error(request):
        client_calls.append(request)
        return httpx.Response(422, json={"message": "invalid payload"})

    client = SNSClient(server_settings, httpx.MockTransport(client_error))
    result = asyncio.run(client.post(
        event_id=event_id,
        workflow_name="transaction",
        url="https://sns.example.test/hook",
        payload={"event_type": "transaction.created"},
    ))
    assert not result.success
    assert result.status_code == 422
    assert result.attempt_count == 1
    assert len(client_calls) == 1


def test_client_timeout_is_returned_as_failure_without_leaking_transport_details():
    calls = []

    def timeout(request):
        calls.append(request)
        raise httpx.ReadTimeout("private connection detail")

    settings = SNSSettings(sns_max_retries=0)
    client = SNSClient(settings, httpx.MockTransport(timeout))
    result = asyncio.run(client.post(
        event_id=UUID("a923ccdf-c5d0-451f-a933-a52d20d49d51"),
        workflow_name="transaction",
        url="https://sns.example.test/hook",
        payload={},
    ))
    assert not result.success
    assert result.error_message == "SNS request timed out"
    assert result.attempt_count == 1
    assert len(calls) == 1


def test_client_retries_network_timeouts():
    calls = []

    def timeout_then_success(request):
        calls.append(request)
        if len(calls) == 1:
            raise httpx.ReadTimeout("private connection detail")
        return httpx.Response(204)

    settings = SNSSettings(sns_max_retries=1)
    client = SNSClient(settings, httpx.MockTransport(timeout_then_success))
    result = asyncio.run(client.post(
        event_id=UUID("a923ccdf-c5d0-451f-a933-a52d20d49d51"),
        workflow_name="transaction",
        url="https://sns.example.test/hook",
        payload={},
    ))
    assert result.success
    assert result.attempt_count == 2
    assert len(calls) == 2


def test_invalid_workflow_url_is_not_retried():
    settings = SNSSettings(sns_max_retries=2)
    result = asyncio.run(SNSClient(settings).post(
        event_id=UUID("a923ccdf-c5d0-451f-a933-a52d20d49d51"),
        workflow_name="transaction",
        url="not a valid URL",
        payload={},
    ))
    assert not result.success
    assert result.error_message == "SNS workflow URL is invalid"
    assert result.attempt_count == 1


def test_bad_callback_secret_is_rejected(client, monkeypatch):
    monkeypatch.setenv("SNS_CALLBACK_SECRET", "callback-secret-for-test")
    response = client.post(
        "/api/v1/integrations/sns/callback",
        json={"event_id": "a923ccdf-c5d0-451f-a933-a52d20d49d51", "status": "completed"},
        headers={"X-SNS-Callback-Secret": "wrong-secret"},
    )
    assert response.status_code == 401


def test_callback_updates_integration_event_only(client, monkeypatch):
    monkeypatch.setenv("SNS_CALLBACK_SECRET", "callback-secret-for-test")
    token = register(client, "sns-callback@example.test")
    created = client.post(
        "/api/v1/transactions",
        headers=auth(token),
        json=transaction("expense", 31.25),
    )
    assert created.status_code == 201
    transaction_id = created.json()["id"]
    with SessionLocal() as database:
        event = database.scalar(select(IntegrationEvent).where(
            IntegrationEvent.idempotency_key == f"transaction.created:{transaction_id}"
        ))
        assert event is not None
        event_id = str(event.id)
        prior_amount = database.get(Transaction, transaction_id).amount

    callback = client.post(
        "/api/v1/integrations/sns/callback",
        json={
            "event_id": event_id,
            "status": "completed",
            "execution_reference": "verified-run",
            "result_summary": "Workflow completed",
        },
        headers={"X-SNS-Callback-Secret": "callback-secret-for-test"},
    )
    assert callback.status_code == 200
    with SessionLocal() as database:
        event = database.get(IntegrationEvent, UUID(event_id))
        financial_row = database.get(Transaction, transaction_id)
        assert event is not None and event.status == "completed"
        assert event.execution_reference == "verified-run"
        assert financial_row is not None
        assert financial_row.amount == prior_amount == Decimal("31.25")


def test_failed_sns_trigger_does_not_break_committed_transaction(client):
    token = register(client, "sns-failure@example.test")
    response = client.post(
        "/api/v1/transactions",
        headers=auth(token),
        json=transaction("expense", 19),
    )
    assert response.status_code == 201
    with SessionLocal() as database:
        row = database.get(Transaction, response.json()["id"])
        event = database.scalar(select(IntegrationEvent).where(
            IntegrationEvent.idempotency_key == f"transaction.created:{response.json()['id']}"
        ))
        assert row is not None
        assert event is not None and event.status == "failed"
        assert event.error_message == "SNS integration is disabled"


def test_anomaly_rule_matches_category_mean_plus_stddev(client):
    register(client, "sns-anomaly@example.test")
    with SessionLocal() as database:
        user = database.scalar(select(User).where(User.email == "sns-anomaly@example.test"))
        assert user is not None
        business = database.get(Business, user.business_id)
        assert business is not None
        baseline = Transaction(
            business_id=business.id,
            type="expense",
            amount=Decimal("50.00"),
            category="Inventory",
            transaction_date=date(2026, 12, 1),
        )
        unusual = Transaction(
            business_id=business.id,
            type="expense",
            amount=Decimal("75.00"),
            category="Inventory",
            transaction_date=date(2026, 12, 2),
        )
        database.add_all([baseline, unusual])
        database.commit()
        database.refresh(unusual)
        payload = expense_anomaly_payload(
            database,
            unusual.id,
            SNSSettings(sns_expense_threshold_amount=1000, sns_expense_stddev_multiplier=2),
        )
        assert payload is not None
        assert payload.rule_matched == ["category_mean_plus_stddev"]
        assert payload.category_limit == Decimal("50.0")


def test_payment_reminder_payload_uses_business_invoice_records(client):
    token = register(client, "sns-reminder@example.test")
    headers = auth(token)
    customer_response = client.post(
        "/api/v1/customers",
        headers=headers,
        json={"name": "Overdue Customer", "email": "customer@example.test"},
    )
    customer_id = customer_response.json()["id"]
    due_date = date.today() - timedelta(days=3)
    invoice_response = client.post(
        "/api/v1/invoices",
        headers=headers,
        json={
            "customer_id": customer_id,
            "amount_due": 1250,
            "due_date": due_date.isoformat(),
        },
    )
    assert invoice_response.status_code == 201
    invoice_id = invoice_response.json()["id"]

    reminder_response = client.post(
        f"/api/v1/integrations/sns/invoices/{invoice_id}/remind",
        headers=headers,
    )
    assert reminder_response.status_code == 200
    with SessionLocal() as database:
        event = database.scalar(select(IntegrationEvent).where(
            IntegrationEvent.idempotency_key.startswith(f"payment.overdue:{invoice_id}:")
        ))
        invoice = database.get(Invoice, invoice_id)
        customer = database.get(Customer, customer_id)
        assert event is not None and invoice is not None and customer is not None
        assert event.payload == {
            "event_type": "payment.overdue",
            "business_id": invoice.business_id,
            "customer_id": customer.id,
            "invoice_id": invoice.id,
            "amount_due": "1250.00",
            "due_date": due_date.isoformat(),
            "days_overdue": 3,
            "currency": "USD",
        }
