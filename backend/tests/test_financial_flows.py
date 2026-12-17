from datetime import date, timedelta

from bson import ObjectId

from app.database import get_database
from conftest import auth, business_id, register


def legacy_transaction(kind: str, amount: float, *, credit: bool = False, day: str = "2026-12-10"):
    return {
        "type": kind,
        "amount": amount,
        "category": "Services" if kind in {"income", "sale", "customer_payment"} else "Inventory",
        "description": f"Test {kind}",
        "transaction_date": day,
        "payment_method": "Cash",
        "contact_name": "Test contact",
        "is_credit": credit,
    }


def paise_transaction(business_id_value: str, **overrides):
    transaction = {
        "amountPaise": 150000,
        "description": "Daily product sales",
        "paymentMethod": "cash",
        "type": "income",
        "transactionDate": "2026-12-16",
        "category": "Sales",
    }
    transaction.update(overrides)
    return {"businessId": business_id_value, "transaction": transaction}


def test_registration_login_and_me(client):
    token = register(client, "owner@example.com")
    profile = client.get("/api/v1/auth/me", headers=auth(token))
    assert profile.status_code == 200
    assert profile.json()["business"]["name"] == "owner shop"
    assert profile.json()["business"]["businessId"].startswith("BUS")
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "owner@example.com", "password": "valid-test-password"},
    )
    assert login.status_code == 200
    assert login.json()["access_token"]


def test_paise_contract_persists_integer_paise_and_returns_saved_id(client):
    token = register(client, "paise@example.com")
    selected_business = business_id(client, token)
    response = client.post(
        "/api/v1/transactions",
        headers=auth(token),
        json=paise_transaction(selected_business),
    )
    assert response.status_code == 201, response.text
    record = response.json()
    assert ObjectId.is_valid(record["id"])
    assert record["amountPaise"] == 150000
    assert record["amount"] == 1500
    saved = get_database().transactions.find_one({"_id": ObjectId(record["id"])})
    assert saved is not None
    assert saved["amountPaise"] == 150000
    assert type(saved["amountPaise"]) is int
    assert saved["businessId"] == selected_business
    assert "amount" not in saved
    assert "updatedAt" in saved and "createdAt" in saved


def test_transaction_filters_and_business_isolation(client):
    first = register(client, "first@example.com")
    second = register(client, "second@example.com")
    first_business = business_id(client, first)
    second_business = business_id(client, second)
    created = client.post(
        "/api/v1/transactions",
        headers=auth(first),
        json=paise_transaction(first_business),
    )
    assert created.status_code == 201
    filtered = client.get(
        "/api/v1/transactions",
        headers=auth(first),
        params={
            "businessId": first_business,
            "type": "income",
            "category": "Sales",
            "startDate": "2026-12-01",
            "endDate": "2026-12-31",
        },
    )
    assert filtered.status_code == 200
    assert len(filtered.json()) == 1
    assert client.get(
        "/api/v1/transactions",
        headers=auth(first),
        params={"businessId": second_business},
    ).status_code == 403
    assert client.get("/api/v1/transactions", headers=auth(second)).json() == []
    assert client.get("/api/v1/transactions").status_code == 401


def test_transaction_idempotency_replays_identical_request_and_rejects_conflict(client):
    token = register(client, "idempotent@example.com")
    selected_business = business_id(client, token)
    headers = {**auth(token), "Idempotency-Key": "workbench-event-001"}
    request = paise_transaction(selected_business)
    original = client.post("/api/v1/transactions", headers=headers, json=request)
    replay = client.post("/api/v1/transactions", headers=headers, json=request)
    conflict = client.post(
        "/api/v1/transactions",
        headers=headers,
        json=paise_transaction(selected_business, amountPaise=200000),
    )
    assert original.status_code == 201
    assert replay.status_code == 200
    assert replay.json()["id"] == original.json()["id"]
    assert conflict.status_code == 409
    assert get_database().transactions.count_documents({}) == 1


