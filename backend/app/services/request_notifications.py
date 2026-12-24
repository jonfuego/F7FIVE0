"""In-app notifications for the request flow. Each helper adds rows to the caller's
session and never commits, so a notification lives or dies with the change that
caused it (a lost insert race leaves none)."""
from __future__ import annotations

from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.notification import (
    KIND_REQUEST_AVAILABLE, KIND_REQUEST_DENIED, KIND_REQUEST_NEW, Notification,
)
from app.models.request import Request
from app.models.user import User, UserRole


def _label(req: Request) -> str:
    return f"{req.title} ({req.year})" if req.year else req.title


def notify_admins_new_request(db: Session, req: Request, requester: User) -> None:
    """Tell every active admin (except the requester) a request is waiting."""
    admin_ids = db.scalars(
        select(User.id).where(User.role == UserRole.admin, User.is_active.is_(True),
                              User.id != requester.id)
    ).all()
    for uid in admin_ids:
        db.add(Notification(
            user_id=uid, kind=KIND_REQUEST_NEW, request_id=req.id,
            title=f"{requester.display_name} requested {_label(req)}",
        ))


def notify_available(db: Session, req: Request) -> None:
    db.add(Notification(
        user_id=req.user_id, kind=KIND_REQUEST_AVAILABLE, request_id=req.id,
        title=f"{_label(req)} is now available",
    ))


def notify_denied(db: Session, req: Request, note: Optional[str]) -> None:
    db.add(Notification(
        user_id=req.user_id, kind=KIND_REQUEST_DENIED, request_id=req.id,
        title=f"{_label(req)} was denied", body=note or None,
    ))
