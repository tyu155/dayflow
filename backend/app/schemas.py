from datetime import datetime
import re
from pydantic import BaseModel, ConfigDict, Field, field_validator
from typing import Optional


class LoginIn(BaseModel):
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=1, max_length=128)


class RegisterIn(BaseModel):
    username: str = Field(min_length=3, max_length=32, pattern=r"^[a-zA-Z0-9_.-]+$")
    email: str = Field(min_length=5, max_length=254)
    password: str = Field(min_length=8, max_length=128)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        value = value.strip().lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
            raise ValueError("Укажи корректный адрес электронной почты")
        return value


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    username: str


class TaskIn(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    description: str = ""
    category: str = "Другое"
    priority: str = "normal"
    deadline: Optional[datetime] = None
    parent_id: Optional[int] = None
    status: str = "planned"
    is_template: bool = False
    important: bool = False
    estimated_minutes: Optional[int] = None


class TaskPatch(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    category: Optional[str] = None
    priority: Optional[str] = None
    deadline: Optional[datetime] = None
    parent_id: Optional[int] = None
    status: Optional[str] = None
    is_template: Optional[bool] = None
    important: Optional[bool] = None
    estimated_minutes: Optional[int] = None


def _assume_utc_if_naive(value: Optional[datetime]) -> Optional[datetime]:
    """SQLite drops tzinfo; all datetimes in this app are stored as UTC."""
    if value is not None and value.tzinfo is None:
        from datetime import timezone
        return value.replace(tzinfo=timezone.utc)
    return value


class TaskOut(BaseModel):
    id: int
    parent_id: Optional[int]
    title: str
    description: str
    category: str
    priority: str
    deadline: Optional[datetime]
    status: str
    is_template: bool
    important: bool
    estimated_minutes: Optional[int]
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)

    @field_validator("deadline", "created_at", mode="after")
    @classmethod
    def normalize_utc(cls, value):
        return _assume_utc_if_naive(value)


class BlockIn(BaseModel):
    task_id: int
    starts_at: datetime
    ends_at: datetime


class BlockOut(BaseModel):
    id: int
    task_id: int
    starts_at: datetime
    ends_at: datetime
    actual_started_at: Optional[datetime]
    actual_ended_at: Optional[datetime]
    task: TaskOut
    model_config = ConfigDict(from_attributes=True)

    @field_validator("starts_at", "ends_at", "actual_started_at", "actual_ended_at", mode="after")
    @classmethod
    def normalize_utc(cls, value):
        return _assume_utc_if_naive(value)


class TimerOut(BaseModel):
    id: int
    task_id: int
    started_at: datetime
    ended_at: Optional[datetime]
    model_config = ConfigDict(from_attributes=True)

    @field_validator("started_at", "ended_at", mode="after")
    @classmethod
    def normalize_utc(cls, value):
        return _assume_utc_if_naive(value)
