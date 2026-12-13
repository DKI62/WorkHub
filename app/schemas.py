from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Login = Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, pattern=r"^[a-z0-9][a-z0-9_.-]{2,47}$")]
Password = Annotated[str, StringConstraints(min_length=12, max_length=256)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
Role = Literal["admin", "executor"]
Money = Annotated[int, Field(strict=True, ge=0, le=100_000_000)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Credentials(Input):
    login: Login
    password: Annotated[str, StringConstraints(min_length=1, max_length=256)]


class InviteInput(Input):
    name: Short
    role: Role = "executor"
    hours: int = Field(default=24, ge=1, le=168)


class Registration(Input):
    token: Annotated[str, StringConstraints(min_length=32, max_length=64)]
    login: Login
    password: Password


class TeamChange(Input):
    name: Short
    active: bool
    role: Role


class DirectionInput(Input):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    active: bool = True


class OrderInput(Input):
    external_id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
    direction_id: int = Field(gt=0)
    client: Short
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    description: str = Field(default="", max_length=10000)
    requirements: str = Field(default="", max_length=10000)
    cost: Money
    reward: Money
    priority: int = Field(default=0, ge=0, le=5)

    @model_validator(mode="after")
    def validate_reward(self) -> Self:
        if self.reward > self.cost:
            raise ValueError("Вознаграждение превышает стоимость")
        return self


class ReviewInput(Input):
    outcome: Literal["full", "partial", "rework", "rejected"]
    reason: str = Field(default="", max_length=2000)

    @model_validator(mode="after")
    def validate_reason(self) -> Self:
        self.reason = self.reason.strip()
        if self.outcome != "full" and not self.reason:
            raise ValueError("Укажите причину решения")
        return self


class Note(Input):
    reason: Reason


class Adjustment(Input):
    user_id: int = Field(gt=0)
    amount: Annotated[int, Field(strict=True, ge=-100_000_000, le=100_000_000)]
    reason: Reason

    @model_validator(mode="after")
    def validate_amount(self) -> Self:
        if self.amount == 0:
            raise ValueError("Сумма корректировки должна отличаться от нуля")
        return self