def test_transaction_update_preserves_history_and_audit_entries(client):
    token = register(client, "history@example.com")
    headers = auth(token)
    created = client.post(
        "/api/v1/transactions",
        headers=headers,
        json=legacy_transaction("expense", 42),
    )
    assert created.status_code == 201
    transaction_id = created.json()["id"]
    updated = client.put(
        f"/api/v1/transactions/{transaction_id}",
        headers=headers,
        json=legacy_transaction("expense", 57, day="2026-12-11"),
    )
    assert updated.status_code == 200
    saved = get_database().transactions.find_one({"_id": ObjectId(transaction_id)})
    assert saved["amountPaise"] == 5700
    assert [entry["action"] for entry in saved["history"]] == [
        "transaction.created",
        "transaction.updated",
    ]
    assert get_database().audit_logs.count_documents({"entity_id": ObjectId(transaction_id)}) == 2


def test_invoice_records_and_overdue_notification_use_mongodb_documents(client):
    token = register(client, "invoice@example.com")
    headers = auth(token)
    customer = client.post(
        "/api/v1/customers",
        headers=headers,
        json={"name": "Overdue Customer", "email": "customer@example.com"},
    ).json()
    due_date = date.today() - timedelta(days=2)
    invoice = client.post(
        "/api/v1/invoices",
        headers=headers,
        json={
            "customer_id": customer["id"],
            "amount_due": 1250,
            "due_date": due_date.isoformat(),
        },
    )
    assert invoice.status_code == 201, invoice.text
    assert invoice.json()["amount_due"] == 1250
    reminder = client.post(
        f"/api/v1/integrations/sns/invoices/{invoice.json()['id']}/remind",
        headers=headers,
    )
    assert reminder.status_code == 200
    check = client.post(
        "/api/v1/integrations/sns/payment-reminders/check",
        headers=headers,
        params={"check_date": date.today().isoformat()},
    )
    assert check.status_code == 200
    assert check.json()["checked"] == 1
    assert check.json()["queued"] == 0


def test_invalid_paise_type_category_and_date_are_rejected(client):
    token = register(client, "validation@example.com")
    selected_business = business_id(client, token)
    invalid_requests = [
        paise_transaction(selected_business, amountPaise=0),
        paise_transaction(selected_business, amountPaise=1.5),
        paise_transaction(selected_business, type="sale"),
        paise_transaction(selected_business, category="  "),
        paise_transaction(selected_business, transactionDate="not-a-date"),
    ]
    for payload in invalid_requests:
        response = client.post("/api/v1/transactions", headers=auth(token), json=payload)
        assert response.status_code == 422, response.text
    assert get_database().transactions.count_documents({}) == 0


def test_old_transaction_payload_still_feeds_financial_summary(client):
    token = register(client, "cash@example.com")
    headers = auth(token)
    assert client.post(
        "/api/v1/transactions",
        headers=headers,
        json=legacy_transaction("sale", 500, credit=True),
    ).status_code == 201
    assert client.post(
        "/api/v1/transactions",
        headers=headers,
        json=legacy_transaction("customer_payment", 125),
    ).status_code == 201
    assert client.post(
        "/api/v1/transactions",
        headers=headers,
        json=legacy_transaction("purchase", 90),
    ).status_code == 201
    summary = client.get(
        "/api/v1/dashboard/summary?start=2026-12-01&end=2026-12-31",
        headers=headers,
    ).json()
    assert summary["income"] == 500
    assert summary["expenses"] == 90
    assert summary["profit"] == 410
    assert summary["receivables"] == 375
    assert summary["cash_balance"] == 35


def test_contact_and_event_data_are_business_scoped(client):
    token = register(client, "events@example.com")
    response = client.post(
        "/api/v1/customers",
        headers=auth(token),
        json={"name": "Customer", "email": "customer@example.com"},
    )
    assert response.status_code == 201
    customer = get_database().customers.find_one({"_id": ObjectId(response.json()["id"])})
    assert customer["businessId"] == business_id(client, token)

    event_response = client.post(
        "/api/v1/integrations/events",
        headers=auth(token),
        json={"event_type": "transaction.created", "payload": {"reference": "test-1"}},
    )
    assert event_response.status_code == 201
    event_id = event_response.json()["id"]
    assert client.get(
        f"/api/v1/integrations/events/{event_id}",
        headers=auth(token),
    ).json()["status"] == "pending"
    other_token = register(client, "other@example.com")
    assert client.get(
        f"/api/v1/integrations/events/{event_id}",
        headers=auth(other_token),
    ).status_code == 404
