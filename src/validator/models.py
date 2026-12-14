"""Student CSV schema definition and Pydantic v2 row validation model."""

from __future__ import annotations

from datetime import date
import math
import re

from pydantic import BaseModel, ConfigDict, field_validator

REQUIRED_COLUMNS: tuple[str, ...] = (
    "student_id",
    "full_name",
    "email",
    "major",
    "gpa",
    "enrollment_date",
    "credits",
    "notes",
)

ALLOWED_MAJORS: frozenset[str] = frozenset({"IT", "SE", "CS", "DS", "IS", "CE", "AI"})

# Standard RFC-like email syntax check without requiring external email-validator wheel
EMAIL_REGEX = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
ISO_DATE_REGEX = re.compile(r"^\d{4}-\d{2}-\d{2}$")
INT_REGEX = re.compile(r"^[+-]?\d+$")

class StudentRecord(BaseModel):
    """Pydantic v2 model enforcing value-level rules for one CSV row."""

    model_config = ConfigDict(str_strip_whitespace=True)

    student_id: str
    full_name: str
    email: str
    major: str
    gpa: float
    enrollment_date: date
    credits: int
    notes: str = ""

    @field_validator("student_id", mode="before")
    @classmethod
    def validate_student_id(cls, value: object) -> str:
        text = "" if value is None else str(value).strip()
        if not text:
            raise ValueError("student_id is required")
        if len(text) > 32:
            raise ValueError("student_id must be at most 32 characters")
        return text

    @field_validator("full_name", mode="before")
    @classmethod
    def validate_full_name(cls, value: object) -> str:
        text = "" if value is None else str(value).strip()
        if not text:
            raise ValueError("full_name is required")
        if len(text) > 100:
            raise ValueError("full_name must be at most 100 characters")
        return text

    @field_validator("email", mode="before")
    @classmethod
    def validate_email(cls, value: object) -> str:
        text = "" if value is None else str(value).strip().lower()
        if not text:
            raise ValueError("email is required")
        if not EMAIL_REGEX.match(text):
            raise ValueError("invalid email format")
        return text

    @field_validator("major", mode="before")
    @classmethod
    def validate_major(cls, value: object) -> str:
        text = "" if value is None else str(value).strip().upper()
        if not text:
            raise ValueError("major is required")
        if text not in ALLOWED_MAJORS:
            allowed = ", ".join(sorted(ALLOWED_MAJORS))
            raise ValueError(f"major must be one of: {allowed}")
        return text

    @field_validator("gpa", mode="before")
    @classmethod
    def validate_gpa(cls, value: object) -> float:
        text = "" if value is None else str(value).strip()
        if not text:
            raise ValueError("gpa is required")
        try:
            num = float(text)
        except ValueError as exc:
            raise ValueError("gpa must be a valid number") from exc
        if not math.isfinite(num):
            raise ValueError("gpa must be a finite number")
        if num < 0.0 or num > 4.0:
            raise ValueError("gpa must be between 0.00 and 4.00")
        return round(num, 2)

    @field_validator("enrollment_date", mode="before")
    @classmethod
    def validate_enrollment_date(cls, value: object) -> date:
        if isinstance(value, date):
            return value
        text = "" if value is None else str(value).strip()
        if not text:
            raise ValueError("enrollment_date is required")
        if not ISO_DATE_REGEX.match(text):
            raise ValueError("enrollment_date must follow YYYY-MM-DD")
        try:
            return date.fromisoformat(text)
        except ValueError as exc:
            raise ValueError("enrollment_date is not a valid calendar date") from exc

    @field_validator("credits", mode="before")
    @classmethod
    def validate_credits(cls, value: object) -> int:
        if isinstance(value, bool):
            raise ValueError("credits must be an integer")
        text = "" if value is None else str(value).strip()
        if not text:
            raise ValueError("credits is required")
        if not INT_REGEX.match(text):
            raise ValueError("credits must be an integer")
        num = int(text)
        if num < 0 or num > 200:
            raise ValueError("credits must be between 0 and 200")
        return num

    @field_validator("notes", mode="before")
    @classmethod
    def validate_notes(cls, value: object) -> str:
        text = "" if value is None else str(value).strip()
        if len(text) > 500:
            raise ValueError("notes must be at most 500 characters")
        return text
