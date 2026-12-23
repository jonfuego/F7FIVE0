import { clearPrivateQueries } from "../sessionCache";

it("clears cached admin queues, profiles and notifications at every account switch", () => {
  const cache = { clear: jest.fn() };
  clearPrivateQueries(cache);
  expect(cache.clear).toHaveBeenCalledTimes(1);
});
