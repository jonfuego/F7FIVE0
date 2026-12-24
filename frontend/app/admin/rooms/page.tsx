// /admin/rooms

"use client";

import { useCallback, useEffect, useState } from "react";
import { AdminPageHeader } from "@/components/admin/AdminPageHeader";
import { RoomsCard, type AdminRoom, type RoomSettings } from "@/components/admin/RoomsCard";
import { apiGet, apiPost, apiPut } from "@/lib/client-api";

export default function AdminRoomsPage() {
  const [rooms, setRooms] = useState<AdminRoom[] | null>(null);
  const [settings, setSettings] = useState<RoomSettings | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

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

  return (
    <>
      <AdminPageHeader title="Watch together" />
      {error ? (
        <p role="alert" className="mb-3 text-sm text-danger">
          {error}
        </p>
      ) : null}
      {rooms && settings ? (
        <RoomsCard rooms={rooms} settings={settings} busy={busy} onSettings={(n) => void save(n)} onEnd={(id) => void end(id)} />
      ) : null}
    </>
  );
}
