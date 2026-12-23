import { createFocusTracker } from "../focusTracker";

describe("focus tracker (the stand-in for Pressable's focused state on the old architecture)", () => {
  it("a focus event turns that view's focus on and a blur turns it off", () => {
    const t = createFocusTracker();
    const seen: boolean[] = [];
    t.subscribe(7, (f) => seen.push(f));
    t.handle({ eventType: "focus", tag: 7 });
    expect(t.isFocused(7)).toBe(true);
    expect(t.current()).toBe(7);
    t.handle({ eventType: "blur", tag: 7 });
    expect(t.isFocused(7)).toBe(false);
    expect(t.current()).toBeNull();
    expect(seen).toEqual([true, false]);
  });

  it("moving focus from one view to another tells both, and only those two", () => {
    const t = createFocusTracker();
    const a: boolean[] = [];
    const b: boolean[] = [];
    const c: boolean[] = [];
    t.subscribe(1, (f) => a.push(f));
    t.subscribe(2, (f) => b.push(f));
    t.subscribe(3, (f) => c.push(f));
    t.handle({ eventType: "focus", tag: 1 });
    t.handle({ eventType: "focus", tag: 2 });
    expect(a).toEqual([true, false]);
    expect(b).toEqual([true]);
    expect(c).toEqual([]);
    expect(t.current()).toBe(2);
  });

  it("a late blur for a view that already lost focus to another does not clear the new one", () => {
    const t = createFocusTracker();
    t.handle({ eventType: "focus", tag: 1 });
    t.handle({ eventType: "focus", tag: 2 });
    t.handle({ eventType: "blur", tag: 1 });
    expect(t.current()).toBe(2);
    expect(t.isFocused(2)).toBe(true);
  });

  it("ignores key events, events without a tag, and a repeated focus on the same view", () => {
    const t = createFocusTracker();
    const seen: boolean[] = [];
    t.subscribe(5, (f) => seen.push(f));
    t.handle({ eventType: "right", tag: 5 });
    t.handle({ eventType: "select", tag: 5 });
    t.handle({ eventType: "focus" });
    t.handle(null);
    t.handle(undefined);
    expect(t.current()).toBeNull();
    t.handle({ eventType: "focus", tag: 5 });
    t.handle({ eventType: "focus", tag: 5 });
    expect(seen).toEqual([true]);
  });

  it("an unsubscribed listener hears nothing more", () => {
    const t = createFocusTracker();
    const seen: boolean[] = [];
    const off = t.subscribe(9, (f) => seen.push(f));
    t.handle({ eventType: "focus", tag: 9 });
    off();
    t.handle({ eventType: "blur", tag: 9 });
    expect(seen).toEqual([true]);
  });

  it("a view that was focused before its listener subscribed is still reported as focused", () => {
    // hasTVPreferredFocus grabs focus as the view mounts, before its effect subscribes.
    const t = createFocusTracker();
    t.handle({ eventType: "focus", tag: 11 });
    expect(t.isFocused(11)).toBe(true);
  });
});
