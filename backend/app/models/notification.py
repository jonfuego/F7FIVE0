"""In-app notifications. Today they carry the request flow: an admin hears a
request arrived, the requester hears it is available or was denied. The app has
no push channel, so the phone and web poll the list and show a badge."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models._mixins import UUIDPKMixin

KIND_REQUEST_NEW = "request_new"
KIND_REQUEST_AVAILABLE = "request_available"
KIND_REQUEST_DENIED = "request_denied"
# The kinds the Requests screens may show or mark read. Any other kind stays out
# of their list, their unread count and their mark-all.
REQUEST_KINDS = (KIND_REQUEST_NEW, KIND_REQUEST_AVAILABLE, KIND_REQUEST_DENIED)


class Notification(UUIDPKMixin, Base):
    __tablename__ = "notifications"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False,
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(String(600), nullable=False)
    body: Mapped[Optional[str]] = mapped_column(Text)
    request_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("requests.id", ondelete="SET NULL"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False,
    )
    read_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    __table_args__ = (Index("ix_notifications_user_read", "user_id", "read_at"),)
