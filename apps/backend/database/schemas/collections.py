"""Unified collection rehearsal contract, separate from legacy execution APIs."""
from decimal import Decimal
from uuid import UUID
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator


class MobileMoneyInstrument(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["mobile_money"]
    phone: str = Field(pattern=r"^\+266[0-9]{8}$")


class CardInstrument(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["card"]
    customer_id: UUID
    # Opaque IthutePay token identifier, not a PAN or provider TransactionIndex.
    payment_token: str = Field(pattern=r"^tok_[A-Za-z0-9_-]{24,64}$")


class CollectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    amount: Decimal = Field(gt=0,max_digits=10,decimal_places=2)
    currency: Literal["LSL"] = "LSL"
    reference: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,64}$")
    instrument: Annotated[MobileMoneyInstrument | CardInstrument, Field(discriminator="type")]
    provider: Literal["mpesa","iveri"] | None = None

    @model_validator(mode="after")
    def match_instrument(self):
        expected = "mpesa" if self.instrument.type == "mobile_money" else "iveri"
        if self.provider is not None and self.provider != expected:
            raise ValueError("Provider and payment instrument mismatch")
        self.provider = expected
        return self
