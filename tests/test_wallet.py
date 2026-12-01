import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_session
from app.main import app
from app.constants import MAX_BALANCE_PAISE


@pytest.fixture
def client():
    # Each test gets a fresh in-memory database. Not entering TestClient's
    # context manager also keeps the app lifespan from opening the prod engine.
    test_engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=test_engine)
    test_session_factory = sessionmaker(
        bind=test_engine, autoflush=False, expire_on_commit=False
    )

    def override_get_session():
        session = test_session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_session] = override_get_session
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()
        test_engine.dispose()


def create_account(client: TestClient) -> int:
    response = client.post("/accounts")
    assert response.status_code == 201
    return response.json()["id"]


def fund_account(client: TestClient, account_id: int, amount: int) -> None:
    response = client.post(
        f"/accounts/{account_id}/deposit", json={"amount": amount}
    )
    assert response.status_code == 200


def transfer_headers(key: str) -> dict[str, str]:
    return {"Idempotency-Key": key}


def test_account_creation_succeeds(client: TestClient):
    response = client.post("/accounts")

    assert response.status_code == 201
    assert isinstance(response.json()["id"], int)


def test_new_account_starts_with_zero_balance(client: TestClient):
    response = client.post("/accounts")

    assert response.status_code == 201
    assert response.json()["balance"] == 0


def test_deposit_succeeds(client: TestClient):
    account_id = create_account(client)

    response = client.post(f"/accounts/{account_id}/deposit", json={"amount": 2500})

    assert response.status_code == 200
    assert response.json() == {"id": account_id, "balance": 2500}


def test_balance_retrieval_succeeds(client: TestClient):
    account_id = create_account(client)
    fund_account(client, account_id, 4200)

    response = client.get(f"/accounts/{account_id}/balance")

    assert response.status_code == 200
    assert response.json() == {"id": account_id, "balance": 4200}


def test_successful_transfer_updates_both_balances(client: TestClient):
    account_a = create_account(client)
    account_b = create_account(client)
    fund_account(client, account_a, 10_000)
    fund_account(client, account_b, 5_000)

    response = client.post(
        "/transfers",
        headers=transfer_headers("successful-transfer"),
        json={
            "from_account_id": account_a,
            "to_account_id": account_b,
            "amount": 2_000,
        },
    )

    assert response.status_code == 200
    assert client.get(f"/accounts/{account_a}/balance").json()["balance"] == 8_000
    assert client.get(f"/accounts/{account_b}/balance").json()["balance"] == 7_000


def test_insufficient_funds_transfer_leaves_both_balances_unchanged(
    client: TestClient,
):
    account_a = create_account(client)
    account_b = create_account(client)
    fund_account(client, account_a, 1_000)
    fund_account(client, account_b, 500)

    response = client.post(
        "/transfers",
        headers=transfer_headers("insufficient-transfer"),
        json={
            "from_account_id": account_a,
            "to_account_id": account_b,
            "amount": 2_000,
        },
    )

    assert response.status_code == 409
    assert client.get(f"/accounts/{account_a}/balance").json()["balance"] == 1_000
    assert client.get(f"/accounts/{account_b}/balance").json()["balance"] == 500


def test_negative_deposit_is_rejected(client: TestClient):
    account_id = create_account(client)

    response = client.post(f"/accounts/{account_id}/deposit", json={"amount": -1})

    assert response.status_code == 422
    assert client.get(f"/accounts/{account_id}/balance").json()["balance"] == 0


def test_zero_transfer_is_rejected(client: TestClient):
    account_a = create_account(client)
    account_b = create_account(client)

    response = client.post(
        "/transfers",
        headers=transfer_headers("zero-transfer"),
        json={
            "from_account_id": account_a,
            "to_account_id": account_b,
            "amount": 0,
        },
    )

    assert response.status_code == 422


def test_transfer_to_nonexistent_account_is_rejected(client: TestClient):
    account_id = create_account(client)
    fund_account(client, account_id, 1_000)

    response = client.post(
        "/transfers",
        headers=transfer_headers("missing-account-transfer"),
        json={
            "from_account_id": account_id,
            "to_account_id": 999_999,
            "amount": 100,
        },
    )

    assert response.status_code == 404
    assert client.get(f"/accounts/{account_id}/balance").json()["balance"] == 1_000


