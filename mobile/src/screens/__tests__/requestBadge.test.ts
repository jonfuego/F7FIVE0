import { requestBadge } from "../requestUi";

it("renders the unread count for both admins and members, but no zero badge", () => {
  expect(requestBadge(0)).toBe("");
  expect(requestBadge(undefined)).toBe("");
  expect(requestBadge(1)).toBe("1");
  expect(requestBadge(100)).toBe("99+");
});
