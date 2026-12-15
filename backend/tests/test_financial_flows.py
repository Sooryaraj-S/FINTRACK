from conftest import auth, register


def transaction(kind: str, amount: float, *, credit: bool = False, day: str = "2026-12-10"):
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


def test_registration_login_and_me(client):
    token = register(client, "owner@example.test")
    profile = client.get("/api/v1/auth/me", headers=auth(token))
    assert profile.status_code == 200
    assert profile.json()["business"]["name"] == "owner shop"
    login = client.post("/api/v1/auth/login", json={"email": "owner@example.test", "password": "valid-test-password"})
    assert login.status_code == 200
    assert login.json()["access_token"]


def test_summary_and_credit_cash_rules(client):
    token = register(client, "cash@example.test")
    headers = auth(token)
    assert client.post("/api/v1/transactions", headers=headers, json=transaction("sale", 500, credit=True)).status_code == 201
    assert client.post("/api/v1/transactions", headers=headers, json=transaction("customer_payment", 125)).status_code == 201
    assert client.post("/api/v1/transactions", headers=headers, json=transaction("purchase", 90)).status_code == 201
    summary = client.get("/api/v1/dashboard/summary?start=2026-12-01&end=2026-12-31", headers=headers).json()
    assert summary["income"] == 500
    assert summary["expenses"] == 90
    assert summary["profit"] == 410
    assert summary["receivables"] == 375
    assert summary["cash_balance"] == 35


def test_business_records_are_isolated(client):
    first = register(client, "first@example.test")
    second = register(client, "second@example.test")
    client.post("/api/v1/transactions", headers=auth(first), json=transaction("income", 42))
    assert client.get("/api/v1/transactions", headers=auth(second)).json() == []
    assert client.get("/api/v1/dashboard/summary", headers=auth(second)).json()["income"] == 0


def test_events_are_persisted_and_scoped(client):
    token = register(client, "events@example.test")
    response = client.post("/api/v1/integrations/events", headers=auth(token), json={
        "event_type": "transaction.created",
        "payload": {"reference": "test-1"},
    })
    assert response.status_code == 201
    event_id = response.json()["id"]
    assert client.get(f"/api/v1/integrations/events/{event_id}", headers=auth(token)).json()["status"] == "pending"
    other = register(client, "other@example.test")
    assert client.get(f"/api/v1/integrations/events/{event_id}", headers=auth(other)).status_code == 404