def test_transfer_to_same_account_is_rejected(client: TestClient):
    account_id = create_account(client)
    fund_account(client, account_id, 1_000)

    response = client.post(
        "/transfers",
        headers=transfer_headers("same-account-transfer"),
        json={
            "from_account_id": account_id,
            "to_account_id": account_id,
            "amount": 100,
        },
    )

    assert response.status_code == 400
    assert client.get(f"/accounts/{account_id}/balance").json()["balance"] == 1_000


def test_deposit_cannot_overflow_sqlite_integer_balance(client: TestClient):
    account_id = create_account(client)
    fund_account(client, account_id, MAX_BALANCE_PAISE)

    response = client.post(f"/accounts/{account_id}/deposit", json={"amount": 1})

    assert response.status_code == 409
    assert client.get(f"/accounts/{account_id}/balance").json()["balance"] == MAX_BALANCE_PAISE


def test_transfer_overflow_rolls_back_source_debit(client: TestClient):
    account_a = create_account(client)
    account_b = create_account(client)
    fund_account(client, account_a, 1)
    fund_account(client, account_b, MAX_BALANCE_PAISE)

    response = client.post(
        "/transfers",
        headers=transfer_headers("overflow-transfer"),
        json={
            "from_account_id": account_a,
            "to_account_id": account_b,
            "amount": 1,
        },
    )

    assert response.status_code == 409
    assert client.get(f"/accounts/{account_a}/balance").json()["balance"] == 1
    assert client.get(f"/accounts/{account_b}/balance").json()["balance"] == MAX_BALANCE_PAISE


def test_duplicate_transfer_returns_original_result_without_repeating(client: TestClient):
    account_a = create_account(client)
    account_b = create_account(client)
    fund_account(client, account_a, 1_000)
    transfer_request = {
        "from_account_id": account_a,
        "to_account_id": account_b,
        "amount": 200,
    }
    headers = transfer_headers("duplicate-transfer")

    first_response = client.post("/transfers", headers=headers, json=transfer_request)
    fund_account(client, account_a, 100)
    duplicate_response = client.post("/transfers", headers=headers, json=transfer_request)

    assert first_response.status_code == 200
    assert duplicate_response.status_code == 200
    assert duplicate_response.json() == first_response.json()
    assert client.get(f"/accounts/{account_a}/balance").json()["balance"] == 900
    assert client.get(f"/accounts/{account_b}/balance").json()["balance"] == 200


def test_different_idempotency_keys_execute_distinct_transfers(client: TestClient):
    account_a = create_account(client)
    account_b = create_account(client)
    fund_account(client, account_a, 1_000)
    transfer_request = {
        "from_account_id": account_a,
        "to_account_id": account_b,
        "amount": 200,
    }

    first_response = client.post(
        "/transfers",
        headers=transfer_headers("transfer-attempt-one"),
        json=transfer_request,
    )
    second_response = client.post(
        "/transfers",
        headers=transfer_headers("transfer-attempt-two"),
        json=transfer_request,
    )

    assert first_response.status_code == 200
    assert second_response.status_code == 200
    assert client.get(f"/accounts/{account_a}/balance").json()["balance"] == 600
    assert client.get(f"/accounts/{account_b}/balance").json()["balance"] == 400


def test_reusing_idempotency_key_with_different_body_is_rejected(
    client: TestClient,
):
    account_a = create_account(client)
    account_b = create_account(client)
    fund_account(client, account_a, 1_000)
    headers = transfer_headers("conflicting-transfer")
    first_response = client.post(
        "/transfers",
        headers=headers,
        json={
            "from_account_id": account_a,
            "to_account_id": account_b,
            "amount": 200,
        },
    )

    conflict_response = client.post(
        "/transfers",
        headers=headers,
        json={
            "from_account_id": account_a,
            "to_account_id": account_b,
            "amount": 300,
        },
    )

    assert first_response.status_code == 200
    assert conflict_response.status_code == 409
    assert conflict_response.json()["detail"] == (
        "Idempotency-Key was already used with a different transfer request."
    )
    assert client.get(f"/accounts/{account_a}/balance").json()["balance"] == 800
    assert client.get(f"/accounts/{account_b}/balance").json()["balance"] == 200


def test_transfer_requires_idempotency_key(client: TestClient):
    response = client.post(
        "/transfers",
        json={"from_account_id": 1, "to_account_id": 2, "amount": 1},
    )

    assert response.status_code == 422
