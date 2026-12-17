import os

os.environ.setdefault("JWT_SECRET_KEY", "test-secret-that-is-never-used-outside-tests")
os.environ.setdefault("APP_ENV", "test")

import mongomock
import pytest
from fastapi.testclient import TestClient

from app.database import ensure_database, set_test_database
from app.main import app


@pytest.fixture(scope="session")
def client():
    mongo_client = mongomock.MongoClient()
    database = mongo_client["fintrack_test"]
    set_test_database(database)
    with TestClient(app) as test_client:
        yield test_client
    set_test_database(None)
    mongo_client.close()


@pytest.fixture(autouse=True)
def clean_database(client, monkeypatch):
    from app.database import get_database

    database = get_database()
    monkeypatch.setenv("SNS_ENABLED", "false")
    for collection_name in database.list_collection_names():
        database[collection_name].delete_many({})
    ensure_database()
    yield


def register(client: TestClient, email: str):
    response = client.post("/api/v1/auth/register", json={
        "email": email,
        "password": "valid-test-password",
        "business_name": f"{email.split('@')[0]} shop",
        "owner_name": "Test Owner",
        "category": "Retail",
        "currency": "INR",
    })
    assert response.status_code == 201, response.text
    return response.json()["access_token"]


def business_id(client: TestClient, token: str):
    profile = client.get("/api/v1/auth/me", headers=auth(token))
    assert profile.status_code == 200
    return profile.json()["business"]["businessId"]


def auth(token: str):
    return {"Authorization": f"Bearer {token}"}
