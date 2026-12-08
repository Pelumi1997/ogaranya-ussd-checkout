"""HTTP request schemas with defensive validation."""
import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class UssdRequest(BaseModel):
    session_id: str = Field(min_length=3, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")
    msisdn: str = Field(min_length=7, max_length=16)
    input: str = Field(default="", max_length=100)
    request_id: str | None = Field(default=None, min_length=5, max_length=100)

    @field_validator("msisdn")
    @classmethod
    def valid_msisdn(cls, value: str) -> str:
        if not re.fullmatch(r"\+?[0-9]{7,15}", value):
            raise ValueError("Use an E.164-style mobile number")
        return value


class PaymentEvent(BaseModel):
    event_id: str = Field(min_length=4, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")
    payment_ref: str = Field(min_length=5, max_length=100)
    amount_kobo: int = Field(gt=0)
    status: Literal["succeeded", "failed", "pending"]
    provider: Literal["sandbox"] = "sandbox"


class SimulatePayment(BaseModel):
    status: Literal["succeeded", "failed", "pending"]
