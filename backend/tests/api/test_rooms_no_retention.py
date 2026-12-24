"""Q5 (Jon, 2026-12-23, spec v2.1 amendments): no retention job and no retention
setting. Chat stays until a sender or an admin deletes it, or an admin deletes the
room."""
from __future__ import annotations

import pathlib
import re
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.models.room import WatchRoom
from app.services import app_settings, room_settings, rooms

from tests.api.test_rooms_release_defaults import c  # noqa: F401  (fixture)
from tests.rooms_support import mk_library, mk_movie_file

APP_DIR = pathlib.Path(__file__).resolve().parents[2] / "app"


# ---- Q5: no retention job, no retention setting --------------------------------------
def test_q5_settings_have_no_retention_field(c):
    out = c.client.get("/api/admin/rooms/settings", headers=c.admin).json()
    assert set(out) == {"enabled", "max_members"}
    assert "retention_days" not in room_settings.RoomSettings.__dataclass_fields__
    put = c.client.put("/api/admin/rooms/settings", headers=c.admin,
                       json={"max_members": 4, "enabled": True}).json()
    assert put == {"enabled": True, "max_members": 4}


@pytest.mark.parametrize("body", [{"retention_days": 7}, {"retention_days": 30, "enabled": True}])
def test_q5_a_retention_value_is_refused_not_ignored(c, body):
    r = c.client.put("/api/admin/rooms/settings", headers=c.admin, json=body)
    assert r.status_code == 422
    assert app_settings.get(c.db, "rooms:retention_days") is None


def test_q5_ended_rooms_stay_in_the_admin_list_however_old(c):
    mf = mk_movie_file(c.db, library=mk_library(c.db))
    rid = uuid.UUID(rooms.create_room(c.db, c.host_user, mf.id)["room"]["id"])
    rooms.end_room(c.db, c.host_user, rid)
    row = c.db.get(WatchRoom, rid)
    row.ended_at = datetime.now(timezone.utc) - timedelta(days=4000)
    c.db.commit()
    listed = c.client.get("/api/admin/rooms", headers=c.admin).json()
    assert [r["id"] for r in listed] == [str(rid)]
    assert listed[0]["state"] == "ended"


def test_q5_nothing_in_the_app_deletes_rooms_or_chat_on_a_schedule():
    """No retention setting, no purge job. A room row or message row is removed only by
    a sender, an admin, or a room delete an admin asks for (Range D)."""
    text = "\n".join(p.read_text(encoding="utf-8") for p in APP_DIR.rglob("*.py"))
    assert "rooms:retention" not in text
    assert not re.search(r"retention_days.*room|room.*retention_days", text, re.I)
    sched = (APP_DIR / "scheduler.py").read_text(encoding="utf-8")
    assert not re.search(r"room.*(purge|retention|prune)|(purge|retention|prune).*room",
                         sched, re.I)
