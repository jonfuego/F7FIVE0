"use client";

// Mounted once in the root layout. Starts the room store while rooms are on and
// the visitor is past the login page, and shows the invite toast. Renders nothing
// when rooms are off.

import { useEffect } from "react";
import { usePathname, useRouter } from "next/navigation";
import { RoomInviteToast } from "@/components/RoomInviteToast";
import { useFeatures } from "@/lib/features";
import { roomStore, useRoomState } from "@/lib/room-store";
import { isMusicRoom, roomWatchHref } from "@/lib/room-view";
import { RoomMusic } from "@/components/RoomMusic";

export function RoomsLayer() {
  const features = useFeatures();
  const pathname = usePathname() ?? "";
  const router = useRouter();
  const st = useRoomState();
  const on = features?.rooms?.enabled === true && !pathname.startsWith("/login");

  useEffect(() => {
    if (on) roomStore.start();
    else roomStore.stop();
  }, [on]);

  const toast = st.active ? st.view.toast : null;
  const music = st.active && isMusicRoom(st.view.snapshot);
  return (
    <>
      {music ? <RoomMusic /> : null}
      {toast ? (
        <RoomInviteToast
          invite={toast}
          onJoin={() => {
            roomStore.dismissToast();
            void roomStore.join(toast.room_id).then((snap) => {
              const href = snap ? roomWatchHref(snap) : null;
              if (href) router.push(href);
            });
          }}
          onDecline={() => {
            roomStore.dismissToast();
            void roomStore.decline(toast.room_id);
          }}
        />
      ) : null}
    </>
  );
}
