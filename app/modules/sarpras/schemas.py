import uuid
from datetime import datetime
from decimal import Decimal
from pydantic import BaseModel, ConfigDict, Field, field_validator


class PublicEducationLevelOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str

    model_config = {"from_attributes": True}


class SarprasItemCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_name: str = Field(min_length=1, max_length=150)
    unit_price: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    quantity: Decimal = Field(gt=0, max_digits=12, decimal_places=2)

    @field_validator("item_name")
    @classmethod
    def validate_item_name(cls, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise ValueError("Nama barang atau kebutuhan wajib diisi.")
        return clean


class SarprasSubmissionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    teacher_name: str = Field(min_length=1, max_length=150)
    education_level_id: uuid.UUID
    subject: str = Field(min_length=1, max_length=120)
    classroom: str = Field(min_length=1, max_length=120)
    submission_month: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    items: list[SarprasItemCreate] = Field(min_length=1, max_length=50)

    @field_validator("teacher_name", "subject", "classroom")
    @classmethod
    def validate_required_text(cls, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise ValueError("Isian ini wajib diisi.")
        return clean


class SarprasSubmissionReceipt(BaseModel):
    receipt_number: str
    status: str
    submitted_at: datetime
    total_amount: Decimal
    item_count: int


class SarprasItemOut(BaseModel):
    id: uuid.UUID
    line_number: int
    item_name: str
    unit_price: Decimal
    quantity: Decimal
    line_total: Decimal

    model_config = {"from_attributes": True}


class SarprasSubmissionOut(BaseModel):
    id: uuid.UUID
    receipt_number: str
    teacher_name: str
    education_level_id: uuid.UUID
    education_level_code: str
    education_level_name: str
    subject: str
    classroom: str
    submission_month: str
    status: str
    submitted_at: datetime
    total_amount: Decimal
    item_count: int


class SarprasSubmissionDetailOut(SarprasSubmissionOut):
    items: list[SarprasItemOut]
