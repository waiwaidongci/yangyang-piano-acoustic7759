import os

os.environ.setdefault("DATABASE_URL", "postgresql://lab@127.0.0.1:15432/lab")
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:16379/0")
os.environ.setdefault("JWT_SECRET", "bbd5d348e91c486175f08ad5dcfaf230763a1e58487b9237ad4ea918c99efc54")
os.environ.setdefault("SEED_DEMO", "false")
os.environ.setdefault("DEMO_PASSWORD", "Local-piano-2026!")

import pytest
from fastapi.testclient import TestClient

from src.app import app
from src.database import pool
from src.enums import Role
from src.models import datasets, users
from src.schemas.datasets import DatasetInput
from src.security import password_digest
from src.services.datasets import prepare

PASSWORD = "Local-piano-2026!"


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="session", autouse=True)
def accounts(client):
    with pool.connection() as conn:
        for role in Role:
            if users.by_username(conn, role.value) is None:
                users.insert(conn, role.value, role.value, password_digest(PASSWORD))
        return {role.value: users.by_username(conn, role.value) for role in Role}


@pytest.fixture(autouse=True)
def clean_tables():
    from src.cache import client as redis_client

    with pool.connection() as conn:
        conn.execute("TRUNCATE studio_rooms, transmission_shifts RESTART IDENTITY CASCADE")
        conn.execute("TRUNCATE datasets, audit_events RESTART IDENTITY CASCADE")
    redis_client.flushdb()
    yield


def token(client, username):
    response = client.post("/api/auth/login", json={"username": username, "password": PASSWORD})
    assert response.status_code == 200, response.text
    return response.headers["authorization"] if "authorization" in response.headers else \
        response.json()["access_token"]


@pytest.fixture
def auth(client):
    def _auth(username):
        access = token(client, username)
        return {"Authorization": f"Bearer {access}"}
    return _auth


@pytest.fixture
def make_dataset(accounts):
    def _make(name, rows):
        rows, checksum = prepare(DatasetInput(name=name, rows=rows))
        with pool.connection() as conn:
            item, _ = datasets.insert(conn, name, checksum, rows, accounts["analyst"]["id"])
        return {"id": str(item["id"]), "row_count": item["row_count"], "rows": rows}
    return _make
