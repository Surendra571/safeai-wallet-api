from pydantic import BaseModel, ConfigDict, Field, StrictInt

from app.constants import MAX_BALANCE_PAISE


class AccountResponse(BaseModel):
    id: int
    balance: int

    model_config = ConfigDict(from_attributes=True)


class DepositRequest(BaseModel):
    amount: StrictInt = Field(gt=0, le=MAX_BALANCE_PAISE)


class BalanceResponse(AccountResponse):
    pass


class TransferRequest(BaseModel):
    from_account_id: StrictInt = Field(gt=0)
    to_account_id: StrictInt = Field(gt=0)
    amount: StrictInt = Field(gt=0, le=MAX_BALANCE_PAISE)


class TransferResponse(BaseModel):
    from_account_id: int
    to_account_id: int
    amount: int
    from_balance: int
    to_balance: int

    model_config = ConfigDict(from_attributes=True)
