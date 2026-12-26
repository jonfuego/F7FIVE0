// /admin/rooms

"use client";

import { useCallback, useEffect, useState } from "react";
import { AdminPageHeader } from "@/components/admin/AdminPageHeader";
import { AdminRoomChat, RoomsCard, type AdminChat, type AdminRoom, type RoomSettings } from "@/components/admin/RoomsCard";
import { apiDelete, apiGet, apiPost, apiPut } from "@/lib/client-api";
import type { ChatPage } from "@/lib/rooms";

export default function AdminRoomsPage() {
  const [rooms, setRooms] = useState<AdminRoom[] | null>(null);
  const [settings, setSettings] = useState<RoomSettings | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [chat, setChat] = useState<AdminChat | null>(null);

  const load = useCallback(async () => {
    try {
      const [list, s] = await Promise.all([
        apiGet<AdminRoom[]>("/api/admin/rooms"),
        apiGet<RoomSettings>("/api/admin/rooms/settings"),
      ]);
      setRooms(list);
      setSettings(s);
      setError(null);
    } catch {
      setError("Could not load rooms");
    }
  }, []);

  useEffect(() => {
    void load();
    const id = window.setInterval(() => void load(), 15_000);
    return () => window.clearInterval(id);
  }, [load]);

  async function save(next: RoomSettings) {
    setBusy(true);
    try {
      setSettings(await apiPut<RoomSettings>("/api/admin/rooms/settings", next));
      setError(null);
    } catch {
      setError("Could not save");
    } finally {
      setBusy(false);
    }
  }

  async function end(roomId: string) {
    setBusy(true);
    try {
      await apiPost(`/api/admin/rooms/${encodeURIComponent(roomId)}/end`, {});
      await load();
    } catch {
      setError("Could not end the room");
    } finally {
      setBusy(false);
    }
  }

  async function openChat(roomId: string) {
    try {
      // up to 2000 messages a room, 100 a page
      const items: ChatPage["items"] = [];
      let after = 0;
      for (let i = 0; i < 25; i++) {
        const page = await apiGet<ChatPage>(
          `/api/admin/rooms/${encodeURIComponent(roomId)}/messages?after_seq=${after}&limit=100`,
        );
        items.push(...page.items);
        if (page.items.length < 100) break;
        after = page.items[page.items.length - 1].seq;
      }
      setChat({ roomId, items });
      setError(null);
    } catch {
      setError("Could not load messages");
    }
  }

  async function deleteMessage(messageId: string) {
    if (!chat) return;
    setBusy(true);
    try {
      await apiDelete(`/api/admin/rooms/${encodeURIComponent(chat.roomId)}/messages/${encodeURIComponent(messageId)}`);
      setChat({ ...chat, items: chat.items.map((m) => (m.id === messageId ? { ...m, body: "", deleted: true } : m)) });
      await load();
    } catch {
      setError("Could not delete the message");
    } finally {
      setBusy(false);
    }
  }

  async function deleteRoom(roomId: string) {
    if (!window.confirm("Delete this room and its chat?")) return;
    setBusy(true);
    try {
      await apiDelete(`/api/admin/rooms/${encodeURIComponent(roomId)}`);
      if (chat?.roomId === roomId) setChat(null);
      await load();
    } catch {
      setError("Could not delete the room");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <AdminPageHeader title="Watch together" />
      {error ? (
        <p role="alert" className="mb-3 text-sm text-danger">
          {error}
        </p>
      ) : null}
      {rooms && settings ? (
        <RoomsCard
          rooms={rooms}
          settings={settings}
          busy={busy}
          onSettings={(n) => void save(n)}
          onEnd={(id) => void end(id)}
          onMessages={(id) => void openChat(id)}
          onDeleteRoom={(id) => void deleteRoom(id)}
        />
      ) : null}
      {chat ? (
        <AdminRoomChat chat={chat} busy={busy} onDelete={(id) => void deleteMessage(id)} onClose={() => setChat(null)} />
      ) : null}
    </>
  );
}
