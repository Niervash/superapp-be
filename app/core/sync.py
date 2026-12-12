import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, TypeVar
from fastapi import HTTPException, status
from pydantic import BaseModel
from sqlalchemy import DateTime, ForeignKey, String, Text, UniqueConstraint, select
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.core.database import Base

TModel = TypeVar("TModel", bound=BaseModel)


class SyncMutation(Base):
    """Idempotency ledger for offline-queued batch mutations."""

    __tablename__ = "sync_mutations"
    __table_args__ = (
        UniqueConstraint("user_id", "client_mutation_id", name="uq_sync_mutation_user_client_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    client_mutation_id: Mapped[str] = mapped_column(String(64), nullable=False)
    mutation_type: Mapped[str] = mapped_column(String(40), nullable=False)
    response_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )


def get_idempotent_response(
    db: Session,
    user_id: uuid.UUID,
    client_mutation_id: str | None,
    response_cls: type[TModel],
) -> TModel | None:
    """Return previously recorded response if client_mutation_id was already processed."""
    if not client_mutation_id:
        return None
    rec = db.scalar(
        select(SyncMutation).where(
            SyncMutation.user_id == user_id,
            SyncMutation.client_mutation_id == client_mutation_id,
        )
    )
    if not rec:
        return None
    return response_cls.model_validate_json(rec.response_json)


def record_idempotent_response(
    db: Session,
    user_id: uuid.UUID,
    client_mutation_id: str | None,
    mutation_type: str,
    response_obj: BaseModel,
) -> None:
    """Persist serialized response for an idempotent mutation (caller commits)."""
    if not client_mutation_id:
        return
    db.add(
        SyncMutation(
            user_id=user_id,
            client_mutation_id=client_mutation_id,
            mutation_type=mutation_type,
            response_json=response_obj.model_dump_json(),
            created_at=datetime.now(UTC),
        )
    )


def _to_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def has_optimistic_conflict(
    existing_updated_at: datetime | None,
    base_updated_at: datetime | None,
) -> bool:
    """Return True when server record is newer than the client's base snapshot."""
    if existing_updated_at is None:
        return False
    if base_updated_at is None:
        return True
    return _to_utc(existing_updated_at) > (_to_utc(base_updated_at) + timedelta(milliseconds=5))


def raise_sync_conflict(conflicts: list[dict[str, Any]]) -> None:
    """Raise HTTP 409 Conflict with structured conflict items for client resolution."""
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={
            "code": "SYNC_CONFLICT",
            "message": "Sebagian data telah diubah di perangkat lain. Pilih versi yang akan digunakan.",
            "conflicts": conflicts,
        },
    )
