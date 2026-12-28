// One Watch Together session for the signed-in user, in the root layout so it survives navigation
// (spec Range C). It opens the live channel only while rooms are enabled (`rooms.enabled` from
// /api/client/features) and someone is signed in, feeds every live event to the RoomSession, and passes
// React Native AppState changes to it (foreground: fresh snapshot; 30 s in the background: the stream
// closes and this client is away).
import { useQuery } from "@tanstack/react-query";
import React, { useEffect, useMemo, useRef, useState } from "react";
import { AppState } from "react-native";

import { useApi, useAuth } from "@/state/auth";
import { createRoomClient, type RoomClient } from "./roomClient";
import { ROOM_OFF, RoomContext, type RoomActions, type RoomContextValue } from "./RoomContext";
import { RoomSession, type AppStateName, type RoomSessionState } from "./roomSession";

type Features = { rooms?: { enabled?: boolean } };

/** `rooms.enabled` from the features endpoint (absent on an older server: off). */
export function roomsEnabled(features: Features | undefined): boolean {
  return features?.rooms?.enabled === true;
}

export function RoomProvider({ children }: { children: React.ReactNode }): React.ReactElement {
  const api = useApi();
  const { status } = useAuth();
  const signedIn = status === "signedIn";
  const features = useQuery({
    queryKey: ["client-features"],
    queryFn: () => api.json<Features>("/api/client/features"),
    staleTime: 5 * 60_000,
    enabled: signedIn,
  });
  const enabled = signedIn && roomsEnabled(features.data);

  const [state, setState] = useState<RoomSessionState | null>(null);
  const sessionRef = useRef<RoomSession | null>(null);
  const clientRef = useRef<RoomClient | null>(null);

  useEffect(() => {
    if (!enabled) return;
    let session: RoomSession | null = null;
    const client = createRoomClient({
      api,
      onEvent: (ev) => session?.handleEvent(ev),
    });
    session = new RoomSession({
      client,
      setTimeout: (fn, ms) => setTimeout(fn, ms),
      clearTimeout: (id) => clearTimeout(id as ReturnType<typeof setTimeout>),
      onChange: setState,
    });
    sessionRef.current = session;
    clientRef.current = client;
    session.start();
    const sub = AppState.addEventListener("change", (next) => session?.appState(next as AppStateName));
    return () => {
      sub.remove();
      session?.stop();
      sessionRef.current = null;
      clientRef.current = null;
      setState(null);
    };
  }, [enabled, api]);

  const actions = useMemo<RoomActions>(
    () => ({
      create: (mediaFileId, opts) => need(sessionRef.current).create(mediaFileId, opts),
      join: (roomId) => need(sessionRef.current).join(roomId),
      decline: (roomId) => need(sessionRef.current).decline(roomId),
      leave: () => need(sessionRef.current).leave(),
      dismissToast: () => sessionRef.current?.dismissToast(),
      command: (type, posMs) => need(sessionRef.current).command(type, posMs),
      report: (r) => {
        const id = sessionRef.current?.state.view.snapshot?.room.id;
        const rev = sessionRef.current?.state.view.lastRev;
        if (!id || rev === null || rev === undefined) return;
        void clientRef.current?.report(id, { ...r, rev }).catch(() => undefined);
      },
      applySnapshot: (snap) => sessionRef.current?.applySnapshot(snap),
      sendMessage: (text) => need(sessionRef.current).sendMessage(text),
      deleteMessage: (id) => need(sessionRef.current).deleteMessage(id),
      react: (id) => need(sessionRef.current).react(id),
      pruneReactions: () => sessionRef.current?.pruneReactions(),
      createMusic: (ids, opts) => need(sessionRef.current).createMusic(ids, opts),
      queueAdd: (ids) => need(sessionRef.current).queueAdd(ids),
      queueRemove: (itemId) => need(sessionRef.current).queueRemove(itemId),
      queueMove: (itemId, to) => need(sessionRef.current).queueMove(itemId, to),
    }),
    [],
  );

  const value = useMemo<RoomContextValue>(
    () =>
      enabled && state
        ? { ...state, enabled: true, actions, api: clientRef.current?.rooms ?? null }
        : { ...ROOM_OFF, enabled },
    [enabled, state, actions],
  );
  return <RoomContext.Provider value={value}>{children}</RoomContext.Provider>;
}

function need(s: RoomSession | null): RoomSession {
  if (!s) throw new Error("rooms_off");
  return s;
}
