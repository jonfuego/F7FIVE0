// A joiner's catch-up icon on another member's phone: room.member_sync for a member who is not me
// walks buffering -> behind -> ready, the icon (memberStatus) shows, stays, then clears.
import { EMPTY_VIEW, reduceEvent, type RoomMember, type RoomSnapshot, type RoomView } from "../rooms";
import { memberStatus } from "../roomView";

const member = (over: Partial<RoomMember>): RoomMember => ({
  id: "u1", display_name: "Ann", role: "member", can_control: false, has_control: false,
  presence: "here", sync: "ready", ...over,
});

const snap = (): RoomSnapshot => ({
  room: { id: "r1", host_user_id: "u0", media_file_id: "m1", media_kind: "movie", title: "T", state: "open", everyone_controls: false, max_members: 6 },
  state: { room_id: "r1", rev: 1, playing: true, anchor_pos_ms: 0, anchor_server_ms: 0, media_file_id: "m1", hold: null, cmd: null, by_user_id: null, server_ms: 0 },
  members: [member({ id: "u0", display_name: "Host", role: "host" }), member({})],
  me: { user_id: "u0", is_host: true, has_control: true },
});

test("room.member_sync for another member: buffering and behind show the icon, ready clears it; other rooms and members are untouched", () => {
  let v: RoomView = { ...EMPTY_VIEW, snapshot: snap(), lastRev: 1 };
  const icons: (string | null)[] = [];
  for (const sync of ["buffering", "behind", "ready"]) {
    v = reduceEvent(v, { type: "room.member_sync", data: { room_id: "r1", user_id: "u1", sync } }, 0).view;
    icons.push(memberStatus(v.snapshot!.members[1]));
  }
  expect(icons).toEqual(["buffering", "buffering", null]);
  expect(v.snapshot!.members[0].sync).toBe("ready");
  const other = reduceEvent(v, { type: "room.member_sync", data: { room_id: "elsewhere", user_id: "u1", sync: "behind" } }, 0);
  expect(other.view.snapshot!.members[1].sync).toBe("ready");
});
