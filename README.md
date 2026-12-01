# SafeAI Wallet API

A small REST API for creating wallet accounts, depositing money, transferring money between accounts, and reading balances. It is built with Python, FastAPI, SQLAlchemy, and SQLite.

## Problem statement

The API manages wallet balances while keeping money exact. Amounts are integer paise, and each transfer updates both accounts or neither. Transfer requests support idempotency keys so that retrying a successful request does not move money twice.

## Features

- Create accounts with an initial balance of zero.
- Deposit positive integer paise into an existing account.
- Transfer paise between two different existing accounts.
- Read an account's current balance.
- Reject invalid requests, missing accounts, insufficient funds, and balances above SQLite's integer limit.
- Process each transfer and its idempotency record in one database transaction.
- Return the original result when a successful transfer is retried with the same key and request.
- Run automated API tests against an isolated in-memory SQLite database.

## Technology stack

- Python
- FastAPI
- SQLAlchemy
- SQLite
- Pytest and FastAPI `TestClient`

## Project structure

```text
safeai-wallet-api/
|-- app/
|   |-- __init__.py
|   |-- constants.py       # SQLite integer balance limit
|   |-- database.py        # SQLite engine and SQLAlchemy sessions
|   |-- main.py            # FastAPI routes and HTTP error responses
|   |-- models.py          # Account and transfer idempotency tables
|   |-- schemas.py         # Request and response validation
|   `-- services.py        # Wallet business rules and database operations
|-- tests/
|   `-- test_wallet.py     # API tests with an in-memory database
|-- .gitignore
|-- README.md
`-- requirements.txt
```

On startup, SQLAlchemy creates missing tables in `wallet.db` in the current working directory. `create_all` does not migrate existing tables.

## Installation

In PowerShell, open the project directory and run:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

## Run the application

From the project directory, run:

```powershell
uvicorn app.main:app --reload
```

The API is available at <http://127.0.0.1:8000>. Interactive API documentation is at <http://127.0.0.1:8000/docs>, and the health check is `GET /health`.

## Run tests

```powershell
python -m pytest -v
```

Each test gets a fresh in-memory SQLite database through a FastAPI dependency override. The test client does not start the application lifespan, so tests do not open or write to `wallet.db`.

## API endpoints

All monetary values are positive integer paise. The maximum request amount and account balance are limited to SQLite's signed 64-bit integer maximum, `9223372036854775807` paise.

### `POST /accounts`

Create an account. No request body is needed.

Example response (`201 Created`):

```json
{
  "id": 1,
  "balance": 0
}
```

### `POST /accounts/{account_id}/deposit`

Deposit an amount into an existing account.

Example request:

```http
POST /accounts/1/deposit
Content-Type: application/json
```

```json
{
  "amount": 5000
}
```

Example response (`200 OK`):

```json
{
  "id": 1,
  "balance": 5000
}
```

### `POST /transfers`

Transfer an amount between two different existing accounts. `Idempotency-Key` is required, must be 1 to 255 characters, and cannot begin or end with whitespace.

Example request:

```http
POST /transfers
Content-Type: application/json
Idempotency-Key: order-123-transfer
```

```json
{
  "from_account_id": 1,
  "to_account_id": 2,
  "amount": 2000
}
```

Example response (`200 OK`):

```json
{
  "from_account_id": 1,
  "to_account_id": 2,
  "amount": 2000,
  "from_balance": 3000,
  "to_balance": 2000
}
```

If the same key and same request are sent again, the API returns this original response without performing another transfer. Reusing a key with a different source, destination, or amount returns `409 Conflict`. Each distinct key represents a separate transfer request.

### `GET /accounts/{account_id}/balance`

Read an existing account's balance.

Example response (`200 OK`):

```json
{
  "id": 1,
  "balance": 3000
}
```

### Error responses

- `400 Bad Request` - source and destination are the same account.
- `404 Not Found` - an account referenced by the request does not exist.
- `409 Conflict` - insufficient funds, a balance limit would be exceeded, or an idempotency key was reused with a different request.
- `422 Unprocessable Entity` - invalid input, including missing/invalid idempotency key or a zero, negative, non-integer, or too-large amount.

Errors use FastAPI's JSON detail format, for example:

```json
{
  "detail": "Idempotency-Key was already used with a different transfer request."
}
```

## Why amounts use integer paise

One rupee is 100 paise. For example, INR 50.00 is represented as `5000` paise. Integer storage avoids floating-point rounding errors when adding, subtracting, and comparing money. The API accepts paise directly; it does not accept decimal rupee amounts.

## How atomic transfers and idempotency work

The service starts one SQLAlchemy transaction and inserts the idempotency key with a unique primary key. It then checks both accounts, conditionally debits the source, credits the destination, and saves the resulting balances on the key record. All of these writes commit together. If validation or a database operation fails, the transaction rolls back, including the key insert and any balance update.

On a repeated key, the service compares the saved source, destination, and amount. A matching request returns the stored result; a different request receives a conflict response. The stored balances are a snapshot of the original successful response, even if either account's balance changes later.

## Database changes for idempotency

The `transfer_idempotency` table stores each successful key, the request's account IDs and amount, and the original response balances. The key is the table's primary key, so SQLite enforces uniqueness. A new database gets this table on startup through SQLAlchemy `create_all`; existing account data is not rewritten.

## Known limitations

- There is no authentication or association between accounts and users.
- Deposits and transfers are not stored in a general transaction ledger; the idempotency table only retains successful transfer request/result data.
- Idempotency records do not expire or get cleaned up.
- SQLite can return database-busy errors under heavier concurrent write load; the application does not retry those errors.
- `create_all` creates missing tables but does not migrate existing tables when the model changes.

## One improvement with more time

I would add a retention policy and cleanup job for old idempotency records, while keeping the retention period long enough to cover client retries.
