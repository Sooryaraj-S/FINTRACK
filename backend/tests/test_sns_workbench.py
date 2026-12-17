import asyncio
from datetime import date
from decimal import Decimal

import httpx
from bson import ObjectId

from app.database import get_database
from app.integrations.sns_workbench.client import SNSClient
from app.integrations.sns_workbench.config import SNSSettings
from app.integrations.sns_workbench.schemas import SNSAPIResult
from app.integrations.sns_workbench.service import create_or_get_event, process_transaction_created
from app.integrations.sns_workbench.triggers import daily_summary_payload
from conftest import auth, business_id, register


def test_transaction_event_is_created_after_commit_and_uses_paise_amount(client):
    token = register(client, "sns-transaction@example.com")
    selected_business = business_id(client, token)
    response = client.post(
        "/api/v1/transactions",
        headers=auth(token),
        json={
            "businessId": selected_business,
            "transaction": {
                "amountPaise": 8750,
                "description": "Cash sale",
                "paymentMethod": "cash",
                "type": "income",
                "transactionDate": date.today().isoformat(),
                "category": "Sales",
            },
        },
    )
    assert response.status_code == 201
    transaction_id = response.json()["id"]
    event = get_database().integration_events.find_one({
        "idempotency_key": f"transaction.created:{transaction_id}",
    })
    assert event is not None
    assert event["businessId"] == selected_business
    assert event["payload"]["amount"] == "87.50"
    assert event["status"] == "failed"
    assert event["error_message"] == "SNS integration is disabled"


def test_duplicate_workflow_idempotency_key_reuses_existing_event(client):
    token = register(client, "sns-idempotent@example.com")
    user = get_database().users.find_one({"email": "sns-idempotent@example.com"})
    assert user is not None
    database = get_database()
    before = database.integration_events.count_documents({})
    event, created = create_or_get_event(
        database,
        business_id=user["business_id"],
        workflow_name="transaction",
        event_type="transaction.created",
        payload={"event_type": "transaction.created", "amount": "12.00"},
        idempotency_key="transaction.created:deduplicated",
    )
    duplicate, duplicate_created = create_or_get_event(
        database,
        business_id=user["business_id"],
        workflow_name="transaction",
        event_type="transaction.created",
        payload={"amount": "999.00"},
        idempotency_key="transaction.created:deduplicated",
    )
    assert created is True
    assert duplicate_created is False
    assert event["_id"] == duplicate["_id"]
    assert duplicate["payload"]["amount"] == "12.00"
    assert database.integration_events.count_documents({}) == before + 1


def test_workflow_http_client_retries_server_errors_with_validated_payload():
    calls = []

    def server_error_then_success(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(503)
        return httpx.Response(202, json={"execution_reference": "run-1"})

    client = SNSClient(SNSSettings(sns_max_retries=1), httpx.MockTransport(server_error_then_success))
    result = asyncio.run(client.post(
        event_id=ObjectId(),
        workflow_name="transaction",
        url="https://sns.example.test/hook",
        idempotency_key="txn:abc",
        payload={
            "event_type": "transaction.created",
            "business_id": "BUS00001",
            "transaction_id": "507f1f77bcf86cd799439011",
            "transaction_type": "income",
            "amount": "25.00",
            "category": "Sales",
            "transaction_date": "2026-12-16",
            "currency": "INR",
        },
    ))
    assert result.success
    assert result.execution_reference == "run-1"
    assert result.attempt_count == 2
    assert len(calls) == 2
    assert calls[0].headers["idempotency-key"] == "txn:abc"


def test_invalid_webhook_payload_is_not_sent():
    calls = []
    client = SNSClient(
        SNSSettings(sns_max_retries=0),
        httpx.MockTransport(lambda request: calls.append(request) or httpx.Response(202)),
    )
    result = asyncio.run(client.post(
        event_id=ObjectId(),
        workflow_name="transaction",
        url="https://sns.example.test/hook",
        idempotency_key="txn:invalid",
        payload={"event_type": "transaction.created", "amount": -1},
    ))
    assert result.success is False
    assert result.error_message == "SNS payload validation failed"
    assert calls == []


def test_secret_protected_callback_updates_only_notification_event(client, monkeypatch):
    token = register(client, "sns-callback@example.com")
    user = get_database().users.find_one({"email": "sns-callback@example.com"})
    assert user is not None
    event, _ = create_or_get_event(
        get_database(),
        business_id=user["business_id"],
        workflow_name="transaction",
        event_type="transaction.created",
        payload={"event_type": "transaction.created"},
        idempotency_key="callback:test",
    )
    get_database().integration_events.update_one({"_id": event["_id"]}, {"$set": {"status": "triggered"}})
    monkeypatch.setenv("SNS_CALLBACK_SECRET", "callback-secret-for-test")

    invalid = client.post(
        "/api/v1/integrations/sns/callback",
        json={"event_id": str(event["_id"]), "status": "completed"},
        headers={"X-SNS-Callback-Secret": "wrong-secret"},
    )
    assert invalid.status_code == 401
    callback = client.post(
        "/api/v1/integrations/sns/callback",
        json={
            "event_id": str(event["_id"]),
            "status": "completed",
            "execution_reference": "verified-run",
            "result_summary": "Workflow completed",
        },
        headers={"X-SNS-Callback-Secret": "callback-secret-for-test"},
    )
    assert callback.status_code == 200
    stored = get_database().integration_events.find_one({"_id": event["_id"]})
    assert stored["status"] == "completed"
    assert stored["execution_reference"] == "verified-run"
    transaction_count = get_database().transactions.count_documents({})
    assert transaction_count == 0


def test_dashboard_financial_summaries_and_daily_workflow_use_paise_data(client):
    token = register(client, "sns-summary@example.com")
    selected_business = business_id(client, token)
    request = {
        "businessId": selected_business,
        "transaction": {
            "amountPaise": 100000,
            "description": "Sales",
            "paymentMethod": "cash",
            "type": "income",
            "transactionDate": "2026-12-16",
            "category": "Sales",
        },
    }
    assert client.post("/api/v1/transactions", headers=auth(token), json=request).status_code == 201
    summary = client.get(
        "/api/v1/dashboard/summary?start=2026-12-16&end=2026-12-16",
        headers=auth(token),
    ).json()
    assert summary["income"] == 1000
    db_business = get_database().businesses.find_one({"businessId": selected_business})
    payload = daily_summary_payload(get_database(), db_business["_id"], date(2026, 12, 16))
    assert payload is not None
    assert payload.revenue == Decimal("1000.0")
    assert payload.currency == "INR"
