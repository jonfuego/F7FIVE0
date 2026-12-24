import { adminQueueRows, canModerateRequest, requestFailureMessage, visibleRequestSections } from "../requestUi";

it("only an admin sees the moderation queue and its actions", () => {
  expect(visibleRequestSections("admin")).toEqual(["mine", "admin"]);
  for (const role of ["member", "system", undefined]) {
    expect(visibleRequestSections(role)).toEqual(["mine"]);
    expect(canModerateRequest(role, "pending")).toBe(false);
  }
  expect(canModerateRequest("admin", "pending")).toBe(true);
  expect(canModerateRequest("admin", "approved")).toBe(false);
  expect(canModerateRequest("admin", "denied")).toBe(false);
});

it("the admin queue has pending and stuck approved requests, not the rest", () => {
  const rows = [
    { id: "1", status: "pending", stuck: false },
    { id: "2", status: "approved", stuck: true },
    { id: "3", status: "approved", stuck: false },
    { id: "4", status: "denied", stuck: false },
    { id: "5", status: "available", stuck: false },
  ];
  expect(adminQueueRows(rows).map((x) => x.id)).toEqual(["1", "2"]);
});

it("shows a useful message when an admin's instant add is misconfigured or the arr is down", () => {
  expect(requestFailureMessage("radarr_quality_profile_id / radarr_root_folder not configured", 422))
    .toMatch(/quality profile and root folder/);
  expect(requestFailureMessage("arr_add_failed", 502)).toMatch(/Radarr or Sonarr/);
  expect(requestFailureMessage(undefined, 500)).toMatch(/Please try again/);
});
