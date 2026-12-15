import os

os.environ.setdefault("DATABASE_URL", "sqlite:///./test_fintrack.db")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret-that-is-never-used-outside-tests")
os.environ.setdefault("APP_ENV", "test")

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(autouse=True)
def clean_database(client, monkeypatch):
    from app.database import Base, engine

    monkeypatch.setenv("SNS_ENABLED", "false")
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield


def register(client: TestClient, email: str):
    response = client.post("/api/v1/auth/register", json={
        "email": email,
        "password": "valid-test-password",
        "business_name": f"{email.split('@')[0]} shop",
        "owner_name": "Test Owner",
        "category": "Retail",
        "currency": "USD",
    })
    assert response.status_code == 201, response.text
    return response.json()["access_token"]


def auth(token: str):
    return {"Authorization": f"Bearer {token}"}
