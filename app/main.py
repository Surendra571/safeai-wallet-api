from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Header, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.database import Base, engine
from app import models  # noqa: F401  Ensures models are registered with Base.
from app.database import get_session
from app.schemas import (
    AccountResponse,
    BalanceResponse,
    DepositRequest,
    TransferRequest,
    TransferResponse,
)
from app.services import (
    AccountNotFoundError,
    BalanceLimitError,
    InsufficientFundsError,
    IdempotencyConflictError,
    SameAccountError,
    create_account,
    deposit,
    get_balance,
    transfer,
)


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(title="SafeAI Wallet API", lifespan=lifespan)


@app.exception_handler(AccountNotFoundError)
async def account_not_found_handler(_: Request, exc: AccountNotFoundError):
    return JSONResponse(status_code=404, content={"detail": str(exc)})


@app.exception_handler(SameAccountError)
async def same_account_handler(_: Request, exc: SameAccountError):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(InsufficientFundsError)
async def insufficient_funds_handler(_: Request, exc: InsufficientFundsError):
    return JSONResponse(status_code=409, content={"detail": str(exc)})


@app.exception_handler(BalanceLimitError)
async def balance_limit_handler(_: Request, exc: BalanceLimitError):
    return JSONResponse(status_code=409, content={"detail": str(exc)})


@app.exception_handler(IdempotencyConflictError)
async def idempotency_conflict_handler(_: Request, exc: IdempotencyConflictError):
    return JSONResponse(status_code=409, content={"detail": str(exc)})


@app.get("/health")
def health_check() -> dict[str, str]:
    return {"status": "ok"}


@app.post(
    "/accounts",
    response_model=AccountResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_account_route(session: Session = Depends(get_session)):
    return create_account(session)


@app.post("/accounts/{account_id}/deposit", response_model=BalanceResponse)
def deposit_route(
    account_id: int,
    request: DepositRequest,
    session: Session = Depends(get_session),
):
    return deposit(session, account_id, request.amount)


@app.post("/transfers", response_model=TransferResponse)
def transfer_route(
    request: TransferRequest,
    idempotency_key: Annotated[
        str,
        Header(
            alias="Idempotency-Key",
            min_length=1,
            max_length=255,
            pattern=r"^\S(?:.*\S)?$",
        ),
    ],
    session: Session = Depends(get_session),
):
    result = transfer(
        session,
        request.from_account_id,
        request.to_account_id,
        request.amount,
        idempotency_key,
    )
    return TransferResponse.model_validate(result)


@app.get("/accounts/{account_id}/balance", response_model=BalanceResponse)
def balance_route(account_id: int, session: Session = Depends(get_session)):
    return get_balance(session, account_id)
