from sqlalchemy import select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.constants import MAX_BALANCE_PAISE
from app.models import TransferIdempotency, WalletAccount


class WalletError(Exception):
    """Base error for wallet business rule failures."""


class AccountNotFoundError(WalletError):
    pass


class SameAccountError(WalletError):
    pass


class InsufficientFundsError(WalletError):
    pass


class BalanceLimitError(WalletError):
    pass


class IdempotencyConflictError(WalletError):
    pass


def create_account(session: Session) -> WalletAccount:
    account = WalletAccount(balance=0)
    session.add(account)
    session.commit()
    session.refresh(account)
    return account


def deposit(session: Session, account_id: int, amount: int) -> WalletAccount:
    result = session.execute(
        update(WalletAccount)
        .where(
            WalletAccount.id == account_id,
            WalletAccount.balance <= MAX_BALANCE_PAISE - amount,
        )
        .values(balance=WalletAccount.balance + amount)
    )
    if result.rowcount == 0:
        session.rollback()
        if session.get(WalletAccount, account_id) is None:
            raise AccountNotFoundError(f"Account {account_id} was not found.")
        raise BalanceLimitError("Deposit would exceed the maximum account balance.")

    session.commit()
    return session.get(WalletAccount, account_id)


def transfer(
    session: Session,
    from_account_id: int,
    to_account_id: int,
    amount: int,
    idempotency_key: str,
) -> TransferIdempotency:
    if from_account_id == to_account_id:
        raise SameAccountError("Source and destination accounts must be different.")

    try:
        with session.begin():
            inserted = session.execute(
                sqlite_insert(TransferIdempotency)
                .values(
                    key=idempotency_key,
                    from_account_id=from_account_id,
                    to_account_id=to_account_id,
                    amount=amount,
                )
                .on_conflict_do_nothing(index_elements=["key"])
            )

            if inserted.rowcount == 0:
                previous = session.get(TransferIdempotency, idempotency_key)
                if previous is None:
                    raise IdempotencyConflictError(
                        "Could not load the previous result for this idempotency key."
                    )
                if (
                    previous.from_account_id != from_account_id
                    or previous.to_account_id != to_account_id
                    or previous.amount != amount
                ):
                    raise IdempotencyConflictError(
                        "Idempotency-Key was already used with a different transfer request."
                    )
                if previous.from_balance is None or previous.to_balance is None:
                    raise IdempotencyConflictError(
                        "The previous transfer result is incomplete."
                    )
                result = previous
            else:
                result = session.get(TransferIdempotency, idempotency_key)

            if inserted.rowcount == 0:
                return result

            source = session.scalar(
                select(WalletAccount).where(WalletAccount.id == from_account_id)
            )
            destination = session.scalar(
                select(WalletAccount).where(WalletAccount.id == to_account_id)
            )
            if source is None:
                raise AccountNotFoundError(
                    f"Source account {from_account_id} was not found."
                )
            if destination is None:
                raise AccountNotFoundError(
                    f"Destination account {to_account_id} was not found."
                )

            debit = session.execute(
                update(WalletAccount)
                .where(
                    WalletAccount.id == from_account_id,
                    WalletAccount.balance >= amount,
                )
                .values(balance=WalletAccount.balance - amount)
            )
            if debit.rowcount != 1:
                raise InsufficientFundsError("Insufficient funds for this transfer.")

            credit = session.execute(
                update(WalletAccount)
                .where(
                    WalletAccount.id == to_account_id,
                    WalletAccount.balance <= MAX_BALANCE_PAISE - amount,
                )
                .values(balance=WalletAccount.balance + amount)
            )
            if credit.rowcount != 1:
                raise BalanceLimitError(
                    "Transfer would exceed the destination account balance limit."
                )
            session.flush()
            session.expire_all()
            source = session.get(WalletAccount, from_account_id)
            destination = session.get(WalletAccount, to_account_id)
            result.from_balance = source.balance
            result.to_balance = destination.balance
        return result
    except Exception:
        session.rollback()
        raise


def get_balance(session: Session, account_id: int) -> WalletAccount:
    account = session.get(WalletAccount, account_id)
    if account is None:
        raise AccountNotFoundError(f"Account {account_id} was not found.")
    return account
