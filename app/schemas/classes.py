from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class CreateClassRequest(BaseModel):
    name: str = Field(min_length=1, max_length=150)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Class name cannot be blank")
        return value


class JoinClassRequest(BaseModel):
    join_code: str = Field(pattern=r"^[A-Z0-9]{8}$")

    @field_validator("join_code", mode="before")
    @classmethod
    def normalize_join_code(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value


class AddClassAdminRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        value = value.strip().lower()
        if value.count("@") != 1 or any(character.isspace() for character in value):
            raise ValueError("Enter a valid teacher email")
        return value


class ClassResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    teacher_id: UUID
    name: str
    join_code: str
    created_at: datetime


class ClassEnrollmentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    class_id: UUID
    student_id: UUID
    joined_at: datetime


class ClassAdminResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    class_id: UUID
    teacher_id: UUID
    assigned_at: datetime


class EnrolledClassResponse(BaseModel):
    id: UUID
    teacher_id: UUID
    name: str
    created_at: datetime
    joined_at: datetime


class ClassParticipantResponse(BaseModel):
    id: UUID
    full_name: str
    email: str
    avatar_url: str | None
    joined_at: datetime


class ManagedClassResponse(BaseModel):
    id: UUID
    teacher_id: UUID
    name: str
    join_code: str
    created_at: datetime
    participants: list[ClassParticipantResponse]


class ClassDetailResponse(BaseModel):
    id: UUID
    teacher_id: UUID
    name: str
    created_at: datetime